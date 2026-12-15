#!/usr/bin/env python3
"""Pinned SHV-E470S ARM regression with optional VExpress MagMa replay."""
import argparse
import gzip
import hashlib
import json
from pathlib import Path
import struct
import time
import zlib

import check_arm_entry as entry
import check_cluster_votes as cluster
import check_idle_abort as idle
import check_pc_balance as pc
import check_sgi_window as sgi
import check_spm_pair as saw
from check_arm_entry import inflate
from check_driver_image import cells, dt_nodes, parts, release_dtbs
from check_pce_ramdisk import records


def digest(data):
    return hashlib.sha256(data).hexdigest()


def extract(image):
    """Read this tree's ARM32 CONFIG_KALLSYMS_ALL from a pinned Image."""
    def align(p):
        return (p + 15) & ~15

    first = struct.pack('<II', 0xc0008000, 0xc0008000)
    assert image.count(first) == 1
    base = image.index(first)
    p = base
    last = 0
    while last <= (addr := struct.unpack_from('<I', image, p)[0]) < 0xd0000000:
        last = addr
        p += 4
    count, = struct.unpack_from('<I', image, align(p))
    assert count == (p - base) // 4 and 100000 < count < 150000
    names = p = align(align(p) + 4)
    markers = []
    for i in range(count):
        if not i % 256:
            markers.append(p - names)
        p += image[p] + 1
    index = align(p)
    assert list(struct.unpack_from('<%dI' % len(markers), image, index)) == markers
    table = align(index + 4 * len(markers))
    tokens = image[table:table+8192].split(b'\0')[:256]
    offsets, pos = [], 0
    for token in tokens:
        offsets.append(pos)
        pos += len(token) + 1
    assert list(struct.unpack_from('<256H', image, align(table + pos))) == offsets
    p = names
    syms = {}
    for addr, in struct.iter_unpack('<I', image[base:base+4*count]):
        end = p + 1 + image[p]
        name = b''.join(tokens[j] for j in image[p+1:end]).decode('ascii')
        syms[name[1:]] = addr
        p = end
    assert syms['_text'] == 0xc0008000
    return syms


def power(node):
    return tuple(cells(node['qcom,' + key])[0] for key in
                 ['latency-us', 'ss-power', 'energy-overhead', 'time-overhead'])


def board(blob, pins):
    tree = dt_nodes(blob)
    assert saw.BOARD in tree['/']['compatible'].split(b'\0')
    assert pins['memory_reg'] == {p: v['reg'].hex() for p, v in tree.items()
                                  if p.startswith('/memory') and 'reg' in v}
    gic = tree['/soc/interrupt-controller@F9000000']
    assert gic['compatible'] == b'qcom,msm-qgic2\0'
    assert cells(gic['reg']) == (0xf9000000, 4096, 0xf9002000, 4096)
    # The LPM driver enumerates child nodes in DT order, not by the reg value.
    root = '/soc/qcom,lpm-levels/qcom,pm-cluster@0/'
    levels = [node for p, node in tree.items() if p.startswith(root+'qcom,pm-cpu/qcom,pm-cpu-level@')]
    votes = [node for p, node in tree.items() if p.startswith(root+'qcom,pm-cluster-level@')]
    assert [x['qcom,spm-cpu-mode'].rstrip(b'\0') for x in levels] == [
        b'wfi', b'retention', b'standalone_pc', b'pc']
    assert [power(x) for x in levels] == idle.LEVELS
    assert [power(x) for x in votes] == cluster.POWER
    assert [cells(x['qcom,min-child-idx'])[0] for x in votes] == [2, 2, 3]
    assert ['qcom,last-core-only' in x for x in votes] == [False, True, True]
    assert ['qcom,notify-rpm' in x for x in votes] == [False, False, True]
    for cpu in range(4):
        assert cells(tree['/cpus/cpu@%d' % cpu]['reg']) == (cpu,)
        props = tree['/soc/qcom,spm@f90%x9000' % (8 + cpu)]
        assert cells(props['qcom,core-id']) == (cpu,)
        assert 'qcom,supports-rpm-hs' not in props
        assert props[saw.KEY+'spc'] != props[saw.KEY+'pc']
    return tree


