#!/usr/bin/env python3
"""Inventory C8 linked OF tables, enabled DT nodes and common provider references.
Coverage hints only. A table/string match does not imply registration or probe.
"""
import argparse
from collections import Counter, defaultdict
from hashlib import sha256
import gzip
from pathlib import Path
import re
from struct import unpack_from

from check_driver_image import Tree, cells, parts, release_dtbs
from read_boot6 import MARK, SLOT, load
from pack_pce_ramdisk import archive_records


def of_tables(elf):
    """Conservative ARM32 struct of_device_id array candidates with sentinel."""
    assert elf[:6] == b'\x7fELF\1\1' and unpack_from('<H', elf, 18)[0] == 40
    shoff = unpack_from('<I', elf, 32)[0]
    size, count = unpack_from('<HH', elf, 46)
    sh = [unpack_from('<10I', elf, shoff+i*size) for i in range(count)]
    ids = defaultdict(set)
    for table in sh:
        if table[1] != 2:  # SHT_SYMTAB
            continue
        names = sh[table[6]][4]
        for pos in range(table[4], table[4]+table[5], table[9]):
            name, value, n, typ, _, idx = unpack_from('<IIIBBH', elf, pos)
            if typ & 15 != 1 or n < 392 or n % 196 or not 0 < idx < count:
                continue
            sec = sh[idx]
            if sec[1] != 1 or not (sec[2] & 2):
                continue
            off = value-sec[3]
            if not 0 <= off <= sec[5]-n:
                continue
            raw = elf[sec[4]+off:sec[4]+off+n]
            if any(raw[-196:-4]):
                continue
            fields = [raw[i+64:i+192].split(b'\0')[0] for i in range(0,n-196,196)]
            if not all(re.fullmatch(rb'[ -~]{0,127}', s) for s in fields):
                continue
            sym = elf[names+name:elf.index(0,names+name)].decode()
            for s in fields:
                if s:
                    ids[s.decode()].add(sym)
    return ids


def enabled(tr, path):
    while path:
        if tr.nodes[path].get('status',b'okay\0') not in (b'okay\0',b'ok\0'):
            return False
        path = path.rpartition('/')[0]
    return True


SPECS = {'clocks':'clock', 'resets':'reset', 'dmas':'dma', 'phys':'phy',
         'iommus':'iommu', 'power-domains':'power-domain', 'interrupts-extended':'interrupt',
         'pwms':'pwm', 'io-channels':'io-channel', 'mboxes':'mbox'}


def providers(tr, key, raw):
    if key.endswith('-supply') or key == 'interrupt-parent' or re.fullmatch(r'pinctrl-\d+', key):
        kind = None
    elif key in SPECS:
        kind = SPECS[key]
    elif re.search(r'(^|-)gpios?$', key):
        kind = 'gpio'
    else:
        return
    while raw:
        handle, raw = raw[:4], raw[4:]
        if handle == bytes(4):
            yield 'placeholder', '-'
            continue
        if handle not in tr.handles:
            yield 'unparsed', handle.hex()
            return
        target = tr.handles[handle]
        if kind:
            spec = tr.nodes[target].get('#'+kind+'-cells', b'')
            if len(spec) != 4 or 4*cells(spec)[0] > len(raw):
                yield 'nonstandard', target
                return
            raw = raw[4*cells(spec)[0]:]
        yield ('enabled' if enabled(tr, target) else 'inactive'), target


def scan(tree, builtin, modules, literals, module_text):
    nodes, refs = [], []
    for p,n in tree.nodes.items():
        if not enabled(tree, p):
            continue
        if 'compatible' in n:
            cs = n['compatible'].rstrip(b'\0').decode().split('\0')
            for label, lookup in (('linked-table', builtin), ('module-table',modules),
                                  ('kernel-text', literals), ('module-text',module_text)):
                if any(c in lookup for c in cs):
                    break
            else:
                label = 'no-literal'
            hits = sorted(set().union(*(builtin.get(c,set()) | modules.get(c,set()) for c in cs)))
            nodes.append((label,p,'|'.join(cs),'|'.join(hits)))
        for key,v in n.items():
            for state,target in providers(tree,key,v):
                refs.append((state,p,key,target))
    return nodes, refs


