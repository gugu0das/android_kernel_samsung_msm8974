#!/usr/bin/env python3
"""INT59: from the real busy abort through IRQ re-enable to schedule.

Use the existing controlled CPU1 post-MMU and CPU0 sender. Compare
synthetic IRQ delivery, deferral and a closed observation window. Stop
before choosing a task. No host write consumes NEED_RESCHED.
"""
import argparse
from hashlib import sha256
from pathlib import Path

from unicorn.arm_const import UC_ARM_REG_CPSR, UC_ARM_REG_R0
from check_handoff_lock import LOCK, layout
from check_idle_abort import IDLE, offset
from check_int56_phase import RECOVERY, parse
from check_int56_s7_peer import OTHER
from check_int59_late import Race, READER59
from check_pc_balance import LOCAL_EVT, exercise
from check_resume_irq import CELLS, PostResume
from check_rpm_route import pinned


class Withdraw(PostResume):
    withdraw = True

    def __init__(self, scenario, race):
        super().__init__(scenario, race.reg)
        self.race = race

    def snapshot(self):
        return bytes(self.u.mem_read(CELLS, self.race.width))

    def check_slot(self, index, tag):
        # The INT59 frame has a session CRC. Check the full frame in the CLI.
        assert self.snapshot()[8*index:8*index+2] == (tag.encode() if tag else b'..')

    def follow(self, start):
        u, s = self.u, self.s
        assert start == s['cpuidle_idle_call']
        assert self.rd(s['sched_set_cpu_cstate'] + 24) == 0xe58c1528
        self.state = s['runqueues'] + offset(2) + 0x528
        u.reg_write(UC_ARM_REG_CPSR, 0x53)
        self.execute(s['cpu_startup_entry'], start)
        assert self.masked() and self.rd(IDLE) == 0
        pc, first = self.race.drive_contention(u, s, start)
        assert first == 1 and self.rd(self.state) == 4
        assert self.masked() and self.rd(self.pending) == 4
        self.execute(pc, s['cpu_suspend_abort'])
        assert u.reg_read(UC_ARM_REG_R0) == 0xfffffff5
        assert self.race.calls == [['write', OTHER] * 2]
        assert self.race.owner == OTHER
        assert self.rd(LOCK) >> 16 == self.rd(LOCK) & 0xffff
        self.check_slot(24, None)
        self.execute(s['cpu_suspend_abort'], s['msm_jtag_restore_state'])
        self.check_slot(24, 'b2')
        self.check_slot(20, None)
        assert self.masked() and self.rd(LOCAL_EVT + 48) == 1
        assert self.masks() == (self.other | 4, 0, 0)
        lpm = s['lpm_cpuidle_enter']
        end = min(a for a in s.values() if a > lpm)
        enable = max(a for a in range(lpm, end, 4) if self.rd(a) == 0xf1080080)
        self.execute(s['msm_jtag_restore_state'], enable)
        assert self.masked() and self.rd(self.state) == 0
        assert self.rd(LOCAL_EVT + 48) == 3 and self.masks() == (self.other, 0, 0)
        for i, tag in [(17, 'N2'), (18, 'K2'), (19, 'r2'), (20, 'd2'),
                       (25, 'J2'), (26, 'O2'), (3, None), (9, None)]:
            self.check_slot(i, tag)
        self.clean = self.snapshot()
        if self.scenario == 'close-clean':
            self.sender('e470s_slot_end')
        self.execute(enable, enable + 4)
        assert not self.masked() and not self.rx and self.rd(self.pending) == 4
        if self.delivered:
            self.deliver(False)  # vector inputs only, live ARM SVC frame
        self.execute(enable + 4, s['schedule'])


def compare(boot, reader):
    assert sha256(reader.read_bytes()).hexdigest() == READER59
    im, s = pinned(boot, '59')
    reg = layout(boot.read_bytes())
    frames = {}
    for mode in ('live', 'pending', 'close-clean'):
        race = Race(reg, '59')
        path = Withdraw(mode, race)
        assert exercise(im, s, 'fixed', 3, 2, handoff=race, post_resume=path) == 1
        frame = path.snapshot()
        row = parse(reader, race.head + frame + b'\n' + RECOVERY, '59')
        assert row['idle_withdrawn'] and row['slots']['cleanup'] == 'd2'
        assert not any(row['pid1_evidence'].values())
        assert row['slots']['rx-observed'] == ('H2' if mode == 'live' else None)
        frames[mode] = frame
    assert frames['live'] != frames['pending'] == frames['close-clean']
    print('PASS same d2 and blank RX with deferred or handled IPI at schedule entry')


if __name__ == '__main__':
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument('int59', type=Path)
    args.add_argument('reader59', type=Path)
    if not __debug__:
        args.error('assertions required')
    opts = args.parse_args()
    compare(opts.int59, opts.reader59)
