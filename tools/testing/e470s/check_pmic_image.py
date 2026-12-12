#!/usr/bin/env python3
"""Verify an extracted BOOT6B or BOOT6C boot.img against BOOT6A and LeeG."""
import argparse
import gzip
from pathlib import Path
import struct

from check_arm_entry import sha, inflate, execute
from check_driver_image import Tree, cells, parts, release_dtbs
from check_mpp1 import spmi, STOCK, RD1
from check_pmic_arm import Arm, replay
from pack_magma import pack

BOOT6A = '78afd548d3dffd5b321721898dc8c4c0c5a482f6bf9d148a5d471396f46229d7'
KERNEL = '3fcd726631e9bcacad3572b89d37a805154c1723fa65312da810e2927291b3a7'
PM = '/soc/qcom,spmi@fc4c0000/qcom,pm8941@'
MPPS, GPIOS = PM+'0/mpps', PM+'0/gpios'
ETH, SOUND = '/soc/spi_eth_phy_vreg', '/soc/sound'
GPIO15 = GPIOS+'/gpio@ce00'
MVS, BOOST = PM+'1/regulator@8300', PM+'1/regulator@a000'
OTG = PM+'0/qcom,charger/qcom,usb-chgpth@1300'
MCLK = dict(mode=1, pull=5, **{'output-type': 0, 'vin-sel': 2,
            'out-strength': 1, 'src-sel': 2, 'master-en': 1})


def ref_cell(path, key, index):
    # Only allow renumbering in reference fields used by these two DTBs.
    if key in ('target-dev', 'interrupt-parent', 'samsung,sdio-host',
               'qcom,misc-ref', 'qcom,msm-imem-phandle', 'qcom,target-dev',
               'qcom,usb-dbm') or key.startswith('qcom,gpio-') or key.endswith('-supply'):
        return index == 0
    if key == 'clocks':
        return index % 2 == 0
    if key == 'interrupt-map':
        # msm8974.dtsi has two USB IRQ routes. Cell 4 is IRQ 133,
        # cell 8 is the parent of the second route (PMIC ID).
        return path == '/soc/ssusb@f9200000' and index == 8
    return key in ('phandle', 'linux,phandle', 'usb-phy', 'pinctrl-0',
                   'pinctrl-1', 'qcom,iommu-contexts')


