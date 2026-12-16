#!/usr/bin/env python3
"""Run one live stopper wait through ARM TTWU, CPU2 registration and return.

Use the pinned post-INT50 kernel. Four equal-capacity groups with CPU2
idle, LLC IDs, worker dispatch, time and interrupt delivery are fixtures.
Never supply a PID 1 CPU choice, successful wake or destination entry.
"""
import argparse
from pathlib import Path

import unicorn as uc
from unicorn.arm_const import (
    UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3, UC_ARM_REG_SP,
)

from check_idle_abort import D, END, IDLE, TASK, offset
from check_irq_pick import (
    CFS, CFS_NR, CURR, H_NR, INIT, LEFT, NODE, NR, ON_CPU, ON_RQ, QUEUED,
    SE, TASK_CFS, VRUNTIME, call, hook, queue, skip, unexpected,
)
from check_irq_schedule import ReturnPath
from check_pc_balance import exercise
from check_stopper_wait import FOREIGN, TI, WORK_TI, Stopper
from check_timer_resched import Mixed, NEED_RESCHED, RESCHED, TIMER
from check_veto_timer import checked_symbols

# Offsets and instruction sites are specific to the pinned ARM EABI image.
WAKE_LIST, ENTRY, WAKING = 1500, 20, 256
TTWU_QUEUE = 1 << 11
LEVEL, GROUPS, SD = FOREIGN + 0x200, FOREIGN + 0x400, FOREIGN + 0x600
MC_FLAGS, SHARE_PKG, AFFINE, BALANCE_WAKE = 0x22f, 0x200, 0x20, 0x10


