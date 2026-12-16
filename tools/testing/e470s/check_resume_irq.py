"""INT55 linked CPU2 resume, cleanup, IRQ and next idle-loop destination.

Supply the post-MMU entry, idle levels, clock/PM devices, IRQ delivery,
GIC bank and CPU0 observer timing. No physical wake or PID 1 is simulated.
The linked CPU0 resched_task sets NEED_RESCHED. Never write it in Python.
"""
import argparse
from pathlib import Path
import zlib

import unicorn as uc
from unicorn.arm_const import (UC_ARM_REG_CP_REG, UC_ARM_REG_CPSR, UC_ARM_REG_LR,
                               UC_ARM_REG_R0, UC_ARM_REG_SP)
from check_handoff_lock import Window, layout
from check_idle_abort import D, END, IDLE, REGS, SENDER, TASK, offset
from check_irq_schedule import ReturnPath
from check_pc_balance import LOCAL_EVT, exercise
from check_rpm_route import pinned
from check_s7_readback import mapping
from check_s7_return import after_bl
from check_sgi_window import CRC
from check_timer_resched import RESCHED
from check_veto_timer import HANDLER, SET_NEXT

# The old SGI fixture uses the same RAM as the PM fixture's local timer.
# Give the 28-cell window an independent page, as in check_idle_frame.
RING = D + 0x30000
CELLS = RING + 8 + 128


def verify(u, index, tag):
    raw = bytes(u.mem_read(CELLS + 8 * index, 8))
    want = b'........'
    if tag:
        pair = tag.encode()
        crc = zlib.crc32(bytes([index]) + pair, CRC) & 0xffffff
        want = pair + b'%06x' % crc
    assert raw == want, (index, raw, want)


