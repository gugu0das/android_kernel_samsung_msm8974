#!/usr/bin/env python3
"""Replay plug correction and Taiko SSR ordering using --taiko test ELF."""
import argparse
from pathlib import Path

from unicorn import UC_HOOK_CODE
from unicorn.arm_const import UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0
from check_r00_mbhc import Replay, STATE, END
from check_r00_unplug import RES, CODEC, CORE, PLUG, HPH
from check_r00_restart import Restart

CORRECT = STATE+356
MUTEX = CODEC+20


class Correction(Restart):
    def __init__(self, *args):
        super().__init__(*args)
        self.stub('wcd9xxx_codec_cs_get_plug_type', lambda *_: self.plug_type)
        self.stub('queue_work_on', self.schedule)
        self.stub('wcd9xxx_onoff_ext_mclk', self.clock)
        self.stub('wcd9xxx_cleanup_hs_polling', lambda *_: 0)
        self.u.hook_add(UC_HOOK_CODE, self.finished, begin=END+8, end=END+8)
        self.writes = []
        self.waiting = self.dispatched = False
        self.return_to = None
        self.clock_balance = 0

    def stub(self, name, fn):
        if name == 'wcd9xxx_turn_onoff_current_source':
            return  # run real codec logic with MMIO simulated
        if name == 'snd_soc_update_bits':
            return super().stub(name, lambda c, r, m, v: self.writes.append((r, m, v)))
        if name == 'cancel_work_sync':
            addr = self.sym[name]
            self.u.hook_add(UC_HOOK_CODE, self.synchronize, begin=addr, end=addr)
        else:
            super().stub(name, fn)

    def clock(self, mbhc, on, *_):
        assert mbhc == STATE and not self.locks
        self.clock_balance += 1 if on else -1
        assert self.clock_balance in (0, 1)

    def schedule(self, cpu, q, work, unused):
        assert work == CORRECT and not self.waiting
        assert self.word(work+12) == self.sym['wcd9xxx_correct_swch_plug']
        assert self.holds == 2 and RES+140 in self.locks
        self.waiting = True
        return 1

    def detect(self):
        self.put(PLUG, 0)
        self.put(HPH, 0)
        self.put(STATE+476, 0)
        self.put(STATE, 0)
        self.plug_type = 3  # synthetic high impedance, queue a recheck
        self.writes.clear()
        self.irq('mech_plug_detect_irq')
        assert self.u.mem_read(STATE+664, 1)[0] == 1
        assert self.waiting and self.holds == 1

    def synchronize(self, u, pc, size, data):
        assert u.reg_read(UC_ARM_REG_R0) == CORRECT and not self.locks
        assert self.word(CORRECT+12) == self.sym['wcd9xxx_correct_swch_plug']
        if self.teardown:
            assert not self.irqs
        pending, self.waiting = self.waiting, False
        if self.dispatched:
            assert pending and self.return_to is None
            self.dispatched = False
            self.return_to = u.reg_read(UC_ARM_REG_LR)
            u.reg_write(UC_ARM_REG_LR, END+8)
            u.reg_write(UC_ARM_REG_PC, self.sym['wcd9xxx_correct_swch_plug'])
        else:
            u.reg_write(UC_ARM_REG_R0, int(pending))
            u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))

    def finished(self, u, pc, size, data):
        assert self.return_to and not self.locks and not self.clock_balance
        assert not self.holds
        u.reg_write(UC_ARM_REG_R0, 0)
        u.reg_write(UC_ARM_REG_PC, self.return_to)
        self.return_to = None


class LockProbe(Correction):
    class Acquired(Exception):
        pass

    def lock(self, addr, *_):
        if addr == MUTEX:
            assert self.probing and RES+140 in self.locks
            raise self.Acquired
        super().lock(addr)

    def check_lock_edge(self, chip):
        self.probing = False
        self.begin(chip)
        self.detect()
        self.plug_type = 2  # reclassified headphone, impedance check
        self.waiting = False
        self.probing = True
        # Stop at the acquisition site. Do not model impedance measurement.
        try:
            self.run(self.sym['wcd9xxx_correct_swch_plug'], END, CORRECT)
        except self.Acquired:
            return
        raise AssertionError('missing BCL -> codec mutex edge')


