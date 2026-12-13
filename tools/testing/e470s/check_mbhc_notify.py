#!/usr/bin/env python3
"""Exercise MBHC callback lifetime on the pinned --taiko ARM replay ELF.

Execute the blocking chain, rwsem, MBHC mutex (including debug checks) and
driver code. Simulate the scheduler with two stacks sharing emulated memory.
Use check_r00_restart's hardware, IRQ and resource lock models.
"""
import argparse
from pathlib import Path

from unicorn import UC_HOOK_CODE
from unicorn.arm_const import UC_ARM_REG_R0, UC_ARM_REG_SP, UC_ARM_REG_LR, UC_ARM_REG_PC

from check_r00_mbhc import STATE, END, DEV
from check_r00_unplug import RES, CODEC, JIFFIES
from check_r00_restart import Restart, CALLBACKS, IDS

# ARM layout from BOOT10. The stack bases carry separate thread_info records.
LOCK, BLOCK, LAST_RESUME = STATE+680, STATE+620, STATE+412
CHAIN, HEAD = RES+48, RES+76
SYSTEM_STATE, DEBUG_LOCKS = 0xc116c404, 0xc11a62e0
WRITER, READER = END-0x1000, END-0x5000
TASK_W, TASK_R = STATE+0x18000, STATE+0x20000
CHIPS = (0x7e015201, 0xb8015201)


