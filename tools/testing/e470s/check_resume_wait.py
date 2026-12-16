"""INT55: continue CPU2's post-MMU idle exit to the original sched_exec caller.

Use one ARM VM per IRQ policy. The host alternates the two CPU contexts,
supplies the idle resume point, IRQ timing, hardware, load and topology.
The stopper starts on a modeled worker stack. PID 1 saves its own frame.
"""
import argparse
from pathlib import Path

from unicorn.arm_const import UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2

from check_handoff_lock import Window, layout
from check_idle_abort import END, IDLE, SENDER, TASK
from check_irq_pick import CURR, INIT, ON_CPU, ON_RQ, RING
from check_pc_balance import exercise
from check_resume_irq import ResumePath
from check_rpm_route import pinned
from check_stopper_after_move import AfterMove
from check_stopper_wait import TI, WAIT, WORK_TI
from check_timer_resched import RESCHED


class ResumeWait(AfterMove, ResumePath):
    def __init__(self, scenario, reg):
        super().__init__(False, None)
        assert scenario in ('live', 'pending')
        self.scenario, self.reg = scenario, reg
        self.delivered = scenario == 'live'
        self.send = (RESCHED,)
        self.receive = self.send if self.delivered else ()
        self.rx, self.sent, self.pm = [], [], []

    def check_slot(self, index, tag):
        self.cell(index, bool(tag), tag.encode() if tag else b'--')

    def snapshot(self):
        # The real sched_exec installs a frame in the stopper fixture's ring.
        base = self.rd(self.s['slot_at'])
        assert self.rd(self.s['ring']) == RING and base + 28 * 8 <= 4096
        return bytes(self.u.mem_read(RING + 8 + base, 28 * 8))

    def observe_request(self):
        # Pause CPU2 at cpu_resume_after_mmu. CPU0 runs sched_exec and
        # the migration callback all the way to cpu_stop_signal_done.
        assert self.rd(self.state) == 4 and not self.rd(self.s['slot_live'])
        self.migrate_caller()
        assert self.rd(self.pending) == 4 and self.rd(self.obj) == 0
        for i, tag in [(10, '42'), (12, 'H2'), (13, 'H2'), (27, None)]:
            self.check_slot(i, tag)

    def observe(self, u, addr, size, key):
        if not self.source and not self.picking and key == 'e470s_slot_stamp':
            i, code, cpu = (u.reg_read(r) for r in (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2))
            if i >= 11:
                assert cpu == 2 and self.masked()
                self.pm.append((i, chr(code)))
                return
        super().observe(u, addr, size, key)

    def no_signal(self):
        # Inspect the live wait queue while the worker remains suspended.
        # This is a bounded control, not a timeout in the guest.
        self.cells(True, True)
        self.check_slot(WAIT, None)
        self.check_slot(27, None)
        assert self.marks()[-1] == ('S8_WAIT_IN', 2)
        assert self.worker.reg_read(UC_ARM_REG_PC) == self.s['cpu_stop_signal_done']
        # The suspended worker still owns its entire stack.
        saved = bytes(self.u.mem_read(WORK_TI, 8192))
        self.setup_cpu0(SENDER)
        self.u.reg_write(UC_ARM_REG_R0, self.original)
        self.execute(self.s['completion_done'], END)
        assert self.u.mem_read(WORK_TI, 8192) == saved
        assert self.u.reg_read(UC_ARM_REG_R0) == self.rd(self.obj) == 0
        assert self.original == self.obj and not self.writes and not self.wakes
        assert self.rd(INIT) == 2 and not self.rd(INIT + ON_CPU) and not self.rd(INIT + ON_RQ)
        assert self.rd(self.rq + CURR) == TASK and self.rd(TI + 20) == 2
        self.node_state(True)
        self.stalled = self.snapshot()

    def wake_irq(self):
        if self.delivered:
            return super().wake_irq()
        assert not self.received and not self.scheduled and self.rd(self.pending) == 4
        self.check_slot(3, None)
        self.check_slot(9, None)

    def verify(self):
        assert self.pm == [(24, 'Z'), (25, 'J'), (26, 'O'), (17, 'Y'),
                           (18, 'K'), (19, 'R'), (11, 'Y'), (20, 'D')]
        self.check_notification()
        self.block()
        self.no_signal()
        self.notify()
        # The worker publishes its first-read sample only after signalling.
        self.check_slot(27, 'F2')
        self.check_slot(WAIT, None)
        self.resume_caller()
        assert self.u.reg_read(UC_ARM_REG_PC) == END
        assert self.rd(self.pending) == (0 if self.delivered else 4)
        assert self.scheduled == ([1, 1] if self.delivered else [])
        assert self.rd(self.peer) == 1 << 4 and not self.rd(self.s['slot_writers'])
        self.check_slot(27, 'F2')
        self.returned = self.snapshot()
        assert changed(self.stalled, self.returned) == [WAIT, 27]
        print('PASS caller', self.scenario, self.events, self.writes,
              'IRQ', len(self.scheduled), 'S8_WAIT_OUT=2 S6_STOP_RET=0')


def changed(first, last):
    assert len(first) == len(last) == 28 * 8
    return [i for i in range(28) if first[8*i:8*i+8] != last[8*i:8*i+8]]


def compare(path):
    raw, s = pinned(path, '55')
    reg = layout(path.read_bytes())
    results = {}
    for scenario in ('live', 'pending'):
        probe = ResumeWait(scenario, reg)
        handoff = Window('55', 'resume', 'scm_call_atomic1', 'H', reg)
        assert exercise(raw, s, 'fixed', 3, 2, handoff=handoff, post_resume=probe) == 1
        probe.verify()
        results[scenario] = probe
    live, held = results['live'], results['pending']
    assert live.marks() == held.marks()
    assert changed(live.stalled, held.stalled) == [3, 9]
    assert changed(live.returned, held.returned) == [3, 9]
    print('PASS only RX slots differ between delivery policies before and after completion')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('int55', type=Path)
    args = parser.parse_args()
    if not __debug__:
        parser.error('assertions required')
    compare(args.int55)
