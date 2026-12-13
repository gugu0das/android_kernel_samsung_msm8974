#!/usr/bin/env python3
"""QPNP probe I/O failure and sibling rollback, using JACTIVE linked ARM.

Use the DT and the real LEDs driver. SPMI, PWM, registration and work
queues are models. A failed SPMI read supplies no value to the caller.
"""
import argparse
from pathlib import Path

from check_driver_image import Tree, cells
from check_jactive_leds import RGB, WLED, Probe

PMIC_VERSION = 0x105
PM8941 = 1


def targets():
    if not __debug__:
        raise RuntimeError('assertions required')
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('before', type=Path, help='unmodified round 22 Kbuild output')
    parser.add_argument('build', type=Path)
    return parser.parse_args()


def trees(args):
    for rev in (0, 3):
        rel = 'arch/arm/boot/dts/qcom/msm8974-sec-jactive-r%02d.dtb' % rev
        raw = (args.build/rel).read_bytes()
        assert raw == (args.before/rel).read_bytes()
        t = Tree(raw)
        ids = cells(t.nodes['/']['qcom,msm-id'])
        assert len(ids) == 6
        assert set(zip(*[iter(ids)]*3)) == {(x, rev, 0) for x in (0x7e015201, 0xb8015201)}
        for node in (RGB, WLED):
            t.active(node)
        assert cells(t.nodes[WLED+'/qcom,wled_0']['qcom,num-strings']) == (3,)
        for chip in ids[::3]:
            yield '%08x/r%02d' % (chip, rev), t


class Bus(Probe):
    def run(self, dt, node, failure=None, retry=False, version=PM8941):
        self.trace = []
        self.errors = failure or {}
        if not retry:
            self.registers = {PMIC_VERSION: version}
        return super().run(dt, node, retry=retry)

    def read(self, ctrl, sid, reg, out):
        self.trace.append(('R', reg, None))
        if len(self.trace) in self.errors:
            return self.errors[len(self.trace)]
        self.u.mem_write(out, bytes([self.registers.get(reg, 0)]))
        return 0

    def write(self, ctrl, sid, reg, addr):
        assert self.base <= reg < self.base + 256
        val = self.u.mem_read(addr, 1)[0]
        self.trace.append(('W', reg, val))
        if len(self.trace) in self.errors:
            return self.errors[len(self.trace)]
        self.registers[reg] = val
        return 0


def main():
    args = targets()
    old, new = Bus(args.before), Bus(args.build)
    for key, tree in trees(args):
        for node, expected, hidden in ((RGB, 12, 9), (WLED, 27, 14)):
            assert old.run(tree, node) == new.run(tree, node) == 0
            good = new.trace[:]
            assert old.trace == good and len(good) == expected
            assert old.registers == new.registers
            names = list(new.leds.values())
            lost = 0
            for i, (op, reg, _) in enumerate(good, 1):
                err = -5 if op == 'R' else -110
                result = old.run(tree, node, {i: err})
                assert result in (0, err)
                lost += result == 0
                assert new.run(tree, node, {i: err}) == err, (key, node, i)
                assert new.trace == good[:i], (key, node, i)
                assert not (new.leds or new.held or new.shutdown or new.jobs)
                # Keep the peripheral state left by the failed attempt.
                assert new.run(tree, node, retry=True) == 0
                assert list(new.leds.values()) == names
                assert [(a, b) for a, b, _ in new.trace] == [(a, b) for a, b, _ in good]
            assert lost == hidden
            print('PASS', key, node.split('@')[-1], 'operations', expected,
                  'baseline hidden', lost, 'new hidden 0, all retried')


if __name__ == '__main__':
    main()
