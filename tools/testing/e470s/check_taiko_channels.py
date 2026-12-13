#!/usr/bin/env python3
"""Replay the real MSM8974 -> ASoC -> Taiko -> SLIMbus channel path.

Use BOOT10 with build_r00_mbhc.py --taiko. The controller table is synthetic.
Run the actual ARM query/deallocation code with no peripheral or sound output.
The 05 baseline traps invalid frees at the allocator boundary. No freed memory
is reused. A marked RX base is retained only to observe the next call.
"""
import argparse
import os
from ctypes import c_int32
from pathlib import Path
from subprocess import check_output

from unicorn import UC_HOOK_CODE
from unicorn.arm_const import UC_ARM_REG_R0
from check_r00_mbhc import DEV, END, STATE
from check_taiko_reset import Codec, CHIPS, CODEC, CONTROL, PARENT, PRIV, CHANS

# Layout from the BOOT10 .cmd flags. Only emulated ARM addresses.
CTRL, TABLE, DAI, CPU, TYPE, CLK, SLOTS = [STATE+i*4096 for i in range(20, 27)]
RX, TX = tuple(range(144, 157)), tuple(range(128, 144))
VI, TX_BASE = PRIV+360, CHANS+24*len(RX)
TOTAL, CAP = len(RX)+len(TX), 32


class BadRelease(Exception):
    pass


