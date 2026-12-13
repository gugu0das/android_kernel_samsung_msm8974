#!/usr/bin/env python3
"""Run E470S MCLK probe and both AUXPCM directions on an ARM --adsp overlay.

GPIO requests, the mux word and lock bookkeeping are emulated. Use the actual
board pin lists from the four BOOT10 selections. No device I/O is performed.
"""
import argparse
from pathlib import Path

from check_r00_mbhc import STATE, DEV, END, Tree
from check_taiko_adsp import Probe, INFO
from check_taiko_mclk import CARD, PDATA, CHIPS

STREAM = STATE+0x50000
RTD = STREAM+256


class Pins(Probe):
    def stub(self, name, fn):
        if name == 'msm8974_dtparse_auxpcm':
            return
        if name == 'devm_kmalloc':
            fn = self.allocate
        if name == 'gpio_free':
            fn = self.free_pin
        if name == 'gpio_request':
            fn = self.request_pin
        super().stub(name, fn)

    def __init__(self, *args):
        self.parsing = None
        self.pin_locks = {}
        super().__init__(*args)
        self.stub('uncached_logk', lambda *_: 0)
        self.stub('snd_soc_register_card', lambda *_: -5)

    def allocate(self, dev, size, *_):
        assert dev == DEV
        if self.parsing is None:
            return INFO+1024
        if size == 32:  # Four gpio_no/name pairs
            return self.parsing+128
        assert size == (12 if self.old else 56), size
        return self.parsing

    def clear(self, fail=None):
        self.busy = fail
        self.claimed, self.foreign, self.released, self.requests = set(), [], [], []

    def request_pin(self, pin, *_):
        if pin in self.pin_locks:
            assert self.pin_locks[pin] in self.locks
        self.requests.append(pin)
        if pin == self.busy or pin in self.claimed:
            return -16
        self.claimed.add(pin)
        return 0

    def free_pin(self, pin, *_):
        if pin in self.pin_locks:
            assert self.pin_locks[pin] in self.locks
        if pin not in self.claimed:
            self.foreign.append(pin)
        else:
            self.claimed.remove(pin)
            self.released.append(pin)

    def pin(self, node, name, *_):
        if self.parsing is not None:
            assert node == DEV+0x400
            return self.aux_pins[self.string(name)]
        if self.stage == 'defer' and self.string(name) == b'qcom,cdc-mclk-gpios':
            return -517
        return super().pin(node, name)

    def map_board(self):
        self.put(DEV+376, DEV+0x400)
        self.u.mem_write(INFO+1024, bytes(32))
        return self.call('msm8974_asoc_machine_probe', DEV-16)

    def machine_cases(self, chip, rev, old):
        for stage in ('busy', 'defer', 'card'):
            self.fresh()
            self.stage = stage
            self.clear(15 if stage == 'busy' else None)
            result = self.start(chip, rev)
            assert self.refs[-1] == 'free'
            if stage == 'busy':
                assert result == -16 and self.requests == [15]
                assert self.foreign == ([15] if old else [])
            elif stage == 'defer':
                assert result == (-19 if old else -517)
                assert not self.requests and not self.foreign
            else:
                assert result == -5 and self.released == [15] and not self.foreign
            assert not self.claimed
            self.finish()
        # Model a live card with the optional US/EURO GPIO absent.
        self.clear()
        self.machine = CARD
        self.put(PDATA, 15, 9600000, 0xfffffffe)
        self.claimed.add(15)
        assert not self.call('msm8974_asoc_machine_remove', DEV-16)
        assert self.released == [15] and not self.claimed
        assert self.foreign == ([0xfffffffe] if old else []), self.foreign

    def arm_port(self, index, pins):
        ctrl = STREAM+1024+index*512
        self.u.mem_write(ctrl, bytes(512))
        self.put(STREAM+8, RTD)
        self.put(RTD+4, CARD)
        self.put(CARD+492, PDATA)
        port = ('prim', 'sec')[index]
        self.aux_pins = {('qcom,'+port+'-auxpcm-gpio-'+key).encode(): pin
                         for key, pin in zip(('clk', 'sync', 'din', 'dout'), pins)}
        self.parsing = ctrl
        out = PDATA+12+index*4
        names = self.sym['msm_'+port+'_auxpcm_gpio_name']
        assert not self.run(self.sym['msm8974_dtparse_auxpcm'], END, DEV-16, out, names)
        self.parsing = None
        assert self.word(out) == ctrl and self.word(ctrl) == ctrl+128
        assert self.word(ctrl+4) == 4
        assert [self.word(ctrl+128+8*i) for i in range(4)] == pins
        if not self.old:
            assert ctrl+16 in self.live and not self.word(ctrl+12)
            self.pin_locks.update(dict.fromkeys(pins, ctrl+16))
        self.put(ctrl+8, ctrl+96)  # memory word reserved for the mock mux
        return ctrl

    def enter(self, index):
        port = ('prim', 'sec')[index]
        return self.call('msm_'+port+'_auxpcm_startup', STREAM)

    def close(self, index):
        port = ('prim', 'sec')[index]
        self.call('msm_'+port+'_auxpcm_shutdown', STREAM)

    def aux_cases(self, pins, old):
        for k in (0, 1):
            group = pins[k]
            for i, denied in enumerate(group):
                self.clear(denied)
                # Each failure is a separate virtual device bind.
                self.stage = 'card'
                self.locks, self.live, self.refs = set(), set(), []
                assert self.map_board() == -5
                self.clear(denied)
                ctrl = self.arm_port(k, group)
                rc = self.enter(k)
                assert self.requests == group[:i+1] and self.word(ctrl+96) == 2
                self.busy = None
                if old:
                    assert rc == -22 and self.foreign == [denied]*(i+1)
                    assert self.claimed == set(group[:i])
                    assert self.enter(k) == 0 and self.requests == group[:i+1]
                else:
                    assert rc == -16 and not self.foreign and not self.claimed
                    assert self.released == group[:i][::-1]
                    assert not self.enter(k) and self.requests[i+1:] == group
                    assert self.claimed == set(group)
                    assert not self.enter(k) and len(self.requests) == i+5
                    self.close(k)
                    assert self.claimed == set(group)
                    self.close(k)
                    assert not self.claimed and not self.foreign
                    self.close(k)
                    assert not self.foreign
                    assert not self.enter(k) and self.claimed == set(group)
                    self.close(k)
                    assert not self.claimed
            self.locks, self.live, self.refs = set(), set(), []
            self.clear()
            assert self.map_board() == -5
            self.clear()
            ctrl = self.arm_port(k, group)
            self.put(ctrl+8, 0)
            assert self.enter(k) == -22 and not self.requests
            self.put(ctrl+8, ctrl+96)
            assert not self.enter(k)
            assert self.requests == ([] if old else group)
            if not old:
                self.close(k)
                assert not self.claimed and not self.foreign
        if not old:
            self.clear()
            self.live = set()
            self.arm_port(0, pins[0])
            self.arm_port(1, pins[1])
            assert not self.enter(0) and not self.enter(1)
            self.close(0)
            assert self.claimed == set(pins[1])
            self.close(1)
            assert not self.claimed and not self.foreign

    def verify(self, chip, rev, old):
        self.old = old
        tree = Tree(self.trees[chip, rev])
        snd = tree.unique('sound')
        assert tree.gpio(snd['qcom,cdc-mclk-gpios'])[1] == (15, 0)
        assert 'qcom,us-euro-gpios' not in snd
        pins = [[tree.gpio(snd['qcom,'+port+'-auxpcm-gpio-'+key])[1][0]
                 for key in ('clk', 'sync', 'din', 'dout')] for port in ('prim', 'sec')]
        assert pins == [[65, 66, 67, 68], [79, 80, 81, 82]]
        self.machine_cases(chip, rev, old)
        self.aux_cases(pins, old)
        print('BASELINE' if old else 'PASS', hex(chip), 'r%02d' % rev,
              'MCLK, optional pin, AUXPCM ownership, retry and close', flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ('build', 'image', 'overlay'):
        parser.add_argument(arg, type=Path)
    parser.add_argument('--before', type=Path)
    args = parser.parse_args()
    for old, overlay in ((True, args.before), (False, args.overlay)):
        if overlay:
            for chip in CHIPS:
                for rev in (0, 3):
                    Pins(args.build, args.image, overlay).verify(chip, rev, old)
