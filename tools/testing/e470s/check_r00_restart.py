#!/usr/bin/env python3
"""ARM MBHC teardown/restart on the pinned BOOT10 kernel, without hardware.

Use the same arguments as check_r00_unplug.py but supply step 02 for --before.
Simulate resources and calibration. Run the actual init/start/deinit functions,
IRQ and worker code, ALSA reports, and input core event filtering.
"""
import argparse
from pathlib import Path
import struct

from unicorn import UC_HOOK_CODE
from unicorn.arm_const import UC_ARM_REG_PC, UC_ARM_REG_R0
from check_r00_mbhc import STATE, END, MASK, INPUT, DEV, JACK, Tree
from check_r00_unplug import (Buttons, RES, CODEC, CORE, PLUG, HPH,
                              PRESSED, BUTTON_STATUS, JIFFIES)

# BOOT10 Taiko mbhc_cb, cdc_intr_ids, and jack IRQ numbers from vmlinux.
CALLBACKS, IDS = 0xc0b94bf0, 0xc0b94c3c
IRQ_MAP = {1: 'hs_remove_irq', 4: 'release_handler', 5: 'dce_handler',
           6: 'hs_insert_irq', 16: 'hphl_ocp_irq', 17: 'hphr_ocp_irq',
           28: 'mech_plug_detect_irq'}
CODES = (226, 115, 114)


