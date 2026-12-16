#!/usr/bin/env python3
"""Check runnable PID 1 migration before it starts waiting for the stopper.

Use linked post-INT50 ARM code with the existing synthetic MC/IRQ fixture.
The timing of worker dispatch and eligibility changes is a test input.
"""
import argparse
from pathlib import Path

from unicorn.arm_const import (
    UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_SP,
)

from check_idle_abort import END, IDLE, TASK, offset
from check_irq_pick import (
    AUX, CFS, CFS_NR, CURR, H_NR, INIT, LEFT, NODE, NR, ON_CPU, ON_RQ, QUEUED,
    SE, TASK_CFS, THREAD, VRUNTIME, hook,
)
from check_pc_balance import exercise
from check_stopper_local import Local
from check_stopper_wait import FOREIGN, TI, WORKER, WORK_TI
from check_stopper_wake import WAKE_LIST
from check_timer_resched import Mixed, NEED_RESCHED, RESCHED, TIMER
from check_veto_timer import checked_symbols

MASK = FOREIGN + 0x1c00
QUEUE_MARK = {'move': b'E2', 'inactive': b'I0', 'affinity': b'F0'}


class Credit(Local):
    # Only this emulated worker also runs the full two-rq transfer and SGI.
    worker_limit = 60000

    def __init__(self, case, reverse):
        super().__init__()
        self.case_name = case
        self.trial, self.early = 'credit', True
        self.remote = case == 'move'
        self.return_cpu = 2 if self.remote else 0
        if self.remote:
            self.send = (TIMER, RESCHED)
            self.receive = self.send[::-1] if reverse else self.send
            self.flag = NEED_RESCHED
        self.transfer, self.results, self.cpu_writes, self.received = [], [], [], []
        self.migrating = False

    def install_frames(self):
        super().install_frames()
        u, s = self.u, self.s
        self.src = s['runqueues'] + offset(0)
        assert self.src == self.dest_rq and self.rq == s['runqueues'] + offset(2)
        for key in ('dequeue_task', 'dequeue_task_fair', 'enqueue_task', 'check_preempt_curr'):
            hook(u, s[key], self.track, key)
        # Observe __migrate_task's own return before the caller replaces r0.
        site = s['migration_cpu_stop'] + 0x4c
        assert self.rd(site) == (0xeb000000 | (((s['__migrate_task'] - site - 8) // 4) & 0xffffff))
        hook(u, site + 4, self.track, 'result')
        self.wr(MASK, 0xb)  # argument to set_cpus_allowed_ptr, still includes CPU0

    def count_write(self, u, kind, addr, size, value, unused):
        # Inherited hook covers the PID 1 thread_info and the live completion.
        if self.obj is not None:
            assert not (self.obj + 20 <= addr < self.obj + 28), 'wait list changed'
            if addr == TI + 20:
                assert self.migrating and size == 4
                self.cpu_writes.append((self.rd(addr), value))
        super().count_write(u, kind, addr, size, value, unused)

    def check_queues(self, moved):
        rd = self.rd
        assert rd(INIT) == rd(INIT + ON_CPU) == 0
        assert rd(INIT + ON_RQ) == rd(INIT + QUEUED) == 1
        assert rd(TI + 20) == (2 if moved else 0)
        assert rd(INIT + TASK_CFS) == (self.rq if moved else self.src) + CFS
        assert rd(self.src + CURR) == AUX and rd(self.rq + CURR) == TASK
        for rq, count, has_init in ((self.src, 2 - int(moved), not moved),
                                     (self.rq, int(moved), moved)):
            assert rd(rq + NR) == rd(rq + CFS_NR) == rd(rq + H_NR) == count
            assert rd(rq + LEFT) == (INIT + NODE if has_init else 0)
            assert not rd(rq + WAKE_LIST)
            assert rd(rq + 8) == 0xffffffff and rd(rq) & 0xffff == rd(rq) >> 16

    def before_worker(self):
        # After the real sched_exec selection and preemption, while the
        # stopper work is queued, model one intervening kernel API call.
        self.check_queues(False)
        rd, s, u = self.rd, self.s, self.u
        assert self.selections == [4] and self.marks() == [('S6_SCHED_IN', 0), ('S6_STOP_IN', 2)]
        assert rd(self.obj) == 0 and rd(rd(s['cpu_active_mask'])) == rd(INIT + 448) == 15
        self.node_state(False)
        self.original = self.obj
        if self.case_name != 'move':
            self.setup_cpu0(THREAD[AUX])
            inactive = self.case_name == 'inactive'
            u.reg_write(UC_ARM_REG_R0, 2 if inactive else INIT)
            u.reg_write(UC_ARM_REG_R1, 0 if inactive else MASK)
            self.execute(s['set_cpu_active' if inactive else 'set_cpus_allowed_ptr'], END)
            if not inactive:
                assert u.reg_read(UC_ARM_REG_R0) == 0
        assert rd(rd(s['cpu_online_mask'])) == 15
        assert rd(rd(s['cpu_active_mask'])) == (11 if self.case_name == 'inactive' else 15)
        assert rd(INIT + 448) == (11 if self.case_name == 'affinity' else 15)
        self.check_queues(False)

    def trace_wait(self, u, addr, size, key):
        a, b, c = (u.reg_read(r) for r in (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2))
        if key == 'wake_up_process':
            # Model a worker requesting preemption. Redirect only this
            # unused-return call to ARM resched_cpu on the current core.
            assert a == WORKER and self.masked() and self.rd(TI) == 0
            assert u.reg_read(UC_ARM_REG_SP) & ~8191 == TI
            u.reg_write(UC_ARM_REG_R0, self.rd(TI + 20))
            u.reg_write(UC_ARM_REG_PC, self.s['resched_cpu'])
            return
        if key == '__migrate_task':
            assert self.masked() and u.reg_read(UC_ARM_REG_SP) & ~8191 == WORK_TI
            assert (a, b, c) == (INIT, 0, 2) and not self.migrating and not self.results
            self.check_queues(False)
            self.migrating = True
            return  # execute the actual callback body
        assert key not in ('try_to_wake_up', 'schedule_timeout'), key
        if key == 'wait_for_completion':
            assert a == self.original == self.obj and self.events == ['signal']
            assert self.selected == INIT and self.rd(TI + 20) == self.return_cpu
            assert self.rd(self.obj) == 1 and self.writes == [(0, 1)]
        super().trace_wait(u, addr, size, key)

    def track(self, u, addr, size, key):
        if self.local:
            return super().track(u, addr, size, key)
        a, b, c = (u.reg_read(r) for r in (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2))
        if not self.migrating:
            # CPU0 initializes AUX's tree node and later reinserts the preempted caller.
            assert key == '__enqueue_entity' and a == self.src + CFS and b in (AUX + SE, INIT + SE)
            return
        assert self.masked() and self.rd(INIT) == 0 and self.rd(INIT + ON_RQ) == 1
        if key == 'result':
            self.results.append(a)
            self.migrating = False
            self.check_queues(self.remote)
            return
        for rq in (self.src, self.rq):
            assert self.rd(rq + 8) == 0 and self.rd(rq + 12) == WORKER
        if key in ('dequeue_task', 'dequeue_task_fair'):
            assert (a, b, c) == (self.src, INIT, 0) and self.rd(TI + 20) == 0
        elif key == 'set_task_cpu':
            assert (a, b) == (INIT, 2) and self.rd(TI + 20) == 0
            assert not self.rd(self.s['e470s_sampling'])
            assert not self.rd(INIT + QUEUED) and self.rd(self.src + NR) == 1
            assert not self.rd(self.src + LEFT) and not self.rd(self.rq + NR)
        elif key == '__enqueue_entity':
            assert (a, b) == (self.rq + CFS, INIT + SE)
        else:
            assert key in ('enqueue_task', 'enqueue_task_fair', 'check_preempt_curr')
            assert (a, b, c) == (self.rq, INIT, 0) and self.rd(TI + 20) == 2
        self.transfer.append(key)

    def observe(self, u, addr, size, key):
        if not self.source and not self.local and not self.picking and key == 'e470s_slot_stamp':
            a, b, c = (u.reg_read(r) for r in (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2))
            assert self.remote and c == 2 and u.reg_read(UC_ARM_REG_SP) & ~8191 == IDLE
            self.received.append((a, chr(b)))
            return
        super().observe(u, addr, size, key)

    def interleave(self):
        self.sent = []
        self.broadcast()
        self.migrate_caller()

    def migrate_caller(self):
        saved = self.u.context_save()
        self.source = True
        self.source_call()
        self.source = False
        self.u.context_restore(saved)
        self.check_queues(self.remote)
        assert self.results == [int(self.remote)]
        assert self.transfer == (['dequeue_task', 'dequeue_task_fair', 'set_task_cpu',
                                  'enqueue_task', 'enqueue_task_fair', '__enqueue_entity',
                                  'check_preempt_curr'] if self.remote else [])
        assert self.cpu_writes == ([(0, 2)] if self.remote else [])
        self.check_notification()
        assert not self.states and not self.links and self.sent == list(self.send)
        self.cell(0, True, b'C0')
        self.cell(1, True, QUEUE_MARK[self.case_name])
        assert self.rd(self.s['e470s_sampling']) == 1
        self.cell(2, self.remote, b'T2')
        # set_task_cpu runs before E44_QUEUE opens the sampling window here.
        self.cell(4, False, b'M2')
        self.cell(8, self.remote, b'C2')
        self.cells(False, False)
        if self.remote:
            self.watch_cpu2()
            sched = self.s['schedule']
            self.u.ctl_remove_cache(sched, sched + 4)
            self.entries = [(INIT, self.rd(INIT + VRUNTIME))]

    def check_notification(self):
        assert self.events == ['signal'] and self.left == [1] and self.marks() == self.signal_marks()
        assert self.writes == [(0, 1)] and self.obj == self.original and self.node is None

    def deliver(self, local):
        Mixed.deliver(self, local)
        assert self.scheduled == [int(self.remote)]
        self.check_notification()
        self.check_queues(self.remote)
        self.cell(9, self.remote, b'A2')
        self.cell(3, self.remote, b'H2')
        assert self.received == ([(9, 'A'), (3, 'H')] if self.remote else [])

    def verify(self):
        if self.remote:
            self.check_return()
            assert self.changes == [(INIT, AUX)]
            assert self.rd(self.src + CURR) == AUX and self.rd(self.src + NR) == 1
            assert self.rd(self.rq + NR) == 1
        else:
            self.resume(10000000)
        assert self.node is None and not self.wake_masks and not self.wakes
        assert self.selections == [4] and not self.states and not self.links
        assert self.cpu_writes == ([(0, 2)] if self.remote else [])
        assert self.rd(TI + 20) == self.return_cpu


def run(raw, symbols):
    s = checked_symbols(raw, symbols)
    for case in ('move', 'inactive', 'affinity'):
        total = 0
        for mode in (2, 3):
            for reverse in ((False, True) if case == 'move' else (False,)):
                for veto in range(3):
                    probe = Credit(case, reverse)
                    rows = exercise(raw, s, 'fixed', mode, 2, veto_probe=True,
                                    count_fixed=True, reject_entry=True, deadlines=probe,
                                    idle_veto=veto)
                    assert rows == [(veto, list(range(veto)))]
                    probe.verify()
                    total += 1
        print('PASS', case, total, QUEUE_MARK[case].decode(), 'migrate', probe.results[0],
              'callback 0, CPU', probe.return_cpu, 'no wait node, done 0->1->0, sched_exec returned')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('image', type=Path)
    parser.add_argument('system_map', type=Path)
    args = parser.parse_args()
    if not __debug__:
        parser.error('assertions required')
    run(args.image.read_bytes(), args.system_map.read_bytes())
