#!/usr/bin/env python3
"""Replay Taiko probe, SLIMbus down/up callbacks, later SSR and removal.

Use BOOT10 with build_r00_mbhc.py --taiko. The driver owns restart and
cleanup. Emulate IRQ registration, hardware, allocation, debugfs and locks.
Keep the actual notifier chain and use check_mbhc_notify.py separately
for interleavings. Never allocate real SLIMbus channels here.
"""
import argparse
from ctypes import c_int32
from pathlib import Path

from unicorn import UC_HOOK_CODE
from unicorn.arm_const import UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_SP
from check_r00_mbhc import STATE, END, Tree
from check_r00_unplug import CODEC, CORE
from check_r00_restart import Restart, IRQ_MAP
from check_mbhc_notify import SYSTEM_STATE, CHIPS

# Layout from BOOT10 .cmd flags and the test codec. ARM local addresses only.
PRIV, CONTROL = STATE-740, CORE-132
RM, LOCK = PRIV+512, STATE+680
PARENT, PLATFORM, PDATA, CHANS = [STATE+0xb000+i*4096 for i in range(4)]
JACK_IRQS = {6, 1, 5, 4, 16, 17}


class Codec(Restart):
    def __init__(self, *args):
        super().__init__(*args)
        self.u.mem_map(STATE-4096, 4096)
        self.cases = 0
        self.stub('q6core_is_adsp_ready', lambda *_: 1)
        self.stub('msm_afe_set_config', self.afe)
        self.stub('dev_set_drvdata', self.set_data)
        self.stub('dev_get_drvdata', self.get_data)
        self.stub('wcd9xxx_get_intf_type', lambda *_: 1)
        self.stub('kfree', self.release_mem)
        self.stub('wcd9xxx_resmgr_get_bandgap', lambda *_: self.vote(1))
        self.stub('wcd9xxx_resmgr_put_bandgap', lambda *_: self.vote(-1))
        self.stub('taiko_handle_pdata', lambda *_: self.errors.get('pdata', 0))
        self.stub('snd_soc_card_change_online_state', lambda c, v, *_: self.online.append(v))
        for name in ('__might_sleep', '_dev_info', 'dev_err', 'wcd9xxx_bring_up',
                     'wcd9xxx_irq_init', 'wcd9xxx_irq_exit', 'taiko_codec_get_buck_mv',
                     'wcd9xxx_clsh_init', 'taiko_codec_init_reg', 'snd_soc_cache_sync',
                     'taiko_init_slim_slave_cfg', 'wcd9xxx_resmgr_post_ssr',
                     'snd_soc_dapm_sync', 'snd_soc_dapm_disable_pin',
                     'snd_soc_dapm_new_controls', 'snd_soc_add_codec_controls',
                     '__init_waitqueue_head'):
            self.stub(name, lambda *_: 0)
        interface, = [n for n in self.sym if n.startswith('taiko_slim_interface_init_reg')]
        self.stub(interface, lambda *_: 0)
        for name in ('wcd9xxx_resmgr_unregister_notifier', 'taiko_post_reset_cb',
                     'wcd9xxx_mbhc_deinit', 'taiko_hs_detect'):
            addr = self.sym[name]
            self.u.hook_add(UC_HOOK_CODE, self.observe, name, begin=addr, end=addr)

    def observe(self, u, pc, size, name):
        # board() stops at the selected entry. Pin it even after Unicorn
        # cached the same block during the previous complete restart.
        if self.selecting and name == 'taiko_hs_detect':
            u.emu_stop()
            return
        self.calls.append(name)
        if name == 'wcd9xxx_resmgr_unregister_notifier':
            self.detaches.append(self.word(RM+76) == STATE+620)
        if name == 'wcd9xxx_mbhc_deinit':
            assert CODEC+20 not in self.locks

    def stub(self, name, fn):
        if name in ('wcd9xxx_resmgr_register_notifier', 'wcd9xxx_resmgr_unregister_notifier'):
            return
        fn = {'__mutex_init': self.init_mutex, 'debugfs_create_file': self.create,
              'debugfs_remove': self.unlink}.get(name, fn)
        super().stub(name, fn)

    def cancel(self, u, pc, size, data):
        assert u.reg_read(UC_ARM_REG_R0) == STATE+4 and RM+140 in self.locks
        assert not self.pending and not self.running
        u.reg_write(UC_ARM_REG_R0, 0)
        u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))

    def init_mutex(self, address, *_):
        assert address not in self.live
        self.live.add(address)
        self.put(address, 1)

    def destroy(self, address, *_):
        assert address not in self.locks
        if address not in self.live:
            self.extra.append(address)
        self.live.discard(address)

    def create(self, ptr, *_):
        name = self.string(ptr)
        assert name in (b'TRRS', b'wcd9xxx_mbhc')
        if name in self.debug:
            self.duplicates.append(name)
            return 0
        self.debug[name] = PDATA+2048+len(name)
        return self.debug[name]

    def unlink(self, ptr, *_):
        if ptr:
            name, = [n for n, p in self.debug.items() if p == ptr]
            del self.debug[name]

    def afe(self, codec, *_):
        assert codec == CODEC and CODEC+20 in self.locks
        self.calls.append('afe')
        return self.errors.get('afe', 0)

    def vote(self, delta):
        self.bg += delta

    def set_data(self, dev, data, *_):
        assert dev == PLATFORM
        self.drv = data

    def get_data(self, dev, *_):
        assert dev in (PARENT, PLATFORM)
        return self.drv if dev == PLATFORM else CONTROL

    def alloc_cal(self, cache, flags, size, *_):
        if size == 158:
            return super().alloc_cal(cache, flags, size)
        kind, ptr = {1640: ('priv', PRIV), 696: ('mem', CHANS)}[size]
        if kind in self.errors:
            return 0
        self.allocs.add(ptr)
        self.u.mem_write(ptr, bytes(size))
        return ptr

    def release_mem(self, ptr, *_):
        if ptr:
            self.allocs.remove(ptr)

    def request(self, core, irq, handler, name):
        assert core == CORE and irq not in self.irqs
        owner = self.word(self.u.reg_read(UC_ARM_REG_SP))
        assert owner == (STATE if irq else PRIV)
        target = 'wcd9xxx_'+IRQ_MAP[irq] if irq else 'taiko_slimbus_irq'
        assert handler == self.sym[target]
        self.attempts.append(irq)
        if irq in self.errors:
            return self.errors[irq]
        self.irqs.add(irq)

    def free(self, core, irq, data, unused):
        assert core == CORE and data == (STATE if irq else PRIV)
        if irq not in self.irqs:
            self.unowned.append(irq)
        self.irqs.discard(irq)

    def call(self, name, ptr):
        rc = self.run(self.sym[name], END, ptr)
        assert not self.locks and not self.warnings
        return c_int32(rc).value

    def probe(self, chip, rev, errors=None, version=2, start_machine=True):
        self.cases += 1
        self.errors = errors or {}
        self.irqs, self.locks, self.live, self.allocs = set(), set(), set(), set()
        self.calls, self.online, self.attempts, self.detaches = [], [], [], []
        self.messages, self.unowned, self.extra, self.duplicates = [], [], [], []
        self.drv, self.bg, self.debug = 0, 0, {}
        self.unplugged = self.pending = self.running = self.teardown = False
        self.holds = 0
        self.resume = None
        self.trace = []
        self.events.clear()
        self.warnings.clear()
        self.u.mem_write(STATE-4096, bytes(0x10000))
        self.selecting = True
        self.board(chip, rev)
        self.selecting = False
        tree = Tree(self.trees[chip, rev])
        assert tree.ref(tree.unique('taiko_codec')['interrupt-parent']) is tree.unique('wcd9xxx-irq')
        self.put(SYSTEM_STATE, 1)  # SYSTEM_RUNNING
        self.rev = rev
        self.put(PLATFORM, PARENT)
        self.put(PARENT+100, PDATA)
        self.put(CONTROL, PARENT, PARENT, PARENT+512)
        self.put(CONTROL+92, version)
        self.put(self.sym['spkr_drv_wrnd'], 1)  # fresh module defaults
        self.put(CODEC+12, PLATFORM)
        self.put(CODEC+308, CODEC)
        rc = self.call('taiko_codec_probe', CODEC)
        if rc:
            return rc
        assert self.word(CONTROL+112) == self.sym['taiko_post_reset_cb']
        assert self.irqs == JACK_IRQS | {0} and self.bg == int(version == 1)
        if not start_machine:
            return 0
        if not rev:
            assert self.run(self.sym['taiko_hs_detect'], END, CODEC, self.cfg) == 0
        self.run(self.sym['taiko_event_register'], END,
                 self.sym['msm8974_taiko_event_cb'], CODEC)
        return 0

    def reset(self, errors=None):
        self.errors = errors or {}
        self.attempts.clear()
        self.calls.clear()
        assert self.call('wcd9xxx_slim_device_down', PARENT) == 0
        rc = self.call('wcd9xxx_slim_device_up', PARENT)
        assert self.online[-2:] == [0, 1] and self.attempts[-1] == 0
        assert self.calls.count('taiko_post_reset_cb') == self.calls.count('afe') == 1
        return rc

    def remove(self):
        return self.call('taiko_codec_remove', CODEC)

    def balanced(self, failed_probe=False):
        assert not self.irqs and not self.unowned and not self.live
        assert not self.extra and not self.duplicates and not self.debug
        assert all(self.detaches) and not self.word(RM+76)
        assert not self.bg and not self.holds and not self.locks
        assert not self.warnings and PRIV not in self.allocs
        if failed_probe:
            assert not self.drv and not self.allocs
            assert self.call('taiko_resume', PLATFORM) == -22
            assert not self.call('wcd9xxx_slim_device_down', PARENT)
            assert not self.call('wcd9xxx_slim_device_up', PARENT)
            assert not self.online and 'taiko_post_reset_cb' not in self.calls
            assert not any(self.word(CONTROL+i) for i in (108, 112, 116, 512, 516, 520, 524))
        elif self.sym['wcd9xxx_init_slimslave'] >= 0xc1800000:
            # The 06 overlay links the MFD and frees both views at codec remove.
            assert not self.allocs
            assert not any(self.word(CONTROL+i) for i in (512, 516, 520, 524))
        else:
            assert self.allocs == {CHANS}  # earlier overlays

    def healthy(self):
        assert self.irqs == JACK_IRQS | ({0} if self.rev else {0, 28})
        assert self.word(RM+76) == STATE+620 and LOCK in self.live
        assert self.u.mem_read(PRIV+492, 1)[0] == int(not self.rev)
        assert len(self.debug) == 2 and not self.duplicates
        assert not self.extra and not self.unowned and all(self.detaches)


