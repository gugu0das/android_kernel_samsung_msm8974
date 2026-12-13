#!/usr/bin/env python3
"""Run Taiko RX, the Qualcomm ADSP notifier and the ARM SRCU list implementation.

Use build_r00_mbhc.py --adsp for both revisions. Emulate memory allocation,
SRCU reader/synchronization primitives, device I/O and the ASoC core boundary.
Never dispatch a list with repeated links or dereference an invalid receiver.
"""
import argparse
from ctypes import c_int32
from pathlib import Path

from unicorn import UC_HOOK_CODE
from unicorn.arm_const import UC_ARM_REG_R0, UC_ARM_REG_PC, UC_ARM_REG_LR, UC_ARM_REG_SP
from check_r00_mbhc import END, STATE, DEV, Tree
from check_taiko_mclk import Clock, CHIPS

INFO = STATE + 0x40000
CHAIN, HEAD = INFO+52, INFO+228


class Rejected(Exception):
    """Intercept a bad list argument before SRCU touches memory."""


class Adsp(Clock):
    def stub(self, name, fn):
        if name in ('subsys_notif_register_notifier', 'subsys_notif_unregister_notifier'):
            return
        super().stub(name, fn)

    def __init__(self, build, image, overlay):
        super().__init__(build, image, overlay)
        assert self.sym['subsys_notif_register_notifier'] >= 0xc1800000
        self.block = self.sym['adsp_state_notifier_block']
        self.lst = self.sym['subsystem_list']
        assert self.word(self.block) == self.sym['msm8974_adsp_state_callback']
        self.stub('srcu_init_notifier_head', self.init_chain)
        self.stub('synchronize_srcu', self.sync)
        self.stub('__srcu_read_lock', self.read_begin)
        self.stub('__srcu_read_unlock', self.read_end)
        self.stub('afe_clear_config', lambda value, *_: self.clears.append(value))
        for name in ('srcu_notifier_chain_register', 'srcu_notifier_chain_unregister',
                     'subsys_notif_register_notifier', 'taiko_event_register'):
            addr = self.sym[name]
            self.u.hook_add(UC_HOOK_CODE, self.boundary, name, begin=addr, end=addr)

    def fresh(self, mode=None):
        self.mode = mode
        self.put(self.lst, self.lst, self.lst)
        self.put(self.block+4, 0)
        self.u.mem_write(INFO, bytes(256))
        self.alloc_attempts = self.syncs = self.adds = 0
        self.drops_adsp = self.events_adsp = 0
        self.readers = 0
        self.clears = []

    def alloc_cal(self, cache, flags, size, *rest):
        if size != 240:
            return super().alloc_cal(cache, flags, size, *rest)
        self.alloc_attempts += 1
        assert self.word(self.lst) == self.lst
        return 0 if self.mode == 'alloc' else INFO

    def init_chain(self, nh, *_):
        assert nh == CHAIN
        self.put(nh, 1)
        self.put(HEAD, 0)

    def read_begin(self, ptr, *_):
        assert ptr == CHAIN+40 and not self.readers
        self.readers = 1
        return 1

    def read_end(self, ptr, idx, *_):
        assert ptr == CHAIN+40 and self.readers == idx == 1
        self.readers = 0

    def sync(self, ptr, *_):
        assert ptr == CHAIN+40 and not self.readers and CHAIN not in self.locks
        self.syncs += 1

    def boundary(self, u, pc, size, name):
        x, n = (u.reg_read(UC_ARM_REG_R0+i) for i in (0, 1))
        if name == 'taiko_event_register':
            self.events_adsp += 1
            return
        assert n == self.block
        if name == 'subsys_notif_register_notifier':
            assert self.string(x) == b'adsp'
            if self.mode in ('null', 'error'):
                u.reg_write(UC_ARM_REG_R0, 0 if self.mode == 'null' else -517)
                u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))
            return
        if x != CHAIN:
            assert self.mode == 'alloc' and name == 'srcu_notifier_chain_register'
            raise Rejected
        if name == 'srcu_notifier_chain_register':
            self.adds += 1
            if self.mode == 'chain':
                u.reg_write(UC_ARM_REG_R0, -12)
                u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))
        else:
            self.drops_adsp += 1
            assert self.word(HEAD) == self.block and not self.word(self.block+4)

    def dispatch(self, attached):
        assert self.word(HEAD) == (self.block if attached else 0)
        assert not self.word(self.block+4) and not self.locks
        self.clears.clear()
        for event in (3, 0):   # AFTER_POWERUP, BEFORE_SHUTDOWN
            result = self.run(self.sym['subsys_notif_queue_notification'], END, INFO, event, 0)
            assert result == int(attached) and not self.readers
            assert len(self.clears) == (2 if attached and not event else 0)
        assert len(set(self.clears)) == len(self.clears)


