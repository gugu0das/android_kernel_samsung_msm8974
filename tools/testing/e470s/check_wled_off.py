#!/usr/bin/env python3
"""Exercise JACTIVE WLED off via the ARM brightness callback and worker.

No measured voltage/current is implied. Saved register bytes are synthetic.
"""
from check_jactive_leds import DEVICE, WLED
from check_qpnp_io import Bus, PM8941, targets, trees

LIMIT, SINKS = 0xd84e, 0xd84f
SAVED = (0xa5, 0xe0)


class Brightness(Bus):
    def stubs(self):
        super().stubs()
        for name in ('usleep_range', 'msleep', 'mutex_lock', 'mutex_unlock'):
            self.hook(name, lambda *_: 0)

    def off(self, dt, errors=None, version=PM8941, retry=False):
        if not retry:
            assert self.run(dt, WLED, version=version) == 0
            self.registers.update(zip((LIMIT, SINKS), SAVED))
        self.errors = errors or {}
        self.trace = []
        self.call('qpnp_led_set', self.drvdata[DEVICE], 0)
        assert len(self.jobs) == 1
        self.call('qpnp_led_work', self.jobs.pop())
        return self.registers[LIMIT], self.registers[SINKS]


def main():
    args = targets()
    old, new = Brightness(args.before), Brightness(args.build)
    for key, dt in trees(args):
        for version in (0, 4, PM8941):
            assert old.off(dt, version=version) == new.off(dt, version=version) == SAVED
            assert old.trace == new.trace
        good = new.trace[:]
        assert len(good) == 34
        index = good.index(('R', LIMIT, None)) + 1
        change = good.index(('W', LIMIT, 1)) + 1
        reset = good.index(('W', LIMIT, SAVED[0])) + 1
        assert index < change < reset
        # On read failure the old code still programmed the temporary limit.
        old.off(dt, {index: -5})
        assert ('W', LIMIT, 1) in old.trace
        assert old.off(dt, {change+1: -5}) == (1, 0x80)
        for i in range(1, len(good)+1):
            assert new.off(dt, {i: -5}) == SAVED, (key, i, new.trace)
            assert new.trace[:i] == good[:i]
            if i == index:
                assert not any(op == 'W' and reg == LIMIT for op, reg, _ in new.trace)
            if change < i <= reset:
                assert new.trace[i:] == [('W', LIMIT, SAVED[0]), ('W', SINKS, SAVED[1])]
            assert new.off(dt, retry=True) == SAVED
        # A persistent bus error cannot guarantee restoration. Do not turn
        # the sinks back on after a failed attempt to restore the limit.
        assert new.off(dt, {reset: -5, reset+1: -110}) == (1, 0x80)
        assert new.trace[reset:] == [('W', LIMIT, SAVED[0])]
        print('PASS', key, 'three nominal traces, 34 single errors and retries, persistent failure')


if __name__ == '__main__':
    main()
