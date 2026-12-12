#!/usr/bin/env python3
"""Exercise WCD9320 button IRQs, switch removal and extension removal on ARM.

Run with the BOOT10 build directory, its boot.img and a build_r00_mbhc.py
overlay. Use the BOOT10 ARM layout. Model MMIO, locks, time, work scheduling
and power holds. The codec decision paths and ALSA input reports execute.
"""
import argparse
from pathlib import Path

from unicorn import UC_HOOK_CODE
from unicorn.arm_const import UC_ARM_REG_R0, UC_ARM_REG_LR, UC_ARM_REG_PC
from check_r00_mbhc import Replay, STATE, END, MASK

RES, CODEC, CORE = (STATE + 0x7000 + i * 4096 for i in range(3))
WORK, PRESSED, HPH, PLUG = STATE+4, STATE+80, STATE+184, STATE+352
BUTTON, BUTTON_STATUS = STATE+520, STATE+576
JIFFIES = 0xc11660c0


class Buttons(Replay):
    def __init__(self, build, image, overlay):
        super().__init__(build, image, True, overlay)
        for name in ('snd_soc_write', 'snd_soc_update_bits', 'msleep',
                     'wcd9xxx_resmgr_cond_update_cond', 'wcd9xxx_mbhc_ctrl_clk_bandgap',
                     'wcd9xxx_set_and_turnoff_hph_padac', 'wcd9xxx_pause_hs_polling',
                     'wcd9xxx_enable_hs_detect',
                     'wcd9xxx_start_hs_polling', 'wcd9xxx_update_z', 'cancel_work_sync',
                     'wcd9xxx_turn_onoff_current_source', 'wcd9xxx_enable_irq',
                     'wcd9xxx_resmgr_get_clk_block', 'wcd9xxx_resmgr_put_clk_block',
                     '__wcd9xxx_switch_micbias',
                     'wcd9xxx_disable_irq'):
            self.stub(name, lambda *_: 0)
        self.stub('snd_soc_read', self.read)
        self.stub('wcd9xxx_read_sta_result', lambda *_: self.sample)
        self.stub('wcd9xxx_read_dce_result', lambda *_: self.sample)
        self.stub('wcd9xxx_codec_sta_dce', self.adc)
        self.stub('__wcd9xxx_codec_sta_dce', self.adc)
        self.stub('usleep_range', self.tick)
        self.stub('wcd9xxx_lock_sleep', self.acquire)
        self.stub('wcd9xxx_unlock_sleep', self.release)
        self.stub('mutex_lock', self.lock)
        self.stub('mutex_unlock', self.unlock)
        self.stub('queue_delayed_work_on', self.queue)
        addr = self.sym['cancel_delayed_work_sync']
        self.u.hook_add(UC_HOOK_CODE, self.cancel, begin=addr, end=addr)
        self.u.hook_add(UC_HOOK_CODE, self.worker_done, begin=END+4, end=END+4)
        self.stub('warn_slowpath_fmt', lambda f, line, *_:
                  self.warnings.append((self.string(f), line)))
        addr = self.sym['snd_soc_jack_report_no_dapm']
        self.u.hook_add(UC_HOOK_CODE, self.report, begin=addr, end=addr)

    def reset(self, chip):
        self.board(chip, 0)
        self.register()
        self.events.clear()
        self.pending = self.unplugged = False
        self.locks = set()
        self.holds = 0
        self.trace = []
        self.running = False
        self.resume = None
        self.put(RES+4, CORE)
        self.put(RES+140, 1)
        self.put(STATE+392, RES, CODEC)
        self.put(STATE+660, CORE+512)
        self.put(STATE, 1)  # polling active
        self.put(PLUG, 1)   # headset
        self.put(HPH, 3)    # SND_JACK_HEADSET
        self.put(STATE+476, 3)
        # Identity converter for simulated STA/DCE values. No hardware writes.
        self.put(STATE+100, 1000, 1000)
        self.put(STATE+120, 1000, 900, 900, 500, 500)
        self.put(STATE+152, 900)
        self.put(JIFFIES, 100)
        self.sample = 0

    def report(self, u, pc, size, data):
        jack, value, mask = (u.reg_read(UC_ARM_REG_R0+i) for i in range(3))
        self.trace.append(('btn' if jack == BUTTON else 'plug', value, mask))

    def lock(self, p, *_):
        assert p not in self.locks
        self.locks.add(p)
        self.put(p, 0)

    def unlock(self, p, *_):
        self.locks.remove(p)
        self.put(p, 1)

    def read(self, codec, reg, *_):
        assert codec == CODEC
        return {969: 12, 331: 4 if self.unplugged else 0}.get(reg, 0)

    def tick(self, *_):
        self.put(JIFFIES, self.word(JIFFIES)+1)

    def adc(self, *_):
        self.tick()
        return self.sample

    def acquire(self, core, *_):
        assert core == CORE
        self.holds += 1
        return 1

    def release(self, core, *_):
        assert core == CORE and self.holds > 0
        self.holds -= 1

    def queue(self, cpu, queue, work, delay):
        assert work == WORK and delay == 40
        assert self.holds and not self.pending
        self.pending = True
        return 1

    def cancel(self, u, pc, size, data):
        assert u.reg_read(UC_ARM_REG_R0) == WORK and RES+140 in self.locks
        pending, self.pending = self.pending, False
        if self.running:
            # Model a worker already dispatched at cancel_delayed_work_sync.
            # Run it to completion before returning false to the IRQ handler.
            assert pending and self.resume is None
            self.running = False
            self.resume = u.reg_read(UC_ARM_REG_LR)
            u.reg_write(UC_ARM_REG_LR, END+4)
            u.reg_write(UC_ARM_REG_PC, self.sym['wcd9xxx_btn_lpress_fn'])
        else:
            u.reg_write(UC_ARM_REG_R0, int(pending))
            u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))

    def worker_done(self, u, pc, size, data):
        assert self.resume and RES+140 in self.locks
        u.reg_write(UC_ARM_REG_R0, 0)
        u.reg_write(UC_ARM_REG_PC, self.resume)
        self.resume = None

    def irq(self, name):
        assert self.run(self.sym['wcd9xxx_'+name], END, 0, STATE) == 1
        assert not self.locks and not self.warnings, (self.locks, self.warnings)

    def press(self, i):
        self.sample = (0, 40, 100)[i]
        self.irq('dce_handler')
        assert self.pending and self.holds == 1
        assert self.word(PRESSED) & (MASK >> i)

    def fire(self):
        assert self.pending
        self.pending = False
        self.run(self.sym['wcd9xxx_btn_lpress_fn'], END, WORK)
        assert self.holds == 0

    def up(self):
        self.sample = 700
        self.irq('release_handler')

    def remove(self, extension):
        self.sample = 1000
        self.unplugged = not extension
        self.irq('hs_remove_irq' if extension else 'mech_plug_detect_irq')
        assert self.word(PLUG) & 255 == (3 if extension else 0)
        assert self.word(HPH) == (4 if extension else 0)

    def reinsert(self):
        # Model a new headset recognized by plug detection. Keep the entire
        # MBHC and ALSA state from the old device, including its input device.
        self.unplugged = False
        self.lock(RES+140)
        self.run(self.sym['wcd9xxx_report_plug'], END, STATE, 1, 3)
        self.unlock(RES+140)
        assert self.word(PLUG) & 255 == 1 and self.word(HPH) == 3
        assert self.trace[-1][:2] == ('plug', 3)
        assert self.word(PRESSED) == self.word(BUTTON_STATUS) == 0
        self.trace.clear()
        self.events.clear()

    def direct_remove(self):
        self.lock(RES+140)
        self.run(self.sym['wcd9xxx_report_plug'], END, STATE, 0, 3)
        self.unlock(RES+140)
        assert self.word(HPH) == 0

    def button_reports(self):
        return [(value, mask) for kind, value, mask in self.trace if kind == 'btn']

    def check(self, i, pair):
        bit, code = MASK >> i, (226, 115, 114)[i]
        assert not self.running and self.resume is None
        assert not self.pending and not self.holds and not self.locks
        assert not self.warnings
        assert self.word(PRESSED) == self.word(BUTTON_STATUS) == 0
        expected = [(bit, bit), (0, bit)] if pair else []
        assert self.button_reports() == expected, self.trace
        # ALSA sends a state snapshot. input core coalesces unchanged keys.
        active, changes = set(), []
        for kind, key, value in self.events:
            if kind != 1 or bool(value) == (key in active):
                continue
            changes.append((key, bool(value)))
            if value:
                active.add(key)
            else:
                active.remove(key)
        assert changes == ([(code, True), (code, False)] if pair else [])
        assert not active