def probe_failures(b, chip, rev, old):
    for version in (1, 2):
        for point in ('priv', 'mem', 'pdata', 0, *sorted(JACK_IRQS)):
            code = -12 if point in ('priv', 'mem') else -16
            assert b.probe(chip, rev, {point: code}, version) == code
            if old:
                assert b.word(CONTROL+112) == b.sym['taiko_post_reset_cb']
                assert b.unowned == ([0] if point == 0 else [])
                if point in JACK_IRQS:
                    assert PRIV in b.allocs and len(b.debug) == 2 and not b.irqs
                if point in (0, 'mem', 'pdata'):
                    assert b.irqs == JACK_IRQS and PRIV not in b.allocs
                    assert b.word(RM+76) == STATE+620 and b.drv == PRIV
                    assert b.bg == int(version == 1 and point != 'pdata')
            else:
                b.balanced(True)


def restart_failures(b, chip, rev, old):
    for irq in (0,) if rev else (0, 6, 1, 5, 4, 16, 17, 28):
        for retry in (False, True):
            assert b.probe(chip, rev) == 0
            b.healthy()
            rc = b.reset({irq: -16})
            assert rc == (0 if old and irq else -16)
            if irq in JACK_IRQS:
                assert b.irqs == {0} and not b.word(RM+76) and LOCK not in b.live
                assert len(b.debug) == (2 if old else 0)
            elif irq == 28:
                assert b.irqs == JACK_IRQS | {0} and LOCK in b.live
            else:
                assert b.irqs == JACK_IRQS | (set() if rev else {28})
            if retry:
                assert b.reset() == 0
                if old and irq:
                    assert b.attempts == [0] and not b.u.mem_read(PRIV+492, 1)[0]
                else:
                    assert b.attempts == ([0] if rev else [6, 1, 5, 4, 16, 17, 28, 0])
                    if not old:
                        b.healthy()
            assert b.remove() == 0
            if not old:
                b.balanced()
            elif irq in JACK_IRQS:
                assert b.unowned == [4, 5, 1, 6, 16, 17]
                assert b.extra == [LOCK] and b.detaches == [True, True, False]
            elif not irq:
                assert b.unowned == [0]
            else:
                assert not b.unowned and not b.extra


