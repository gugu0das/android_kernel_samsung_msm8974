#!/usr/bin/env python3
"""Compare three ARM wake orders around the sleeping PID 1's rq removal.

The two CPU register sets share memory. Stop only at instruction boundaries,
leaving the guest to acquire and release every lock and own all queue changes.
"""
import argparse
from pathlib import Path

import unicorn as uc
from unicorn.arm_const import (
    UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R3, UC_ARM_REG_R4,
    UC_ARM_REG_R9, UC_ARM_REG_R10, UC_ARM_REG_SP,
)

from check_idle_abort import END, TASK
from check_irq_pick import (
    CFS, CFS_NR, CURR, H_NR, INIT, LEFT, NR, ON_CPU, ON_RQ, QUEUED, SE, hook,
)
from check_pc_balance import exercise
from check_stopper_after_move import AfterMove
from check_stopper_wait import Stopper, TI, WAIT, WORKER, WORK_TI
from check_stopper_wake import WAKE_LIST
from check_veto_timer import checked_symbols


class Race(AfterMove):
    def __init__(self, reverse, order):
        super().__init__(reverse, None)
        self.order = order
        self.reads, self.membership, self.staying = [], [], []

    def install_frames(self):
        super().install_frames()
        u, rd = self.u, self.rd
        base = self.s['try_to_wake_up']
        # ttwu_remote is inlined. Observe the registers after the actual
        # loads and the inline result after __task_rq_unlock.
        for off, op, reg, key in (
                (0x4c, 0xe594301c, UC_ARM_REG_R3, 'initial'),
                (0x90, 0xe594a01c, UC_ARM_REG_R10, 'locked'),
                (0xc8, 0xe35a0000, UC_ARM_REG_R10, 'remote'),
                (0xd4, 0xe5943018, UC_ARM_REG_R3, 'on_cpu')):
            assert rd(base + off) == op
            hook(u, base + off + (0 if key == 'remote' else 4), self.observe_read, (key, reg))
        self.before_lock = base + 0x74
        delta = self.s['_raw_spin_lock'] - self.before_lock - 8
        assert rd(self.before_lock) == (0xeb000000 | ((delta // 4) & 0xffffff))
        u.hook_add(uc.UC_HOOK_MEM_WRITE, self.member, begin=INIT + ON_CPU, end=INIT + ON_RQ + 3)

    def member(self, u, kind, addr, size, value, unused):
        if self.phase != 'move':
            assert size == 4 and addr - INIT in (ON_RQ, ON_CPU)
            self.membership.append((addr - INIT, self.rd(addr), value))

    def owned(self, addr):
        assert self.rd(addr + 8) == 0 and self.rd(addr + 12) == WORKER
        word = self.rd(addr)
        assert (word & 0xffff) != word >> 16

    def during_wake(self):
        self.owned(self.obj + 4)
        self.owned(INIT + 1096)
        assert self.writes == [(0, 1)] and self.rd(self.obj) == 1
        assert self.events == ['wait', 'block', 'signal']
        self.node_state(True)

    def observe_read(self, u, addr, size, info):
        key, reg = info
        assert self.phase == 'notify' and self.masked()
        assert u.reg_read(UC_ARM_REG_SP) & ~8191 == WORK_TI and u.reg_read(UC_ARM_REG_R4) == INIT
        self.during_wake()
        if key == 'locked':
            assert u.reg_read(UC_ARM_REG_R9) == self.rq
            self.owned(self.rq)
        else:
            self.unlocked(self.rq)
        value = u.reg_read(reg)
        if key != 'remote':
            assert value == self.rd(INIT + (ON_CPU if key == 'on_cpu' else ON_RQ))
        self.reads.append((key, value))

    def arm_wait(self):
        self.begin_wait()
        u, s, rd = self.u, self.s, self.rd
        # The existing 'block' event is the schedule_timeout entry probe.
        # Prove separately whether the caller ever actually leaves its rq.
        sched = s['schedule']
        u.ctl_remove_cache(sched, sched + 4)
        self.execute(s['wait_for_completion'], sched)
        assert self.events == ['wait', 'block'] and not self.writes and not rd(self.obj)
        assert self.states == [(0, 2)] and rd(INIT) == 2
        assert rd(INIT + ON_CPU) == rd(INIT + ON_RQ) == rd(INIT + QUEUED) == 1
        assert rd(self.rq + CURR) == INIT and rd(TI + 20) == 2
        assert u.reg_read(UC_ARM_REG_SP) & ~8191 == TI and not self.masked()
        self.node_state(True)
        assert sorted(self.queue_ops) == [(20, self.node), (24, self.node)]
        for lock in (self.obj + 4, INIT + 1096, self.rq):
            self.unlocked(lock)
        self.waiter = u.context_save()

    def first_read(self):
        self.start_notify()
        self.execute(self.s['cpu_stop_signal_done'], self.before_lock)
        assert self.reads == [('initial', 1)] and self.u.reg_read(UC_ARM_REG_R0) == self.rq
        assert self.rd(INIT + ON_RQ) == self.rd(INIT + ON_CPU) == 1
        self.unlocked(self.rq)
        self.during_wake()

    def lose_rq(self):
        u, s = self.u, self.s
        worker = u.context_save()
        self.phase, self.source = 'block', False
        u.context_restore(self.waiter)
        self.execute(s['schedule'], s['tick_nohz_idle_enter'])
        self.record_idle()
        # CPU0 still holds the completion and PI locks. CPU2 has naturally
        # dropped its rq lock, cleared on_cpu and switched to its idle stack.
        self.during_wake()
        self.phase, self.source = 'notify', True
        u.context_restore(worker)
        assert u.reg_read(UC_ARM_REG_PC) == self.before_lock

    def track(self, u, addr, size, key):
        if self.phase == 'notify' and self.order == 'light':
            assert key in ('ttwu_do_wakeup', 'check_preempt_curr')
            assert self.masked() and self.rd(INIT) == 2
            assert u.reg_read(UC_ARM_REG_R0) == self.rq and u.reg_read(UC_ARM_REG_R1) == INIT
            self.owned(self.rq)
            self.during_wake()
            self.wake_ops.append(key)
            return
        if self.phase == 'stay':
            # CFS can put back the current entity before picking it again.
            assert key == '__enqueue_entity' and self.masked()
            assert u.reg_read(UC_ARM_REG_R0) == self.rq + CFS and u.reg_read(UC_ARM_REG_R1) == INIT + SE
            self.staying.append(key)
            return
        super().track(u, addr, size, key)

    def boundary(self, u, addr, size, key):
        if self.phase == 'stay':
            assert key in ('schedule', '__schedule') and not self.masked()
            assert u.reg_read(UC_ARM_REG_SP) & ~8191 == TI
            self.staying.append(key)
            return
        super().boundary(u, addr, size, key)

    def observe(self, u, addr, size, key):
        if self.phase == 'stay':
            assert key in ('pick_next_task_fair', 'set_next_entity', 'picked', 'e470s_slot_stamp')
            assert u.reg_read(UC_ARM_REG_SP) & ~8191 == TI and self.rd(self.rq + CURR) == INIT
            if key == 'picked':
                assert u.reg_read(UC_ARM_REG_R0) == INIT and self.masked()
            if key == 'e470s_slot_stamp':
                assert u.reg_read(UC_ARM_REG_R0) == WAIT
                # The caller is still current. Check WAIT on its live stack,
                # not as an interrupt observed on idle before a second pick.
                Stopper.observe(self, u, addr, size, key)
            self.staying.append(key)
            return
        super().observe(u, addr, size, key)

    def stay(self):
        u, rd = self.u, self.rd
        assert self.reads == [('initial', 1), ('locked', 1), ('remote', 1)]
        assert self.wake_ops == ['ttwu_do_wakeup', 'check_preempt_curr']
        assert self.states == [(0, 2), (2, 0)]
        assert self.selections == [4] and not self.picks and not self.enqueued
        assert not self.sent and not self.links and not self.moves
        assert rd(INIT + ON_RQ) == rd(INIT + ON_CPU) == rd(INIT + QUEUED) == 1
        assert rd(self.rq + NR) == rd(self.rq + H_NR) == rd(self.rq + CFS_NR) == 1
        assert not rd(INIT) and not rd(self.rq + LEFT) and not rd(self.rq + WAKE_LIST)
        self.phase, self.source = 'stay', False
        u.context_restore(self.waiter)
        self.execute(self.s['schedule'], END)
        assert self.staying == ['schedule', '__schedule', '__enqueue_entity',
                                'pick_next_task_fair', 'set_next_entity', 'picked', 'e470s_slot_stamp']
        assert rd(self.rq + CURR) == INIT and rd(INIT + ON_CPU) == 1
        assert not self.membership and not self.sent and not rd(self.pending)
        assert self.switches == [(TASK, INIT)]
        self.check_returned()

    def verify(self):
        if self.order == 'asleep':
            super().verify()
            assert self.reads == [('initial', 0), ('on_cpu', 0)]
        else:
            self.arm_wait()
            self.first_read()
            if self.order == 'recheck':
                self.lose_rq()
            self.finish_notify()
            if self.order == 'light':
                self.stay()
            else:
                assert self.reads == [('initial', 1), ('locked', 0), ('remote', 0), ('on_cpu', 0)]
                self.check_enqueued()
                self.resume_caller()
        if self.order != 'light':
            assert self.membership == [(ON_RQ, 1, 0), (ON_CPU, 1, 0),
                                       (ON_RQ, 0, 1), (ON_CPU, 0, 1)]
        assert not self.links and not self.moves and self.cpu_writes == [(0, 2)]
        for lock in (self.rq, self.src, INIT + 1096):
            self.unlocked(lock)


def run(raw, symbols):
    s = checked_symbols(raw, symbols)
    common = None
    for order in ('light', 'recheck', 'asleep'):
        total = 0
        for mode in (2, 3):
            for reverse in (False, True):
                for veto in range(3):
                    probe = Race(reverse, order)
                    rows = exercise(raw, s, 'fixed', mode, 2, veto_probe=True, count_fixed=True,
                                    reject_entry=True, deadlines=probe, idle_veto=veto)
                    assert rows == [(veto, list(range(veto)))]
                    probe.verify()
                    if common is None:
                        common = probe.marks()
                    assert probe.marks() == common
                    total += 1
        print('PASS', order, total, probe.reads, 'sleep dequeue / wake enqueue',
              probe.wake_ops.count('dequeue_task'), probe.wake_ops.count('enqueue_task'),
              'done 0->1->0, node removed, sched_exec returned')
    print('PASS identical S6/S8 sequence across the three orders')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('image', type=Path)
    parser.add_argument('system_map', type=Path)
    args = parser.parse_args()
    if not __debug__:
        parser.error('assertions required')
    run(args.image.read_bytes(), args.system_map.read_bytes())
