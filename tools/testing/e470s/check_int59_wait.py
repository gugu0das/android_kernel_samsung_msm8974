#!/usr/bin/env python3
"""INT59 busy withdrawal -> restored sched_exec stack -> stopper completion.

One linked ARM VM per delivery order. Model initial runqueues, worker
dispatch, CPU interleaving, SFPB, monitor, cache, clock and IRQ input.
Supply the open_exec result and its caller registers. Follow the actual
do_execve BL through sched_exec, task switches and the same completion.
Stop on entry to mm_alloc without a host return from sched_exec.
"""
import argparse
from hashlib import sha256
from pathlib import Path

from unicorn.arm_const import (
    UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R4,
    UC_ARM_REG_R5, UC_ARM_REG_R6, UC_ARM_REG_R7, UC_ARM_REG_R9, UC_ARM_REG_SP,
)

from check_handoff_lock import PEER, layout
from check_idle_abort import D, END, IDLE, SENDER, TASK
from check_int55_reader import BOOT, RECOVERY
from check_int56_phase import parse
from check_int59_exit import Withdraw
from check_int59_late import Race, READER59
from check_irq_pick import CURR, INIT, ON_CPU, ON_RQ, RING, TOP, hook
from check_pc_balance import exercise
from check_resume_wait import ResumeWait
from check_rpm_route import pinned
from check_s7_return import after_bl
from check_stopper_wait import FOREIGN, TI, WAIT, WORK_TI


BPRM, FILE, NAME = D + 0x36000, D + 0x36400, D + 0x36800


class StopRace(Race):
    def prepare_window(self, u, s):
        # Stopper owns the ring. The linked caller emits E5_OPEN_RET.
        assert self.rd(s['ring']) == RING and not self.rd(s['slot_live'])
        prefix, tail = self.head.split(b'E5_OPEN_RET', 1)
        assert tail.startswith(b' rc=0\n')
        prefix += b'E5_OPEN_IN rc=0\n'
        u.mem_write(RING + 8, prefix)
        self.wr(RING + 4, len(prefix))
        self.wr(s['session_start'], len(BOOT))

    def issue(self, sender):
        assert not self.rd(IDLE) and not self.sgir
        self.path.migrate_caller()
        assert self.rd(IDLE) == 2 and self.sgir == [0x40002]
        self.path.check_slot(10, '42')
        self.path.check_slot(WAIT, None)