def logs(captures):
    for ver, cap in enumerate(captures,4):
        raw = load(cap)
        splits = list(re.finditer(rb'(?m)^\{\d+\} sbl1_ddr_init',raw))
        assert splits and splits[0].start() == 0
        first = raw[:splits[1].start()] if len(splits) > 1 else raw
        markers, seen, results, pending = [], set(), {}, []
        for line in first.splitlines():
            m = MARK.fullmatch(line)
            if m:
                session, name, code = m.groups()
                seen.add(session)
                markers.append((name.decode(),int(code)))
            s = SLOT.fullmatch(line)
            if s:
                sign, slot, code = s.groups()
                if sign == b'+':
                    assert slot not in results and code is None
                    pending.append(slot)
                else:
                    assert pending.pop() == slot
                    results[slot] = int(code)
        assert len(seen) == 1 and ('I20C%d_BUILD'%ver,0) in markers
        assert [r for k,r in markers if k=='DSI_RET'] == [0,-19]
        assert markers.index(('PANEL_REGISTER',1)) < markers.index(('DSI_RET',0))
        assert len(results) == (843 if ver == 6 else 846)
        assert pending == ([b'363'] if ver == 6 else [])
        errors = {k:v for k,v in results.items() if v < 0}
        assert errors == {b'07c':-1,b'07d':-1,b'21a':-19,b'33e':-12}
        print('C%d'%ver, len(first.splitlines()), 'lines',len(results),'returns',markers[-1],sha256(first).hexdigest())


def main():
    if not __debug__:
        raise RuntimeError('run with assertions enabled')
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('build',type=Path)
    ap.add_argument('image',type=Path)
    ap.add_argument('--output',type=Path)
    ap.add_argument('--captures',type=Path,nargs=4,metavar=('C4','C5','C6','C7'))
    args = ap.parse_args()
    z = args.build
    img = args.image.read_bytes()
    assert sha256(img).hexdigest() == 'c056722d241b27aafeb1a94c5f1edcd7b5f47f3b60bd26718f7ceac96fec7cf5'
    boot = z/'arch/arm/boot'
    assert (boot/'zImage').read_bytes() == parts(img)[0]
    kernel = (boot/'Image').read_bytes()
    config = gzip.decompress(kernel[kernel.index(b'IKCFG_ST\x1f\x8b')+8:].split(b'IKCFG_ED')[0])
    assert config == (z/'.config').read_bytes()
    rd = {n:b for n, _, b, _ in archive_records(gzip.decompress(parts(img)[1]))}
    assert sha256(rd['init']).hexdigest() == 'dd9e4ae346ae188c7d88018a5de748aaade16c94121a9ba6cd9f8b805bc54f99'
    assert not any(n.endswith('.ko') for n in rd)
    mods = list(z.rglob('*.ko'))
    assert len(mods) == 17
    builtin = of_tables((z/'vmlinux').read_bytes())
    modules, module_text = defaultdict(set), set()
    def strings(raw):
        return set(x.decode() for x in re.findall(rb'[ -~]{3,127}(?=\x00)',raw))
    literals = strings(kernel)
    for mod in mods:
        binary = mod.read_bytes()
        for key, syms in of_tables(binary).items():
            modules[key].update(syms)
        module_text.update(strings(binary))
    assert 'qcom,mdss-dsi-ctrl' in builtin
    print('config',Counter(re.findall(rb'^CONFIG_\w+=(y|m)$', config,re.M)), 'ko',len(mods),
          'OF compatibles',len(builtin),len(modules))
    baseline = {}
    for (chip,rev),blob in sorted(release_dtbs(img).items()):
        tree = Tree(blob)
        nodes,refs = scan(tree,builtin,modules,literals,module_text)
        assert baseline.setdefault(rev,(nodes,refs)) == (nodes,refs)
        assert {n[2] for n in nodes if n[0]=='module-table'} == {'qcom,msm_tspp','qcom,qcrypto'}
        assert len(nodes) == {0:460,3:461}[rev]
        assert [r[2] for r in refs if r[0]!='enabled'] == ['flash-wa-supply']
        assert len(refs) == {0:217,3:222}[rev]
        print('%08x r%02d'%(chip,rev),len(tree.nodes),len(nodes),Counter(n[0] for n in nodes),
              len(refs),Counter(r[0] for r in refs))
        if args.output:
            for name, rows in (('nodes',nodes),('refs',refs)):
                path = args.output/('r%02d-%s.tsv'%(rev,name))
                path.write_text(''.join('\t'.join(r)+'\n' for r in rows))
    assert set(baseline[0][0]) < set(baseline[3][0])
    assert [n[1] for n in baseline[3][0] if n not in baseline[0][0]] == ['/soc/earjack']
    if args.captures:
        logs(args.captures)


if __name__ == '__main__':
    main()