class Channels(Codec):
    max_instructions = 100000

    def __init__(self, build, image, overlay):
        super().__init__(build, image, overlay)
        nm = check_output([os.getenv('CROSS_COMPILE', 'arm-eabi-')+'nm',
                           str(overlay)], text=True)
        for line in nm.splitlines():
            addr, kind, symbol = line.split()
            if symbol in ('spdev', 'codec_clk', 'taiko_dai'):
                self.sym[symbol] = int(addr, 16)
        self.stub('of_get_named_gpio_flags', lambda *_: -2)
        self.stub('snd_soc_dapm_enable_pin', lambda *_: 0)
        self.stub('clk_get', self.clk_get)
        self.stub('clk_put', self.clk_put)
        self.stub('taiko_get_afe_config', lambda *_: 0)
        self.stub('afe_set_config', lambda *_: 0)
        self.stub('subsys_notif_register_notifier', lambda *_: TYPE+128)
        self.stub('subsys_notif_unregister_notifier', lambda *_: 0)
        for name in ('snd_soc_dai_set_channel_map', 'taiko_set_channel_map',
                     'wcd9xxx_init_slimslave', 'slim_query_ch', 'slim_dealloc_ch'):
            addr = self.sym[name]
            self.u.hook_add(UC_HOOK_CODE, self.see, name, begin=addr, end=addr)

    def see(self, u, pc, size, name):
        self.calls.append(name)
        if name == 'slim_query_ch':
            assert u.reg_read(UC_ARM_REG_R0) == PARENT
            self.queries.append(u.reg_read(UC_ARM_REG_R0+1))
        if name == 'slim_dealloc_ch':
            self.drops.append(u.reg_read(UC_ARM_REG_R0+1))

    def afe(self, codec, *_):
        if CODEC+20 in self.locks:
            return super().afe(codec)
        assert codec == CODEC
        self.calls.append('afe')
        return self.errors.get('afe', 0)

    def clk_get(self, device, name, *_):
        assert not self.clock and self.string(name) == b'osr_clk'
        self.clock = 1
        return CLK

    def clk_put(self, ptr, *_):
        assert ptr == CLK and self.clock == 1
        self.clock = 0

    def release_mem(self, ptr, *_):
        if ptr in (CHANS, TX_BASE) and self.mapping:
            # Record the call without letting a real allocator handle it.
            self.bad.append(ptr-CHANS)
            if ptr == TX_BASE:
                raise BadRelease
            return
        super().release_mem(ptr)

    def board(self, chip, rev):
        entry = self.sym['msm_audrx_init']
        # Split the previously executed function again at the board probes.
        self.u.ctl_remove_cache(entry, entry+0x830)
        super().board(chip, rev)

    def begin_map(self, chip, rev, free, shared=()):
        self.clock = 0
        self.bad, self.queries, self.drops = [], [], []
        self.mapping = False
        assert self.probe(chip, rev, start_machine=False) == 0
        assert self.word(CONTROL+520) == CHANS and self.word(CONTROL+524) == TX_BASE
        self.u.mem_write(CTRL, bytes(7*4096))
        self.put(CONTROL+532, TYPE)
        self.put(TYPE+20, 1)
        self.put(PARENT+464, CTRL, 0x17)
        self.put(CTRL+1652, TABLE, CAP)
        for index in range(CAP-free):
            row = TABLE+88*index
            self.put(row+28, 1)
            self.put(row+76, index+1, 1)
        assert len(shared) <= CAP-free
        for index, channel in enumerate(shared):
            self.put(TABLE+88*index+76, channel)
        self.initial = self.entries()
        self.put(DEV+1420, CODEC, 0, DAI, CPU)
        self.put(CPU+8, DEV)
        self.put(DAI+8, DEV)
        self.put(DAI+16, self.sym['taiko_dai'])
        self.put(DAI+192, CODEC)
        self.put(self.sym['spdev'], DEV-16)
        self.calls.clear()
        assert self.word(VI) == self.word(VI+4) == VI

    def entries(self):
        return [(self.word(p+28), self.word(p+76) & 255, self.word(p+80))
                for p in range(TABLE, TABLE+CAP*88, 88)]

    def active(self):
        return sum(e[2]-f[2] for e, f in zip(self.entries(), self.initial))

    def map_board(self):
        self.mapping = True
        try:
            return self.call('msm_audrx_init', DEV)
        finally:
            self.mapping = False

    def clean(self, removed=False):
        assert not self.bad and not self.warnings and not self.locks
        assert not self.word(CONTROL+512) and not self.word(CONTROL+516)
        for actual, initial in zip(self.entries(), self.initial):
            if initial[0]:
                assert actual == initial
            else:
                # The bus keeps the old channel number in unused table rows.
                assert actual[0] == actual[2] == 0
        if removed:
            assert not self.allocs and not self.irqs
            assert not self.word(CONTROL+520) and not self.word(CONTROL+524)
        else:
            assert self.allocs == {PRIV, CHANS}
            assert self.word(CONTROL+520) == CHANS and self.word(CONTROL+524) == TX_BASE
            assert self.word(VI) == self.word(VI+4) == VI

    def mapped(self):
        assert self.active() == TOTAL and not self.bad
        assert self.word(CONTROL+512) == len(RX) and self.word(CONTROL+516) == len(TX)
        rows = self.entries()
        for i, channel in enumerate(RX+TX):
            ptr = CHANS+i*24
            assert self.word(ptr+4) == channel
            handle = self.word(ptr+8) & 65535
            state, number, refs = rows[handle]
            assert (state, number, refs) == (1, channel, self.initial[handle][2]+1)
        left, right = TX_BASE+10*24+16, TX_BASE+11*24+16
        assert self.word(VI) == left and self.word(VI+4) == right
        assert self.word(left) == right and self.word(left+4) == VI
        assert self.word(right) == VI and self.word(right+4) == left
        # Read TX11/12 back through the actual DAI operation for AIF4_VIFEED.
        self.put(DAI+4, 6)
        self.put(END-0x1000, 0)
        assert not self.run(self.sym['taiko_get_channel_map'], END,
                            DAI, SLOTS+512, SLOTS+516, 0)
        self.put(DAI+4, 0)
        assert self.word(SLOTS+512) == 2
        assert (self.word(SLOTS+516), self.word(SLOTS+520)) == TX[10:12]

    def dai_map(self, tx=TX, rx=RX):
        self.put(SLOTS, *tx)
        self.put(SLOTS+128, *rx)
        self.put(END-0x1000, SLOTS+128)
        rc = self.run(self.sym['snd_soc_dai_set_channel_map'], END,
                      DAI, len(tx), SLOTS, len(rx))
        return c_int32(rc).value

    def finish(self, bus_first=False):
        if bus_first:
            assert not self.call('wcd9xxx_deinit_slimslave', CONTROL)
        assert not self.remove()
        self.clean(removed=True)
        calls = self.drops.copy()
        assert not self.call('wcd9xxx_deinit_slimslave', CONTROL)
        assert self.drops == calls
        self.clean(removed=True)
        if 'msm8974_put_codec_clk' in self.sym and self.clock:
            self.run(self.sym['msm8974_put_codec_clk'])
            assert not self.clock and not self.word(self.sym['codec_clk'])


def baseline(b, chip, rev):
    for n in range(TOTAL):
        b.begin_map(chip, rev, n)
        try:
            b.map_board()
        except BadRelease:
            assert b.bad == ([0, 312] if n < len(RX) else [312])
            assert b.active() == n and not b.drops
            assert b.queries[:n+1] == list((RX+TX)[:n+1])
        else:
            raise AssertionError('05 did not reach the invalid release')
    b.begin_map(chip, rev, 29)
    assert not b.remove() and b.allocs == {CHANS}
    assert not b.call('wcd9xxx_deinit_slimslave', CONTROL)
    assert b.drops == [0]*TOTAL and b.active() == -1
    b.begin_map(chip, rev, 0, TX)
    # Quarantine RX storage at kfree. All TX channels already exist, so
    # observing the caller result does not require a real invalid free.
    assert b.map_board() == 0 and b.bad == [0] and b.active() == len(TX)
    assert 'afe' in b.calls and b.queries == [RX[0], *TX]


