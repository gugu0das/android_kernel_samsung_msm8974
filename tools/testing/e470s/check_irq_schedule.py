#!/usr/bin/env python3
"""Follow CPU2 through ARM IRQ return after a PM veto, Unicorn 2.1.4.

Use the fixed post-INT50 ARM and System.map pins. Each trial owns a new
machine. Never consume NEED_RESCHED in the fixture. Stop before task choice.
"""
import argparse
from itertools import permutations
from pathlib import Path
import struct

import unicorn as uc
from unicorn.arm_const import (
    UC_ARM_REG_CPSR, UC_ARM_REG_CP_REG, UC_ARM_REG_PC, UC_ARM_REG_LR,
    UC_ARM_REG_R0, UC_ARM_REG_SP, UC_CPU_ARM_CORTEX_A15,
)
from check_idle_abort import BASE, D, END, IDLE, TASK, offset
from check_pc_balance import LOCAL_EVT, exercise
from check_timer_resched import Mixed, TIMER, RESCHED, NEED_RESCHED
from check_veto_timer import Deadlines, checked_symbols

FRAME = D + 0x3c00
MASK = 128
REGS = list(range(UC_ARM_REG_R0, UC_ARM_REG_R0 + 13)) + [
    UC_ARM_REG_SP, UC_ARM_REG_LR, UC_ARM_REG_CPSR]