def read_boot(data, build, pins):
    ident = pins['builds'][build]
    if digest(data) != ident['boot']:
        raise ValueError('wrong boot SHA for INT' + build)
    z, rd, second, q = parts(data)
    assert digest(z) == ident['kernel'] and digest(q) == pins['qcdt']
    assert not second and digest(rd) == pins['ramdisk']
    assert data[64:576].split(b'\0')[0].decode() == pins['boot_args']
    fields = ['kernel', 'ramdisk', 'second_unused', 'tags', 'page']
    layout = {k: struct.unpack_from('<I', data, off)[0]
              for k, off in zip(fields, (12, 20, 28, 32, 36))}
    assert {k: hex(v) for k, v in layout.items()} == pins['layout']
    image = inflate(z, True)
    assert digest(image) == ident['image'] and ident['marker'].encode() in image
    config = zlib.decompress(image.split(b'IKCFG_ST', 1)[1], 31)
    assert digest(config) == pins['config']
    options = dict(line.split('=', 1) for line in config.decode().splitlines()
                   if line.startswith('CONFIG_'))
    assert all(options['CONFIG_'+k] == 'y' for k in
               ['KALLSYMS_ALL', 'SMP', 'CPU_PM', 'CPU_IDLE', 'ARM_GIC', 'E470S_BOOTDIAG'])
    assert options['CONFIG_NR_CPUS'] == '4'
    syms = extract(image)
    offset = int(options['CONFIG_PAGE_OFFSET'], 0) - int(options['CONFIG_PHYS_OFFSET'], 0)
    assert syms['_text'] - offset == layout['kernel']
    assert layout['kernel'] + len(image) <= syms['_end'] - offset <= layout['tags']
    assert layout['tags'] + len(q) <= layout['ramdisk']
    assert digest(gzip.decompress(rd)) == pins['cpio']
    fs = records(rd)
    assert fs['sbin/ueventd'][1] == b'../init'
    assert {k: digest(fs[k][1]) for k in pins['rd_files']} == pins['rd_files']
    dt = {'%08x-r%02d' % key: blob for key, blob in release_dtbs(data).items()}
    assert len(dt) == 4 and {k: digest(v) for k, v in dt.items()} == pins['boards']
    trees = {k: board(v, pins) for k, v in dt.items()}
    print('INT'+build, ident['commit'][:12], ident['marker'], 'boot/config/RD/DT verified')
    return image, syms, trees, rd


def compare_saw(kernels, full):
    for build, (image, syms, trees, _) in kernels.items():
        old = build == '49'
        for key, tree in sorted(trees.items()):
            compat = tree['/']['compatible'].split(b'\0')
            cycle = [(4, 0, 'spc'), (4, 1, 'spc' if old else 'pc'), (4, 0, 'spc')]
            for cpu in range(4) if full else (2,):
                props = tree['/soc/qcom,spm@f90%x9000' % (8 + cpu)]
                result = saw.run(image, syms, props, compat, saw.V21, cycle, vectors=full)
                assert result == [17, 17 if old else 35, 17]
            print('INT'+build, key, 'CPU0-3' if full else 'CPU2', 'SAW offsets', result)
        sgi.check(image, syms, False, boundary=True)


def check_pm(image, syms, full):
    entries = []
    for mode, peers in ([(2, 0), (2, 2), (3, 0), (3, 2)] if full else [(3, 2)]):
        entries += pc.exercise(image, syms, 'fixed', mode, peers, veto_probe=True)
    # This is a characterization of immutable INT50. A check for a fixed
    # kernel must instead require zero backend entries and exact rollback.
    wrong = sum(targets != list(range(i)) for i, targets in entries)
    print('KNOWN FAILURE INT50: -EPERM followed by backend + CPU_PM_EXIT',
          len(entries), 'excess rollbacks', wrong, 'normal retries', len(entries)//2)
    assert wrong == len(entries), entries
    if full:
        import check_rpm_reject
        pc.suite(image, syms, 'fixed')
        cluster.suite(image, syms, 'current')
        check_rpm_reject.suite(image, syms, 'fixed')
        sgi.check(image, syms, False)
    else:
        cluster.multi(image, syms, 'current', (0, 1, 3), 3, 'cancel')
        cluster.multi(image, syms, 'current', (0, 1, 3), 3, 'pending')
        print('PASS CPU2 cancel/pending, retry and drain')


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('int49', type=Path)
    p.add_argument('int50', type=Path)
    tests = p.add_mutually_exclusive_group()
    tests.add_argument('--full', action='store_true', help='all ARM cases and both VM boots')
    tests.add_argument('--arm', action='store_true', help='extended ARM cases only')
    p.add_argument('--lab', type=Path, help='private MagMa VM proof directory')
    p.add_argument('--rom', type=Path, help='local original MagMa R5 ZIP')
    p.add_argument('--out', type=Path, help='new private results directory')
    p.add_argument('--strict', action='store_true', help='fail also on known INT50 issue')
    args = p.parse_args()
    if not __debug__:
        p.error('assertions required')
    options = (args.lab, args.rom, args.out)
    if (args.full and not all(options)) or (not args.full and any(options)):
        p.error('--full requires --lab, --rom and --out together')
    if args.full and args.out.exists():
        p.error('output directory must not exist')
    pins = json.loads(Path(__file__).with_name('vboard_int50.json').read_text())
    start = time.monotonic()
    kernels = {k: read_boot(path.read_bytes(), k, pins)
               for k, path in [('49', args.int49), ('50', args.int50)]}
    extended = args.arm or args.full
    compare_saw(kernels, extended)
    image, syms, _, rd = kernels['50']
    check_pm(image, syms, extended)
    if extended:
        raw = args.int50.read_bytes()
        assert digest(raw) == pins['builds']['50']['boot']
        z, ramdisk, tables = entry.parts(raw)
        for selector, dt in sorted(tables.items()):
            print('ARM entry %08x-r%02d' % selector)
            entry.execute(z, ramdisk, dt, image, 'unmapped')
    print('ARM baseline matched in %.2fs' % (time.monotonic()-start), flush=True)
    if args.full:
        from vboard_magma import run
        run(args.lab.resolve(), args.rom, rd, pins, args.out)
    print('Baseline complete in %.2fs, known CPU PM defect remains' % (time.monotonic()-start))
    if args.strict:
        raise SystemExit(2)


if __name__ == '__main__':
    main()
