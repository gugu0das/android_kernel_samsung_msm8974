"""INT55: follow a single CPU2 post-MMU idle exit through ARM task restore.

The CPU0 request, CPU2 queue contents and trace-window timing are controlled
independently. A queue trace is fixture input, never evidence of migration.
The ARM scheduler selects a task and restores its saved synthetic caller.
"""
import argparse
from pathlib import Path

from unicorn.arm_const import UC_ARM_REG_R0

from check_handoff_lock import Window, layout
from check_idle_abort import IDLE, TASK
from check_irq_pick import (CURR, HIGH, INIT, LOW, PEER, PICK, PIDS, RUN,
                            Selection, queue, saved_frame)
from check_pc_balance import exercise
from check_resume_irq import PostResume, RING, verify
from check_rpm_route import pinned
from check_timer_resched import NEED_RESCHED


class ResumeChoice(Selection, PostResume):
    def __init__(self, scenario, reg, frames, entries, window):
        super().__init__(scenario, reg)
        self.configure_choice(frames, entries, window)

    def install_window(self, u, s, wr):
        # PostResume.observe_request opens the 28-cell frame on its own
        # page when CPU2 reaches the modeled post-MMU entry point.
        assert not self.rd(s['slot_live']) and not self.rd(s['e470s_sampling'])

    def request(self):
        # Keep the same sender for the no-init control. This tests a
        # different runnable set, not a claim that PID 1 was dequeued.
        assert self.rd(self.rq + CURR) == TASK and self.rd(IDLE) == 0
        assert self.rd(self.s['ring']) == RING
        rq = queue(self.u, self.s, self.rd, self.wr, 2, TASK, self.entries)
        assert rq == self.rq and self.rd(self.state) == 4
        super().request()

    def observe(self, u, addr, size, key):
        if not self.picking and key == 'e470s_slot_stamp':
            # Earlier PM, request and IRQ stamps are checked by PostResume.
            assert u.reg_read(UC_ARM_REG_R0) not in (PICK, RUN)
            return
        super().observe(u, addr, size, key)

    def cells(self, picked, ran):
        verify(self.u, PICK, 'S2' if picked else None)
        verify(self.u, RUN, 'R2' if ran else None)

    def check_requests(self):
        assert not self.hits and self.scheduled == ([1] if self.delivered else [])
        assert self.rd(self.pending) == (0 if self.delivered else 4)
        assert self.rd(IDLE) == NEED_RESCHED and self.rd(self.rq + CURR) == TASK
        assert self.rd(self.s['e470s_sampling']) == 1
        self.cells(False, False)

    def finish(self, expected):
        # Continue on the same VM, stack and registers. The ARM code must
        # clear NEED_RESCHED, update rq->curr and restore the selected stack.
        before = self.snapshot()
        self.check_choice(expected)
        assert self.rd(IDLE) == 0 and self.rd(self.pending) == (0 if self.delivered else 4)
        assert self.rx.count('scheduler_ipi') == int(self.delivered)
        assert self.rd(self.peer) == 1 << 4 and self.rd(self.s['slot_writers']) == 0
        after = self.snapshot()
        changed = [i for i in range(28) if before[8*i:8*i+8] != after[8*i:8*i+8]]
        assert changed == ([] if expected != INIT else [PICK] if self.close_at_pick
                           else [PICK, RUN]), changed
        print('PASS restore', self.scenario, 'queue', [PIDS[t] for t, _ in self.entries],
              'winner', PIDS[self.selected], 'pending', self.rd(self.pending),
              'S2', 'S2' in self.steps, 'R2', 'R2' in self.steps)


def compare(path):
    raw, s = pinned(path, '55')
    reg = layout(path.read_bytes())
    # Separate ARM switch-outs produce the two saved frames. No caller PC,
    # return register or winner is substituted by the host on CPU2.
    frames = {task: saved_frame(raw, s, task) for task in (INIT, PEER)}
    trials = [
        ([(INIT, LOW)], INIT, 'open'),
        ([(PEER, LOW)], PEER, 'open'),
        ([(INIT, HIGH), (PEER, LOW)], PEER, 'open'),
        ([(INIT, LOW), (PEER, HIGH)], INIT, 'open'),
        ([(INIT, LOW)], INIT, 'close-after-pick'),
    ]
    for entries, expected, window in trials:
        for order in ((entries, entries[::-1]) if len(entries) == 2 else (entries,)):
            paired = []
            for scenario in ('live', 'pending'):
                probe = ResumeChoice(scenario, reg, frames, order, window)
                handoff = Window('55', 'resume', 'scm_call_atomic1', 'H', reg)
                assert exercise(raw, s, 'fixed', 3, 2, handoff=handoff, post_resume=probe) == 1
                probe.finish(expected)
                paired.append((probe.selected, probe.steps))
            assert paired[0] == paired[1]
    print('PASS 7 paired CPU2 task choices and stack restores, no PID 1 wait or user entry claimed')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('int55', type=Path)
    args = parser.parse_args()
    if not __debug__:
        parser.error('assertions required')
    compare(args.int55)