class ReturnPath(Mixed):
    def __init__(self, case, send, receive, split=False):
        super().__init__(case, send, receive)
        self.split = split
        self.route = []
        self.raised = False
        self.flag = NEED_RESCHED if RESCHED in send else 0

    def install(self, u, s, rd, wr, other):
        super().install(u, s, rd, wr, other)
        u.hook_add(uc.UC_HOOK_MEM_WRITE, self.flags, begin=IDLE, end=IDLE + 3)
        wr(s['handle_arch_irq'], s['gic_handle_irq'])
        self.tick = s['tick_cpu_sched'] + offset(2)
        for key in ('__irq_svc', 'gic_handle_irq', 'svc_preempt',
                    'preempt_schedule_irq', 'preempt_schedule', 'schedule', '__schedule',
                    'tick_nohz_idle_exit',
                    'schedule_preempt_disabled', 'tick_nohz_idle_enter',
                    'rcu_idle_enter', 'rcu_idle_exit', 'arch_cpu_idle_prepare',
                    'arch_cpu_idle_enter', 'arch_cpu_idle_exit'):
            addr = s[key]
            u.hook_add(uc.UC_HOOK_CODE, self.boundary, key, begin=addr, end=addr)

    def flags(self, u, kind, addr, size, value, unused):
        # CPU writes only. The base fixture's host-side flag reset is
        # replaced in after_delivery, with state checked again at the stop.
        assert addr == IDLE and size == 4
        if value & NEED_RESCHED:
            assert self.flag
            self.raised = True
        else:
            assert not self.raised, 'request cleared before scheduler entry'

    def masked(self):
        return bool(self.u.reg_read(UC_ARM_REG_CPSR) & MASK)

    def boundary(self, u, addr, size, key):
        if key in ('schedule', '__schedule'):
            # emu_start ends before execution at the selected entry point.
            raise AssertionError(('premature scheduling', key))
        if key == 'preempt_schedule':
            # A preempt_enable() can test the request even with an outer
            # disable. Execute the kernel guard and forbid __schedule above.
            assert self.rd(IDLE + 4) or self.masked()
            return
        if key in ('__irq_svc', 'gic_handle_irq', 'svc_preempt', 'preempt_schedule_irq'):
            assert self.masked() and self.rd(IDLE) == self.flag
            self.route.append((key, self.rd(IDLE + 4)))
            return
        if key in ('tick_nohz_idle_exit', 'schedule_preempt_disabled'):
            assert not self.masked() and self.rd(IDLE) == NEED_RESCHED
            assert self.rd(IDLE + 4) == 1
            assert self.rd(self.tick + 88) == int(key == 'tick_nohz_idle_exit')
            self.route.append(key)
            return  # run both functions, including the preempt count decrement
        if key == 'tick_nohz_idle_enter':
            # inidle=1, idle_active=0, tick_stopped=0 at modeled IRQ exit.
            self.wr(self.tick + 88, 1)
            assert not self.rd(self.tick + 92) and not self.rd(self.tick + 108)
        elif key in ('rcu_idle_exit', 'arch_cpu_idle_exit'):
            assert not self.masked() and self.rd(IDLE) == self.flag
            self.route.append(key)
        u.reg_write(UC_ARM_REG_R0, 0)
        u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))

    def execute(self, begin, end, *, count=30000):
        try:
            self.u.emu_start(begin, end, count=count)
        except uc.UcError as error:
            raise RuntimeError((hex(self.u.reg_read(UC_ARM_REG_PC)), self.route)) from error
        pc = self.u.reg_read(UC_ARM_REG_PC)
        assert pc == end, (hex(pc), hex(end), self.route)

    def exception(self, count):
        # As in check_idle_return, supply only the vector stub's three words.
        # The live SVC stack, exception save/restore and return are ARM code.
        u, s = self.u, self.s
        resume = u.reg_read(UC_ARM_REG_PC)
        saved = [u.reg_read(r) for r in REGS]
        assert saved[-1] & 0x9f == 0x13
        assert self.raised == bool(self.flag)
        assert self.rd(IDLE + 4) == count and self.rd(IDLE) == self.flag
        u.mem_write(FRAME, struct.pack('<III', saved[0], resume, saved[-1]))
        u.reg_write(UC_ARM_REG_CPSR, saved[-1] | MASK)
        u.reg_write(UC_ARM_REG_R0, FRAME)
        if count == 0 and self.flag:
            self.execute(s['__irq_svc'], s['__schedule'])
            assert self.route == [(name, 0) for name in (
                '__irq_svc', 'gic_handle_irq', 'svc_preempt', 'preempt_schedule_irq')]
            assert self.rd(IDLE + 4) == 0x40000000  # PREEMPT_ACTIVE
            assert not self.masked() and self.rd(IDLE) == self.flag
            return
        self.execute(s['__irq_svc'], resume)
        assert saved == [u.reg_read(r) for r in REGS]
        assert self.rd(IDLE + 4) == count and self.rd(IDLE) == self.flag
        self.route.append('return')

    def dispatch(self):
        self.exception(1)

    def groups(self):
        return [(k,) for k in self.receive] if self.split else [self.receive]

    def after_delivery(self):
        assert self.rd(IDLE) == self.flag and not self.masked()

    def check_restored(self):
        Deadlines.check_restored(self)
        assert self.rd(self.peer) == 1 << 4

    def run(self, start, clock, delay):
        u, s = self.u, self.s
        assert start == s['cpuidle_idle_call']
        u.reg_write(UC_ARM_REG_CPSR, 0x53)
        self.execute(s['cpu_startup_entry'], start)
        assert self.masked() and self.rd(IDLE) == 0 and self.rd(IDLE + 4) == 1
        # Common exit after scheduler-state cleanup on this linked driver.
        lpm = s['lpm_cpuidle_enter']
        end = min(a for a in s.values() if a > lpm)
        resume = max(a for a in range(lpm, end, 4) if self.rd(a) == 0xf1080080) + 4
        clock = super().run(start, clock, delay, stop=resume)
        assert u.reg_read(UC_ARM_REG_PC) == resume
        assert self.route == [('__irq_svc', 1), ('gic_handle_irq', 1), 'return'] * len(self.groups())
        if not self.flag:
            # A second visit may reuse a block already translated by Unicorn.
            u.hook_add(uc.UC_HOOK_CODE, lambda vm, *_: vm.emu_stop(),
                       begin=start, end=start)
        self.execute(resume, s['schedule'] if self.flag else start)
        return clock

    def check_destination(self):
        tail = ['rcu_idle_exit', 'arch_cpu_idle_exit']
        if self.flag:
            tail += ['tick_nohz_idle_exit', 'schedule_preempt_disabled']
        assert self.route == [('__irq_svc', 1), ('gic_handle_irq', 1), 'return'] * len(self.groups()) + tail
        assert self.rd(IDLE) == self.flag
        assert self.rd(IDLE + 4) == int(not self.flag)
        assert self.masked() == (not self.flag)
        assert self.rd(self.tick + 88) == int(not self.flag)
        target = 'schedule' if self.flag else 'cpuidle_idle_call'
        assert self.u.reg_read(UC_ARM_REG_PC) == self.s[target]


