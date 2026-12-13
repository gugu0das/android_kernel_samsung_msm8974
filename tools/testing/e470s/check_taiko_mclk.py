#!/usr/bin/env python3
"""ARM MCLK acquisition/rollback against the BOOT10 ABI and four DTs.

Use build_r00_mbhc.py --taiko for both 06 and 07. Execute the board, DAPM
widget, MBHC caller, Taiko and inline clk_prepare_enable. Inject errors only
at the consumer API boundary. No RPM, analog calibration or real sound I/O.
"""
import argparse
import os
from ctypes import c_int32
from pathlib import Path
from subprocess import check_output

from unicorn import UC_HOOK_CODE
from unicorn.arm_const import UC_ARM_REG_PC, UC_ARM_REG_R0
from check_r00_mbhc import STATE, END, DEV
from check_taiko_channels import Channels, CHIPS, CLK, CODEC, CAP, SLOTS
from check_r00_correction import CORRECT

CARD, PDATA = SLOTS+1024, SLOTS+2048
ON = ['prepare', 'enable', 'taiko+']
OFF = ['taiko-', 'disable', 'unprepare']
FAILED = {'prepare': ['prepare'], 'enable': ['prepare', 'enable', 'unprepare']}
ERROR = {'defer': -517, 'missing': -2, 'null': -19, 'prepare': -5, 'enable': -16}


