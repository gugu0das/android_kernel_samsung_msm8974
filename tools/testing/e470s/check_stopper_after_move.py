#!/usr/bin/env python3
"""Execute the linked ARM stopper with PID 1 blocking on the destination CPU.

Serialize two CPUs in the MC/IRQ fixture. Preserve the original caller frame,
completion and both runqueues. Vary when the worker can finish logging.
"""
import argparse
from pathlib import Path
import struct

import unicorn as uc
from unicorn.arm_const import (
    UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_SP,
)

from check_idle_abort import END, IDLE, TASK, offset
from check_irq_pick import (
    AUX, CFS, CFS_NR, CURR, H_NR, INIT, LEFT, NODE, NR, ON_CPU, ON_RQ, QUEUED,
    RING, SAVED, TASK_CFS, TOP, VRUNTIME,
)
from check_pc_balance import exercise
from check_stopper_migrate import Credit
from check_stopper_wait import Stopper, TI, WAIT, WORK_TI, WORKER
from check_stopper_wake import Wake, WAKE_LIST, WAKING
from check_timer_resched import Mixed, NEED_RESCHED, RESCHED
from check_veto_timer import checked_symbols


def unexpected_write(u, kind, addr, size, value, index):
    raise AssertionError(('reused diagnostic cell', index))