def svc_control(raw, s, kind):
    """Separate synthetic preemptible SVC context, never the idle thread."""
    u = uc.Uc(uc.UC_ARCH_ARM, uc.UC_MODE_ARM)
    u.ctl_set_cpu_model(UC_CPU_ARM_CORTEX_A15)
    u.mem_map(0xc0000000, 0x2000000)
    u.mem_write(BASE, raw)
    u.mem_map(D, 0x20000)

    def rd(p):
        return struct.unpack('<I', u.mem_read(p, 4))[0]

    def wr(p, value):
        u.mem_write(p, struct.pack('<I', value))

    wr(s['nr_cpu_ids'], 4)
    wr(rd(s['cpu_online_mask']), 15)
    for i in range(4):
        wr(s['__per_cpu_offset'] + 4 * i, offset(i))
        wr(s['__cpu_logical_map'] + 4 * i, i)
    wr(TASK + 4, IDLE)
    wr(IDLE + 12, TASK)
    wr(IDLE + 20, 2)
    wr(s['tick_cpu_device'] + offset(2), LOCAL_EVT)
    wr(s['tick_cpu_device'] + offset(2) + 4, 1)
    u.reg_write(UC_ARM_REG_CPSR, 0x53)
    u.reg_write(UC_ARM_REG_CP_REG, (15, 0, 0, 13, 0, 0, 4, offset(2)))
    u.reg_write(UC_ARM_REG_SP, IDLE + 8128)
    u.reg_write(UC_ARM_REG_PC, END)
    m = ReturnPath('none', (kind,), (kind,))
    m.install(u, s, rd, wr, 0)
    m.sent, m.rx, m.observed, m.queue = [], [], [], [kind, 1023]
    m.tx = m.due = m.now = 0
    if kind == RESCHED:
        m.request()
    else:
        wr(D + 0x3d00, 4)
        m.call(s['tick_broadcast'], 0, D + 0x3d00)
    assert m.sent == [kind] and rd(m.pending) == 1 << kind
    m.exception(0)
    assert m.observed == [(kind, 1 << kind), (1023, 0)]
    assert rd(m.pending) == 0
    if kind == TIMER:
        assert m.route == [('__irq_svc', 0), ('gic_handle_irq', 0), 'return']
        assert m.rx == [('EOI', TIMER), 'handle_IPI', 'irq_enter',
                        'tick_receive_broadcast', 'callback', 'irq_exit'], m.rx
    else:
        assert m.rx == [('EOI', RESCHED), 'handle_IPI', 'scheduler_ipi']
    print('PASS SVC count=0', m.route, 'pc', hex(u.reg_read(UC_ARM_REG_PC)))


def run(raw, symbols):
    s = checked_symbols(raw, symbols)
    for kind in (TIMER, RESCHED):
        svc_control(raw, s, kind)
    both = list(permutations((TIMER, RESCHED)))
    trials = [(case, tx, rx) for case in ('pending', 'equal') for tx in both for rx in both]
    trials += [('pending', (TIMER,), (TIMER,)), ('none', (RESCHED,), (RESCHED,))]
    returns = entries = repeats = 0
    for case, tx, rx in trials:
        total = 0
        for mode in (2, 3):
            for split in ((False, True) if len(rx) == 2 else (False,)):
                for veto in range(3):
                    m = ReturnPath(case, tx, rx, split)
                    rows = exercise(raw, s, 'fixed', mode, 2, veto_probe=True,
                                    count_fixed=True, reject_entry=True, deadlines=m,
                                    idle_veto=veto)
                    assert rows == [(veto, list(range(veto)))]
                    assert m.hits == [int(TIMER in tx)] and m.scheduled == [int(RESCHED in tx)]
                    returns += m.route.count('return')
                    entries += int(m.flag != 0)
                    repeats += int(m.flag == 0)
                    total += 1
        print('PASS', case, tx, rx, total, 'schedule' if m.flag else 'idle again')
    assert (returns, entries, repeats) == (156, 102, 6)
    print('PASS idle IRQ returns', returns, 'schedule entries', entries, 'idle again', repeats)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('image', type=Path)
    parser.add_argument('system_map', type=Path)
    args = parser.parse_args()
    if not __debug__:
        parser.error('assertions required')
    run(args.image.read_bytes(), args.system_map.read_bytes())
