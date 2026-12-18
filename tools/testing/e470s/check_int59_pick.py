#!/usr/bin/env python3
"""INT59/61: real CPU0 -> CPU2 migration, S:7 withdrawal and CFS switch.

Synthesize the CPU0 caller, initial runnable entities and saved kernel
frames, clocks, lock device, IRQ delivery and sampling close. Never supply
a CPU2 pick or switch result. No actual device or userspace execution.
"""
import argparse
from hashlib import sha256
from pathlib import Path

from unicorn.arm_const import UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2
from check_handoff_lock import layout
from check_idle_abort import D, IDLE, SENDER, TASK, offset
from check_int56_phase import RECOVERY, parse
from check_int59_exit import Withdraw
from check_int59_late import Race, READER59, READER61
from check_irq_pick import (AUX, CFS, CFS_NR, CURR, HIGH, H_NR, INIT, LEFT,
                            LOW, NODE, NR, ON_CPU, ON_RQ, PEER, PICK, PIDS,
                            QUEUED, RUN, TASK_CFS, THREAD,
                            Selection, call, hook, queue, saved_frame, skip,
                            unexpected)
from check_pc_balance import exercise
from check_rpm_route import pinned
from check_stopper_wake import WAKE_LIST
from check_timer_resched import NEED_RESCHED

ARRAY = D + 0x2c000
QUEUE = 1  # E44_QUEUE


class Migrate(Race):
    def issue(self, sender):
        # Replace the synthetic queue record and standalone resched_task
        # with the real migration helper, including both runqueue locks.
        assert not self.rd(IDLE) and not self.sgir
        sender('e470s_slot_stamp', 0, ord('C'), 0)
        assert sender('__migrate_task', INIT, 0, 2, 1) == 1
        assert self.rd(IDLE) == NEED_RESCHED and self.sgir == [0x40002]
        sender('e470s_s7_report')