class Clock(Channels):
    def __init__(self, build, image, overlay):
        super().__init__(build, image, overlay)
        nm = check_output([os.getenv('CROSS_COMPILE', 'arm-eabi-')+'nm',
                           str(overlay)], text=True)
        for line in nm.splitlines():
            addr, kind, name = line.split()
            if name in ('clk_users', 'dapm_clk_users', 'mbhc_clk_users', 'cdc_mclk_mutex', 'slim_tx_master'):
                self.sym[name] = int(addr, 16)
        for op in ('prepare', 'enable', 'disable', 'unprepare'):
            self.stub('clk_'+op, lambda ptr, *_, op=op: self.provider(op, ptr))
        addr = self.sym['taiko_mclk_enable']
        self.u.hook_add(UC_HOOK_CODE, self.taiko, begin=addr, end=addr)
        self.stub('gpio_free', lambda *_: 0)
        self.stub('__arm_iounmap', lambda *_: 0)
        self.stub('snd_soc_unregister_card', self.unregister)

    def stub(self, name, fn):
        if name == 'taiko_get_afe_config':
            fn = lambda *_: SLOTS
        if name == 'afe_set_config':
            fn = self.afe_step
        super().stub(name, fn)

    def afe_step(self, *_):
        self.afe_count += 1
        return -5 if self.fail == 'afe'+str(self.afe_count) else 0

    def calibration_hooks(self):
        # 06 and 07 both call through mbhc_cfg. Skip only the analog body
        # between the success branch and the real clock-off call.
        self.latest = 'msm8974_put_codec_clk' in self.sym
        a = self.sym['wcd9xxx_init_and_calibrate']
        start, off = (0x48, 0x7e8) if self.latest else (0x3c, 0x7d0)
        assert self.word(a+start) == 0xe5943058 and self.word(a+off) == 0xe3a01000
        if self.latest:
            assert self.word(a+0x40) == 0xe2507000
        self.u.hook_add(UC_HOOK_CODE, lambda u, *_: u.reg_write(UC_ARM_REG_PC, a+off),
                        begin=a+start, end=a+start)
        self.stub('wcd9xxx_calibrate_hs_polling', lambda *_: 0)

    def get_data(self, dev, *_):
        return CARD if dev == DEV else super().get_data(dev)

    def unregister(self, card, *_):
        assert card == CARD
        self.refs.append('unregister')

    def clk_get(self, dev, name, *_):
        assert dev == DEV and self.string(name) == b'osr_clk'
        self.refs.append('get')
        if self.fail in ('defer', 'missing', 'null'):
            return 0 if self.fail == 'null' else ERROR[self.fail]
        self.clock += 1
        return CLK

    def clk_put(self, ptr, *_):
        assert ptr == CLK and self.clock > 0
        self.refs.append('put')
        self.clock -= 1

    def provider(self, op, ptr):
        assert self.sym['cdc_mclk_mutex'] in self.locks
        self.steps.append(op)
        if ptr != CLK:
            assert not self.latest and self.fail in ('defer', 'missing')
            assert c_int32(ptr).value == ERROR[self.fail]
            return -22
        assert self.clock == 1
        if self.fail == op:
            return ERROR[op]
        if op == 'prepare':
            self.prepared += 1
        if op == 'enable':
            assert self.prepared == 1
            self.enabled += 1
        if op == 'disable':
            self.enabled -= 1
        if op == 'unprepare':
            self.prepared -= 1
        if self.latest:
            assert 0 <= self.enabled <= self.prepared <= 1
        return 0

    def taiko(self, u, *_):
        assert u.reg_read(UC_ARM_REG_R0) == CODEC
        assert self.sym['cdc_mclk_mutex'] in self.locks
        if self.latest:
            assert self.prepared == self.enabled == 1
        self.steps.append('taiko+' if u.reg_read(UC_ARM_REG_R0+1) else 'taiko-')

    def start(self, chip, rev, failure=None):
        self.fail = failure
        self.steps, self.refs = [], []
        self.afe_count = self.prepared = self.enabled = 0
        self.begin_map(chip, rev, CAP)
        self.put(SLOTS+12, CODEC)
        self.put(CARD+492, PDATA)
        self.put(PDATA+12, PDATA+64, PDATA+128)
        assert int.from_bytes(self.props['qcom,taiko-mclk-clk-freq'], 'big') == 9600000
        return self.map_board()

    def power(self, on, dapm=True):
        if dapm:
            rc = self.run(self.sym['msm8974_mclk_event'], END, SLOTS, 0, 1 if on else 8)
        else:
            assert self.rev == 0
            rc = self.run(self.sym['wcd9xxx_onoff_ext_mclk'], END, STATE, int(on))
        assert not self.locks and not self.warnings
        return c_int32(rc).value

    def counts(self, dapm=0, mbhc=0):
        if self.latest:
            assert self.word(self.sym['dapm_clk_users']) == dapm
            assert self.word(self.sym['mbhc_clk_users']) == mbhc
            assert self.prepared == self.enabled == int(bool(dapm+mbhc))
        else:
            assert self.word(self.sym['clk_users']) == dapm+mbhc
        assert self.bg == int(bool(dapm+mbhc))
        assert not self.locks

    def end(self):
        self.counts()
        # Test codec and machine teardown separately. Do not run ALSA twice.
        assert self.call('msm8974_asoc_machine_remove', DEV-16) == 0
        if self.latest:
            assert self.refs[-2:] == ['unregister', 'put']
            assert not self.clock and not self.word(self.sym['codec_clk'])
        else:
            assert self.refs[-1] == 'unregister'
        self.finish()
        # The global SLIMbus master lock is not a machine clock resource.
        assert self.live == {self.sym['slim_tx_master']+44}
        assert not self.irqs and not self.unowned and not self.locks and not self.holds