def compare(old, new, stock, combined):
    assert list(old.nodes) == list(new.nodes)
    removed = {MPPS} | ({OTG} if combined else set())
    assert set(old.handles.values()) - removed == set(new.handles.values())
    assert all(p in old.handles.values() for p in removed)
    edits = {(ETH, 'gpio')}
    if combined:
        edits.add((MVS, 'parent-supply'))
        edits.update((GPIO15, 'qcom,'+k) for k in MCLK)
    actual = set()
    for p, props in old.nodes.items():
        curr = new.nodes[p]
        for key in props.keys() | curr.keys():
            a, b = props.get(key), curr.get(key)
            if a == b:
                continue
            if (p, key) in edits:
                actual.add((p, key))
                continue
            if key in ('linux,phandle', 'phandle') and p in removed:
                assert old.handles[a] == p and b is None
                continue
            assert a and b and len(a) == len(b) and len(a) % 4 == 0, (p, key)
            for offset in range(0, len(a), 4):
                u, v = a[offset:offset+4], b[offset:offset+4]
                if u != v:
                    assert ref_cell(p, key, offset//4), (p, key, offset)
                    assert old.handles[u] == new.handles[v], (p, key, offset)
    assert edits == actual
    for t in (old, new, stock):
        for p in (ETH, MPPS+'/mpp@a400', GPIO15, SOUND, MVS, BOOST):
            t.active(p)
        assert t.nodes[MPPS+'/mpp@a000']['status'] == b'disabled\0'
        assert cells(t.nodes[MPPS+'/mpp@a400']['qcom,pin-num']) == (5,)
        assert cells(t.nodes[GPIO15]['qcom,pin-num']) == (15,)
        mclk = t.nodes[SOUND]['qcom,cdc-mclk-gpios']
        assert t.handles[mclk[:4]] == GPIOS and cells(mclk[4:]) == (15, 0)
        vbus, = [v['vbus_dwc3-supply'] for v in t.nodes.values() if 'vbus_dwc3-supply' in v]
        assert t.handles[vbus] == MVS
        assert t.nodes[BOOST]['regulator-name'] == b'8941_boost\0'
    assert old.handles[old.nodes[ETH]['gpio'][:4]] == MPPS
    assert cells(old.nodes[ETH]['gpio'][4:]) == (5, 0)
    assert 'gpio' not in stock.nodes[ETH] and 'gpio' not in new.nodes[ETH]
    assert old.handles[old.nodes[MVS]['parent-supply']] == OTG
    assert stock.handles[stock.nodes[MVS]['parent-supply']] == BOOST
    assert new.handles[new.nodes[MVS]['parent-supply']] == (BOOST if combined else OTG)
    assert new.nodes[PM+'0/qcom,charger']['status'] == b'disabled\0'
    assert cells(new.nodes[MVS]['qcom,ocp-enable']) == (1,)
    assert cells(new.nodes[MVS]['qcom,soft-start-enable']) == (1,)
    assert all('regulator-always-on' not in new.nodes[p] for p in (MVS, BOOST))
    for key, val in MCLK.items():
        name = 'qcom,'+key
        assert name not in old.nodes[GPIO15]
        assert cells(stock.nodes[GPIO15][name]) == (val,)
        if combined:
            assert new.nodes[GPIO15][name] == stock.nodes[GPIO15][name]
    for t in (old, new):
        pair = t.nodes[SOUND]['qcom,cdc-mclk-gpios'][:8]
        assert [(p, k) for p,v in t.nodes.items() for k,x in v.items()
                if pair in x] == [(SOUND, 'qcom,cdc-mclk-gpios')]
        assert cells(t.nodes[SOUND]['qcom,taiko-mclk-clk-freq']) == (9600000,)
    bad = []
    for p,v in new.nodes.items():
        try:
            new.active(p)
        except AssertionError:
            continue
        for key, val in v.items():
            if key.endswith('-supply'):
                target = new.handles[val]
                try:
                    new.active(target)
                except AssertionError:
                    bad.append((p, key))
    expected = {(PM+'1/qcom,leds@d300', 'flash-wa-supply')}
    if not combined:
        expected.add((MVS, 'parent-supply'))
    assert set(bad) == expected, bad
    return len(actual)


def reject_regressions(control, blob, stock, combined):
    mutations = [
        (ETH, 'gpio', control.nodes[ETH]['gpio']),
        (MPPS+'/mpp@a400', 'status', b'disabled\0'),
        (MVS, 'qcom,ocp-enable', bytes(4)),
        (MVS, 'parent-supply', bytes(4)),
        (GPIO15, 'qcom,src-sel', bytes(4)),
        (MPPS+'/mpp@a000', 'status', b'okay\0'),
    ]
    usb = '/soc/ssusb@f9200000'
    irq = bytearray(Tree(blob).nodes[usb]['interrupt-map'])
    irq[19] ^= 1
    mutations.append((usb, 'interrupt-map', bytes(irq)))
    for path, key, value in mutations:
        bad = Tree(blob)
        bad.nodes[path][key] = value
        try:
            compare(control, bad, stock, combined)
        except (AssertionError, KeyError):
            continue
        raise AssertionError((path, key, 'unexpectedly accepted'))


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('variant', choices=['B', 'C'])
    for name in ('control', 'rollback', 'boot', 'symbols'):
        ap.add_argument(name, type=Path)
    ap.add_argument('--build', type=Path)
    ap.add_argument('--entry', action='store_true')
    args = ap.parse_args()
    old, stock, new = (f.read_bytes() for f in (args.control, args.rollback, args.boot))
    assert sha(old) == BOOT6A and sha(stock) == STOCK
    assert len(old) == len(new) <= 20*1024*1024
    assert old[:576] == new[:576] and old[596:2048] == new[596:2048]
    z, rd, second, q = parts(new)
    assert parts(old)[:3] == [z, rd, second] and not second
    assert sha(z) == KERNEL and sha(rd) == RD1 and gzip.decompress(rd).startswith(b'070701')
    table_end = len(new)-16-len(q)+2048
    assert old[2048:table_end] == new[2048:table_end]
    assert struct.unpack_from('<I', z, 36) == (0x016f2818,)
    if args.build:
        assert new == pack(old, args.build)
    syms = {n:int(a, 16) for a,typ,n in
            (l.split(maxsplit=2) for l in args.symbols.read_text().splitlines())}
    image = inflate(z, True)
    arm = Arm(image, syms)
    slot = syms['__initcall_start'] + (0x17b-1)*4 - syms['_text']
    assert struct.unpack_from('<I', image, slot)[0] == syms['qpnp_pin_init']
    controls, stocks = release_dtbs(old), release_dtbs(stock)
    for key, blob in sorted(release_dtbs(new).items()):
        before, after = Tree(controls[key]), Tree(blob)
        stop = lambda raw: struct.unpack_from('>I', raw, 8)[0]
        assert controls[key][40:stop(controls[key])] == blob[40:stop(blob)]
        assert not any(blob[struct.unpack_from('>I', blob, 4)[0]:])
        count = compare(before, after, Tree(stocks[key]), args.variant == 'C')
        reject_regressions(before, blob, Tree(stocks[key]), args.variant == 'C')
        assert spmi(image, syms, after) == list(range(2, 9))
        replay(arm, before, after, args.variant == 'C')
        print('PASS %#x r%02d' % key, count, 'semantic DT edits, 7 negative cases, ARM SPMI, GPIO translation, fixed probe/backoff',
              'and simulated MVS1/boost lookup' if args.variant == 'C' else '')
        if args.entry:
            execute(z, rd, blob, image, 'unmapped' if key[1] == 0 else 'busy')
    print('PASS BOOT6'+args.variant, 'boot.img', sha(new), 'header, QCDT selectors, RD1, kernel, slot 17b')


if __name__ == '__main__':
    if not __debug__:
        raise RuntimeError('assertions required')
    main()