class Notify(Restart):
    def stub(self, name, fn):
        # Exercise the real notifier calls and MBHC mutex on this kernel.
        if name in ('__mutex_init', 'mutex_destroy',
                    'wcd9xxx_resmgr_register_notifier', 'wcd9xxx_resmgr_unregister_notifier'):
            return
        if name in ('mutex_lock', 'mutex_unlock'):
            def selective(u, addr, size, data):
                lock = u.reg_read(UC_ARM_REG_R0)
                if lock != LOCK:
                    fn(lock)
                    u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))
            addr = self.sym[name]
            self.u.hook_add(UC_HOOK_CODE, selective, begin=addr, end=addr)
        else:
            super().stub(name, fn)

    def __init__(self, *args):
        super().__init__(*args)
        self.stub('__might_sleep', lambda *_: 0)
        self.stub('dev_get_drvdata', lambda dev, *_: RES-512 if dev == DEV else 0)
        self.stub('wake_up_process', self.wake)
        self.break_at = None
        for name in ('wcd9xxx_event_notify', 'schedule', 'down_read', 'up_read',
                     'mutex_unlock', 'wcd9xxx_resmgr_unregister_notifier', 'mutex_destroy',
                     'blocking_notifier_chain_unregister', 'notifier_chain_unregister'):
            addr = self.sym[name]
            self.u.hook_add(UC_HOOK_CODE, self.pause, begin=addr, end=addr)
        for name in ('wcd9xxx_event_notify', 'mutex_destroy', 'wcd9xxx_resmgr_unregister_notifier',
                     'down_write', 'down_read', 'up_write', 'up_read', 'mutex_lock', 'mutex_unlock'):
            addr = self.sym[name]
            self.u.hook_add(UC_HOOK_CODE, self.record, name, begin=addr, end=addr)

    def pause(self, u, addr, size, data):
        if addr == self.break_at:
            if addr != self.sym['mutex_unlock'] or u.reg_read(UC_ARM_REG_R0) == LOCK:
                u.emu_stop()

    def record(self, u, addr, size, name):
        ptr = u.reg_read(UC_ARM_REG_R0)
        if name in ('mutex_lock', 'mutex_unlock') and ptr != LOCK:
            return
        if name == 'wcd9xxx_event_notify':
            assert ptr == BLOCK and self.word(CHAIN) == 1
            assert u.reg_read(UC_ARM_REG_R0+2) == RES
        if name == 'mutex_destroy':
            assert ptr == LOCK and not self.irqs and not self.locks
        if name == 'wcd9xxx_resmgr_unregister_notifier':
            assert ptr == RES and not self.locks
        self.log.append(name)

    def request(self, core, irq, handler, name):
        if irq == self.fail_irq:
            return -16  # -EBUSY from the mocked IRQ controller
        return super().request(core, irq, handler, name)

    def wake(self, task, *_):
        assert task == TASK_W
        assert self.word(task) == 2
        self.put(task, 0)  # wake_up_process makes the writer runnable
        self.log.append('wake')
        return 1

    def setup(self, chip, rev=0, running=True):
        self.fail_irq = None
        self.log = []
        self.warnings.clear()
        self.put(SYSTEM_STATE, int(running))
        self.put(DEBUG_LOCKS, 1)
        for stack, task in ((WRITER, TASK_W), (READER, TASK_R)):
            self.put(stack & ~8191, 0, 0, 0, task)
            self.put(task, 0, stack & ~8191, 1)
        self.put(HEAD, 0)
        self.run(self.sym['__init_rwsem'], END, CHAIN, 0, 0)
        self.begin(chip, rev)
        assert self.word(HEAD) == BLOCK and self.word(BLOCK+4) == 0
        assert self.word(BLOCK) == self.sym['wcd9xxx_event_notify']
        assert self.word(LOCK+36) == LOCK and self.word(LOCK) == 1
        assert self.word(CHAIN) == 0
        assert not self.warnings
        self.log.clear()

    def step(self, name=None, stack=WRITER, args=(), stop=None):
        u = self.u
        if name is not None:
            u.reg_write(UC_ARM_REG_PC, self.sym[name])
            u.reg_write(UC_ARM_REG_LR, END)
            u.reg_write(UC_ARM_REG_SP, stack)
            for n, value in enumerate(args):
                u.reg_write(UC_ARM_REG_R0+n, value)
        target = self.sym[stop] if stop else END
        self.break_at = target
        u.emu_start(u.reg_read(UC_ARM_REG_PC), END, count=30000)
        self.break_at = None
        assert u.reg_read(UC_ARM_REG_PC) == target, (stop, hex(u.reg_read(UC_ARM_REG_PC)), self.log)

    def notify(self, stop=None, clock=False):
        if clock:
            # Inject PRE_MCLK_ON at the real resource-manager entry.
            self.step('wcd9xxx_resmgr_notifier_call', READER, (RES, 5), stop)
        else:
            self.step('taiko_resume', READER, (DEV,), stop)

    def shutdown(self, stop=None):
        self.teardown = True
        self.step('wcd9xxx_mbhc_deinit', WRITER, (STATE,), stop)

    def finish_wait(self, reader):
        # The real __down_write_nested has queued the teardown task and
        # reached schedule(). Let the reader finish on its own ARM stack.
        assert self.word(CHAIN) == 1 and self.word(TASK_W) == 2
        writer = self.u.context_save()
        self.u.context_restore(reader)
        self.step()
        assert self.word(CHAIN) == 0 and self.log[-1] == 'wake'
        self.u.context_restore(writer)
        self.u.reg_write(UC_ARM_REG_PC, self.u.reg_read(UC_ARM_REG_LR))
        self.step()
        assert self.word(TASK_W) == 0 and self.log.count('wake') == 1

    def detached(self, before=False):
        assert not self.irqs and not self.unowned and not self.locks
        assert self.word(LOCK+36) == 0 and self.word(LOCK) == 1
        assert self.word(HEAD) == self.word(CHAIN) == 0
        assert self.word(CHAIN+20) == self.word(CHAIN+24) == CHAIN+20
        assert self.log.count('mutex_destroy') == 1
        assert self.log.count('wcd9xxx_resmgr_unregister_notifier') == 1
        if not before:
            assert self.log.count('down_write') == self.log.count('up_write')
            assert self.log.index('mutex_destroy') > max(
                i for i, event in enumerate(self.log) if event == 'up_write')
            assert not self.warnings and self.word(DEBUG_LOCKS) == 1
        snapshot = self.log.copy()
        last = self.word(LAST_RESUME)
        self.put(JIFFIES, last+1)
        self.notify()
        assert self.log == snapshot and self.word(LAST_RESUME) == last


def overlap(b, chip, running, point, before=False, external=False):
    b.setup(chip, 3 if external else 0, running)
    b.notify(point, clock=not running)
    assert b.word(CHAIN) == int(point != 'down_read')
    assert b.word(LOCK) == int(point != 'mutex_unlock')
    reader = b.u.context_save()
    waits = point != 'down_read' and (running or not before)
    b.shutdown('schedule' if waits else None)
    if waits:
        assert b.word(LOCK+36) == (0 if before else LOCK)
        b.finish_wait(reader)
    else:
        b.u.context_restore(reader)
        b.step()
    touches = point != 'down_read' and not external
    assert b.log.count('mutex_lock') == b.log.count('mutex_unlock') == int(touches)
    assert b.word(LAST_RESUME) == (100 if touches and running else 0)
    if before and touches and point in ('wcd9xxx_event_notify', 'mutex_unlock'):
        (path, line), = b.warnings
        if point == 'mutex_unlock':
            assert path.endswith(b'kernel/mutex-debug.c') and line == 106
        else:
            assert path.endswith(b'kernel/mutex.c') and line == 341
    else:
        assert not b.warnings
    b.detached(before)


