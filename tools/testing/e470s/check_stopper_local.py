#!/usr/bin/env python3
"""Follow an ARM stopper waiter back to CPU0 despite sched_exec targeting CPU2.

Keep the pinned Affine fixture through registration. After the worker, model
ordinary scheduling points on CPU0's incumbent and supply only elapsed time.
CFS accounts that time, reinserts the incumbent and chooses between two tasks.
"""
import argparse
from pathlib import Path
import struct

import unicorn as uc
from unicorn.arm_const import (
    UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2,
    UC_ARM_REG_SP,
)

from check_idle_abort import END, TASK, offset
from check_irq_pick import (
    AUX, CFS, CPU, CURRENT, CURR, HIGH, INIT, LEFT, LOW, NODE, NR, ON_CPU, ON_RQ,
    PICK, PID, PIDS, QUEUED, RUN, SAVED, SE, STACK, SWITCHES, THREAD, TOP, VRUNTIME,
    hook,
)
from check_pc_balance import exercise
from check_stopper_wait import FOREIGN, TI, WAIT
from check_stopper_wake import Affine, MC_FLAGS, SD
from check_timer_resched import TIMER
from check_veto_timer import checked_symbols

AUX_TI = THREAD[AUX]
AUX_RETURN = END + 4
# ARM EABI offsets in the pinned kernel. rq clock and task clock are u64.
CLOCK, CLOCK_TASK = 1200, 1208
BEFORE = [
    ('S6_SCHED_IN', 0), ('S6_STOP_IN', 2), ('S8_WAIT_IN', 0),
    ('S6_WORK_OUT', 0), ('S8_CB_RET', 0), ('S8_SIG_IN', 0),
    ('S8_COMPLETE', 0), ('S8_WAKE', 1), ('S8_SIG_OUT', 0),
]