def run(b, chip, rev):
    new = b.latest
    initial = ON+OFF if not rev else []
    for fail in ('defer', 'missing', 'null'):
        rc = b.start(chip, rev, fail)
        if not new:
            assert rc == 0 and not b.clock
            if fail != 'null':
                assert b.word(b.sym['codec_clk']) == ERROR[fail] & 0xffffffff
                assert b.power(True) == 0
                b.counts(1)
                assert b.power(False) == 0
                assert b.steps[-5:] == ['prepare', 'taiko+']+OFF
            b.end()
            continue
        assert rc == ERROR[fail] and b.refs == ['get'] and not b.clock
        assert not b.steps and not b.queries and 'afe' not in b.calls
        assert not b.word(b.sym['codec_clk']) and b.power(True) == -22
        b.counts()
        b.fail = None
        assert b.map_board() == 0 and b.clock == 1 and b.steps == initial
        b.end()

    for i in (1, 2, 3):
        assert b.start(chip, rev, 'afe'+str(i)) == -5
        assert b.afe_count == i and not b.steps
        if not new and i > 1:
            assert b.clock and b.refs == ['get']
            b.end()
            continue
        assert not b.clock and b.refs == ['get', 'put']
        b.fail = None
        assert not b.map_board()
        b.end()

    for fail, steps in FAILED.items():
        if not rev:
            rc = b.start(chip, rev, fail)
            if new:
                assert rc == ERROR[fail] and b.steps == steps
                assert b.refs == ['get', 'put'] and not b.clock and 28 not in b.irqs
                b.counts()
                b.fail = None
                assert not b.map_board() and b.steps == steps+ON+OFF
                assert 28 in b.irqs
            else:
                assert rc == 0 and b.steps == steps+['taiko+']+OFF
                assert b.prepared == b.enabled == -1
            b.end()

        assert not b.start(chip, rev) and b.steps == initial
        b.steps.clear()
        b.fail = fail
        rc = b.power(True)
        if not new:
            assert rc == 0 and b.steps == steps+['taiko+']
            b.counts(1)
            b.fail = None
            assert not b.power(True) and b.steps == steps+['taiko+']
            b.counts(2)
            assert not b.power(False) and not b.power(False)
            assert b.prepared == b.enabled == -1
        else:
            assert rc == ERROR[fail] and b.steps == steps
            b.counts()
            assert b.power(False) == -22 and b.steps == steps
            b.fail = None
            assert not b.power(True)
            b.counts(1)
            assert not b.power(False) and b.steps == steps+ON+OFF
        b.end()

    assert b.start(chip, rev) == 0 and b.steps == initial
    b.steps.clear()
    assert not b.power(True) and not b.power(True)
    b.counts(2)
    assert not b.power(False)
    b.counts(1)
    assert not b.power(False)
    assert b.power(False) == -22 and b.steps == ON+OFF
    b.end()

    if new:
        assert not b.start(chip, rev)
        assert b.map_board() == -16 and b.clock == 1 and b.refs == ['get', 'get', 'put']
        assert b.power(True) == b.power(False) == 0
        b.end()

    if not rev and new:
        # A late DAPM power-down cannot consume a subsequent MBHC vote.
        assert not b.start(chip, rev)
        b.steps.clear()
        b.fail = 'prepare'
        assert b.power(True) == -5
        b.fail = None
        assert not b.power(True, False)
        assert b.power(False) == -22
        b.counts(0, 1)
        assert not b.power(True)
        b.counts(1, 1)
        assert not b.power(False, False)
        b.counts(1)
        assert b.power(False, False) == -22
        assert not b.power(False) and b.steps == ['prepare']+ON+OFF
        b.end()

        for fail, steps in FAILED.items():
            assert not b.start(chip, rev)
            b.steps.clear()
            b.fail = fail
            b.holds = 1
            assert b.word(CORRECT+12) == b.sym['wcd9xxx_correct_swch_plug']
            b.run(b.word(CORRECT+12), END, CORRECT)
            assert b.steps == steps and not b.holds
            b.counts()
            b.end()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('build', 'image', 'overlay'):
        parser.add_argument(name, type=Path)
    parser.add_argument('--before', type=Path, help='06 --taiko ELF')
    a = parser.parse_args()
    for old, path in ((True, a.before), (False, a.overlay)):
        if not path:
            continue
        b = Clock(a.build, a.image, path)
        assert b.latest != old
        for chip in CHIPS:
            for rev in (0, 3):
                count = b.cases
                run(b, chip, rev)
                print('BASELINE' if old else 'PASS', f'{chip:#x} r{rev:02d}:',
                      b.cases-count, 'cases', flush=True)


if __name__ == '__main__':
    main()