def independent_steps(b, chip, rev, old):
    cases = [({}, 0), ({'pdata': -22}, -22), ({'afe': -110}, -110),
             ({'afe': -5, 0: -16}, -5)]
    if not rev:
        cases += [({6: -16, 'afe': -110, 0: -12}, -16),
                  ({'pdata': -22, 28: -16, 'afe': -110, 0: -12}, -22)]
    for errors, first in cases:
        assert b.probe(chip, rev) == 0
        assert b.reset(errors) == (errors.get(0, 0) if old else first)
        assert b.remove() == 0
        if not old:
            b.balanced()


def subsequent_cycles(b, chip):
    for irq in (6, 28):
        for stop in (False, True):
            assert b.probe(chip, 0) == 0
            assert b.reset({irq: -16}) == -16
            assert b.reset({irq: -12}) == -12
            if stop:
                b.run(b.sym['taiko_hs_detect_exit'], END, CODEC)
                assert not b.reset() and b.attempts == [0]
                assert 'taiko_hs_detect' not in b.calls
            else:
                for _ in range(2):
                    assert not b.reset()
                    b.healthy()
            assert b.remove() == 0
            b.balanced()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('build', 'image', 'overlay'):
        parser.add_argument(name, type=Path)
    parser.add_argument('--before', type=Path, help='04 ARM overlay')
    args = parser.parse_args()
    for old, overlay in ((True, args.before), (False, args.overlay)):
        if not overlay:
            continue
        b = Codec(args.build, args.image, overlay)
        for chip in CHIPS:
            for rev in (0, 3):
                start = b.cases
                probe_failures(b, chip, rev, old)
                restart_failures(b, chip, rev, old)
                independent_steps(b, chip, rev, old)
                if not old and not rev:
                    subsequent_cycles(b, chip)
                count = b.cases-start
                print('BASELINE' if old else 'PASS', f'{chip:#x} r{rev:02d}: {count} cases',
                      flush=True)


if __name__ == '__main__':
    main()