class Wake(Stopper):
    native_mc = False

    def __init__(self, split_llc, feature, reverse):
        super().__init__('other', reverse)
        self.split_llc = split_llc
        self.expected_cpu = 0 if self.native_mc else 2
        self.feature = feature
        self.deferred = split_llc and feature
        self.split = False  # two deliveries within one modeled exception
        self.selections, self.picks, self.cache, self.enabled = [], [], [], []
        self.enqueued, self.states, self.links = [], [], []
        self.wake_masks, self.moves, self.drains = [], [], []

    def install_frames(self):
        super().install_frames()
        u, s, rd, wr = self.u, self.s, self.rd, self.wr
        queue(u, s, rd, wr, 2, TASK, [])
        call(u, s['__raw_spin_lock_init'], s['nr_lock'] + offset(2), 0)
        # Root CFS and RT per-CPU pointer arrays. No RT entity is enqueued.
        for i, field in enumerate((40, 68, 72)):
            wr(s['root_task_group'] + field, FOREIGN + 0x120 + i * 16)
        for cpu in range(4):
            rq = s['runqueues'] + offset(cpu)
            leaf = rq + 1152  # INIT_LIST_HEAD(&rq->leaf_cfs_rq_list)
            wr(leaf, leaf)
            wr(leaf + 4, leaf)
            wr(rd(s['root_task_group'] + 40) + 4 * cpu, rq + CFS)
            # Two nice-0 tasks initially on CPU0, one unit of background
            # load each on 1 and 3. ARM will dequeue the sleeping caller.
            wr(rq + 64, (2048, 1024, 0, 1024)[cpu])
            group = GROUPS + 64 * cpu
            wr(group, GROUPS + 64 * ((cpu + 1) % 4))
            wr(group + 8, 1)
            wr(group + 12, group + 32)
            wr(group + 16, 1 << cpu)
            wr(group + 36, 1024)
        wr(INIT + 444, 4)  # all four CPUs allowed by queue()'s mask
        self.dest_rq = s['runqueues'] + offset(self.expected_cpu)
        self.attach_domains()
        feat = s['sysctl_sched_features']
        assert rd(feat) & TTWU_QUEUE
        if not self.feature:
            wr(feat, rd(feat) & ~TTWU_QUEUE)  # negative control, this VM only
        for key in ('set_task_cpu', 'sched_ttwu_pending', 'enqueue_task_fair',
                    '__enqueue_entity', 'ttwu_do_wakeup'):
            hook(u, s[key], self.track, key)
        hook(u, s['select_fallback_rq'], unexpected, 'fallback')
        # After CFS selection, at the feature test and after the two LLC loads.
        for key, addr, op in (
                ('dest', s['try_to_wake_up'] + 0x170, 0xe3a01020),
                ('feat', s['try_to_wake_up'] + 0x1f0, 0xe3120b02),
                ('llc', s['cpus_share_cache'] + 0x20, 0xe050c003)):
            assert rd(addr) == op, (key, hex(rd(addr)))
            hook(u, addr, self.track, key)
        for addr in (INIT, self.rq + WAKE_LIST):
            u.hook_add(uc.UC_HOOK_MEM_WRITE, self.write, begin=addr, end=addr + 3)

    def attach_domains(self):
        """Use sd_init_MC and cpu_attach_domain to compute cache IDs."""
        s, wr, rd, u = self.s, self.wr, self.rd, self.u
        hook(u, s['rq_attach_root'], skip, 'root-domain bookkeeping')
        hook(u, s['call_rcu'], unexpected, 'unexpected domain retirement')
        assert not rd(s['sysctl_sched_wake_to_idle'])
        saved = u.context_save()
        for cpu in range(4):
            sd = SD + cpu * 256
            # Isolated per_cpu_ptr(tl->data.sd, cpu) for the current call.
            wr(LEVEL + 16, LEVEL + 64 - offset(cpu))
            wr(LEVEL + 64, sd)
            call(u, s['sd_init_MC'], LEVEL, cpu)
            assert rd(sd + 60) == MC_FLAGS
            if not self.native_mc:
                # Equal load-based search in all four CPU2 controls.
                flags = (MC_FLAGS & ~AFFINE) | BALANCE_WAKE
                wr(sd + 60, flags & ~SHARE_PKG if self.split_llc else flags)
            wr(sd + 8, GROUPS + 64 * cpu)
            wr(sd + 244, 4)
            wr(sd + 248, 15)
            u.reg_write(UC_ARM_REG_R2, cpu)
            call(u, s['cpu_attach_domain'], sd, 0)
            assert rd(s['runqueues'] + offset(cpu) + 1224) == sd
            assert rd(s['sd_llc'] + offset(cpu)) == (0 if self.split_llc else sd)
        u.context_restore(saved)
        self.ids = tuple(rd(s['sd_llc_id'] + offset(i)) for i in (0, 2))
        assert self.ids == (0, 2 if self.split_llc else 0)

    def write(self, u, kind, addr, size, value, unused):
        assert size == 4
        log = self.states if addr == INIT else self.links
        log.append((self.rd(addr), value))

    def trace_wait(self, u, addr, size, k):
        # Only the worker dispatch is modeled. Do not take the earlier
        # fixture's placement, migration or successful-wakeup shortcuts.
        a, b, c = (u.reg_read(r) for r in (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2))
        if k == 'select_task_rq_fair':
            assert (a, c) == (INIT, 0) and b == (16 if self.wakes else 4)
            self.selections.append(b)
            return
        if k == '__migrate_task':
            assert (a, b, c) == (INIT, 0, 2)
            assert self.rd(INIT) == 2 and not self.rd(INIT + ON_RQ)
            return
        if k == 'try_to_wake_up':
            assert a == INIT and u.reg_read(UC_ARM_REG_SP) & ~8191 == WORK_TI
            self.wake_masks.append(b)
            if self.rd(INIT) & b:
                self.node_state(True)
                assert b == 3 and self.rd(self.obj) == 1 and self.rd(INIT) == 2
                self.wakes += 1
            return
        super().trace_wait(u, addr, size, k)

    def track(self, u, addr, size, key):
        a, b, c, d = (u.reg_read(r) for r in
                      (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3))
        cpu = self.rd((u.reg_read(UC_ARM_REG_SP) & ~8191) + 20)
        if key == 'dest':
            self.picks.append(a)
        elif key == 'feat':
            assert c == self.rd(self.s['sysctl_sched_features'])
            self.enabled.append(bool(c & TTWU_QUEUE))
        elif key == 'llc':
            self.cache.append((a, d))
        elif key == 'set_task_cpu':
            assert a == INIT and cpu == 0 and self.rd(INIT) == WAKING
            self.moves.append((self.rd(TI + 20), b))
        elif key == 'sched_ttwu_pending':
            assert self.rx[-2:] == ['scheduler_ipi', 'irq_enter']
            self.check_registration(False)
            self.drains.append(cpu)
        elif key == '__enqueue_entity' and not self.wakes:
            return  # CPU0 source tree
        else:
            if key == '__enqueue_entity':
                assert (a, b) == (self.dest_rq + CFS, INIT + SE)
            else:
                assert (a, b) == (self.dest_rq, INIT)
            assert self.rd(self.dest_rq + 8) == cpu and self.masked()
            assert self.rd(INIT) == WAKING and not self.rd(self.dest_rq + WAKE_LIST)
            self.enqueued.append((key, cpu))

    def probe_mask(self, mask):
        # Real wake_up_state, first while sleeping, then before and after
        # the target interrupt. No second completion or extra work item.
        u = self.u
        saved = u.context_save()
        self.setup_cpu0(WORK_TI)
        u.reg_write(UC_ARM_REG_R0, INIT)
        u.reg_write(UC_ARM_REG_R1, mask)
        self.execute(self.s['wake_up_state'], END)
        assert u.reg_read(UC_ARM_REG_R0) == 0
        u.context_restore(saved)

    def pending_control(self):
        super().pending_control()  # complete another object, three observations
        assert self.wake_masks == []
        self.probe_mask(1)  # TASK_INTERRUPTIBLE cannot wake this waiter
        assert self.wake_masks == [1] and self.rd(self.obj) == 0
        assert self.rd(INIT) == 2 and self.rd(TI + 20) == 0
        assert not self.rd(INIT + ON_RQ) and not self.rd(self.rq + NR)
        assert not self.links and not self.enqueued
        self.node_state(True)

    def check_registration(self, ready):
        rd, rq = self.rd, self.rq
        assert rd(self.obj) == 1 and self.writes == [(0, 1)]
        self.node_state(True)
        assert rd(TI + 20) == 2 and rd(INIT + TASK_CFS) == rq + CFS
        assert rd(rq + CURR) == TASK and rd(INIT + ON_CPU) == 0
        assert rd(INIT) == (0 if ready else WAKING)
        assert rd(INIT + ON_RQ) == rd(INIT + QUEUED) == int(ready)
        assert rd(rq + NR) == rd(rq + H_NR) == rd(rq + CFS_NR) == int(ready)
        assert rd(rq + LEFT) == (INIT + NODE if ready else 0)
        assert rd(rq + WAKE_LIST) == (0 if ready else INIT + ENTRY)
        assert rd(INIT + ENTRY) == 0
        assert rd(IDLE) == (NEED_RESCHED if ready else 0)
        self.cells(False, False)

    def run(self, start, clock, delay):
        # First let CPU2 reach the real pre-backend veto. CPU0 will run
        # from interleave(), never populating the target via Choice.interleave.
        return ReturnPath.run(self, start, clock, delay)

    def start_worker(self):
        self.sent = []
        self.broadcast()
        saved = self.u.context_save()
        self.source = True
        self.source_call()
        self.source = False
        self.u.context_restore(saved)
        assert self.selections == [4, 16]  # SD_BALANCE_EXEC, SD_BALANCE_WAKE
        assert self.picks == [self.expected_cpu]
        assert self.enabled == [self.feature]
        assert self.cache == ([self.ids] if self.feature else [])
        self.cell(1, True, b'O0')  # migration callback found an off-rq task

    def interleave(self):
        self.start_worker()
        self.watch_cpu2()
        sched = self.s['schedule']
        self.u.ctl_remove_cache(sched, sched + 4)
        assert self.moves == [(0, 2)]
        self.cell(4, True, b'M2')  # TTWU later changed the CPU
        self.check_registration(not self.deferred)
        self.probe_mask(3)
        assert self.rd(self.pending) == 6
        self.check_registration(not self.deferred)
        assert not self.drains

    def bank(self, u, kind, addr, size, value, unused):
        if self.deferred and addr == D + 0xf00 and value & 15 == RESCHED:
            assert size == 4 and value == (4 << 16) | RESCHED and self.sent == [TIMER]
            assert self.rd(self.pending) == 6 and self.rd(IDLE) == 0
            assert self.rd(self.rq + WAKE_LIST) == INIT + ENTRY
            self.sent.append(RESCHED)
            return
        super().bank(u, kind, addr, size, value, unused)

    def trace(self, u, addr, size, key):
        if self.deferred and key == 'scheduler_ipi':
            assert self.active == RESCHED and self.rd(self.pending) == self.at_entry
            assert self.masked()
            self.check_registration(False)
            self.rx.append(key)
            self.flag = NEED_RESCHED  # return assertion only, no guest write
            return
        super().trace(u, addr, size, key)

    def deliver(self, local):
        assert not local and not self.rx and self.sent == [TIMER, RESCHED]
        self.queue = [*self.receive, 1023]
        self.observed = []
        if self.deferred:
            self.flag = 0  # expected on entry; IRQ handler must set it
        self.dispatch()
        assert self.observed == [(self.receive[0], 6), (self.receive[1], 1 << self.receive[1]),
                                 (1023, 0)]
        expected = []
        for ipi in self.receive:
            expected += [('EOI', ipi), 'handle_IPI']
            if ipi == TIMER:
                expected += ['irq_enter', 'tick_receive_broadcast', 'callback', 'irq_exit']
            else:
                expected.append('scheduler_ipi')
                if self.deferred:
                    expected += ['irq_enter', 'irq_exit']
        assert self.rx == expected
        assert not self.queue and self.rd(self.pending) == 0
        assert self.drains == ([2] if self.deferred else [])
        self.check_registration(True)
        self.probe_mask(3)
        self.check_registration(True)
        assert self.sent == [TIMER, RESCHED] and self.rd(self.pending) == 0
        assert self.wake_masks == [1, 3, 3, 3]
        assert self.states == [(0, 2), (2, WAKING), (WAKING, 0)], self.states
        assert self.links == ([(0, INIT + ENTRY), (INIT + ENTRY, 0)] if self.deferred else [])
        assert self.enqueued == [(name, 2 if self.deferred else 0) for name in
                                 ('enqueue_task_fair', '__enqueue_entity', 'ttwu_do_wakeup')]
        self.scheduled.append(self.rx.count('scheduler_ipi'))
        # Only the subsequent choice assertion reads this host-side copy.
        self.entries = [(INIT, self.rd(INIT + VRUNTIME))]
        self.after_delivery()