class Restart(Buttons):
    def __init__(self, *args):
        super().__init__(*args)
        for name in ('init_timer_key', 'debugfs_create_file', 'debugfs_remove',
                     'wcd9xxx_resmgr_register_notifier', 'wcd9xxx_resmgr_unregister_notifier',
                     'wcd9xxx_regmgr_cond_register', 'wcd9xxx_regmgr_cond_deregister'):
            self.stub(name, lambda *_: 0)
        self.stub('__mutex_init', lambda addr, *_: self.put(addr, 1))
        self.stub('mutex_destroy', self.destroy)
        self.stub('wcd9xxx_request_irq', self.request)
        self.stub('wcd9xxx_free_irq', self.free)
        self.stub('input_pass_values.part.2', self.deliver)
        self.stub('irq_to_desc', lambda *_: CORE+1024)
        self.stub('_raw_spin_lock_irqsave', lambda *_: 0)
        self.stub('_raw_spin_unlock_irqrestore', lambda *_: 0)
        self.stub('printk', lambda fmt, *_: self.messages.append(self.string(fmt)))
        self.calibration_hooks()

    def calibration_hooks(self):
        # Legacy tests skip both clock calls. check_taiko_mclk retains them.
        a = self.sym['wcd9xxx_init_and_calibrate']
        latest = 'msm8974_put_codec_clk' in self.sym
        start, end = (0x34, 0x7fc) if latest else (0x30, 0x7e4)
        assert self.word(a+start) == 0xe1a00004 and self.word(a+end) == 0xe3a02001

        def skip(u, *_):
            if latest:
                u.reg_write(UC_ARM_REG_R0+7, 0)  # MCLK success result in r7
            u.reg_write(UC_ARM_REG_PC, a+end)
        self.u.hook_add(UC_HOOK_CODE, skip, begin=a+start, end=a+start)

    def stub(self, name, fn):
        if name == 'input_event':
            # Bypass the spinlock wrapper but execute input_handle_event.
            addr = self.sym[name]
            self.u.hook_add(UC_HOOK_CODE, self.raw, begin=addr, end=addr)
        else:
            super().stub(name, fn)

    def raw(self, u, pc, size, data):
        dev, t, k, v = [u.reg_read(UC_ARM_REG_R0+i) for i in range(4)]
        assert dev == INPUT
        self.events.append((t, k, v))
        u.reg_write(UC_ARM_REG_PC, self.sym['input_handle_event'])

    def deliver(self, dev, vals, count, unused):
        assert dev == INPUT and vals == INPUT+1024 and 1 < count < 32
        packet = list(struct.iter_unpack('<HHi', self.u.mem_read(vals, count*8)))
        assert packet[-1] == (0, 0, 0)
        assert all(t == 1 for t, k, v in packet[:-1])
        self.keys_out.extend((k, v) for t, k, v in packet[:-1])

    def new_button(self, codec, name, mask, dest):
        if self.string(name) == b'Headset Jack':
            assert dest == STATE+420 and not self.word(STATE+460)
            self.put(STATE+460, JACK+512)
        else:
            assert not self.word(STATE+560)
            super().new_button(codec, name, mask, dest)

    def request(self, core, irq, handler, name):
        assert core == CORE and irq not in self.irqs
        assert handler == self.sym['wcd9xxx_'+IRQ_MAP[irq]]
        if irq == 28 and self.reject_switch:
            return -16  # -EBUSY at wcd9xxx_request_irq
        self.irqs.add(irq)

    def free(self, core, irq, data, unused):
        assert core == CORE and data == STATE
        if irq not in self.irqs:
            self.unowned.append(irq)
        else:
            self.irqs.remove(irq)

    def destroy(self, mutex, *_):
        assert mutex == STATE+680 and not self.irqs and not self.locks
        self.at_destroy = self.pending, self.holds, self.word(PRESSED), self.word(BUTTON_STATUS)

    def cancel(self, u, pc, size, data):
        if self.teardown:
            assert not self.irqs
        super().cancel(u, pc, size, data)

    def begin(self, chip, rev=0, reject=False):
        self.board(chip, rev)
        dt = Tree(self.trees[chip, rev])
        taiko = dt.unique('taiko_codec')
        assert dt.ref(taiko['interrupt-parent']) is dt.unique('wcd9xxx-irq')
        assert struct.unpack('>31I', taiko['interrupts']) == tuple(range(31))
        self.reject_switch, self.unowned, self.messages = reject, [], []
        self.irqs, self.locks = set(), set()
        self.caps.clear()
        self.events.clear()
        self.keys_out, self.trace = [], []
        self.pending = self.running = self.unplugged = self.teardown = False
        self.holds = self.sample = 0
        self.resume = self.at_destroy = None
        self.put(RES+4, CORE)
        self.put(RES+44, CORE+512)  # synthetic micbias platform data
        self.put(RES+220, 1)  # WCD9XXX_CDC_TYPE_TAIKO
        self.put(RES+140, 1)
        self.put(JIFFIES, 100)
        self.start(external=bool(rev))
        if rev or reject:
            return
        self.put(DEV+20, JACK)
        assert self.run(self.sym['snd_jack_dev_register'], END, DEV) == 0
        assert self.word(JACK+4) == 1
        # Model input_register_device buffer and capabilities, using the
        # values recorded by input_set_capability on this board.
        self.put(INPUT+936, 0, 32, INPUT+1024)
        for kind, key in self.caps:
            if kind == 1:
                addr = INPUT+28+4*(key//32)
                self.put(addr, self.word(addr) | (1 << (key % 32)))
        assert all((1, k) in self.caps for k in CODES)
        self.plug()

    def start(self, external=False):
        assert not self.irqs
        self.put(END-0x1000, CALLBACKS, IDS, 9600000, 1)
        assert self.run(self.sym['wcd9xxx_mbhc_init'], END, STATE, RES, CODEC,
                        self.sym['taiko_enable_mbhc_micbias']) == 0
        assert self.word(STATE+16) == self.sym['wcd9xxx_btn_lpress_fn']
        assert self.irqs == set(IRQ_MAP)-{28}
        if external:
            return  # r03 codec probe initializes MBHC, machine skips taiko_hs_detect
        rc = self.run(self.sym['wcd9xxx_mbhc_start'], END, STATE, self.cfg)
        if self.reject_switch:
            assert rc == 0xfffffff0 and self.irqs == set(IRQ_MAP)-{28}
            assert any(b'Failed to request insert detect irq' in m for m in self.messages)
            return
        assert rc == 0 and not self.messages
        assert self.irqs == set(IRQ_MAP) and not self.warnings
        assert self.word(STATE+560) == JACK and self.word(STATE+660) == IDS
        assert not self.locks

    def plug(self):
        # Apply the same synthetic headset / ADC inputs as the removal tests.
        # Do not reset work, key masks, jack state, input device, or PM refs.
        self.put(STATE, 1)
        self.put(PLUG, 1)
        self.put(HPH, 3)
        self.put(STATE+476, 3)
        self.put(STATE+100, 1000, 1000)
        self.put(STATE+120, 1000, 900, 900, 500, 500)
        self.put(STATE+152, 900)

    def end(self):
        self.teardown = True
        self.at_destroy = None
        self.run(self.sym['wcd9xxx_mbhc_deinit'], END, STATE)
        self.teardown = False
        assert self.at_destroy is not None and not self.irqs and not self.locks
        assert not self.warnings

    def verify(self, i, pair):
        assert not self.unowned
        self.check(i, pair)
        assert self.keys_out == ([(CODES[i], 1), (CODES[i], 0)] if pair else [])
        assert not any(self.u.mem_read(INPUT+272, 96))
        if self.at_destroy is not None:
            assert self.at_destroy == (False, 0, 0, 0)
        self.trace.clear()
        self.keys_out.clear()
        self.events.clear()


def reproduce(b, chip, i):
    for held in (False, True):
        b.begin(chip)
        b.press(i)
        bit = MASK >> i
        if held:
            b.fire()
        b.end()
        if held:
            assert b.at_destroy == (False, 0, bit, bit)
        else:
            assert b.at_destroy == (True, 1, bit, 0)
        b.start()
        b.plug()
        if not held:
            assert not b.keys_out
            b.fire()
        assert b.keys_out == [(CODES[i], 1)]
        assert b.word(PRESSED) == b.word(BUTTON_STATUS) == bit
        b.end()


def bounce(b, chip, i):
    for held in (False, True):
        b.begin(chip)
        b.press(i)
        if held:
            b.fire()
        b.irq('mech_plug_detect_irq')
        assert b.word(PLUG) & 255 == 1
        b.up()
        b.verify(i, held)
        j = (i+1) % 3
        b.press(j)
        b.fire()
        b.up()
        b.verify(j, True)
        b.end()
    # Raw ALSA snapshots repeat all the up states. Check the real ARM filter
    # against both a duplicate release and a release with no preceding down.
    b.begin(chip)
    for level in (0, 1, 1, 0, 0):
        b.run(b.sym['snd_jack_report'], END, JACK, level*(MASK >> i))
    assert [v for t, k, v in b.events if t == 1 and k == CODES[i]] == [0, 1, 1, 0, 0]
    assert b.keys_out == [(CODES[i], 1), (CODES[i], 0)]
    b.end()


def regression(b, chip, i):
    for mode in ('idle', 'pending', 'running', 'held', 'short', 'long', 'canceled'):
        b.begin(chip)
        j = (i+1) % 3
        # Same jack, work item and input state across two SSR cycles and remove.
        for n in range(3):
            if mode != 'idle':
                b.press(i)
            if mode in ('held', 'long'):
                b.fire()
            if mode in ('short', 'long'):
                b.up()
            if mode == 'canceled':
                b.irq('mech_plug_detect_irq')
            b.running = mode == 'running'
            b.end()
            b.verify(i, mode in ('held', 'running', 'short', 'long'))
            if n == 2:
                break
            b.start()
            b.plug()
            b.up()
            b.verify(i, False)
            b.press(j)
            b.fire()
            b.up()
            b.verify(j, True)


def ownership(b, chip, before):
    for rev, reject in ((3, False), (0, True)):
        b.begin(chip, rev, reject)
        b.end()
        assert b.at_destroy == (False, 0, 0, 0)
        assert not b.keys_out and not b.trace
        assert b.unowned == ([28] if before else []), b.unowned
        if before:
            # Model a mapped descriptor with no registered action. Replay
            # __free_irq separately. 28 is the local offset, not a Linux virq.
            assert b.word(CORE+1024+48) == 0
            b.run(b.sym['__free_irq'], END, 512+28, STATE)
            (path, line), = b.warnings
            assert path.endswith(b'kernel/irq/manage.c') and line == 1294
            b.warnings.clear()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('build', 'image', 'overlay'):
        parser.add_argument(name, type=Path)
    parser.add_argument('--before', type=Path, help='step 02 ARM overlay')
    args = parser.parse_args()
    old = Restart(args.build, args.image, args.before) if args.before else None
    current = Restart(args.build, args.image, args.overlay)
    for chip in (0x7e015201, 0xb8015201):
        if old:
            ownership(old, chip, True)
            print(f'REPRO {chip:#x} r03 skipped start / r00 failed switch IRQ: '
                  'unmatched free and __free_irq warning', flush=True)
            for i in range(3):
                reproduce(old, chip, i)
                bounce(old, chip, i)
            print(f'REPRO {chip:#x} three buttons: pending survives teardown, '
                  'late EV_KEY after restart, held key retained', flush=True)
        ownership(current, chip, False)
        print(f'PASS {chip:#x} r03 skipped start / r00 failed switch IRQ: balanced')
        for i in range(3):
            regression(current, chip, i)
            bounce(current, chip, i)
        print(f'PASS {chip:#x} 21 sequences (42 SSR, 21 remove), '
              '6 debounce/release/next press, 3 input core controls')


if __name__ == '__main__':
    main()
