#!/usr/bin/env python3
"""Compare both experimental DTBs with every BOOT10 selection, without packing a boot image."""
from argparse import ArgumentParser
from pathlib import Path
from hashlib import sha256
import struct
import subprocess
import tempfile
from check_driver_image import Tree, cells, release_dtbs

BOOT10 = 'e439aa58438c693e81fb5a45d9485c62852b11a5bf87c6b5e46cd7c02eb51f18'
BOARD = '/soc/e470s-wlan'
GROUP = '/soc/pinctrl@fd510000/wlan-host-wake'


def normalized(t, path, key):
    v = t.nodes[path][key]
    if key in ('phandle', 'linux,phandle', 'pinctrl-0', 'pinctrl-1'):
        return tuple(t.handles[v[i:i+4]] for i in range(0, len(v), 4))
    if path == '/soc/uart@f995e000' and key == 'clocks':
        return tuple((t.handles[v[i:i+4]], v[i+4:i+8]) for i in range(0, len(v), 8))
    return v


def check(old, new):
    assert new.nodes.keys() - old.nodes.keys() == {BOARD, GROUP, GROUP + '/gpio'}
    for path, before in old.nodes.items():
        after = new.nodes[path]
        assert before.keys() == after.keys(), path
        for key, value in before.items():
            if after[key] != value:
                assert normalized(old, path, key) == normalized(new, path, key), (path, key)
    new.active(BOARD)
    node = new.nodes[BOARD]
    assert node['compatible'] == b'samsung,e470s-bcm4335\0'
    assert new.gpio(node['host-wake-gpios']) == (b'qcom,msm-gpio\0', (54, 0))
    assert new.handles[node['samsung,sdio-host']] == '/soc/sdhci@f98a4900'
    assert node['samsung,sdio-host'] == new.unique('ice4@19')['samsung,sdio-host']
    assert new.ref(node['samsung,sdio-host'])['samsung,virtual-card-detect'] == b''
    assert node['pinctrl-names'] == b'default\0'
    assert new.handles[node['pinctrl-0']] == GROUP + '/gpio'
    state = new.ref(node['pinctrl-0'])
    assert cells(state['drive-strength']) == (2,) and state['bias-pull-down'] == b''
    group = new.nodes[GROUP]
    assert cells(group['qcom,pins'])[1:] == (54,) and cells(group['qcom,pin-func']) == (0,)
    assert new.nodes['/soc/spi@f9966000']['status'] == b'disabled\0'


def check_module(build, symvers):
    ko = build/'drivers/net/wireless/bcmdhd/bcmdhd.ko'
    flags = (build/'.config').read_text().splitlines()
    for config in ('E470S_BCMDHD=y', 'BCMDHD=m', 'BCMDHD_SDIO=y', 'BCM4335=y',
                   'BCMDHD_HW_OOB=y', 'BCMDHD_GPIO_WL_HOSTWAKEUP=54'):
        assert 'CONFIG_' + config in flags
    for name in ('bcmdhd_sta.bin', 'nvram_net.txt'):
        assert b'/system/etc/wifi/' + name.encode() + b'\0' in ko.read_bytes()
    exports = {row[1]: int(row[0], 16) for row in map(str.split, symvers.read_text().splitlines())}
    imports = {line.split()[-1] for line in subprocess.check_output(
        ['arm-eabi-nm', '-u', ko], text=True).splitlines()}
    with tempfile.TemporaryDirectory() as d:
        raw = Path(d)/'versions'
        subprocess.run(['arm-eabi-objcopy', '-O', 'binary', '-j', '__versions', ko, raw], check=True)
        versions = {name.split(b'\0')[0].decode(): crc for crc, name in
                    struct.iter_unpack('<I60s', raw.read_bytes())}
    assert versions.keys() == imports | {'module_layout'}, versions.keys() ^ (imports | {'module_layout'})
    for symbol, crc in versions.items():
        assert exports[symbol] == crc, symbol
    print('PASS', len(imports), 'module imports and module_layout match reference CRCs,',
          'firmware defaults checked, sha256', sha256(ko.read_bytes()).hexdigest())


def main():
    p = ArgumentParser(description=__doc__)
    p.add_argument('build', type=Path)
    p.add_argument('boot10', type=Path)
    p.add_argument('reference_symvers', type=Path)
    args = p.parse_args()
    boot = args.boot10.read_bytes()
    assert sha256(boot).hexdigest() == BOOT10
    for (chip, rev), old in sorted(release_dtbs(boot).items()):
        dtb = args.build/f'arch/arm/boot/dts/qcom/msm8974-sec-jactive-r{rev:02d}.dtb'
        new = Tree(dtb.read_bytes())
        ids = cells(new.nodes['/']['qcom,msm-id'])
        assert (chip, rev, 0) in zip(ids[::3], ids[1::3], ids[2::3])
        check(Tree(old), new)
        print(f'PASS {chip:#x} r{rev:02d} SDCC2 + ICE4, GPIO 54, existing DT unchanged after phandle resolution')
    check_module(args.build, args.reference_symvers)


if __name__ == '__main__':
    main()