def shortage(b, chip, rev, n):
    b.begin_map(chip, rev, n)
    assert b.map_board() == -54  # -EXFULL from the real slim_query_ch
    assert b.queries == list((RX+TX)[:n+1])
    assert len(b.drops) == len(set(b.drops)) == n
    assert b.calls[:3] == ['snd_soc_dai_set_channel_map', 'taiko_set_channel_map',
                            'wcd9xxx_init_slimslave']
    assert not b.clock and not b.word(b.sym['codec_clk'])
    assert 'afe' not in b.calls and 'taiko_hs_detect' not in b.calls
    b.clean()

    for i in range(TOTAL):
        node = CHANS+i*24+16
        assert b.word(node) == b.word(node+4) == node

    # The other client frees some handles. Retry the same card/codec instance.
    for i in range(CAP-n):
        assert b.run(b.sym['slim_dealloc_ch'], END, PARENT, i) == 0
    b.initial = b.entries()
    b.queries.clear()
    b.drops.clear()
    assert b.map_board() == 0
    assert b.clock == 1 and b.calls.count('afe') == 1
    assert b.calls.count('taiko_hs_detect') == int(not rev)
    assert b.queries == list(RX+TX)
    b.mapped()
    b.finish(bus_first=bool(n % 2))
    assert len(set(b.drops)) == len(b.drops) == TOTAL


def controls(b, chip, rev):
    b.begin_map(chip, rev, 0)
    b.finish()
    assert not b.drops

    b.begin_map(chip, rev, 0, TX)
    assert b.map_board() == -54
    assert b.queries == [RX[0]] and 'afe' not in b.calls
    b.clean()
    b.finish()

    b.begin_map(chip, rev, CAP)
    b.put(PARENT+464, 0)
    assert b.map_board() == -22  # no SLIMbus controller
    assert b.queries == [RX[0]] and not b.drops and not b.clock
    b.clean()
    b.finish()

    for n in (0, 10, 23):
        b.begin_map(chip, rev, n, (RX[0], TX[0]))
        assert b.map_board() == -54
        assert 0 in b.drops and (1 in b.drops) == (n >= len(RX)-1)
        b.clean()
        b.finish()

    for bus_first in (False, True):
        b.begin_map(chip, rev, 27, (RX[0], TX[0]))
        assert b.map_board() == 0 and b.active() == TOTAL
        assert b.entries()[0][2] == b.entries()[1][2] == 2
        b.mapped()
        assert not b.dai_map()
        assert b.dai_map(rx=RX[::-1]) == b.dai_map(tx=TX[::-1]) == -16
        assert b.dai_map(tx=TX[:-1]) == -16
        assert len(b.queries) == TOTAL and not b.drops
        b.mapped()
        assert not b.reset()
        assert len(b.queries) == TOTAL and not b.drops
        b.mapped()
        b.finish(bus_first)
        assert len(b.drops) == TOTAL

    for tx, rx in ((TX[:11], RX), (TX+(144,), RX), (TX, ()), (TX, RX+(157,))):
        b.begin_map(chip, rev, CAP)
        assert b.dai_map(tx, rx) == -22
        assert not b.queries
        b.clean()
        b.finish()

    b.begin_map(chip, rev, CAP)
    b.errors['afe'] = -5
    assert b.map_board() == -5 and not b.clock
    assert 'taiko_hs_detect' not in b.calls
    b.mapped()
    b.finish()
    assert len(b.drops) == TOTAL


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('build', 'image', 'overlay'):
        parser.add_argument(name, type=Path)
    parser.add_argument('--before', type=Path, help='05 ARM overlay')
    args = parser.parse_args()
    for previous, overlay in ((True, args.before), (False, args.overlay)):
        if not overlay:
            continue
        b = Channels(args.build, args.image, overlay)
        for chip in CHIPS:
            for rev in (0, 3):
                start = b.cases
                if previous:
                    baseline(b, chip, rev)
                else:
                    for n in range(TOTAL):
                        shortage(b, chip, rev, n)
                    controls(b, chip, rev)
                print('BASELINE' if previous else 'PASS', f'{chip:#x} r{rev:02d}:',
                      b.cases-start, 'cases', flush=True)


if __name__ == '__main__':
    main()