class AfterMove(Credit):
    def __init__(self, reverse, pause):
        super().__init__('move', reverse)
        self.phase = 'move'
        self.pause = pause
        self.paused = False
        self.switches, self.queue_ops, self.wake_ops = [], [], []

    def unlocked(self, addr):
        word = self.rd(addr)
        assert (word & 0xffff) == word >> 16 and self.rd(addr + 8) == 0xffffffff

    def run_worker(self, stopper):
        # Pause at the actual call, after migration but before decrementing nr_todo.
        s, rd = self.s, self.rd
        self.execute(s['cpu_stopper_thread'], s['cpu_stop_signal_done'], count=self.worker_limit)
        assert self.u.reg_read(UC_ARM_REG_SP) & ~8191 == WORK_TI
        assert self.u.reg_read(UC_ARM_REG_R0) + 12 == self.obj
        assert rd(stopper + 20) == rd(stopper + 24) == stopper + 20
        self.worker = self.u.context_save()

    def check_notification(self):
        assert self.obj == self.original and not self.events and not self.writes
        assert not self.rd(self.obj) and self.rd(self.obj - 12) == 1
        assert not self.rd(self.s['e470s_exec_signal'])
        self.node_state(False)
        self.unlocked(self.obj + 4)
        assert self.marks() == [('S6_SCHED_IN', 0), ('S6_STOP_IN', 2),
                                ('S6_WORK_OUT', 2), ('S8_CB_RET', 0)]

    def count_write(self, u, kind, addr, size, value, unused):
        if self.phase == 'move':
            return super().count_write(u, kind, addr, size, value, unused)
        if addr == self.obj:
            owner = WORKER if value else INIT
            assert self.rd(addr + 16) == owner and self.rd(addr + 12) == (0 if value else 2)
        if self.obj is not None and self.obj + 20 <= addr < self.obj + 28:
            assert self.masked() and self.rd(self.obj + 12) == 2
            assert self.rd(self.obj + 16) == INIT and size == 4
            self.queue_ops.append((addr - self.obj, value))
        if addr == TI + 20:
            assert self.phase == 'notify'
            self.cpu_writes.append((self.rd(addr), value))
        Stopper.count_write(self, u, kind, addr, size, value, unused)

    def trace_wait(self, u, addr, size, key):
        if self.phase == 'move':
            return super().trace_wait(u, addr, size, key)
        if key == 'schedule_timeout':
            self.unlocked(self.obj + 4)
            assert not self.masked() and self.rd(TI + 20) == 2
        if key == 'e470s_exec_step':
            label = bytes(u.mem_read(u.reg_read(UC_ARM_REG_R0), 32)).split(b'\0')[0].decode()
            if label == 'S8_WAIT_OUT':
                self.unlocked(self.obj + 4)
            if label in ('S8_WAKE', 'S8_SIG_OUT'):
                assert u.reg_read(UC_ARM_REG_SP) & ~8191 == WORK_TI
                # The caller may have already returned and retired the object.
                assert self.left == [0] and u.reg_read(UC_ARM_REG_R1) == int(label == 'S8_WAKE')
                if self.obj is not None:
                    self.unlocked(self.obj + 4)
                if not self.paused and label == self.pause:
                    self.paused = True
                    u.emu_stop()
                return
        Wake.trace_wait(self, u, addr, size, key)

    def boundary(self, u, addr, size, key):
        if self.phase == 'block':
            if key == 'tick_nohz_idle_enter':
                u.emu_stop()  # also stop on a previously translated idle block
                return
            assert key in ('schedule', '__schedule', 'preempt_schedule')
            return
        super().boundary(u, addr, size, key)

    def changed(self, u, kind, addr, size, value, unused):
        self.switches.append((self.rd(addr), value))
        if self.phase == 'block':
            assert self.masked() and value == TASK and self.rd(addr) == INIT
            return
        super().changed(u, kind, addr, size, value, unused)

    def observe(self, u, addr, size, key):
        if self.phase == 'block':
            if key == '__switch_to':
                assert u.reg_read(UC_ARM_REG_R0) == INIT and u.reg_read(UC_ARM_REG_R2) == IDLE
            if key == 'restored':
                assert u.reg_read(UC_ARM_REG_SP) & ~8191 == IDLE
                assert tuple(u.reg_read(r) for r in SAVED) == self.idle_frame
            return
        if self.phase == 'resume' and key == '__switch_to':
            assert u.reg_read(UC_ARM_REG_R0) == TASK and u.reg_read(UC_ARM_REG_R1) == IDLE
            assert u.reg_read(UC_ARM_REG_R2) == TI and self.masked()
            assert self.rd(self.rq + CURR) == INIT and self.rd(INIT + ON_CPU) == 1
            self.cells(True, True)  # both stamps belong to the first switch
            self.steps.append(key)
            return
        super().observe(u, addr, size, key)

    def track(self, u, addr, size, key):
        if self.phase == 'block':
            assert key in ('dequeue_task', 'dequeue_task_fair')
            assert u.reg_read(UC_ARM_REG_R0) == self.rq and u.reg_read(UC_ARM_REG_R1) == INIT
            self.wake_ops.append(key)
            return
        if self.phase == 'notify':
            if key == 'dest':
                # Consume the observed select_task_rq result only in the observer.
                cpu = u.reg_read(UC_ARM_REG_R0)
                self.dest_rq = self.s['runqueues'] + offset(cpu)
            if key in ('enqueue_task', 'check_preempt_curr'):
                assert u.reg_read(UC_ARM_REG_R0) == self.dest_rq and u.reg_read(UC_ARM_REG_R1) == INIT
                self.wake_ops.append(key)
                return
            return Wake.track(self, u, addr, size, key)
        super().track(u, addr, size, key)

    def begin_wait(self):
        u, s, rd = self.u, self.s, self.rd
        self.picking = True
        assert u.reg_read(UC_ARM_REG_PC) == s['schedule']
        self.execute(s['schedule'], s['wait_for_completion'])
        assert self.steps == ['schedule', '__schedule', 'pick_next_task_fair', 'set_next_entity',
                              'picked', 'clear', 'curr', 'S2', '__switch_to', 'restored',
                              'finish_task_switch', 'e470s_exec_switched', 'R2']
        assert rd(self.rq + CURR) == self.selected == INIT and rd(TI + 20) == 2
        self.cells(True, True)
        assert self.marks()[-2:] == [('S8_SWITCH', 2), ('S8_WAIT_IN', 2)]
        assert not self.queue_ops and not self.writes and not rd(self.obj)
        self.node_state(False)
        self.idle_frame = struct.unpack('<10I', u.mem_read(IDLE + 28, 40))
        # The source used the preemption path, but the destination now
        # enters the queued wait path. No completion has run yet.
        self.early, self.picking, self.phase = False, False, 'block'

    def block(self):
        self.begin_wait()
        self.execute(self.s['wait_for_completion'], self.s['tick_nohz_idle_enter'])
        assert self.events == ['wait', 'block'] and not self.writes and not self.rd(self.obj)
        assert self.rd(self.obj - 12) == 1
        self.unlocked(self.obj + 4)
        self.unlocked(INIT + 1096)
        self.record_idle()

    def record_idle(self):
        u, s, rd = self.u, self.s, self.rd
        self.node_state(True)
        assert rd(INIT) == 2 and rd(TI + 20) == 2 and not rd(INIT + ON_CPU)
        assert not rd(INIT + ON_RQ) and not rd(INIT + QUEUED)
        assert self.switches == [(TASK, INIT), (INIT, TASK)]
        assert rd(self.rq + CURR) == TASK and rd(TASK + ON_CPU) == 1
        assert rd(self.src + CURR) == AUX and rd(self.src + NR) == 1
        assert not any(rd(self.rq + field) for field in (NR, CFS_NR, H_NR, LEFT, WAKE_LIST))
        assert sorted(self.queue_ops) == [(20, self.node), (24, self.node)]
        self.unlocked(self.rq)
        self.unlocked(self.src)
        assert self.wake_ops == ['dequeue_task', 'dequeue_task_fair']
        assert self.states == [(0, 2)] and self.obj == self.original
        assert not self.masked() and rd(IDLE + 4) == 1 and not rd(IDLE)
        # IRQ and switch cells are single-assignment; the second dispatch
        # must not overwrite the evidence of the first.
        base = RING + 8 + rd(s['slot_at'])
        for index in (3, 5, 6, 9):
            addr = base + index * 8
            u.hook_add(uc.UC_HOOK_MEM_WRITE, unexpected_write, index, begin=addr, end=addr + 7)
        self.frames[INIT] = bytes(u.mem_read(TI, 8192))
        self.idle = u.context_save()

    def start_notify(self):
        self.phase, self.source = 'notify', True
        u, s = self.u, self.s
        u.context_restore(self.worker)
        assert u.reg_read(UC_ARM_REG_PC) == s['cpu_stop_signal_done']
        self.sent = []
        self.send = (RESCHED,)

    def notify(self):
        self.start_notify()
        self.finish_notify()
        self.check_enqueued()

    def finish_notify(self):
        u, s = self.u, self.s
        u.emu_start(u.reg_read(UC_ARM_REG_PC), END, count=self.worker_limit)
        assert u.reg_read(UC_ARM_REG_PC) == (s['e470s_exec_step'] if self.pause else END)
        self.worker = u.context_save()
        rd = self.rd
        assert self.paused == bool(self.pause)
        assert self.wakes == 1 and self.wake_masks == [3] and self.left == [0]
        assert self.events == ['wait', 'block', 'signal'] and self.writes == [(0, 1)]
        assert self.obj == self.original and rd(self.obj) == 1
        self.node_state(True)
        for lock in (self.obj + 4, self.rq, self.src, INIT + 1096):
            self.unlocked(lock)

    def check_enqueued(self):
        rd = self.rd
        assert self.selections == [4, 16] and self.picks == [2]
        assert self.states == [(0, 2), (2, WAKING), (WAKING, 0)]
        assert self.enqueued == [(k, 0) for k in ('enqueue_task_fair', '__enqueue_entity', 'ttwu_do_wakeup')]
        assert self.wake_ops == ['dequeue_task', 'dequeue_task_fair', 'enqueue_task', 'check_preempt_curr']
        assert self.cpu_writes == [(0, 2)] and not self.moves and not self.links
        assert self.dest_rq == self.rq and rd(TI + 20) == 2 and rd(INIT + TASK_CFS) == self.rq + CFS
        assert not rd(INIT) and not rd(INIT + ON_CPU) and rd(INIT + ON_RQ) == rd(INIT + QUEUED) == 1
        assert rd(self.rq + CURR) == TASK and rd(self.rq + LEFT) == INIT + NODE
        assert rd(self.rq + NR) == rd(self.rq + CFS_NR) == rd(self.rq + H_NR) == 1
        assert rd(self.src + NR) == 1 and not rd(self.rq + WAKE_LIST)
        assert self.sent == [RESCHED] and rd(IDLE) == NEED_RESCHED

    def wake_irq(self):
        Mixed.deliver(self, False)
        assert self.scheduled == [1, 1] and not self.rd(self.pending)
        assert self.received == [(9, 'A'), (3, 'H')] * 2
        self.cell(9, True, b'A2')
        self.cell(3, True, b'H2')

    def resume_caller(self, end=END):
        u, rd, s = self.u, self.rd, self.s
        self.source, self.phase = False, 'irq'
        u.context_restore(self.idle)
        self.rx, self.receive = [], (RESCHED,)
        tick = s['tick_nohz_idle_enter']
        assert u.reg_read(UC_ARM_REG_PC) == tick
        u.ctl_remove_cache(tick, tick + 4)
        self.wake_irq()
        assert rd(self.obj) == 1 and rd(self.rq + CURR) == TASK
        self.node_state(True)
        # Resume at the idle-loop head. The pending flag must bring CPU2
        # back to the scheduler without entering a second sleep.
        self.entries = [(INIT, rd(INIT + VRUNTIME))]
        self.steps.clear()
        self.selected = None
        self.phase, self.picking = 'resume', True
        self.execute(tick, end)
        assert self.steps == ['schedule', '__schedule', 'pick_next_task_fair', 'set_next_entity',
                              'picked', 'clear', 'curr', '__switch_to', 'restored', 'finish_task_switch']
        assert self.switches == [(TASK, INIT), (INIT, TASK), (TASK, INIT)]
        assert rd(self.rq + CURR) == self.selected == INIT and rd(INIT + ON_CPU) == 1
        self.check_returned()

    def check_returned(self):
        u, rd, s = self.u, self.rd, self.s
        assert not rd(IDLE) and not rd(TASK + ON_CPU) and not rd(self.rq + LEFT)
        assert u.reg_read(UC_ARM_REG_SP) == TI + TOP and not rd(TI + 4) and not self.masked()
        assert self.obj is None and self.writes == [(0, 1), (1, 0)]
        assert self.events == ['wait', 'block', 'signal', 'remove', 'out', 'return']
        assert sorted(self.queue_ops[2:]) == [(20, self.original + 20), (24, self.original + 20)]
        self.cells(True, True)
        self.cell(WAIT, True, b'W2')
        self.unlocked(self.rq)
        assert not rd(s['e470s_exec_signal']) and not rd(s['slot_live'])
        assert self.cpu_writes == [(0, 2)] and self.changes == [(INIT, AUX)]
        assert rd(self.src + NR) == rd(self.rq + NR) == 1
        assert rd(self.src + CURR) == AUX and rd(TI + 20) == 2
        assert not rd(INIT) and rd(INIT + ON_RQ) == rd(INIT + QUEUED) == 1
        tail = [('S8_WAKE', 1), ('S8_SIG_OUT', 0)]
        split = {None: 2, 'S8_WAKE': 0, 'S8_SIG_OUT': 1}[self.pause]
        before = [('S6_SCHED_IN', 0), ('S6_STOP_IN', 2), ('S6_WORK_OUT', 2),
                  ('S8_CB_RET', 0), ('S8_SWITCH', 2), ('S8_WAIT_IN', 2),
                  ('S8_SIG_IN', 0), ('S8_COMPLETE', 0)]
        returned = before + tail[:split] + [('S8_WAIT_OUT', 2), ('S6_STOP_RET', 0)]
        assert self.marks() == returned, self.marks()
        if self.pause:
            self.source = True
            self.phase = 'late'
            u.context_restore(self.worker)
            self.execute(s['e470s_exec_step'], END)
        assert self.marks() == returned + tail[split:] and not rd(s['exec_lost'])
        assert self.wakes == 1 and self.writes == [(0, 1), (1, 0)]

    def verify(self):
        self.block()
        self.notify()
        self.resume_caller()


def run(raw, symbols):
    s = checked_symbols(raw, symbols)
    for pause in (None, 'S8_WAKE', 'S8_SIG_OUT'):
        total = 0
        for mode in (2, 3):
            for reverse in (False, True):
                for veto in range(3):
                    probe = AfterMove(reverse, pause)
                    rows = exercise(raw, s, 'fixed', mode, 2, veto_probe=True, count_fixed=True,
                                    reject_entry=True, deadlines=probe, idle_veto=veto)
                    assert rows == [(veto, list(range(veto)))]
                    probe.verify()
                    total += 1
        print('PASS', total, 'deferred from', pause, 'CPU2 blocked, one wake to CPU2,',
              'node removed, done 0->1->0, sched_exec returned')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('image', type=Path)
    parser.add_argument('system_map', type=Path)
    args = parser.parse_args()
    if not __debug__:
        parser.error('assertions required')
    run(args.image.read_bytes(), args.system_map.read_bytes())