def late_arrival(b, chip, running, before):
    b.setup(chip, running=running)
    b.shutdown('wcd9xxx_resmgr_unregister_notifier' if before else 'mutex_destroy')
    writer = b.u.context_save()
    b.notify(clock=not running)
    assert b.log.count('wcd9xxx_event_notify') == int(before)
    if before:
        (path, line), = b.warnings
        assert path.endswith(b'kernel/mutex.c') and line == 341
    b.u.context_restore(writer)
    b.step()
    b.detached(before)


def unwind(b, chip, running, irq):
    # SSR reuses the jack and its config. Fail each of the six probe IRQs
    # after registration, while the notifier can still receive an event.
    b.setup(chip, running=running)
    b.shutdown()
    b.detached()
    b.log.clear()
    b.teardown = False
    b.fail_irq = irq
    b.put(WRITER, CALLBACKS, IDS, 9600000, 1)
    b.step('wcd9xxx_mbhc_init', WRITER,
           (STATE, RES, CODEC, b.sym['taiko_enable_mbhc_micbias']),
           'wcd9xxx_resmgr_unregister_notifier')
    assert b.word(HEAD) == BLOCK and not b.irqs
    writer = b.u.context_save()
    b.notify('mutex_unlock', clock=not running)
    assert b.word(LOCK) == 0
    reader = b.u.context_save()
    b.u.context_restore(writer)
    b.step(stop='schedule')
    assert b.word(LOCK+36) == LOCK
    b.finish_wait(reader)
    assert b.u.reg_read(UC_ARM_REG_R0) == 0xfffffff0
    b.detached()
    # Re-register the same state and check a single delivery on retry.
    b.fail_irq = None
    b.messages.clear()
    b.log.clear()
    b.put(SYSTEM_STATE, 1)
    b.start()
    b.put(JIFFIES, 999)
    b.notify()
    assert b.log.count('wcd9xxx_event_notify') == 1
    assert b.word(LAST_RESUME) == 999
    b.shutdown()
    b.detached()


def transition(b, chip, point):
    # Switch from SYSTEM_BOOTING to SYSTEM_RUNNING before and after the
    # notifier core selects the boot path. In either case, a writer must
    # wait until our reader releases the semaphore. Preserve -ENOENT too.
    b.setup(chip, running=False)
    b.notify('mutex_unlock', clock=True)
    reader = b.u.context_save()
    b.shutdown(point)
    b.put(SYSTEM_STATE, 1)
    b.step(stop='schedule')
    assert b.word(LOCK+36) == LOCK
    b.finish_wait(reader)
    b.detached()
    assert b.log.count('up_write') == (2 if point == 'blocking_notifier_chain_unregister' else 1)
    for state in (0, 1):
        b.put(SYSTEM_STATE, state)
        b.step('wcd9xxx_resmgr_unregister_notifier', WRITER, (RES, BLOCK))
        assert b.u.reg_read(UC_ARM_REG_R0) == 0xfffffffe
        assert not b.warnings and b.word(CHAIN) == b.word(HEAD) == 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('build', 'image', 'overlay'):
        parser.add_argument(name, type=Path)
    parser.add_argument('--before', type=Path, help='step 03 --taiko ELF')
    args = parser.parse_args()
    before = Notify(args.build, args.image, args.before) if args.before else None
    current = Notify(args.build, args.image, args.overlay)
    assert current.sym['wcd9xxx_resmgr_unregister_notifier'] >= 0xc1800000
    for chip in CHIPS:
        for running in (True, False):
            mode = 'runtime resume' if running else 'boot PRE_MCLK_ON'
            for b in (before, current):
                if b is None:
                    continue
                for stop in ('down_read', 'wcd9xxx_event_notify', 'mutex_unlock', 'up_read'):
                    overlap(b, chip, running, stop, b is before)
                late_arrival(b, chip, running, b is before)
                overlap(b, chip, running, 'wcd9xxx_event_notify', b is before, external=True)
                if b is before:
                    print(f'REPRO {chip:#x} {mode} r00: invalid and held mutex warnings')
            for irq in (6, 1, 5, 4, 16, 17):
                unwind(current, chip, running, irq)
            print(f'PASS {chip:#x} {mode}: 5 r00 orders, r03 bypass, '
                  '6 IRQ unwind/re-register paths, no warnings')

        for point in ('blocking_notifier_chain_unregister', 'notifier_chain_unregister'):
            transition(current, chip, point)
        print(f'PASS {chip:#x} boot state transition before/after branch, -ENOENT preserved')


if __name__ == '__main__':
    main()
