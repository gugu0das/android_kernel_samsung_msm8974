#!/usr/bin/env python3
"""Compare named slots in the booted 3.4 DTs with the two ARM name-to-index functions.

No hardware. Only reg_name and seq_val are inputs to the index checks.
The 3.10 call receives a list in emulated memory, never an activated node.
"""
import argparse
from hashlib import sha256
import json
from pathlib import Path
from struct import pack, unpack_from

from check_driver_image import Tree, cells, release_dtbs
from check_jactive_leds import Probe
from check_ssr_probe import BASE, Driver

ROOT = '/soc/qcom,cci@fda0C000/'
PIN34 = 'c033d6cfdcf75597ec8f4be83e49949d3116012af12fd7aacd200c175821115f'
PINC8 = 'c056722d241b27aafeb1a94c5f1edcd7b5f47f3b60bd26718f7ceac96fec7cf5'
# Ordered reference from the two Samsung generic camera slots, not HAL sequences.
EXPECTED = {
    0: (('cam_vdig', '8941_l3'), ('cam_vio', '8941_lvs2'),
        ('cam_vaf', '8941_l23'), ('cam_vana', '8941_l17')),
    2: (('cam_vdig', '8941_lvs3'), ('cam_vana', '8941_lvs3'),
        ('cam_vio', '8941_lvs3')),
}
TABLE, STEP, STRINGS = [BASE+i*4096 for i in (1, 2, 3)]


def read(image, pin):
    data = image.read_bytes()
    assert sha256(data).hexdigest() == pin
    return release_dtbs(data)


def slots(tree):
    return {path for path, n in tree.nodes.items()
            if b'qcom,camera' in n.get('compatible', b'').split(b'\0')}


def reference(src, targets, slot):
    p = ROOT+'qcom,camera@'+str(slot)
    src.active(p)
    n = src.nodes[p]
    assert cells(n['cell-index']) == (slot,)
    names = n['qcom,cam-vreg-name'].decode().rstrip('\0').split('\0')
    assert 'qcom,cam-custom-vreg-name' not in n
    mapping = []
    for name in names:
        # Resolve each phandle only within its own source DT.
        provider = src.handles[n[name+'-supply']]
        src.active(provider)
        label = src.nodes[provider]['regulator-name']
        for other in targets:
            assert provider in other.nodes
            other.active(provider)
            assert other.nodes[provider]['regulator-name'] == label
        mapping.append((name, label.rstrip(b'\0').decode()))
    assert tuple(mapping) == EXPECTED[slot]
    return names


class Index(Driver):
    call = Probe.call

    def stubs(self):
        self.hook('printk', lambda *_: 0)
        for name in ('regulator_get', 'regulator_enable', 'msm_camera_power_up'):
            self.hook(name, self.forbidden)

    def forbidden(self, *_):
        raise AssertionError('unexpected power call')

    def check(self, a, names):
        self.u.mem_write(TABLE, bytes(len(names)*a['vreg_len']))
        self.u.mem_write(STEP, bytes(len(names)*a['step_len']))
        for i, name in enumerate(names):
            s = STRINGS+64*i
            self.u.mem_write(s, name.encode()+b'\0')
            self.put(TABLE+i*a['vreg_len'], s)
            p = STEP+i*a['step_len']
            self.put(p, a['reg'])
            self.u.mem_write(p+a['step_val'], pack('<H', a[name]))
        rc = self.call('msm_camera_fill_vreg_params', TABLE, len(names), STEP, len(names))
        assert rc == 0
        pairs = {}
        for i, name in enumerate(names):
            offset = STEP+i*a['step_len']+a['step_val']
            index = unpack_from('<H', self.u.mem_read(offset, 2))[0]
            assert index == i
            pairs[a[name]] = index
        return pairs


def main(args):
    a = json.loads(args.layout.read_text())
    assert a['s34']['command'] == 0xc00856c9 and a['s310']['command'] == 0xc0b456ca
    assert [(a[k]['cam_vaf'], a[k]['cam_vana']) for k in ('s34', 's310')] == [(2, 3), (3, 2)]
    ref = read(args.rollback, PIN34)
    c8 = read(args.c8, PINC8)
    models = (Index(args.samsung), Index(args.build))
    for (chip, rev), blob in sorted(ref.items()):
        old = Tree(blob)
        shipped = Tree(c8[chip, rev])
        dtb = args.build/('arch/arm/boot/dts/qcom/msm8974-sec-jactive-r%02d.dtb' % rev)
        new = Tree(dtb.read_bytes())
        assert cells(new.nodes['/']['qcom,msm-id']) == (0x7e015201, rev, 0, 0xb8015201, rev, 0)
        assert all(t.nodes['/']['compatible'].split(b'\0')[0] == b'samsung,jactivelteskt'
                   for t in (shipped, new))
        assert slots(old) == {ROOT+'qcom,camera@0', ROOT+'qcom,camera@2'}
        assert not slots(shipped) and not slots(new)
        for slot in (0, 2):
            names = reference(old, [shipped, new], slot)
            mapping = [m.check(a[k], names) for m, k in zip(models, ('s34', 's310'))]
            print(hex(chip), 'r%02d' % rev, 'slot', slot, 'Samsung providers', EXPECTED[slot],
                  '3.4 / 3.10 logical enum to Samsung index', mapping)
    print('PASS four selectors, 8 Samsung slots, 28 supply references, 56 ARM index results')
    print('PASS same provider paths/names in both target DT sets, no generic camera slots in 3.10')


if __name__ == '__main__':
    if not __debug__:
        raise RuntimeError('assertions required')
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ('samsung', 'rollback', 'build', 'c8', 'layout'):
        parser.add_argument(key, type=Path)
    main(parser.parse_args())