class Probe(Adsp):
    """Pause the machine probe at ASoC registration, run RX, then resume."""

    def stub(self, name, fn):
        if name == 'of_get_named_gpio_flags':
            fn = self.pin
        super().stub(name, fn)

    def __init__(self, *args):
        super().__init__(*args)
        for name in ('dev_err', '_dev_info', '__dynamic_dev_dbg',
                     'snd_soc_of_parse_card_name', 'snd_soc_of_parse_audio_routing',
                     'devm_gpio_request_one'):
            self.stub(name, lambda *_: 0)
        self.stub('devm_kmalloc', lambda *_: INFO+1024)
        self.stub('devm_kfree', self.release)
        self.stub('of_property_read_u32_array', self.rate)
        self.stub('of_property_read_string', lambda *_: -22)
        self.stub('gpio_request', lambda pin, *_: -16 if pin == 100 else 0)
        self.stub('msm8974_dtparse_auxpcm', self.aux)

    def set_data(self, dev, data, *_):
        if dev == DEV:
            self.machine = data
        else:
            super().set_data(dev, data)

    def unregister(self, card, *_):
        assert card == self.machine and not self.word(HEAD)
        self.refs.append('unregister')

    def release(self, dev, ptr, *_):
        assert dev == DEV and ptr == INFO+1024
        self.refs.append('free')

    def pin(self, node, name, *_):
        key = self.string(name)
        if key == b'qcom,cdc-mclk-gpios':
            return 15
        if key == b'qcom,fsa8038_enable':
            return 23
        if key == b'qcom,ext-ult-lo-amp-gpio' and self.stage == 'amp':
            return 100   # synthetic optional pin, only for the failure branch
        return -2

    def rate(self, node, key, dst, count):
        assert self.string(key) == b'qcom,taiko-mclk-clk-freq' and count == 1
        self.put(dst, 9600000)

    def aux(self, *_):
        self.ports += 1
        return -19 if self.stage == 'aux'+str(self.ports) else 0

    def map_board(self):
        # Clock.start has prepared the codec, DAI and bus at this point.
        self.put(DEV+376, DEV+0x400)
        self.ports = 0
        self.u.reg_write(UC_ARM_REG_LR, END)
        self.u.reg_write(UC_ARM_REG_SP, END-0x1000)
        self.u.reg_write(UC_ARM_REG_R0, DEV-16)
        stop = self.sym['snd_soc_register_card']
        self.u.emu_start(self.sym['msm8974_asoc_machine_probe'], stop,
                         count=self.max_instructions)
        assert self.u.reg_read(UC_ARM_REG_PC) == stop
        assert self.u.reg_read(UC_ARM_REG_R0) == self.machine
        ctx = self.u.context_save()
        sp = self.u.reg_read(UC_ARM_REG_SP)
        stack = bytes(self.u.mem_read(sp, END-0x1000-sp))
        result = super().map_board()
        assert result == 0
        self.dispatch(True)
        # The remaining ALSA links are outside this test. A failure there
        # must not cause a second unregister of a card that never went live.
        self.u.context_restore(ctx)
        self.u.mem_write(sp, stack)
        self.u.reg_write(UC_ARM_REG_R0, -5 if self.stage == 'dai' else 0)
        self.u.emu_start(self.u.reg_read(UC_ARM_REG_LR), END, count=self.max_instructions)
        assert self.u.reg_read(UC_ARM_REG_PC) == END
        return c_int32(self.u.reg_read(UC_ARM_REG_R0)).value

    def late(self, chip, rev, old):
        tree = Tree(self.trees[chip, rev])
        sound = tree.unique('sound')
        assert tree.gpio(sound['qcom,cdc-mclk-gpios'])[1] == (15, 0)
        assert sound['qcom,prim-auxpcm-gpio-set'] == b'prim-gpio-prim\0'
        assert 'qcom,ext-ult-lo-amp-gpio' not in sound
        for stage, error in [('dai', -5), ('aux1', -19), ('aux2', -19),
                             ('amp', -16), ('mux', -22)]:
            self.stage = stage
            self.fresh()
            rc = self.start(chip, rev)
            assert rc == error, (stage, rc)
            self.dispatch(old)
            assert self.drops_adsp == self.syncs == int(not old)
            assert self.refs[-1] == 'free'
            expect_unregister = not old and stage != 'dai'
            assert self.refs.count('unregister') == int(expect_unregister)
            if expect_unregister:
                assert self.refs[-3:] == ['unregister', 'put', 'free']
            assert self.clock == int(old and stage != 'dai')
            self.finish()
            assert not self.irqs and not self.unowned and not self.locks
        print('BASELINE' if old else 'PASS', hex(chip), 'r%02d' % rev,
              '5 late machine-probe errors', flush=True)


