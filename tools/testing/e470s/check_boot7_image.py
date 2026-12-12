#!/usr/bin/env python3
"""Check a BOOT7 through BOOT10 boot.img against the distributed BOOT6C, 6A and rollback."""
import argparse
import gzip
from pathlib import Path
import struct
from check_arm_entry import parts as geometry, sha, inflate, execute
from check_driver_image import parts, Tree, cells, release_dtbs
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


def audit_s1(tree, proxy):
    root = '/soc/qcom,rpm-smd/rpm-regulator-smpb1'
    parent = tree.nodes[root]
    tree.active(root)
    assert parent['qcom,resource-name'] == b'smpb\0'
    assert cells(parent['qcom,resource-id']) == (1,)
    assert not cells(parent.get('qcom,allow-atomic', bytes(4)))[0]
    for suffix, mask in (('', 3), ('-ao', 1), ('-so', 2)):
        node = root + '/regulator-s1' + suffix
        tree.active(node)
        v = tree.nodes[node]
        assert cells(v['qcom,set']) == (mask,)
        assert cells(v['regulator-min-microvolt']) == (675000,)
        assert cells(v['regulator-max-microvolt']) == (1050000,)
        assert not {'regulator-always-on', 'regulator-boot-on'}.intersection(v)
        links = []
        for path, props in tree.nodes.items():
            try:
                tree.active(path)
            except AssertionError:
                continue
            links += [path+'/'+k for k, val in props.items()
                      if k.endswith('-supply') and tree.handles.get(val) == node]
        expected = []
        if mask == 3:
            expected.append('/soc/qcom,mss@fc880000/vdd_mx-supply')
            if not proxy:
                expected.append('/soc/qcom,wcnss-wlan@fb000000/qcom,pronto-vddmx-supply')
        elif mask == 2:
            assert cells(v['qcom,init-voltage']) == (675000,)
        elif proxy:
            assert cells(v['qcom,proxy-consumer-voltage']) == (1050000, 1050000)
            expected.append(node+'/proxy-supply')
        assert sorted(links) == sorted(expected), links
        assert ('qcom,proxy-consumer-enable' in v) == (proxy and mask == 1)
        print('S1', '3.10' if proxy else '3.4', 'set', mask, 'DT links', links)