class Pick(Selection, Withdraw):
    def __init__(self, scenario, race, frames, entries):
        super().__init__(scenario, race)
        self.configure_choice(frames, entries, 'closed' if scenario == 'close-clean' else 'open')
        self.transfer = []
        self.enqueued = 0

    def install_window(self, u, s, wr):
        assert not self.rd(s['slot_live']) and not self.rd(s['e470s_sampling'])

    def install_frames(self):
        super().install_frames()
        u, s, rd, wr = self.u, self.s, self.rd, self.wr
        self.src = s['runqueues'] + offset(0)
        wr(rd(s['cpu_active_mask']), 15)
        wr(self.src + CURR, AUX)
        wr(SENDER + 12, AUX)
        for i, field in enumerate((36, 40, 68, 72)):
            wr(s['root_task_group'] + field, ARRAY + i * 16)
        for cpu in range(4):
            rq = s['runqueues'] + offset(cpu)
            wr(rq + 1152, rq + 1152)
            wr(rq + 1156, rq + 1152)
            wr(ARRAY + 16 + 4*cpu, rq + CFS)
        for cpu in (0, 2):
            call(u, s['__raw_spin_lock_init'], s['nr_lock'] + offset(cpu), 0)
        call(u, s['__raw_spin_lock_init'], INIT + 1096, 0)
        wr(INIT + 444, 4)
        queue(u, s, rd, wr, 0, AUX, [(AUX, 0), (INIT, dict(self.entries)[INIT])])
        queue(u, s, rd, wr, 2, TASK, [e for e in self.entries if e[0] != INIT])
        for cpu, rq in [(0, self.src), (2, self.rq)]:
            wr(rq + 64, rd(rq + NR) * 1024)
            wr(s['nr'] + offset(cpu), rd(rq + NR))
        assert rd(self.src + LEFT) == INIT + NODE and rd(THREAD[INIT] + 20) == 0
        assert rd(self.rq + NR) == len(self.entries) - 1
        hook(u, s['update_rq_clock'], skip, 'clock')
        for key in ('spin_bug', 'dump_stack', '__schedule_bug'):
            hook(u, s[key], unexpected, key)
        for key in ('dequeue_task', 'set_task_cpu', 'enqueue_task', 'check_preempt_curr'):
            hook(u, s[key], self.track, key)

    def track(self, u, addr, size, name):
        a, b = u.reg_read(UC_ARM_REG_R0), u.reg_read(UC_ARM_REG_R1)
        assert self.masked() and self.rd(INIT) == 0
        for rq in (self.src, self.rq):
            assert self.rd(rq + 8) == 0 and self.rd(rq + 12) == AUX
        if name == 'set_task_cpu':
            assert (a, b) == (INIT, 2) and self.rd(THREAD[INIT] + 20) == 0
        else:
            assert a == (self.src if name == 'dequeue_task' else self.rq) and b == INIT
        self.transfer.append(name)

    def observe(self, u, addr, size, key):
        if not self.picking and key == 'e470s_slot_stamp':
            slot = u.reg_read(UC_ARM_REG_R0)
            assert slot not in (PICK, RUN)
            if slot == QUEUE:
                assert (u.reg_read(UC_ARM_REG_R1), u.reg_read(UC_ARM_REG_R2)) == (ord('E'), 2)
                assert self.transfer == ['dequeue_task', 'set_task_cpu', 'enqueue_task']
                assert self.rd(IDLE) == 0 and not self.race.sgir
                self.check_direct()
                self.enqueued += 1
            return
        super().observe(u, addr, size, key)

    def cells(self, picked, ran):
        self.check_slot(PICK, 'S2' if picked else None)
        self.check_slot(RUN, 'R2' if ran else None)

    def check_direct(self):
        rd = self.rd
        assert rd(self.src + NR) == 1 and not rd(self.src + LEFT)
        assert rd(self.rq + CURR) == TASK
        assert not rd(self.src + WAKE_LIST) and not rd(self.rq + WAKE_LIST)
        assert all(rd(self.rq + field) == len(self.entries) for field in (NR, CFS_NR, H_NR))
        assert rd(INIT) == rd(INIT + ON_CPU) == 0
        assert rd(INIT + ON_RQ) == rd(INIT + QUEUED) == 1
        assert rd(INIT + TASK_CFS) == self.rq + CFS and rd(THREAD[INIT] + 20) == 2
        # Inspect the actual scheduler tree, not just the accounting.
        root = rd(self.rq + LEFT - 4)
        assert root
        nodes = [v for v in (root, rd(root + 4), rd(root + 8)) if v]
        assert sorted(nodes) == sorted(t + NODE for t, _ in self.entries)
        assert rd(self.rq + LEFT) == min(self.entries, key=lambda e: e[1])[0] + NODE

    def check_requests(self):
        self.check_direct()
        assert self.enqueued == 1 and self.rd(IDLE) == NEED_RESCHED
        assert self.transfer == ['dequeue_task', 'set_task_cpu', 'enqueue_task', 'check_preempt_curr']
        assert self.rd(self.s['e470s_sampling']) == int(self.live)
        self.check_slot(1, 'E2')
        self.check_slot(2, 'T2')
        self.cells(False, False)

    def finish(self, expected, reader):
        self.check_choice(expected)
        assert self.rd(IDLE) == 0 and self.rd(self.pending) == (0 if self.delivered else 4)
        assert self.rd(self.rq + NR) == len(self.entries)
        if expected == PEER:
            assert self.rd(INIT + ON_CPU) == 0 and self.rd(INIT + ON_RQ) == 1
            assert self.rd(self.rq + LEFT) == INIT + NODE
        marked = self.live and expected == INIT
        frame = self.snapshot()
        row = parse(reader, self.race.head + frame + b'\n' + RECOVERY, self.race.version,
                    selection='restored' if marked else 'unobserved')
        assert row['idle_withdrawn'] and row['slots']['cleanup'] == 'd2'
        assert row['slots']['picked'] == ('S2' if marked else None)
        assert row['slots']['resumed'] == ('R2' if marked else None)
        assert not row['slots']['rx-observed'] and not row['slots']['stop-return']
        assert row['slots']['enqueue-state'] == '42' and row['slots']['sgir-target'] == 'C2'
        assert self.rx.count('scheduler_ipi') == int(self.delivered)
        assert not self.rd(self.rq + WAKE_LIST)
        assert not row['pid1_evidence']['user_tid']
        print('PASS', self.scenario, 'nr', len(self.entries), 'winner/restored PID',
              PIDS[self.selected], 'R2', marked, 'IRQ callbacks', self.rx.count('scheduler_ipi'))
        return frame


def compare(image, reader, ver='59'):
    assert sha256(reader.read_bytes()).hexdigest() == {'59': READER59, '61': READER61}[ver]
    raw, s = pinned(image, ver)
    reg = layout(image.read_bytes())
    frames = {t: saved_frame(raw, s, t) for t in (INIT, PEER)}
    cases = [([(INIT, LOW)], INIT),
             ([(INIT, LOW), (PEER, HIGH)], INIT),
             ([(INIT, HIGH), (PEER, LOW)], PEER)]
    for mode in ('pending', 'close-clean'):
        results = []
        for entries, expected in cases:
            race = Migrate(reg, ver)
            path = Pick(mode, race, frames, entries)
            assert exercise(raw, s, 'fixed', 3, 2, handoff=race, post_resume=path) == 1
            results.append(path.finish(expected, reader))
        assert results[0] == results[1]
        assert (results[1] == results[2]) == (mode == 'close-clean')


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('image', type=Path)
    cli.add_argument('reader', type=Path)
    args = cli.parse_args()
    if not __debug__:
        cli.error('assertions required')
    compare(args.image, args.reader)
