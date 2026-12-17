#!/usr/bin/env python3
"""E470S: from sched_exec through one real stop_one_cpu completion.

Pinned post-INT50 ARM code, synthetic CPU0 and CPU2. Worker dispatch, task
placement, wake eligibility, hardware, clocks and IRQ delivery are models.
Keep the caller, its wait node and completion in one VM and one live stack.
"""
import argparse
from pathlib import Path
import re
import zlib

import unicorn as uc
from unicorn.arm_const import (
    UC_ARM_REG_CPSR, UC_ARM_REG_CP_REG, UC_ARM_REG_PC, UC_ARM_REG_LR,
    UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_SP,
)

from check_idle_abort import D, END, offset
from check_irq_pick import (
    AUX, CURR, HIGH, INIT, LOW, ON_CPU, ON_RQ, PICK, RING, RUN, THREAD, TOP,
    Choice, call, hook, queue, skip, unexpected,
)
from check_pc_balance import MM, exercise
from check_timer_resched import NEED_RESCHED
from check_veto_timer import checked_symbols

TI = THREAD[INIT]
WORKER, WORK_TI, FOREIGN = D + 0x30000, D + 0x32000, D + 0x34000
MAX_TIMEOUT = 0x7fffffff
WAIT = 7


class Stopper(Choice):
    return_cpu = 2
    worker_limit = 30000

    def __init__(self, trial, reverse):
        super().__init__({}, [(INIT, LOW)], 'open', reverse)
        self.trial = trial
        self.early = trial == 'credit'
        self.source = False
        self.obj = self.node = None
        self.writes, self.events = [], []
        self.wakes = 0
        self.pending_checks = 0
        self.left = []

    def install_frames(self):
        # The caller will create its own frame in run(), before idle starts.
        u, s, wr = self.u, self.s, self.wr
        u.mem_map(WORKER, 0x6000)
        wr(s['seen'], 1 | (1 << 7))  # synthetic BEGIN and INIT_TRY
        for k in ('slot_live', 'e470s_sampling', 'slot_crc', 'slot_at'):
            wr(s[k], 0)
        u.mem_write(RING + 8, bytes(4096))
        for k in ('select_task_rq_fair', 'wake_up_process', '__migrate_task',
                  'try_to_wake_up', 'cpu_stop_queue_work', 'wait_for_completion',
                  'complete', 'schedule_timeout', 'cpu_stop_signal_done',
                  'e470s_exec_step', 'list_del', 'stop_one_cpu'):
            hook(u, s[k], self.trace_wait, k)
        hook(u, s['update_rq_clock'], skip, 'clock')
        hook(u, s['spin_bug'], unexpected, 'spin_bug')
        # BL stop_one_cpu in sched_exec, then the first instruction after it.
        site = s['sched_exec'] + 0x110
        assert self.rd(site) == (0xeb000000 | (((s['stop_one_cpu'] - site - 8) // 4) & 0xffffff))
        hook(u, site + 4, self.trace_wait, 'stop_return')
        # Observe the residual exclusive-wake quota before complete() logs !left.
        site = s['complete'] + 0x70
        assert self.rd(site) == (0xeb000000 | (((s['__wake_up_common'] - site - 8) // 4) & 0xffffff))
        hook(u, site + 4, self.trace_wait, 'wake_return')
        u.hook_add(uc.UC_HOOK_MEM_WRITE, self.count_write, begin=TI, end=TI + 8191)

    def count_write(self, u, kind, addr, size, value, unused):
        if addr != self.obj:
            return
        # Watch the live object only, starting after cpu_stop_init_done.
        before = self.rd(addr)
        pc = u.reg_read(UC_ARM_REG_PC)
        assert size == 4 and self.masked()
        if value == 0:
            self.node_state(False)
        assert pc == (self.s['complete'] + 0x40 if value else self.s['wait_for_common'] + 0xe8)
        assert (before, value) == ((0, 1) if not self.writes else (1, 0))
        assert len(self.writes) < 2
        self.writes.append((before, value))

    def node_state(self, queued):
        head, rd = self.obj + 20, self.rd
        link = rd(head)
        assert link == rd(head + 4)
        if not queued:
            assert link == head
            return
        assert TI < link < self.obj and rd(link) == rd(link + 4) == head
        assert rd(link - 12) == 1 and rd(link - 8) == INIT
        assert rd(link - 4) == self.s['default_wake_function']
        if self.node is None:
            self.node = link
        assert link == self.node

    def pending_control(self):
        # Observe a blocked task without scheduling it or inventing a
        # timeout. The real work stays on the stopper list until afterwards.
        u, rd, s = self.u, self.rd, self.s
        if self.trial == 'other':
            call(u, s['cpu_stop_init_done'], FOREIGN, 1)
            call(u, s['complete'], FOREIGN + 12, 0)
            assert rd(FOREIGN + 12) == 1
        for _ in range(3):
            self.setup_cpu0(WORK_TI)
            u.reg_write(UC_ARM_REG_R0, self.obj)
            self.execute(s['completion_done'], END)
            assert u.reg_read(UC_ARM_REG_R0) == 0 and rd(self.obj) == 0
            assert rd(INIT) == 2 and rd(INIT + ON_CPU) == rd(INIT + ON_RQ) == 0
            assert rd(self.obj - 12) == 1 and not rd(s['e470s_exec_signal'])
            assert not self.writes and not self.wakes and self.events == ['wait', 'block']
            assert self.marks()[-1] == ('S8_WAIT_IN', 0)
            self.node_state(True)
            self.pending_checks += 1

    def trace_wait(self, u, addr, size, k):
        rd, wr, s = self.rd, self.wr, self.s
        a, b, c = (u.reg_read(r) for r in (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2))
        state = u.reg_read(UC_ARM_REG_SP) & ~8191
        value = None
        if k == 'select_task_rq_fair':
            assert (a, b, c) == (INIT, 4, 0)
            value = 2
        elif k == 'wake_up_process':
            assert a == WORKER and state == TI and self.masked()
            # Model a stopper requesting immediate preemption, or waiting
            # until PID 1 blocks. The kernel must clear the flag itself.
            if self.early:
                assert not rd(TI)
                wr(TI, NEED_RESCHED)
            value = 1
        elif k == '__migrate_task':
            assert (a, b, c) == (INIT, 0, 2) and state == WORK_TI
            assert rd(INIT + ON_RQ) == int(self.early)
            if self.early:
                wr(TI + 20, 2)
            wr(s['e470s_sampling'], 1)  # model admission, not proof of migration
            value = 1
        elif k == 'try_to_wake_up':
            assert state == WORK_TI and not self.early and (a, b) == (INIT, 3)
            self.node_state(True)
            assert rd(self.obj) == 1 and rd(INIT) == 2 and not rd(INIT + ON_RQ)
            wr(INIT, 0)  # synthetic successful wake onto CPU2
            wr(TI + 20, 2)
            self.wakes += 1
            value = 1
        elif k == 'stop_one_cpu':
            assert state == TI and a == 0 and b == s['migration_cpu_stop']
            assert rd(c) == INIT and rd(c + 4) == 2 and rd(c + 8) & 255 == 1
        elif k == 'cpu_stop_queue_work':
            assert state == TI and a == 0 and self.obj is None
            self.obj = rd(b + 16) + 12
            assert TI < self.obj < TI + TOP and rd(self.obj) == 0
            assert rd(self.obj - 12) == 1
            self.node_state(False)
        elif k == 'wait_for_completion':
            assert state == TI and a == self.obj and rd(a) == int(self.early)
            self.node_state(False)
            self.events.append('wait')
        elif k == 'schedule_timeout':
            assert state == TI and not self.early and a == MAX_TIMEOUT
            assert rd(INIT) == 2 and not rd(self.obj)
            self.node_state(True)
            self.events.append('block')
        elif k == 'list_del' and a == self.node:
            assert state == TI and rd(self.obj) == 1 and self.masked()
            self.node_state(True)
            self.events.append('remove')
        elif k == 'cpu_stop_signal_done':
            assert a + 12 == self.obj and b == 1 and state == WORK_TI
        elif k == 'complete':
            if a == FOREIGN + 12:
                assert self.trial == 'other'
                return
            assert a == self.obj == rd(s['e470s_exec_signal']) and rd(a) == 0
            assert rd(a - 12) == 0 and state == WORK_TI
            self.node_state(not self.early)
            self.events.append('signal')
        elif k == 'wake_return':
            # A foreign complete() must leave the original done at zero.
            if rd(self.obj) == 0:
                assert self.trial == 'other' and a == 1 and rd(FOREIGN + 12) == 1
            else:
                assert self.writes == [(0, 1)] and a == int(self.early)
                self.left.append(a)
        elif k == 'e470s_exec_step':
            key = bytes(u.mem_read(a, 40)).split(b'\0')[0].decode()
            if key in ('S8_CREDIT', 'S8_WAKE'):
                assert rd(self.obj) == 1 and self.left == [int(self.early)]
                assert b == int(not self.left[0])
                self.node_state(not self.early)
            if key == 'S8_WAIT_OUT':
                assert state == TI and b == rd(TI + 20) == self.return_cpu
                assert rd(self.obj) == 0
                assert not rd(s['e470s_exec_signal']) and self.writes == [(0, 1), (1, 0)]
                self.node_state(False)
                self.events.append('out')
                self.obj = None  # never inspect the dead frame after return
        elif k == 'stop_return':
            assert state == TI and a == 0 and self.events[-1] == 'out'
            self.events.append('return')
        if value is not None:
            u.reg_write(UC_ARM_REG_R0, value)
            u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))

    def boundary(self, u, addr, size, key):
        if self.source and key in ('__schedule', 'schedule', 'preempt_schedule'):
            return
        super().boundary(u, addr, size, key)

    def observe(self, u, addr, size, key):
        if self.source:
            return
        if key == 'e470s_slot_stamp' and u.reg_read(UC_ARM_REG_R0) == WAIT:
            assert self.events[-1] == 'return'
            assert (u.reg_read(UC_ARM_REG_R1), u.reg_read(UC_ARM_REG_R2)) == (ord('W'), 2)
            return
        super().observe(u, addr, size, key)

    def cell(self, index, present, pair):
        base = RING + 8 + self.rd(self.s['slot_at'])
        crc = self.rd(self.s['slot_crc'])
        token = zlib.crc32(bytes([index]) + pair, crc) & 0xffffff
        raw = bytes(self.u.mem_read(base + index * 8, 8))
        assert raw == (pair + b'%06x' % token if present else b'........'), raw

    def cells(self, picked, ran):
        self.cell(PICK, picked, b'S2')
        self.cell(RUN, ran, b'R2')

    def marks(self):
        n = self.rd(RING + 4)
        assert n < 4096
        buf = bytes(self.u.mem_read(RING + 8, n))
        return [(k.decode(), int(v)) for k, v in re.findall(rb' (S[68]_\w+) rc=(-?\d+)\n', buf)]

    def setup_cpu0(self, stack):
        u = self.u
        u.reg_write(UC_ARM_REG_CPSR, 0x53)
        u.reg_write(UC_ARM_REG_CP_REG, (15, 0, 0, 13, 0, 0, 4, offset(0)))
        u.reg_write(UC_ARM_REG_SP, stack + TOP)
        u.reg_write(UC_ARM_REG_LR, END)
        u.reg_write(UC_ARM_REG_R0, 0)

    def before_worker(self):
        if self.trial in ('other', 'no-signal'):
            self.pending_control()

    def exec_entry(self):
        return self.s['sched_exec']

    def source_call(self):
        u, rd, wr, s = self.u, self.rd, self.wr, self.s
        wr(rd(s['cpu_active_mask']), 15)
        # Root group has a per-CPU se array with no parent entities.
        wr(s['root_task_group'] + 36, FOREIGN + 0x100)
        wr(INIT + 536, MM)
        wr(s['runqueues'] + offset(0) + CURR, INIT)
        rq = queue(u, s, rd, wr, 0, INIT, [(INIT, HIGH), (AUX, LOW)])
        # CPU0 starts with two runnable entities, then PID 1 may block.
        call(u, s['__raw_spin_lock_init'], s['nr_lock'] + offset(0), 0)
        assert s['nr'] == s['nr_lock'] + 16
        wr(s['nr'] + offset(0), 2)
        stopper = s['cpu_stopper'] + offset(0)
        call(u, s['__raw_spin_lock_init'], stopper, 0)
        call(u, s['__raw_spin_lock_init'], INIT + 1096, 0)
        wr(stopper + 16, 1)
        wr(stopper + 20, stopper + 20)
        wr(stopper + 24, stopper + 20)
        wr(s['cpu_stopper_task'] + offset(0), WORKER)
        wr(WORKER + 4, WORK_TI)
        wr(WORK_TI + 12, WORKER)
        self.setup_cpu0(TI)
        self.execute(self.exec_entry(), s['__switch_to'] + 8)
        assert rd(rq + CURR) == AUX and rd(TI + 60) == u.reg_read(UC_ARM_REG_SP)
        assert u.reg_read(UC_ARM_REG_R0) == INIT
        assert rd(TI + 4) == (0x40000002 if self.early else 2)
        assert rd(TI + 64) == u.reg_read(UC_ARM_REG_LR) and rd(TI) == 0
        assert self.events == ([] if self.early else ['wait', 'block']), self.events
        assert rd(self.obj) == 0 and rd(s['slot_live']) == 1
        self.node_state(not self.early)
        # Model CPU0's incoming auxiliary thread at the switch tail.
        # ARM finish_task_switch clears on_cpu and releases the source rq.
        self.setup_cpu0(THREAD[AUX])
        wr(THREAD[AUX] + 4, 2)
        u.reg_write(UC_ARM_REG_CPSR, 0xd3)
        u.reg_write(UC_ARM_REG_R0, rq)
        u.reg_write(UC_ARM_REG_R1, INIT)
        self.execute(s['finish_task_switch'], END)
        assert rd(INIT + ON_CPU) == 0 and rd(rq + 8) == 0xffffffff
        assert rd(rq) & 0xffff == rd(rq) >> 16
        self.before_worker()
        assert rd(stopper + 20) != stopper + 20
        self.setup_cpu0(WORK_TI)
        self.run_worker(stopper)

    def run_worker(self, stopper):
        rd, s = self.rd, self.s
        self.execute(s['cpu_stopper_thread'], END, count=self.worker_limit)
        assert rd(stopper + 20) == rd(stopper + 24) == stopper + 20
        assert rd(s['e470s_exec_signal']) == self.obj and rd(self.obj) == 1
        assert self.writes == [(0, 1)] and self.wakes == int(not self.early)
        if self.trial == 'other':
            assert rd(FOREIGN + 12) == 1
        self.node_state(not self.early)

    def watch_cpu2(self):
        assert self.rd(TI + 20) == 2
        self.frames[INIT] = bytes(self.u.mem_read(TI, 8192))
        self.watch_return()

    def run(self, start, clock, delay):
        old = self.u.context_save()
        self.source = True
        self.source_call()
        self.watch_cpu2()
        self.source = False
        self.u.context_restore(old)
        # A queued caller has already executed schedule() on CPU0. Retranslate
        # its first block so Unicorn honors CPU2's stop at that same address.
        sched = self.s['schedule']
        self.u.ctl_remove_cache(sched, sched + 4)
        return super().run(start, clock, delay)

    def check_return(self):
        self.check_choice(INIT)
        self.cell(WAIT, True, b'W2')
        self.check_caller()

    def signal_marks(self):
        expected = [('S6_SCHED_IN', 0), ('S6_STOP_IN', 2)]
        if not self.early:
            expected.append(('S8_WAIT_IN', 0))
        expected += [('S6_WORK_OUT', self.return_cpu if self.early else 0),
                     ('S8_CB_RET', 0), ('S8_SIG_IN', 0), ('S8_COMPLETE', 0),
                     ('S8_CREDIT', 0) if self.early else ('S8_WAKE', 1),
                     ('S8_SIG_OUT', 0)]
        return expected

    def check_caller(self):
        assert self.pending_checks == (3 if self.trial in ('other', 'no-signal') else 0)
        assert self.obj is None and self.writes == [(0, 1), (1, 0)]
        assert (self.node is None) == self.early
        assert self.wakes == int(not self.early)
        assert self.events == (['signal', 'wait'] if self.early else
                               ['wait', 'block', 'signal', 'remove']) + ['out', 'return']
        expected = self.signal_marks() + [('S8_SWITCH', self.return_cpu)]
        if self.early:
            expected.append(('S8_WAIT_IN', self.return_cpu))
        expected += [('S8_WAIT_OUT', self.return_cpu), ('S6_STOP_RET', 0)]
        assert self.marks() == expected, self.marks()
        assert not self.rd(self.s['exec_lost']) and not self.rd(self.s['slot_live'])


def run(raw, symbols):
    s = checked_symbols(raw, symbols)
    for trial in ('credit', 'queued', 'other', 'no-signal'):
        total = checks = 0
        for mode in (2, 3):
            for reverse in (False, True):
                for veto in range(3):
                    probe = Stopper(trial, reverse)
                    rows = exercise(raw, s, 'fixed', mode, 2, veto_probe=True,
                                    count_fixed=True, reject_entry=True, deadlines=probe,
                                    idle_veto=veto)
                    assert rows == [(veto, list(range(veto)))]
                    probe.check_return()
                    checks += probe.pending_checks
                    total += 1
        print('PASS', trial, total, 'pending observations', checks,
              'left', probe.left[0], 'done 0->1->0, S8_WAIT_OUT=2, S6_STOP_RET=0')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('image', type=Path)
    parser.add_argument('system_map', type=Path)
    args = parser.parse_args()
    if not __debug__:
        parser.error('assertions required')
    run(args.image.read_bytes(), args.system_map.read_bytes())