def clock_supplies(tree):
    path = '/soc/qcom,clock-krait@f9016000'
    tree.active(path)
    result = {k: tree.handles[v] for k,v in tree.nodes[path].items() if k.endswith('-supply')}
    assert set(result) == {'cpu%d-supply' % i for i in range(4)} | {
        'l2-dig-supply', 'hfpll-dig-supply', 'hfpll-analog-supply'}
    for supplier in result.values():
        tree.active(supplier)
    for i in range(4):
        assert result['cpu%d-supply' % i].endswith('regulator@f90%x8000' % (i+8))
    assert result['l2-dig-supply'].endswith('/regulator-s2-corner-ao')
    assert result['hfpll-dig-supply'] == result['l2-dig-supply']
    assert result['hfpll-analog-supply'].endswith('/regulator-l12-ao')
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ('boot6a', 'boot6c', 'rollback', 'boot', 'build'):
        parser.add_argument(arg, type=Path)
    parser.add_argument('--entry', action='store_true')
    parser.add_argument('--boot7', type=Path, help='For BOOT8 supply the original BOOT7 image')
    parser.add_argument('--boot8', type=Path, help='For BOOT9 supply the original BOOT8 and BOOT7 images')
    parser.add_argument('--boot9', type=Path, help='For BOOT10 supply the BOOT7, 8 and 9 control images')
    args = parser.parse_args()
    version = 8 if args.boot7 else 7
    a, c, stock, new = [p.read_bytes() for p in
                        (args.boot6a, args.boot6c, args.rollback, args.boot)]
    assert (sha(a), sha(c), sha(stock)) == (BOOT6A, BOOT6C, STOCK)
    if args.boot7:
        seven = args.boot7.read_bytes()
        assert sha(seven) == '2525f19f7b1b7fdb2953fc0665883952f4d5e967708c410cad7d4c46adb32d37'
        assert new == pack(seven, args.build) and parts(seven)[1:] == parts(new)[1:]
    if args.boot8:
        assert args.boot7
        version = 9
        eight = args.boot8.read_bytes()
        assert sha(eight) == 'abc360a099b6b5d8b52780d44223ea662a7d01aa763daeb1e52190f6b69611d3'
        assert new == pack(eight, args.build) and parts(eight)[1:] == parts(new)[1:]
    if args.boot9:
        assert args.boot8
        version = 10
        nine = args.boot9.read_bytes()
        assert sha(nine) == '0b7a31a8e3e89c5269ded1bf75c7788bd5cf6901164c80ab7bcdbd510c4a7bde'
        assert new == pack(nine, args.build) and parts(nine)[1:] == parts(new)[1:]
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
    assert all(s+b'\0' in raw for s in (b'P%d_BUILD' % version, b'P7_LOCK_IN', b'P7_DONE', b'PID1_MOUNT'))
    if version == 10:
        assert b'P9_BUILD\0' not in raw and 'e470s_s1_unvote' in syms
        for tag in ('PEERS', 'A_UV', 'S_UV', 'OTHER_A_UV', 'OTHER_S_UV', 'A_KEYS', 'S_KEYS',
                    'V_MIN', 'V_LOCK_IN', 'V_LOCKED', 'V_OLD', 'V_SET_RET', 'V_RPM_IN', 'V_RPM_RET'):
            assert ('P10_'+tag+'\0').encode() in raw
    if version >= 9:
        assert b'P8_BUILD\0' not in raw and 'e470s_rpm_watch' in syms
        assert all(b'rpm-standalone' not in dt for dt in tables.values())
        for tag in ('QUEUE', 'QUEUE_FAIL', 'DATA', 'TASK', 'RX', 'MATCH', 'ORPHAN',
                    'LOOKUP', 'NO_ENTRY', 'LOCK_IN', 'LOCKED', 'WOKE'):
            assert ('P9_'+tag+'\0').encode() in raw
    if version >= 8:
        assert b'P7_BUILD\0' not in raw and 'e470s_s1_disable' in syms
        for tag in ('CORE_LOCKED', 'PROVIDER_IN', 'RPM_LOCKED', 'ACTIVE_EN', 'SLEEP_EN',
                    'A_SEND_IN', 'A_ACK_IN', 'A_ACK_RET', 'S_SEND_IN', 'S_ACK_IN',
                    'S_ACK_RET', 'AGG_RET', 'PROVIDER_RET', 'CORE_RET', 'CORE_UNLOCKED'):
            assert ('P8_'+tag+'\0').encode() in raw
    print('PASS header except size and digest, RD1, QCDT byte equality, slot 362', hex(slot))
    arm = Arm(raw, syms)
    controls, stocks = release_dtbs(a), release_dtbs(stock)
    for key, blob in sorted(tables.items()):
        before, after, old = Tree(controls[key]), Tree(blob), Tree(stocks[key])
        audit(old, False)
        audit(after, True)
        audit_s1(old, False)
        audit_s1(after, True)
        if version == 10:
            assert clock_supplies(old) == clock_supplies(after)
            for path in ('/soc/qcom,gcc@fc400000', '/soc/qcom,mmsscc@fd8c0000',
                         '/soc/qcom,lpasscc@fe000000'):
                after.active(path)
                rail = after.handles[after.nodes[path]['vdd_dig-supply']]
                after.active(rail)
                assert rail.endswith('/regulator-s2-corner')
            wlan = '/soc/qcom,wcnss-wlan@fb000000'
            old.active(wlan)
            assert after.nodes[wlan]['status'] == b'disabled\0'
            assert after.nodes['/soc/qcom,msm-cpufreq']['clock-names'].split(b'\0')[:-1] == [
                b'l2_clk', b'cpu0_clk', b'cpu1_clk', b'cpu2_clk', b'cpu3_clk']
            print('PASS %#x r%02d' % key, 'Krait CPU, L2, HFPLL, GCC, MMSS and LPASS supplies')
        assert compare(before, after, old, True) == 9
        reject_regressions(before, blob, old, True)
        assert spmi(raw, syms, after) == list(range(2, 9))
        replay(arm, before, after, True)
        print('PASS %#x r%02d' % key, '6C DT, 7 negative cases, ARM SPMI/GPIO/probe/lookup')
        if args.entry:
            execute(z, rd, blob, raw, 'unmapped' if key[1] == 0 else 'busy')
            print('PASS %#x r%02d' % key, 'ARM zImage to start_kernel')
    print('PASS BOOT%d' % version, sha(new), 'zImage', sha(z), 'RD1', sha(rd))


if __name__ == '__main__':
    if not __debug__:
        raise RuntimeError('assertions required')
    main()
