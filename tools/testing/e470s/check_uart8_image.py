#!/usr/bin/env python3
"""Verify the UART8 port against the known Samsung and CD1 boot images."""
from pathlib import Path
import gzip
import hashlib
import struct
import sys

from check_driver_image import Tree, cells, parts
from check_framebuffer import release_dtbs

UART = '/soc/uart@f995e000'
PINS = '/soc/pinctrl@fd510000/bt-uart8'
CD1 = 'b9e20ac97ff4b97f6da8bf5401d6a11f1755fa2b35a587ce4d99709e567e693e'
STOCK = 'c033d6cfdcf75597ec8f4be83e49949d3116012af12fd7aacd200c175821115f'
RD1 = '29f452723f2a6406c866a5993b069052d59ee9a8cb80ee04448709d666174e2c'


def unchanged(old, new):
    # DTC can renumber phandles when an unrelated label gains its first user.
    assert set(new.nodes) - set(old.nodes) == {UART, PINS, PINS + '/uart'}
    assert old.nodes.keys() <= new.nodes.keys()
    for path, props in old.nodes.items():
        added = set(new.nodes[path]) - set(props)
        assert added <= {'phandle', 'linux,phandle'} | ({'uart0'} if path == '/aliases' else set())
        for key, before in props.items():
            after = new.nodes[path][key]
            if before == after:
                continue
            assert len(before) == len(after) and len(before) % 4 == 0, (path, key)
            for offset in range(0, len(before), 4):
                a, b = before[offset:offset+4], after[offset:offset+4]
                assert a == b or (a in old.handles and b in new.handles and
                                  old.handles[a] == new.handles[b]), (path, key)


def check(stock, control, candidate, build):
    for image, digest in ((stock, STOCK), (control, CD1), (parts(candidate)[1], RD1)):
        assert hashlib.sha256(image).hexdigest() == digest
    assert parts(candidate)[1] == parts(control)[1]
    assert b'/dev/ttyHS0' in gzip.decompress(parts(candidate)[1])
    assert parts(candidate)[0] == (build / 'arch/arm/boot/zImage').read_bytes()
    cdt, sdt = release_dtbs(control), release_dtbs(stock)
    for (chip, rev), blob in release_dtbs(candidate).items():
        compiled = (build / f'arch/arm/boot/dts/qcom/msm8974-sec-jactive-r{rev:02}.dtb').read_bytes()
        assert blob[:len(compiled)] == compiled and not any(blob[len(compiled):])
        t = Tree(blob)
        unchanged(Tree(cdt[chip, rev]), t)
        t.active(UART)
        n = t.nodes[UART]
        samsung = Tree(sdt[chip, rev])
        orig = samsung.nodes[UART]
        for key in ('compatible','reg','reg-names','interrupt-names','qcom,bam-tx-ep-pipe-index',
                    'qcom,bam-rx-ep-pipe-index','qcom,msm-bus,name','qcom,msm-bus,num-cases',
                    'qcom,msm-bus,num-paths','qcom,msm-bus,vectors-KBps'):
            assert n[key] == orig[key], key
        assert cells(n['interrupts']) == (0,114,0,0,239,0)
        irqmap = cells(orig['interrupt-map'])
        assert (irqmap[2:5],irqmap[7:10]) == ((0,114,0),(0,239,0))
        assert t.ref(n['interrupt-parent'])['compatible'] == samsung.ref(orig['interrupt-map'][4:8])['compatible']
        assert t.nodes['/aliases']['uart0'] == UART.encode() + b'\0'
        assert t.nodes['/aliases']['serial0'] == b'/soc/serial@f991e000\0'
        for path in ('/soc/serial@f995e000','/soc/uart@f995d000','/soc/spi@f9966000'):
            assert t.nodes[path]['status'] == b'disabled\0'
        gcc = '/soc/qcom,gcc@fc400000'
        t.active(gcc)
        assert n['clock-names'] == b'core_clk\0iface_clk\0'
        clocks = cells(n['clocks'])
        assert clocks[0] == clocks[2] and tuple(clocks[1::2]) == (0x1e1965a3,0x8f283c1d)
        assert t.handles[n['clocks'][:4]] == gcc
        assert n['pinctrl-names'] == b'default\0sleep\0'
        assert n['pinctrl-0'] == n['pinctrl-1'] and t.handles[n['pinctrl-0']] == PINS + '/uart'
        mux = t.nodes[PINS]
        assert cells(mux['qcom,pin-func']) == (2,) and cells(mux['qcom,num-grp-pins']) == (4,)
        pins = mux['qcom,pins']
        for i, signal in enumerate(('tx','rx','cts','rfr')):
            gpio, flags = cells(orig['qcom,' + signal + '-gpio'])[1:]
            assert t.handles[pins[i*8:i*8+4]] == '/soc/pinctrl@fd510000/gp'
            assert cells(pins[i*8+4:i*8+8]) == (gpio,) and gpio == 45+i and not flags
        state = t.ref(n['pinctrl-0'])
        assert cells(state['drive-strength']) == (8,) and 'bias-disable' in state
        print(f'PASS {chip:#x} r{rev:02}: Samsung UART8, ttyHS0 alias, IRQ 114/239, GCC clocks, GPIO 45–48, BAM TX2/RX3 and CD1 peripheral DT comparison')


if __name__ == '__main__':
    stock, control, candidate, build = map(Path, sys.argv[1:])
    check(stock.read_bytes(), control.read_bytes(), candidate.read_bytes(), build)
