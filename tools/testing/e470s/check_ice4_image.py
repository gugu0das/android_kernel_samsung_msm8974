#!/usr/bin/env python3
"""Audit LeeG board wiring against the ICE4 trial in every QCDT selection."""
import argparse
import hashlib
from pathlib import Path
import re
import struct
import zlib

from check_driver_image import Tree, cells, compare, parts
from check_framebuffer import release_dtbs

STREAM_HASH = '00c6bf9bcec581196b236cf92b4cc72e177eb45aa9182b4478fd5e29a2931a32'


def kernel_image(zimage, release):
    for signature in re.finditer(b'\x1f\x8b\x08', zimage):
        try:
            image = zlib.decompress(zimage[signature.start():], 31)
        except zlib.error:
            continue
        if b'Linux version ' + release + b' ' in image:
            return image
    raise ValueError('missing experimental ICE4 kernel')


def check(stock_image, control, trial, build, supplier=None):
    assert hashlib.sha256(control).hexdigest() == 'f21d60f9f84b5cc6c2fbb5c531ebe0037657a04be63f827300fd70060d6dbda5'
    stock, before, after = [release_dtbs(x) for x in (stock_image, control, trial)]
    old, new = parts(control), parts(trial)
    assert old[1:3] == new[1:3] and new[0] == (build / 'arch/arm/boot/zImage').read_bytes()
    release = b'3.10.84-e470s-ice4-supply1'
    if supplier is not None:
        assert hashlib.sha256(supplier).hexdigest() == 'f632878bfc6e4bb412c3ec163854c788e338c382282d2902c62e42291bcad272'
        reference = release_dtbs(supplier)
        release = b'3.10.84-e470s-sdio-cd1'
    kernel = kernel_image(new[0], release)
    tag = kernel.index(b'IKCFG_ST\x1f\x8b\x08')
    cfg = zlib.decompress(kernel[tag+8:], 31)
    assert cfg == (build / '.config').read_bytes()
    assert b'CONFIG_E470S_ICE4=y' in cfg.splitlines()
    assert b'# CONFIG_BCMDHD is not set' in cfg.splitlines()
    if supplier is not None:
        assert b'CONFIG_E470S_SDIO_CD=y' in cfg.splitlines()
        assert b'# CONFIG_BRCMFMAC is not set' in cfg.splitlines()
    inc = Path(__file__).resolve().parents[3] / 'drivers/i2c/busses/e470s-ice4-24m.inc'
    stream = bytes(int(x,16) for x in re.findall(r'\b0x([0-9a-f]{2})\b',inc.read_text()))
    assert hashlib.sha256(stream).hexdigest() == STREAM_HASH and kernel.count(stream) == 1
    print('PASS ARM kernel, embedded E470S configuration, exact ICE4 bitstream, original RD1 ramdisk')

    for key in after:
        _, rev = key
        blob = after[key]
        size = struct.unpack_from('>I',blob,4)[0]
        assert blob[:size] == (build / f'arch/arm/boot/dts/qcom/msm8974-sec-jactive-r{rev:02d}.dtb').read_bytes()
        vendor, prev, now = (Tree(d[key]) for d in (stock, before, after))
        compare(vendor, now)
        for name in ('spi@f9966000','qcom,mdss_edp@fd923400'):
            assert vendor.unique(name)['status'] in (b'disable\0',b'disabled\0')
            assert 'status' not in prev.unique(name)
            assert now.unique(name)['status'] == b'disabled\0'
        host = '/soc/i2c@f9928000'
        child = host + '/ice4@19'
        now.active(child)
        cur, old = now.nodes[child], vendor.unique('barcode_emul_ice4@19')
        assert cells(cur['reg']) == cells(old['reg']) == (0x19,)
        for samsung, legacy in [('creset','cresetb'),('reset','reset_n'),('cdone','cdone'),('irda-wake','irda_en')]:
            # Samsung drove IRDA wake to a raw low with gpio_direction_output.
            a,b = now.gpio(cur[f'samsung,{samsung}-gpios']), vendor.gpio(old[f'barcode,{legacy}'])
            assert a[0] == b[0] and a[1][0] == b[1][0]
        for prop,pin in [('qcom,sda-gpio',29),('qcom,scl-gpio',30)]:
            assert now.gpio(now.nodes[host][prop]) == vendor.gpio(vendor.nodes[host][prop])
            assert now.gpio(now.nodes[host][prop])[1][0] == pin
        assert cur['clock-names'] == b'source\0gate\0'
        raw = cur['clocks']
        for pos,number in [(0,0x081d3661),(8,0xcee7e51d)]:
            path = now.handles[raw[pos:pos+4]]
            now.active(path)
            assert now.nodes[path]['compatible'] == b'qcom,mmsscc-8974v2\0'
            assert cells(raw[pos+4:pos+8]) == (number,)
        for idx,serial in [(0,0),(1,3)]:
            links = now.nodes[host][f'pinctrl-{idx}']
            groups = []
            for off in range(0,len(links),4):
                path = now.handles[links[off:off+4]]
                state,group = now.nodes[path],now.nodes[path.rsplit('/',1)[0]]
                assert cells(state['drive-strength']) == (2,)
                pins = cells(group['qcom,pins'])[1::2]
                groups.append((pins,cells(group['qcom,pin-func'])[0]))
            assert groups == [((29,30),serial),((26,),6),((53,57,58),0)]
        sdc2 = '/soc/sdhci@f98a4900'
        if supplier is None:
            assert now.nodes[sdc2]['status'] == b'disabled\0'
            role = 'supplier only'
        else:
            prior = Tree(reference[key])
            now.active(sdc2)
            assert prior.nodes[sdc2]['status'] == b'disabled\0'
            assert now.nodes['/aliases']['sdhc2'] == sdc2.encode()+b'\0'
            assert now.handles[cur['samsung,sdio-host']] == sdc2
            assert now.nodes[sdc2]['samsung,virtual-card-detect'] == b''
            assert 'cd-gpios' not in now.nodes[sdc2] and 'qcom,nonremovable' not in now.nodes[sdc2]
            assert 'qcom,nonhotplug' not in now.nodes[sdc2]
            assert cells(now.nodes[sdc2]['reg']) == (0xf98a4900,0x11c,0xf98a4000,0x800)
            for path in ('/soc/sdhci@f9824900','/soc/sdhci@f9864900'):
                assert prior.nodes[path] == now.nodes[path], path
            for prop in ('vdd-supply','vdd-io-supply'):
                assert now.ref(now.nodes[sdc2][prop])['regulator-name'] == b'8941_s3\0'
            assert {k:v for k,v in now.nodes[sdc2].items()
                    if k not in ('status','linux,phandle','phandle','samsung,virtual-card-detect')} == {
                        k:v for k,v in prior.nodes[sdc2].items() if k != 'status'}
            role = 'exclusive SDCC2 power and virtual detect'
        now.active('/soc/sdhci@f9824900')
        now.active('/soc/sdhci@f9864900')
        print(f'PASS {key[0]:#x} r{rev:02d}: SPI/eDP, GP0 source and gate, pad mux, ICE4, {role}, eMMC/microSD and panel')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('stock34','rd1','candidate','build_dir'):
        parser.add_argument(name,type=Path)
    parser.add_argument('--supplier', type=Path, help='original ICE4 supplier boot.img for a virtual CD trial')
    args = parser.parse_args()
    check(args.stock34.read_bytes(),args.rd1.read_bytes(),args.candidate.read_bytes(),args.build_dir,
          args.supplier.read_bytes() if args.supplier else None)