def reproduce(b, chip, i):
    bit = MASK >> i
    for held in (False, True):
        b.reset(chip)
        b.press(i)
        if held:
            b.fire()
        b.remove(True)
        if not held:
            assert b.pending and b.holds == 1
            b.fire()
            assert b.trace[-2][0:2] == ('plug', 4)
        assert b.word(PRESSED) == b.word(BUTTON_STATUS) == bit
        assert b.button_reports() == [(bit, bit)]
    b.reset(chip)
    b.press(i)
    b.irq('mech_plug_detect_irq')  # debounce reads "still connected"
    b.press((i+1) % 3)
    b.fire()
    assert b.word(BUTTON_STATUS) == bit | (MASK >> ((i+1) % 3))
    b.reset(chip)
    b.press(i)
    b.direct_remove()
    assert not b.pending and b.word(PRESSED) == bit
    b.reset(chip)
    b.press(i)
    b.remove(False)
    assert b.button_reports() == [(0, bit)]  # raw report, not an Android key-up
    b.reset(chip)
    b.press(i)
    b.fire()
    b.remove(False)
    b.check(i, True)


def regression(b, chip, i):
    count = 0
    for path in ('mechanical', 'extension', 'direct'):
        for mode in ('idle', 'short', 'long', 'pending', 'running', 'held'):
            b.reset(chip)
            if mode != 'idle':
                b.press(i)
            if mode in ('long', 'held'):
                b.fire()
            if mode in ('long', 'short'):
                b.up()
            b.running = mode == 'running'
            if path == 'direct':
                b.direct_remove()
            else:
                b.remove(path == 'extension')
            # Key release must precede jack removal, including LINEOUT.
            pair = mode in ('short', 'long', 'running', 'held')
            b.check(i, pair)
            assert [kind for kind, _, _ in b.trace] == (
                (['btn', 'btn'] if pair else []) + ['plug']*(2 if path == 'extension' else 1))
            before = list(b.trace)
            b.up()
            b.up()
            assert b.trace == before
            b.check(i, pair)
            b.reinsert()
            other = (i+1) % 3
            b.press(other)
            b.fire()
            b.up()
            b.check(other, True)
            count += 1
    b.reset(chip)
    b.press(i)
    b.irq('mech_plug_detect_irq')
    b.check(i, False)
    other = (i+1) % 3
    b.press(other)
    b.fire()
    b.up()
    b.check(other, True)
    # No new key on a bounce, no early release of an already published one.
    b.reset(chip)
    b.press(i)
    b.fire()
    b.irq('mech_plug_detect_irq')
    assert b.word(BUTTON_STATUS) == MASK >> i
    b.up()
    b.check(i, True)
    # A false electrical removal must not consume a normal press.
    b.reset(chip)
    b.press(i)
    b.sample = 700
    b.irq('hs_remove_irq')
    assert b.pending and b.word(HPH) == 3 and not b.trace
    b.up()
    b.check(i, True)
    return count + 3


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for k in ('build', 'image', 'overlay'):
        parser.add_argument(k, type=Path)
    parser.add_argument('--before', type=Path, help='step 01 overlay for reproduction')
    args = parser.parse_args()
    control = Buttons(args.build, args.image, args.before) if args.before else None
    candidate = Buttons(args.build, args.image, args.overlay)
    for chip in (0x7e015201, 0xb8015201):
        if control:
            for i in range(3):
                reproduce(control, chip, i)
            print(f'REPRO {chip:#x} r00 all three keys: late/stuck press, '
                  'bounce carry, stale mask and unpaired raw release')
        candidate.board(chip, 3)
        count = sum(regression(candidate, chip, i) for i in range(3))
        print(f'PASS {chip:#x} r03 bypass, r00 {count} ARM cases. '
              'No duplicate release, stale keys or remaining work holds.')


if __name__ == '__main__':
    main()