class Affine(Wake):
    """Untouched MC flags with the same four groups. Stop before local pick."""
    native_mc = True

    def __init__(self):
        super().__init__(False, True, False)
        self.send = self.receive = (TIMER,)
        self.flag = 0

    def interleave(self):
        self.start_worker()
        assert not self.moves
        self.cell(4, False, b'M2')
        self.probe_mask(3)
        assert self.wake_masks == [1, 3, 3]
        assert self.states == [(0, 2), (2, WAKING), (WAKING, 0)]
        assert self.enqueued == [(name, 0) for name in
                                 ('enqueue_task_fair', '__enqueue_entity', 'ttwu_do_wakeup')]
        rd, rq = self.rd, self.dest_rq
        assert rd(TI + 20) == 0 and rd(INIT) == 0 and not rd(INIT + ON_CPU)
        assert rd(INIT + ON_RQ) == rd(INIT + QUEUED) == 1
        assert rd(rq + NR) == rd(rq + H_NR) == rd(rq + CFS_NR) == 2
        assert rd(rq + LEFT) == INIT + NODE and not rd(rq + WAKE_LIST)
        assert not rd(self.rq + NR) and not self.links and not self.drains
        self.node_state(True)
        self.cells(False, False)

    def deliver(self, local):
        Mixed.deliver(self, local)
        assert self.scheduled == [0] and self.writes == [(0, 1)]


