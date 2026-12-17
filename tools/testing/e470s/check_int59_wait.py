#!/usr/bin/env python3
"""INT59 busy withdrawal -> restored sched_exec stack -> stopper completion.

One linked ARM VM per delivery order. Model initial runqueues, worker
dispatch, CPU interleaving, SFPB, monitor, cache, clock and IRQ input.
Keep the caller's own stack, wait node and completion throughout.
"""
import argparse
from hashlib import sha256
from pathlib import Path

from unicorn.arm_const import UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_SP
from check_handoff_lock import PEER, layout
from check_idle_abort import END, IDLE, SENDER, TASK
from check_int55_reader import BOOT, RECOVERY
from check_int56_phase import parse
from check_int59_exit import Withdraw
from check_int59_late import Race, READER59
from check_irq_pick import CURR, INIT, ON_CPU, ON_RQ, RING, hook
from check_pc_balance import exercise
from check_resume_wait import ResumeWait
from check_rpm_route import pinned
from check_s7_return import after_bl
from check_stopper_wait import FOREIGN, TI, WAIT, WORK_TI


class StopRace(Race):
    def prepare_window(self, u, s):
        # Stopper owns the ring. Supply only a pre-sched_exec prefix.
        assert self.rd(s['ring']) == RING and not self.rd(s['slot_live'])
        prefix = self.head.split(b'S6_SCHED_IN')[0].rsplit(b'\n', 1)[0]
        assert prefix.endswith(b'E5_OPEN_RET rc=0\n')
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
        assert not self.returns
        assert self.events == ['wait', 'block'] and not self.writes and not self.wakes
        assert self.marks()[-1] == ('S8_WAIT_IN', 2)
        self.cells(True, True)
        self.check_slot(WAIT, None)

    def verify(self, app):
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
        self.resume_caller()
        assert self.returns == ['wait_for_completion', 'stop_one_cpu']
        assert self.u.reg_read(UC_ARM_REG_PC) == END and self.rd(FOREIGN + 12) == 1
        assert self.rd(self.pending) == (0 if self.delivered else 4)
        assert self.scheduled == ([1, 1] if self.delivered else [])
        assert self.race.sgir == [0x40002, 0x40002]
        assert not self.rd(self.s['slot_writers'])
        for stage, log in [('waiting', waiting), ('signalled', signalled), ('returned', self.log())]:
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
            assert slots['stop-return'] == ('W2' if stage == 'returned' else None)
            assert not row['pid1_evidence']['user_tid']
            print(stage, 'IRQ, resume, CPU1 sample, return:',
                  slots['rx-observed'], slots['resumed'], slots['cpu1-at-queue'], slots['stop-return'])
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