class Wait(ResumeWait):
    withdraw = True
    follow = Withdraw.follow

    def __init__(self, mode, race):
        super().__init__(mode, race.reg)
        self.race = race
        race.path = self

    def install(self, u, s, rd, wr, other):
        saved = bytes(u.mem_read(PEER, 8192))
        super().install(u, s, rd, wr, other)
        assert bytes(u.mem_read(PEER, 8192)) == saved
        self.returns = []
        for caller, callee in [('stop_one_cpu', 'wait_for_completion'),
                               ('sched_exec', 'stop_one_cpu')]:
            pc = s[caller]
            length = min(a for a in s.values() if a > pc) - pc
            site = after_bl(s, rd, caller, callee, length)
            hook(u, site, self.after_call, callee)

    def exec_entry(self):
        # Match the linked do_execve register layout after open_exec.
        # The file and filename are fixtures. Only pointer stores follow.
        u, s, rd = self.u, self.s, self.rd
        pc = s['do_execve']
        size = min(a for a in s.values() if a > pc) - pc
        start = after_bl(s, rd, 'do_execve', 'open_exec', size)
        self.sched_out = after_bl(s, rd, 'do_execve', 'sched_exec', size)
        self.alloc_ret = after_bl(s, rd, 'do_execve', 'mm_alloc', size)
        assert start < self.sched_out < self.alloc_ret
        assert rd(start) == rd(self.sched_out) == 0xe3550000  # cmp r5, #0
        assert rd(start + 4) == 0xe1a09000  # mov r9, r0
        assert self.rd(TI + 12) == INIT and self.rd(TI + 20) == 0
        u.mem_map(BPRM, 4096)
        u.mem_write(NAME, b'/init\x00')
        for reg, val in ((UC_ARM_REG_R0, FILE), (UC_ARM_REG_R4, BPRM),
                         (UC_ARM_REG_R5, 1), (UC_ARM_REG_R6, NAME), (UC_ARM_REG_R7, TI)):
            u.reg_write(reg, val)
        self.exec_path = []
        hook(u, s['sched_exec'], self.enter_sched, 'sched_exec')
        return start

    def enter_sched(self, u, addr, size, key):
        assert u.reg_read(UC_ARM_REG_LR) == self.sched_out
        assert u.reg_read(UC_ARM_REG_SP) == TI + TOP
        assert self.log().endswith(b'E5_OPEN_RET rc=0\n')
        self.exec_path.append(key)

    def trace_wait(self, u, addr, size, key):
        if key == 'e470s_exec_step':
            label = bytes(u.mem_read(u.reg_read(UC_ARM_REG_R0), 24)).split(b'\0', 1)[0]
            if label in (b'S6_SCHED_OUT', b'S6_MM_IN'):
                assert self.returns == ['wait_for_completion', 'stop_one_cpu']
                assert self.rd(TI + 20) == 2 and self.rd(self.rq + CURR) == INIT
                assert u.reg_read(UC_ARM_REG_SP) == TI + TOP
                if label == b'S6_MM_IN':
                    # Observe the actual ring at entry, before this call appends.
                    assert u.reg_read(UC_ARM_REG_LR) == self.alloc_ret - 4
                    self.before_mm = self.log()
                self.exec_path.append((label.decode(), u.reg_read(UC_ARM_REG_R1)))
        super().trace_wait(u, addr, size, key)

    def after_call(self, u, addr, size, callee):
        assert u.reg_read(UC_ARM_REG_SP) & ~8191 == TI and self.rd(TI + 20) == 2
        assert self.writes == [(0, 1), (1, 0)]
        if callee == 'wait_for_completion':
            assert self.obj == self.original and not self.rd(self.obj)
            assert self.events[-1] == 'remove'
            self.node_state(False)
        else:
            assert self.obj is None and u.reg_read(UC_ARM_REG_R0) == 0
        self.returns.append(callee)

    def snapshot(self):
        at = self.rd(self.s['slot_at'])
        assert 0 < at <= self.rd(RING + 4) - self.race.width
        return bytes(self.u.mem_read(RING + 8 + at, self.race.width))

    def log(self):
        size = self.rd(RING + 4)
        assert 0 < size < 4096
        return bytes(self.u.mem_read(RING + 8, size))

    def pending_control(self):
        assert self.worker.reg_read(UC_ARM_REG_PC) == self.s['cpu_stop_signal_done']
        assert self.obj == self.original and self.rd(self.obj - 12) == 1
        self.setup_cpu0(SENDER)
        self.u.reg_write(UC_ARM_REG_R0, self.original)
        self.execute(self.s['completion_done'], END)
        assert self.u.reg_read(UC_ARM_REG_R0) == self.rd(self.obj) == 0
        self.node_state(True)
        assert self.rd(INIT) == 2 and not self.rd(INIT + ON_CPU) and not self.rd(INIT + ON_RQ)
        assert self.rd(self.rq + CURR) == TASK
        assert not self.returns and self.exec_path == ['sched_exec']
        assert self.events == ['wait', 'block'] and not self.writes and not self.wakes
        assert self.marks()[-1] == ('S8_WAIT_IN', 2)
        self.cells(True, True)
        self.check_slot(WAIT, None)

    def reach_alloc(self):
        self.check_notification()
        self.block()
        saved = bytes(self.u.mem_read(WORK_TI, 8192))
        self.pending_control()
        waiting = self.log()
        assert self.rd(FOREIGN + 12) == 0 and FOREIGN + 12 != self.original
        # Use the existing observer's foreign-object branch. Only ARM
        # writes the completion counters and mutates the wait list.
        previous, self.trial = self.trial, 'other'
        self.sender('cpu_stop_init_done', FOREIGN, 1)
        self.sender('complete', FOREIGN + 12)
        assert self.rd(FOREIGN + 12) == 1
        self.pending_control()
        assert self.u.mem_read(WORK_TI, 8192) == saved
        assert waiting == self.log()
        self.trial = previous
        self.notify()
        assert self.obj == self.original and self.writes == [(0, 1)]
        self.check_slot(WAIT, None)
        assert not self.returns
        signalled = self.log()
        self.resume_caller(self.sched_out)
        assert self.returns == ['wait_for_completion', 'stop_one_cpu']
        pc = self.u.reg_read(UC_ARM_REG_PC)
        assert pc == self.sched_out and self.rd(FOREIGN + 12) == 1
        assert self.exec_path == ['sched_exec']
        assert self.u.reg_read(UC_ARM_REG_R9) == FILE
        assert self.rd(TI + 12) == INIT and self.rd(TI + 20) == 2
        assert self.rd(self.pending) == (0 if self.delivered else 4)
        assert self.scheduled == ([1, 1] if self.delivered else [])
        assert self.race.sgir == [0x40002, 0x40002]
        assert not self.rd(self.s['slot_writers'])
        returned = self.log()
        # Continue from the actual return address with its live registers.
        self.execute(pc, self.s['mm_alloc'])
        assert self.u.reg_read(UC_ARM_REG_LR) == self.alloc_ret
        assert self.exec_path == ['sched_exec', ('S6_SCHED_OUT', 2), ('S6_MM_IN', 0)]
        assert self.marks()[-2:] == self.exec_path[1:]
        assert [self.rd(BPRM + i) for i in (152, 176, 180)] == [FILE, NAME, NAME]
        assert self.u.mem_read(self.rd(BPRM + 176), 6) == b'/init' + bytes(1)
        assert not self.rd(self.s['exec_lost'])
        return [('waiting', waiting), ('signalled', signalled), ('returned', returned),
                ('before-mm-log', self.before_mm), ('mm', self.log())]

    def verify(self, app):
        for stage, log in self.reach_alloc():
            row = parse(app, log + RECOVERY, '59', selection='restored')
            slots = row['slots']
            assert slots['queue'] == 'E2' and slots['resched'] == 'T2'
            assert slots['enqueue-state'] == '42' and slots['sgir-target'] == 'C2'
            assert slots['suspend-result'] == 'b2'
            # The worker publishes the saved CPU1 sample only after signalling.
            reported = stage != 'waiting'
            for name in ('cpu1-at-queue', 'cpu1-after-signal'):
                assert slots[name] == ('Z1' if reported else None)
            assert slots['s7-first'] == ('B2' if reported else None)
            assert slots['phase-after-signal'] == ('d2' if reported else None)
            assert row['idle_withdrawn'] and slots['cleanup'] == 'd2'
            assert slots['picked'] == 'S2' and slots['resumed'] == 'R2'
            assert slots['rx-observed'] == ('H2' if self.delivered else None)
            back = stage not in ('waiting', 'signalled')
            assert slots['stop-return'] == ('W2' if back else None)
            sync = row['sync']
            assert sync.get('S8_WAIT_OUT') == (2 if back else None)
            assert sync.get('S6_STOP_RET') == (0 if back else None)
            assert sync.get('S6_SCHED_OUT') == (2 if stage in ('before-mm-log', 'mm') else None)
            assert sync.get('S6_MM_IN') == (0 if stage == 'mm' else None)
            assert (b'S6_MM_IN' in log) == (stage == 'mm')
            assert b'E5_MM_RET' not in log and b'S6_ALLOC_RET' not in log
            assert not row['pid1_evidence']['user_tid']
            print(stage, 'IRQ, resume, return, SCHED_OUT, MM_IN:',
                  slots['rx-observed'], slots['resumed'], slots['stop-return'],
                  sync.get('S6_SCHED_OUT'), sync.get('S6_MM_IN'))
        print('PASS', self.scenario, 'IRQ', len(self.scheduled), 'same wait after foreign signal',
              self.events, self.writes, self.returns, self.marks()[-2:])


def compare(image, app):
    assert sha256(app.read_bytes()).hexdigest() == READER59
    im, s = pinned(image, '59')
    reg = layout(image.read_bytes())
    for mode in ('live', 'pending'):
        race = StopRace(reg, '59')
        path = Wait(mode, race)
        assert exercise(im, s, 'fixed', 3, 2, handoff=race, post_resume=path) == 1
        path.verify(app)


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('image', type=Path)
    cli.add_argument('reader', type=Path)
    opts = cli.parse_args()
    if not __debug__:
        cli.error('assertions required')
    compare(opts.image, opts.reader)