def run(raw, symbols):
    s = checked_symbols(raw, symbols)

    def check(probe, mode, veto):
        rows = exercise(raw, s, 'fixed', mode, 2, veto_probe=True,
                        count_fixed=True, reject_entry=True, deadlines=probe,
                        idle_veto=veto)
        assert rows == [(veto, list(range(veto)))]

    for mode in (2, 3):
        for veto in range(3):
            check(Affine(), mode, veto)
    print('PASS 6 MC defaults, exec CPU2, wake CPU0, local registration only')
    for split, feature in ((False, True), (True, True), (True, False), (False, False)):
        total = 0
        for mode in (2, 3):
            for reverse in (False, True):
                for veto in range(3):
                    probe = Wake(split, feature, reverse)
                    check(probe, mode, veto)
                    probe.check_return()
                    total += 1
        print('PASS', total, 'LLC', probe.ids, 'TTWU_QUEUE', probe.enabled[0],
              'selected CPU', probe.picks[0], 'drains', probe.drains,
              'one enqueue, TASK_RUNNING, S8_WAIT_OUT, S6_STOP_RET=0')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('image', type=Path)
    parser.add_argument('system_map', type=Path)
    args = parser.parse_args()
    if not __debug__:
        parser.error('assertions required')
    run(args.image.read_bytes(), args.system_map.read_bytes())