class Local(Affine):
    return_cpu = 0
    local = False

    def install_frames(self):
        super().install_frames()
        s, wr, rd = self.s, self.wr, self.rd
        # Minimal root cpuacct membership and inactive group timers so
        # update_curr can debit real ARM runtime against the synthetic clock.
        for i, task in enumerate((AUX, INIT)):
            wr(task + 1160, s['init_css_set'])
            wr(task + 988, FOREIGN + 0x1200 + i * 0x400)
        wr(s['init_css_set'] + 36, s['root_cpuacct'])
        wr(s['root_cpuacct'], FOREIGN + 0x1000)
        assert rd(s['root_cpuacct'] + 32) == s['root_cpuacct_cpuusage']
        self.usage = s['root_cpuacct_cpuusage'] + offset(0)
        self.changes = []
        addr = self.dest_rq + CURR
        self.u.hook_add(uc.UC_HOOK_MEM_WRITE, self.change, begin=addr, end=addr + 3)

    def change(self, u, kind, addr, size, value, unused):
        assert size == 4 and self.masked()
        assert u.reg_read(UC_ARM_REG_PC) == self.s['__schedule'] + 0x268
        self.changes.append((self.rd(addr), value))
        if self.local:
            assert self.steps[-1] == 'picked' and value == self.selected
            self.steps.append('curr')

    def boundary(self, u, addr, size, key):
        if not self.local:
            return super().boundary(u, addr, size, key)
        assert key in ('schedule_preempt_disabled', 'schedule', '__schedule')
        assert u.reg_read(UC_ARM_REG_SP) & ~8191 == AUX_TI
        assert not self.masked() and self.rd(AUX_TI + 4) == int(key == 'schedule_preempt_disabled')
        self.steps.append(key)

    def track(self, u, addr, size, key):
        if not self.local:
            return super().track(u, addr, size, key)
        # put_prev_entity reinserts AUX. This is not a second PID 1 wake.
        assert key == '__enqueue_entity' and self.masked()
        assert u.reg_read(UC_ARM_REG_R0) == self.dest_rq + CFS
        assert u.reg_read(UC_ARM_REG_R1) == AUX + SE
        self.steps.append('reinsert')

    def observe(self, u, addr, size, key):
        if not self.local:
            return super().observe(u, addr, size, key)
        rd, rq = self.rd, self.dest_rq
        a, b, c = (u.reg_read(r) for r in (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2))
        stack = u.reg_read(UC_ARM_REG_SP) & ~8191
        assert rd(stack + 20) == 0 and rd(rq + CPU) == 0
        if key == 'pick_next_task_fair':
            assert a == rq and rd(rq + CURR) == AUX and stack == AUX_TI
            assert self.masked() and rd(rq + 8) == 0 and rd(rq + 12) == AUX
            assert rd(rq + NR) == 2 and rd(INIT) == rd(AUX) == 0
            for task in (INIT, AUX):
                assert rd(task + ON_RQ) == rd(task + QUEUED) == 1
        elif key == 'set_next_entity':
            assert a == rq + CFS and b + 8 == rd(rq + LEFT)
        elif key == 'picked':
            assert a in (AUX, INIT) and rd(rq + CURRENT) == a + SE
            assert rd(rq + CURR) == AUX and rd(a + PID) == PIDS[a]
            self.selected = a
        elif key == 'e470s_slot_stamp':
            assert rd(rq + CURR) == self.selected == INIT
            assert (a, b, c) in ((PICK, ord('S'), 0), (RUN, ord('R'), 0), (WAIT, ord('W'), 0))
            assert stack == (AUX_TI if a == PICK else TI)
            assert self.masked() == (a == PICK)
            if a == WAIT:
                assert self.events[-1] == 'return'
            key = chr(b) + '0'
        elif key == '__switch_to':
            assert (a, b, c) == (AUX, AUX_TI, TI) and self.masked()
            assert rd(rq + CURR) == INIT and rd(rq + SWITCHES) == 2
            self.cell(PICK, True, b'S0')
            self.cell(RUN, False, b'R0')
        elif key == 'restored':
            assert a == AUX and stack == TI and self.masked()
            assert tuple(u.reg_read(r) for r in SAVED) == self.saved
            assert rd(TI + 12) == INIT and rd(rq + CURR) == INIT
        elif key == 'finish_task_switch':
            assert (a, b) == (rq, AUX) and stack == TI and self.masked()
        elif key == 'e470s_exec_switched':
            assert stack == TI and not self.masked() and rd(AUX + ON_CPU) == 0
            assert rd(rq + 8) == 0xffffffff and rd(INIT + ON_CPU) == 1
        self.steps.append(key)

    def unconsumed(self):
        rd, rq = self.rd, self.dest_rq
        assert self.changes == [(INIT, AUX)] and rd(rq + CURR) == AUX
        assert self.obj == self.original and rd(self.obj) == 1 and self.writes == [(0, 1)]
        assert rd(INIT + ON_CPU) == 0 and rd(INIT + ON_RQ) == 1
        assert rd(rq + LEFT) == INIT + NODE and rd(AUX_TI + 4) == 1
        assert self.marks() == BEFORE and self.events == ['wait', 'block', 'signal']
        self.node_state(True)
        self.cells(False, False)
        self.cell(WAIT, False, b'W0')

    def resume(self, interval):
        u, s, rd, rq = self.u, self.s, self.rd, self.dest_rq
        assert rd(SD + 60) == MC_FLAGS and rd(s['sysctl_sched_wake_to_idle']) == 0
        assert self.picks == [0] and self.moves == [] and rd(TI + 20) == 0
        self.original = self.obj
        self.unconsumed()
        self.saved = struct.unpack('<10I', u.mem_read(TI + 28, 40))
        self.watch_return()
        self.local = True
        # Recover the actual incumbent from the source rq, not from the
        # requested migration CPU. Its preempt count is 1 at the switch tail.
        self.setup_cpu0(rd(rd(rq + CURR) + STACK))
        assert rd(INIT + VRUNTIME) == HIGH and rd(AUX + VRUNTIME) == LOW
        assert rd(rq + CLOCK) == rd(rq + CLOCK_TASK) == HIGH and not rd(self.usage)
        # END is already saved in the original sched_exec call chain. Let
        # either caller stop the VM and verify the observed return PC.
        for pc in (END, AUX_RETURN):
            hook(u, pc, lambda vm, *_: vm.emu_stop(), 'return')
        for elapsed in range(0, HIGH - LOW + interval, interval):
            # The inherited update_rq_clock fixture is stationary. Supply
            # both clocks, never vruntime, task state, TIF flags or a winner.
            for field in (CLOCK, CLOCK_TASK):
                u.mem_write(rq + field, struct.pack('<Q', HIGH + elapsed))
            self.steps.clear()
            self.selected = None
            u.reg_write(UC_ARM_REG_LR, AUX_RETURN)
            staying = LOW + elapsed < HIGH
            self.execute(s['schedule_preempt_disabled'], AUX_RETURN if staying else END)
            assert rd(AUX + VRUNTIME) == LOW + elapsed and rd(self.usage) == elapsed
            assert rd(INIT + VRUNTIME) == HIGH
            prefix = ['schedule_preempt_disabled', 'schedule', '__schedule',
                      'reinsert', 'pick_next_task_fair', 'set_next_entity', 'picked']
            if staying:
                assert self.selected == AUX and self.steps == prefix
                assert u.reg_read(UC_ARM_REG_SP) == AUX_TI + TOP
                self.unconsumed()
                continue
            assert self.selected == INIT and self.steps == prefix + [
                'curr', 'S0', '__switch_to', 'restored', 'finish_task_switch',
                'e470s_exec_switched', 'R0', 'W0']
            break
        else:
            raise AssertionError('no local switch in the fixture window')
        assert self.changes == [(INIT, AUX), (AUX, INIT)]
        assert rd(rq + CURR) == INIT and rd(rq + LEFT) == AUX + NODE
        assert rd(rq + 8) == 0xffffffff and rd(rq) & 0xffff == rd(rq) >> 16
        assert u.reg_read(UC_ARM_REG_SP) == TI + TOP and not self.masked()
        assert not rd(TI + 4) and rd(TI + 20) == 0 and rd(s['slot_pick']) == 1
        assert self.events == ['wait', 'block', 'signal', 'remove', 'out', 'return']
        assert self.obj is None and self.writes == [(0, 1), (1, 0)] and self.wakes == 1
        assert self.marks() == BEFORE + [('S8_SWITCH', 0), ('S8_WAIT_OUT', 0), ('S6_STOP_RET', 0)]
        assert not rd(s['exec_lost']) and not rd(s['slot_live']) and not rd(s['e470s_sampling'])
        for index, pair in ((PICK, b'S0'), (RUN, b'R0'), (WAIT, b'W0')):
            self.cell(index, True, pair)
        assert rd(self.rq + CURR) == TASK and not rd(self.rq + NR)
        assert self.sent == [TIMER] and not self.moves and not self.drains
        return elapsed


def run(raw, symbols):
    s = checked_symbols(raw, symbols)
    for interval in (10000000, 6000000):
        stops = []
        for mode in (2, 3):
            for veto in range(3):
                probe = Local()
                rows = exercise(raw, s, 'fixed', mode, 2, veto_probe=True,
                                count_fixed=True, reject_entry=True, deadlines=probe,
                                idle_veto=veto)
                assert rows == [(veto, list(range(veto)))]
                stops.append(probe.resume(interval))
        assert len(stops) == 6 and len(set(stops)) == 1
        print('PASS', len(stops), 'synthetic interval', interval, 'ns, prior AUX returns',
              stops[0] // interval, 'per trial, exec target 2, wake 0,',
              'AUX retained before S0/R0/W0, done 0->1->0, S8_WAIT_OUT=0, S6_STOP_RET=0')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('image', type=Path)
    parser.add_argument('system_map', type=Path)
    args = parser.parse_args()
    if not __debug__:
        parser.error('assertions required')
    run(args.image.read_bytes(), args.system_map.read_bytes())