def check(b, chip, rev, old):
    for mode, expected in [('error', -517), ('null', -14), ('chain', -12), ('alloc', -22)]:
        if old and mode == 'alloc':
            continue
        b.fresh(mode)
        rc = b.start(chip, rev)
        if old and mode in ('error', 'chain'):
            assert rc == 0 and b.events_adsp == 1 and not b.word(HEAD)
            b.end()
            continue
        assert rc == expected, (mode, rc, expected)
        b.counts()
        assert b.events_adsp == b.clock == b.drops_adsp == 0
        assert not b.word(HEAD) and not b.locks
        b.finish()
        assert not b.irqs and not b.unowned
        if not old:
            # Retry after ASoC has released the failed codec. Keep the same
            # subsystem registry, including any successful allocation.
            b.mode = None
            assert b.start(chip, rev) == 0 and b.events_adsp == 1
            assert b.alloc_attempts == 1 + int(mode == 'alloc')
            b.dispatch(True)
            b.end()
            b.dispatch(False)
            assert b.syncs == b.drops_adsp == 1
    b.fresh()
    assert b.start(chip, rev) == 0
    assert b.alloc_attempts == b.adds == b.events_adsp == 1
    b.dispatch(True)
    assert b.map_board() == -16 and b.adds == 1
    assert not b.reset() and b.adds == 1
    b.dispatch(True)
    b.end()
    b.dispatch(old)
    assert b.syncs == b.drops_adsp == int(not old)
    assert b.start(chip, rev) == 0 and b.adds == 2 and b.alloc_attempts == 1
    if old:
        # Detect the duplicate structurally. Do not traverse the cycle.
        assert b.word(HEAD) == b.word(b.block+4) == b.block
        b.fresh('alloc')
        b.locks = set()
        b.u.mem_write(INFO+512, b'adsp\0')
        try:
            b.run(b.sym['subsys_notif_register_notifier'], END, INFO+512, b.block)
        except Rejected:
            assert b.alloc_attempts == 1
        else:
            raise AssertionError('expected a bad receiver on the old provider')
    else:
        b.dispatch(True)
        b.end()
        b.dispatch(False)
        assert b.syncs == b.drops_adsp == 2
    print('BASELINE' if old else 'PASS', hex(chip), 'r%02d' % rev,
          'allocation, error propagation, callbacks, removal, rebind', flush=True)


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
                    check(Adsp(args.build, args.image, overlay), chip, rev, old)
                    Probe(args.build, args.image, overlay).late(chip, rev, old)
