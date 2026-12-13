#!/usr/bin/env python3
"""Compare the scope of active JACTIVE DT bindings in two linked builds.

A match indicates that metadata is present. The driver may still not bind.
No handset image is needed. Use this comparison only for non-DT changes.
"""
import argparse
from collections import Counter, defaultdict
from pathlib import Path
import re
import zlib

from check_c8_inventory import of_tables, scan
from check_driver_image import Tree, cells


def literals(buf):
    return set(s.decode() for s in re.findall(rb'[ -~]{3,127}(?=\x00)', buf))


def inventory(root):
    kernel = (root/'arch/arm/boot/Image').read_bytes()
    assert zlib.decompress(kernel.split(b'IKCFG_ST', 1)[1], 31) == (root/'.config').read_bytes()
    builtin = of_tables((root/'vmlinux').read_bytes())
    modules, mod_text = defaultdict(set), set()
    files = list(root.rglob('*.ko'))
    for path in files:
        raw = path.read_bytes()
        for name, matches in of_tables(raw).items():
            modules[name].update(matches)
        mod_text.update(literals(raw))
    result = {}
    image_text = literals(kernel)
    for rev in (0, 3):
        raw = (root/('arch/arm/boot/dts/qcom/msm8974-sec-jactive-r%02d.dtb' % rev)).read_bytes()
        tree = Tree(raw)
        ids = cells(tree.nodes['/']['qcom,msm-id'])
        assert len(ids) == 6
        assert set(zip(*[iter(ids)]*3)) == {(chip,rev,0) for chip in (0x7e015201,0xb8015201)}
        rows, refs = scan(tree, builtin, modules, image_text, mod_text)
        result[rev] = (raw, rows, refs)
    return result, sorted(str(p.relative_to(root)) for p in files)


def main():
    if not __debug__:
        raise RuntimeError('assertions required')
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('before', type=Path)
    ap.add_argument('candidate', type=Path)
    ap.add_argument('--output', type=Path)
    args = ap.parse_args()
    assert (args.before/'.config').read_bytes() == (args.candidate/'.config').read_bytes()
    prev, mods = inventory(args.before)
    current, linked = inventory(args.candidate)
    assert mods == linked
    print('Identical Kconfig and module set', len(linked))
    if args.output:
        args.output.mkdir(parents=True, exist_ok=True)
    for rev, (dt, nodes, refs) in current.items():
        assert prev[rev][0] == dt
        for name, a, b in (('nodes',prev[rev][1],nodes), ('refs',prev[rev][2],refs)):
            diff = (Counter(a)-Counter(b), Counter(b)-Counter(a))
            assert a == b, (rev, name, diff)
            print('r%02d' % rev, name, len(b), dict(Counter(r[0] for r in b)))
            if args.output:
                path = args.output/('r%02d-%s.tsv' % (rev,name))
                path.write_text(''.join('\t'.join(row)+'\n' for row in b))
        assert all(r[0] == 'enabled' for r in refs)
        print('Module-only OF matches', sorted({r[2] for r in nodes if r[0]=='module-table'}))


if __name__ == '__main__':
    main()
