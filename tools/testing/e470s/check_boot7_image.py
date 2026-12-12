#!/usr/bin/env python3
"""Check one BOOT7 boot.img against the distributed BOOT6C, 6A and rollback."""
import argparse
import gzip
from pathlib import Path
import struct
from check_arm_entry import parts as geometry, sha, inflate, execute
from check_driver_image import parts, Tree, release_dtbs
from check_mpp1 import STOCK, RD1, spmi
from check_pmic_image import BOOT6A, compare, reject_regressions
from check_pmic_arm import Arm, replay
from pack_magma import pack

BOOT6C = 'ec5decdd2305a4a9ecd22a560d823b2361afa8d3ab377de351c603091e496b38'
RAILS = ('8941_l12', '8841_s2_corner', '8841_s1_ao')


def audit(tree, proxy):
    for rail in RAILS:
        key, = [p for p, v in tree.nodes.items()
                if '/qcom,rpm-smd/' in p and v.get('regulator-name') == rail.encode() + b'\0']
        tree.active(key)
        provider = tree.nodes[key]
        links = []
        for path, props in tree.nodes.items():
            try:
                tree.active(path)
            except AssertionError:
                continue
            links.extend(path + '/' + k for k, v in props.items()
                         if k.endswith('-supply') and tree.handles.get(v) == key)
        assert ('qcom,proxy-consumer-enable' in provider) == proxy
        if proxy:
            assert tree.handles[provider['proxy-supply']] == key
        if rail == '8941_l12':
            assert any(p.endswith('mdss_dsi@fd922800/vddio-supply') for p in links)
        elif rail == '8841_s2_corner':
            assert any(p.endswith('mdss_mdp@fd900000/vdd-cx-supply') for p in links)
            if proxy:
                assert sum(p.endswith('/vdd_dig-supply') for p in links) >= 3
        else:
            assert rail == '8841_s1_ao'
            assert links == ([key + '/proxy-supply'] if proxy else [])
            parent = key.rpartition('/')[0]
            for child in ('regulator-s1', 'regulator-s1-ao', 'regulator-s1-so'):
                tree.active(parent+'/'+child)
        print('3.10' if proxy else '3.4', rail, 'enabled DT references', sorted(links))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ('boot6a', 'boot6c', 'rollback', 'boot', 'build'):
        parser.add_argument(arg, type=Path)
    parser.add_argument('--entry', action='store_true')
    args = parser.parse_args()
    a, c, stock, new = [p.read_bytes() for p in
                        (args.boot6a, args.boot6c, args.rollback, args.boot)]
    assert (sha(a), sha(c), sha(stock)) == (BOOT6A, BOOT6C, STOCK)
    assert new == pack(c, args.build)
    assert c[:8] == new[:8] and c[12:576] == new[12:576] and c[596:2048] == new[596:2048]
    assert parts(c)[1:] == parts(new)[1:]
    z, rd, tables = geometry(new)
    assert sha(rd) == RD1 and gzip.decompress(rd).startswith(b'070701')
    syms = {n: int(addr, 16) for addr, _, n in
            (l.split(maxsplit=2) for l in (args.build/'System.map').read_text().splitlines())}
    raw = inflate(z, True)
    assert raw == (args.build/'arch/arm/boot/Image').read_bytes()
    slot = syms['__initcall_start'] + (0x362-1)*4
    assert struct.unpack_from('<I', raw, slot-syms['_text'])[0] == syms['regulator_proxy_consumer_remove_all']
    assert all(s+b'\0' in raw for s in (b'P7_BUILD', b'P7_LOCK_IN', b'P7_DONE', b'PID1_MOUNT'))
    print('PASS header except size and digest, RD1, QCDT byte equality, slot 362', hex(slot))
    arm = Arm(raw, syms)
    controls, stocks = release_dtbs(a), release_dtbs(stock)
    for key, blob in sorted(tables.items()):
        before, after, old = Tree(controls[key]), Tree(blob), Tree(stocks[key])
        audit(old, False)
        audit(after, True)
        assert compare(before, after, old, True) == 9
        reject_regressions(before, blob, old, True)
        assert spmi(raw, syms, after) == list(range(2, 9))
        replay(arm, before, after, True)
        print('PASS %#x r%02d' % key, '6C DT, 7 negative cases, ARM SPMI/GPIO/probe/lookup')
        if args.entry:
            execute(z, rd, blob, raw, 'unmapped' if key[1] == 0 else 'busy')
            print('PASS %#x r%02d' % key, 'ARM zImage to start_kernel')
    print('PASS BOOT7', sha(new), 'zImage', sha(z), 'RD1', sha(rd))


if __name__ == '__main__':
    if not __debug__:
        raise RuntimeError('assertions required')
    main()