def verify_callback(build, image, overlay):
    # Execute the codec callback separately with MBHC calls traced and its
    # register, resource restore and DAI operations mocked.
    b = Replay(build, image, True, overlay)
    taiko = STATE+0x10000
    b.put(CORE+116, CODEC)
    b.put(CODEC+12, CODEC+512)
    b.put(CODEC+512, CORE)
    b.stub('dev_get_drvdata', lambda dev, *_: CORE if dev == CORE else taiko)
    defaults = {}
    b.stub('snd_soc_write', lambda c, r, v, _: defaults.update({r: v}))
    for name in ('snd_soc_update_bits',
                 'taiko_codec_init_reg', 'snd_soc_cache_sync', 'taiko_handle_pdata',
                 'taiko_init_slim_slave_cfg', 'taiko_slim_interface_init_reg.isra.18',
                 'wcd9xxx_resmgr_post_ssr', 'taiko_cleanup_irqs', 'taiko_setup_irqs'):
        b.stub(name, lambda *_: 0)
    trace = []
    for name in ('snd_soc_card_change_online_state', 'mutex_lock', 'mutex_unlock',
                 'wcd9xxx_mbhc_deinit', 'wcd9xxx_mbhc_init', 'taiko_hs_detect'):
        b.stub(name, lambda a, *_, n=name: trace.append((n, a)))
    observed = []
    for enabled, version in ((True, 1), (True, 2), (False, 2)):
        trace.clear()
        defaults.clear()
        b.put(CORE+92, version)
        b.put(taiko+740+664, 1)  # pending correction had enabled current source
        b.put(taiko+492, int(enabled) | (0x100 if overlay else 0))  # initialized
        assert b.run(b.sym['taiko_post_reset_cb'], END, CORE) == 0
        expected = [('snd_soc_card_change_online_state', 0), ('mutex_lock', MUTEX)]
        if enabled:
            expected.insert(0 if overlay else 2, ('wcd9xxx_mbhc_deinit', taiko+740))
            expected += [('wcd9xxx_mbhc_init', taiko+740), ('taiko_hs_detect', CODEC)]
        expected.append(('mutex_unlock', MUTEX))
        assert trace == expected, trace
        assert defaults[0x150] == 0xf1
        if version == 1:
            assert defaults[0x133] == 0x41
        cached = b.u.mem_read(taiko+740+664, 1)[0]
        assert cached == int(not (enabled and overlay)), (enabled, version, cached)
        if enabled:
            observed.append(cached)
    assert observed[0] == observed[1]
    return observed[0]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('build', 'image', 'overlay'):
        parser.add_argument(name, type=Path)
    parser.add_argument('--before', type=Path, help='step 02 overlay')
    args = parser.parse_args()
    previous_cs = verify_callback(args.build, args.image, None)
    reset_cs = verify_callback(args.build, args.image, args.overlay)
    print('PASS Taiko post_reset ordering, internal and external detector')
    current = Correction(args.build, args.image, args.overlay)
    old = Correction(args.build, args.image, args.before) if args.before else None
    for chip in (0x7e015201, 0xb8015201):
        if old:
            old.begin(chip)
            old.detect()
            old.end()
            assert old.at_destroy == (False, 1, 0, 0) and old.waiting
            old.start()
            assert old.waiting and old.holds == 1
            old.waiting = False
            assert old.u.mem_read(STATE+664, 1)[0] == previous_cs == 1
            # Even a new enable request skips the writes if the stale
            # software flag survived register reset.
            old.writes.clear()
            old.lock(RES+140)
            old.run(old.sym['wcd9xxx_turn_onoff_current_source'], END, STATE, STATE+156, 1, 0)
            old.unlock(RES+140)
            assert not old.writes
            print(f'REPRO {chip:#x} correction still queued with 1 sleep hold after SSR')
        for mode in ('idle', 'pending', 'dispatched', 'completed', 'canceled'):
            b = current
            b.begin(chip)
            for n in range(2):
                if mode != 'idle':
                    b.detect()
                    assert (0x150, 0x10, 0) in b.writes
                if mode == 'completed':
                    b.waiting = False
                    b.unplugged = True
                    b.run(b.sym['wcd9xxx_correct_swch_plug'], END, CORRECT)
                    b.unplugged = False
                    assert not b.holds
                if mode == 'canceled':
                    b.lock(RES+140)
                    b.run(b.sym['wcd9xxx_cancel_hs_detect_plug'], END, STATE, CORRECT)
                    b.unlock(RES+140)
                    assert not b.waiting and not b.holds
                b.dispatched = mode == 'dispatched'
                b.end()
                assert not b.waiting and not b.dispatched and not b.return_to
                assert not b.clock_balance
                b.verify(0, False)
                if not n:
                    # Apply the state observed at the separate SSR boundary.
                    b.u.mem_write(STATE+664, bytes([reset_cs]))
                    b.start()
                    b.plug()
                    b.press(0)
                    b.up()
                    b.verify(0, True)
        # A lock-edge probe deliberately stops mid-worker. Isolate its state.
        probe = LockProbe(args.build, args.image, args.overlay)
        probe.check_lock_edge(chip)
        print(f'PASS {chip:#x} correction lock order, 5 restarts and removals, balanced refs')


if __name__ == '__main__':
    main()