class ResumePath(ReturnPath):
    """Share the post-MMU route across synthetic requests and a live stopper."""

    def install(self, u, s, rd, wr, other):
        super().install(u, s, rd, wr, other)
        mapping(s, wr, self.reg)

    def groups(self):
        return [self.receive] if self.delivered else []

    def sender(self, func, *args):
        u = self.u
        ctx = u.context_save()
        self.wr(SENDER + 4, 1)
        self.wr(SENDER + 20, 0)
        u.reg_write(UC_ARM_REG_CP_REG, (15, 0, 0, 13, 0, 0, 4, offset(0)))
        u.reg_write(UC_ARM_REG_CPSR, 0xd3)
        u.reg_write(UC_ARM_REG_SP, SENDER + 8128)
        u.reg_write(UC_ARM_REG_LR, END)
        for reg, value in zip(REGS, args):
            u.reg_write(reg, value)
        self.execute(self.s[func], END, count=5000)
        value = u.reg_read(UC_ARM_REG_R0)
        u.context_restore(ctx)
        return value

    def observe_request(self):
        # Model the worker and enqueue context only. Use the real reschedule
        # request on the target idle thread and the real driver cstate.
        u, s = self.u, self.s
        u.mem_map(RING, 4096)
        self.wr(s['ring'], RING)
        self.wr(RING, 0x4d474f4c)
        self.wr(s['slot_at'], 128)
        self.wr(s['slot_crc'], CRC)
        u.mem_write(CELLS, b'.' * (28 * 8))
        self.wr(s['slot_live'], 1)
        self.sender('e470s_slot_stamp', 0, ord('C'), 0)
        phase = self.sender('e470s_idle_watch')
        assert phase >> 8 and phase & 255 == ord('H')
        state = self.rd(self.state)
        assert state == 4
        self.sender('e470s_slot_stamp', 1, ord('E'), 2)
        self.wr(s['exec_resched_target'], TASK)
        self.request()
        self.wr(s['exec_resched_target'], 0)
        self.wr(s['e470s_tx_cpu'], 0)
        self.sender('e470s_slot_stamp', 10, ord('0') + state, 2)
        self.sender('e470s_idle_report', phase)
        self.sender('e470s_s7_report')
        assert self.sent == [RESCHED] and self.rd(self.pending) == 4
        for i, tag in [(2, 'T2'), (8, 'C2'), (10, '42'), (12, 'H2'),
                       (13, 'H2'), (27, 'F2')]:
            verify(u, i, tag)

    def snapshot(self):
        return bytes(self.u.mem_read(CELLS, 28 * 8))

    def check_slot(self, index, tag):
        verify(self.u, index, tag)

    def follow(self, start):
        u, s = self.u, self.s
        assert start == s['cpuidle_idle_call']
        assert self.rd(s['sched_set_cpu_cstate'] + 24) == 0xe58c1528
        self.state = s['runqueues'] + offset(2) + 0x528
        u.reg_write(UC_ARM_REG_CPSR, 0x53)
        self.execute(s['cpu_startup_entry'], start)
        self.execute(start, s['cpu_resume_after_mmu'])
        assert self.masked() and self.rd(IDLE) == 0
        if self.flag:
            self.observe_request()
        ret = after_bl(s, self.rd, 'msm_pm_spm_power_collapse', 'cpu_suspend', 640)
        self.execute(s['cpu_resume_after_mmu'], ret)
        assert u.reg_read(UC_ARM_REG_R0) == 0 and self.masked()
        if self.flag:
            self.check_slot(24, None)
        self.execute(ret, s['msm_jtag_restore_state'])
        assert self.masked() and self.rd(self.state) == 4
        assert self.rd(LOCAL_EVT + 48) == 1 and self.masks() == (self.other | 4, 0, 0)
        assert self.rd(self.pending) == (4 if self.flag else 0) and not self.rx
        if self.flag:
            self.check_slot(24, 'Z2')
            for i in (3, 9, 11, 17, 18, 19, 20, 25, 26):
                self.check_slot(i, None)
            self.z = self.snapshot()
            # Force a closed observation window only as a loss control.
            # No inference that PID 1 waited or the actual ring wrapped.
            if self.scenario == 'close-z':
                self.sender('e470s_slot_end')

        # Last cpsie i is the common exit of the pinned LPM driver.
        lpm = s['lpm_cpuidle_enter']
        end = min(a for a in s.values() if a > lpm)
        enable = max(a for a in range(lpm, end, 4) if self.rd(a) == 0xf1080080)
        self.execute(s['msm_jtag_restore_state'], enable)
        assert self.masked() and self.rd(self.state) == 0
        assert self.rd(LOCAL_EVT + 48) == 3 and self.masks() == (self.other, 0, 0)
        if self.flag:
            if self.scenario == 'close-z':
                assert self.snapshot() == self.z
            else:
                for i, tag in [(11, 'Y2'), (17, 'Y2'), (18, 'K2'), (19, 'R2'),
                               (20, 'D2'), (25, 'J2'), (26, 'O2')]:
                    self.check_slot(i, tag)
            for i in (3, 9):
                self.check_slot(i, None)
            self.clean = self.snapshot()
            if self.scenario == 'close-clean':
                self.sender('e470s_slot_end')
        self.execute(enable, enable + 4)
        assert not self.masked() and not self.rx
        assert self.rd(self.pending) == (4 if self.flag else 0)
        if self.delivered:
            self.deliver(False)
        if not self.flag:
            u.hook_add(uc.UC_HOOK_CODE, lambda vm, *_: vm.emu_stop(), begin=start, end=start)
        self.execute(enable + 4, s['schedule'] if self.flag else start)

    def check_destination(self):
        super().check_destination()
        assert self.rd(LOCAL_EVT) == HANDLER and self.rd(LOCAL_EVT + 4) == SET_NEXT
        assert self.rd(self.s['slot_writers']) == 0
        assert self.rd(self.peer) == 1 << 4
        assert self.rd(self.pending) == (4 if self.scenario == 'pending' else 0)
        assert self.rx.count('scheduler_ipi') == int(self.delivered)
        assert self.sent == list(self.send)
        if self.flag:
            seen = self.scenario == 'live'
            self.check_slot(9, 'A2' if seen else None)
            self.check_slot(3, 'H2' if seen else None)
            for i in (5, 6, 7):
                self.check_slot(i, None)
            if not seen:
                assert self.snapshot() == self.clean
        print('PASS', self.scenario, 'IRQ callbacks', self.rx.count('scheduler_ipi'),
              'pending', self.rd(self.pending), 'schedule' if self.flag else 'idle')


class PostResume(ResumePath):
    def __init__(self, scenario, reg):
        self.reg = reg
        self.scenario = scenario
        self.delivered = scenario not in ('pending', 'quiet')
        super().__init__('none', () if scenario == 'quiet' else (RESCHED,),
                         (RESCHED,) if self.delivered else ())
        self.rx, self.sent = [], []


def compare(path):
    image, s = pinned(path, '55')
    reg = layout(path.read_bytes())
    runs = {}
    for case in ('live', 'pending', 'close-z', 'close-clean', 'quiet'):
        path_test = PostResume(case, reg)
        handoff = Window('55', 'resume', 'scm_call_atomic1', 'H', reg)
        assert exercise(image, s, 'fixed', 3, 2, handoff=handoff, post_resume=path_test) == 1
        runs[case] = path_test
    live = runs['live']
    assert live.snapshot() != live.clean != live.z
    assert live.z == runs['close-z'].snapshot()
    assert live.clean == runs['pending'].snapshot() == runs['close-clean'].snapshot()
    print('PASS same Z-only or cleanup trace across distinct CPU2 progress points')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('int55', type=Path)
    args = parser.parse_args()
    if not __debug__:
        parser.error('assertions required')
    compare(args.int55)
