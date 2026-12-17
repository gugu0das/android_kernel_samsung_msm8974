#!/usr/bin/env python3
"""Follow the pinned CPU2 idle IRQ fixture through a real ARM CFS choice.

Runqueue population, task eligibility, group membership, time and hardware
are inputs. No hook supplies a winner or modifies the scheduler's return.
"""
import argparse
from pathlib import Path
import struct
import zlib

import unicorn as uc
from unicorn.arm_const import (
    UC_ARM_REG_CPSR, UC_ARM_REG_CP_REG, UC_ARM_REG_PC, UC_ARM_REG_LR,
    UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R4, UC_ARM_REG_SP,
    UC_CPU_ARM_CORTEX_A15,
)

from check_idle_abort import BASE, D, END, IDLE, TASK, offset
from check_irq_schedule import ReturnPath
from check_pc_balance import MM, exercise
from check_sgi_window import CRC
from check_timer_resched import RESCHED, TIMER, NEED_RESCHED
from check_veto_timer import checked_symbols

# offsetof with the pinned ARM EABI config (FAIR_GROUP_SCHED, SCHEDSTATS).
NR, SWITCHES, CFS, CURR, RQ_IDLE, CPU = 16, 80, 88, 1176, 1180, 1272
CFS_NR, H_NR, LEFT, CURRENT, CFS_RQ = 96, 100, 132, 136, 220
STACK, ON_CPU, ON_RQ, CLASS, SE, NODE = 4, 24, 28, 48, 56, 64
QUEUED, VRUNTIME, TASK_CFS, PID, TGID = 84, 104, 348, 576, 580
INIT, PEER, AUX = D + 0x20000, D + 0x21000, D + 0x22000
THREAD = {INIT: D + 0x24000, PEER: D + 0x26000, AUX: D + 0x28000}
PIDS = {INIT: 1, PEER: 27, AUX: 39}
RING = D + 0x2a000
CELLS = RING + 8 + 128
PICK, RUN = 5, 6
TOP = 8128
LOW, HIGH = 1000000, 40000000
SAVED = list(range(UC_ARM_REG_R4, UC_ARM_REG_R4 + 8)) + [UC_ARM_REG_SP, UC_ARM_REG_PC]


def hook(u, address, callback, label):
    u.hook_add(uc.UC_HOOK_CODE, callback, label, begin=address, end=address)


def skip(u, addr, size, key):
    # No RCU housekeeping or changing rq clock in this fixture.
    u.reg_write(UC_ARM_REG_R0, 0)
    u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))


def unexpected(u, addr, size, key):
    raise AssertionError((key, hex(u.reg_read(UC_ARM_REG_LR))))


def call(u, addr, a, b):
    """Isolated sender stack. Never change interrupted CPU registers."""
    old = u.context_save()
    u.reg_write(UC_ARM_REG_CPSR, 0xd3)
    u.reg_write(UC_ARM_REG_CP_REG, (15, 0, 0, 13, 0, 0, 4, offset(0)))
    # D + 0x4000 holds the suspended CPU1 frame in the INT59 fixture.
    u.reg_write(UC_ARM_REG_SP, D + 0x2e000 + TOP)
    u.reg_write(UC_ARM_REG_LR, END)
    u.reg_write(UC_ARM_REG_R0, a)
    u.reg_write(UC_ARM_REG_R1, b)
    u.emu_start(addr, END, count=10000)
    assert u.reg_read(UC_ARM_REG_PC) == END
    u.context_restore(old)


def queue(u, s, rd, wr, cpu, current, entries, *, threads=THREAD):
    """Flat root CFS group. Supply accounting, leave tree construction to ARM."""
    rq = s['runqueues'] + offset(cpu)
    assert rd(rq) == 0 and rd(rq + LEFT) == 0
    wr(rq, 1)  # fixture owns rq while creating entities
    wr(rq + CPU, cpu)
    assert rd(rq + CURR) == current
    wr(rq + RQ_IDLE, TASK)
    wr(rq + CFS_RQ, rq)
    wr(rq + 236, s['root_task_group'])
    wr(rq + NR, len(entries))
    wr(rq + CFS_NR, len(entries))
    wr(rq + H_NR, len(entries))
    wr(rq + CFS, 1024 * len(entries))
    wr(rq + 1200, HIGH)
    wr(rq + 1208, HIGH)
    link = rq + 1280  # rq.cfs_tasks list head
    for task, vruntime in entries:
        thread = threads[task]
        wr(thread + 12, task)
        wr(thread + 20, cpu)
        wr(task + STACK, thread)
        wr(task + PID, PIDS[task])
        wr(task + TGID, PIDS[task])
        wr(task + CLASS, s['fair_sched_class'])
        wr(task + 428, s['root_task_group'])
        wr(task + 448, 15)
        for field in (32, 36, 40):
            wr(task + field, 120)  # SCHED_NORMAL, nice 0
        wr(task + ON_CPU, int(task == current))
        wr(task + ON_RQ, 1)
        wr(task + QUEUED, 1)
        wr(task + SE, 1024)
        wr(task + TASK_CFS, rq + CFS)
        wr(task + VRUNTIME, vruntime)
        wr(link, task + 76)
        wr(task + 80, link)
        link = task + 76
        if task == current:
            wr(rq + CURRENT, task + SE)
            wr(task + 88, HIGH)  # exec_start matches rq clock
        else:
            call(u, s['__enqueue_entity'], rq + CFS, task + SE)
    wr(link, rq + 1280)
    wr(rq + 1284, link)
    wr(rq, 0)
    call(u, s['__raw_spin_lock_init'], rq, 0)
    assert rd(rq + 4) == 0xdead4ead and rd(rq + 8) == 0xffffffff
    return rq


def saved_frame(raw, s, outgoing):
    """Generate this candidate's suspended kernel stack in a separate VM.

    CPU0 switches away from a running CFS task with higher vruntime. Stop
    immediately after __switch_to saves the registers. Reuse only the stack
    and thread_info, not this machine's rq, task accounting or locks.
    """
    u = uc.Uc(uc.UC_ARCH_ARM, uc.UC_MODE_ARM)
    u.ctl_set_cpu_model(UC_CPU_ARM_CORTEX_A15)
    u.mem_map(0xc0000000, 0x2000000)
    u.mem_write(BASE, raw)
    u.mem_map(D, 0x30000)

    def rd(p):
        return struct.unpack('<I', u.mem_read(p, 4))[0]

    def wr(p, value):
        u.mem_write(p, struct.pack('<I', value))

    for key in ('rcu_note_context_switch', 'update_rq_clock',
                'debug_smp_processor_id', 'sched_clock'):
        hook(u, s[key], skip, key)  # synthetic CPU 0, constant time
    for key in ('printk', '__schedule_bug', 'spin_bug', 'dump_stack'):
        hook(u, s[key], unexpected, key)
    wr(s['nr_cpu_ids'], 4)
    wr(rd(s['cpu_online_mask']), 15)
    for i in range(4):
        wr(s['__per_cpu_offset'] + i * 4, offset(i))
    stack = THREAD[outgoing]
    wr(outgoing + 536, MM)
    wr(MM + 40, 2)
    wr(s['runqueues'] + offset(0) + CURR, outgoing)
    rq = queue(u, s, rd, wr, 0, outgoing, [(outgoing, HIGH), (AUX, LOW)])
    u.reg_write(UC_ARM_REG_CPSR, 0x53)
    u.reg_write(UC_ARM_REG_CP_REG, (15, 0, 0, 13, 0, 0, 4, offset(0)))
    u.reg_write(UC_ARM_REG_SP, stack + TOP)
    u.reg_write(UC_ARM_REG_LR, END)
    stop = s['__switch_to'] + 8
    assert rd(stop - 4) == 0xe8ac6ff0  # stmia ip!, {r4-r11, sp, lr}
    try:
        u.emu_start(s['schedule'], stop, count=30000)
    except uc.UcError as error:
        raise RuntimeError(hex(u.reg_read(UC_ARM_REG_PC))) from error
    assert u.reg_read(UC_ARM_REG_PC) == stop, hex(u.reg_read(UC_ARM_REG_PC))
    assert rd(rq + CURR) == AUX and u.reg_read(UC_ARM_REG_R0) == outgoing
    assert rd(stack + 60) == u.reg_read(UC_ARM_REG_SP)
    assert rd(stack + 64) == u.reg_read(UC_ARM_REG_LR)
    assert rd(stack + 4) == 2 and rd(stack) == 0
    assert rd(stack + 12) == outgoing and rd(stack + 20) == 0
    return bytes(u.mem_read(stack, 8192))


class Selection:
    """Shared CFS and context checks for linked ReturnPath fixtures."""

    def configure_choice(self, frames, entries, window):
        self.frames, self.entries = frames, entries
        self.live = window != 'closed'
        self.close_at_pick = window == 'close-after-pick'
        self.picking = False
        self.steps = []
        self.selected = None

    def install(self, u, s, rd, wr, other):
        super().install(u, s, rd, wr, other)
        u.mem_map(INIT, 0x10000)
        wr(TASK + CLASS, s['idle_sched_class'])
        wr(TASK + ON_CPU, 1)
        self.rq = s['runqueues'] + offset(2)
        wr(self.rq + CURR, TASK)  # start on the idle thread
        curr = self.rq + CURR
        u.hook_add(uc.UC_HOOK_MEM_WRITE, self.changed, begin=curr, end=curr + 3)
        wr(MM + 40, 2)
        self.install_window(u, s, wr)
        hook(u, s['rcu_note_context_switch'], skip, 'rcu')
        for key in ('pick_next_task_fair', 'set_next_entity', 'e470s_slot_stamp',
                    '__switch_to', 'finish_task_switch', 'e470s_exec_switched'):
            hook(u, s[key], self.observe, key)
        # The inlined pick_next_task receives the class result in r0.
        self.result = s['__schedule'] + 0x228
        assert rd(self.result) == 0xe1a09000
        hook(u, self.result, self.observe, 'picked')
        self.install_frames()

    def install_frames(self):
        for task, _ in self.entries:
            self.u.mem_write(THREAD[task], self.frames[task])
            assert self.rd(THREAD[task] + 12) == task
        self.watch_return()

    def watch_return(self):
        u, s, rd = self.u, self.s, self.rd
        # Common saved return PC, produced by the BL in __schedule.
        resume, = {rd(THREAD[t] + 64) for t, _ in self.entries}
        assert resume == s['__schedule'] + 0x568
        assert rd(s['__switch_to'] + 0x38) == 0xe894aff0
        hook(u, resume, self.observe, 'restored')

    def boundary(self, u, addr, size, key):
        if self.picking and key in ('schedule', '__schedule'):
            assert u.reg_read(UC_ARM_REG_SP) & ~8191 == IDLE
            assert self.rd(IDLE) == NEED_RESCHED and not self.masked()
            self.steps.append(key)
            return
        super().boundary(u, addr, size, key)

    def flags(self, u, kind, addr, size, value, unused):
        if not self.picking:
            return super().flags(u, kind, addr, size, value, unused)
        assert self.steps[-1] == 'picked' and self.masked()
        assert size == 4 and value == 0 and self.rd(IDLE) == NEED_RESCHED
        self.steps.append('clear')

    def changed(self, u, kind, addr, size, value, unused):
        assert self.steps[-1] == 'clear' and self.rd(addr) == TASK
        assert u.reg_read(UC_ARM_REG_PC) == self.s['__schedule'] + 0x268
        assert self.masked() and size == 4 and value == self.selected
        assert self.rd(IDLE) == 0
        self.steps.append('curr')

    def cells(self, picked, ran):
        for index, pair, present in ((PICK, b'S2', picked), (RUN, b'R2', ran)):
            token = zlib.crc32(bytes([index]) + pair, CRC) & 0xffffff
            cell = bytes(self.u.mem_read(CELLS + index * 8, 8))
            want = pair + b'%06x' % token if present else b'........'
            assert cell == want, (index, cell)

    def observe(self, u, addr, size, key):
        rd, rq = self.rd, self.rq
        a, b, c = (u.reg_read(r) for r in (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2))
        stack = u.reg_read(UC_ARM_REG_SP) & ~8191
        if key == 'pick_next_task_fair':
            assert a == rq and rd(rq + CURR) == TASK and rd(rq + CPU) == 2
            assert rd(rq + 8) == 2 and rd(rq + 12) == TASK and self.masked()
            assert rd(IDLE) == NEED_RESCHED and rd(rq + NR) == len(self.entries)
            for task, runtime in self.entries:
                assert rd(task) == 0 and rd(task + ON_RQ) == rd(task + QUEUED) == 1
                assert rd(task + CLASS) == self.s['fair_sched_class']
                assert rd(task + VRUNTIME) == runtime and rd(task + 32) == 120
                assert rd(task + 440) == 0 and rd(task + ON_CPU) == 0
                assert rd(task + 448) & (1 << 2) and rd(THREAD[task] + 20) == 2
                assert rd(task + STACK) == THREAD[task] and rd(task + SE) == 1024
        elif key == 'set_next_entity':
            assert a == rq + CFS and b + 8 == rd(rq + LEFT)
        elif key == 'picked':
            self.selected = a
            assert a in dict(self.entries) and rd(rq + CURRENT) == a + SE
            assert rd(rq + CURR) == TASK and rd(IDLE) == NEED_RESCHED
            assert rd(a + PID) == PIDS[a] and rd(THREAD[a] + 20) == 2
        elif key == 'e470s_slot_stamp':
            assert self.live and self.selected == INIT and rd(rq + CURR) == INIT
            assert (a, b, c) in ((PICK, ord('S'), 2), (RUN, ord('R'), 2))
            assert stack == (IDLE if a == PICK else THREAD[INIT])
            assert self.masked() == (a == PICK)
            key = 'S2' if a == PICK else 'R2'
        elif key == '__switch_to':
            assert (a, b, c) == (TASK, IDLE, THREAD[self.selected])
            assert rd(rq + CURR) == self.selected and stack == IDLE
            assert self.masked() and rd(self.selected + ON_CPU) == 1
            assert rd(rq + SWITCHES) == 1
            self.cells(self.live and self.selected == INIT, False)
        elif key == 'restored':
            assert stack == THREAD[self.selected] and self.masked()
            actual = tuple(u.reg_read(reg) for reg in SAVED)
            assert actual == struct.unpack_from('<10I', self.frames[self.selected], 28)
            assert rd(stack + 20) == 2 and rd(stack + 12) == self.selected
            assert rd(rq + CURR) == self.selected and a == TASK
        elif key == 'finish_task_switch':
            assert (a, b) == (rq, TASK) and stack == THREAD[self.selected]
            assert self.masked() and rd(stack + 12) == self.selected
        elif key == 'e470s_exec_switched':
            assert not self.masked() and stack == THREAD[self.selected]
            assert rd(stack + 12) == self.selected and rd(stack + 20) == 2
            assert rd(TASK + ON_CPU) == 0 and rd(rq + 8) == 0xffffffff
        self.steps.append(key)

    def check_choice(self, expected):
        u, s, rd = self.u, self.s, self.rd
        assert u.reg_read(UC_ARM_REG_PC) == s['schedule']
        self.check_requests()
        assert not self.steps
        self.picking = True
        # Only ARM instructions choose a task and consume NEED_RESCHED.
        if self.close_at_pick:
            self.execute(u.reg_read(UC_ARM_REG_PC), s['__switch_to'])
            assert self.steps[-1] == 'S2' and rd(s['e470s_sampling']) == 1
            self.cells(True, False)
            # A synthetic end of sampling on another CPU, not a real wrap.
            call(u, s['e470s_slot_end'], 0, 0)
            assert rd(s['slot_live']) == rd(s['e470s_sampling']) == 0
        self.execute(u.reg_read(UC_ARM_REG_PC), END)
        assert self.selected == rd(self.rq + CURR) == expected, 'unexpected winner'
        assert u.reg_read(UC_ARM_REG_SP) == THREAD[expected] + TOP
        assert rd(THREAD[expected] + 4) == 0 and not self.masked()
        assert rd(self.rq + 8) == 0xffffffff and rd(TASK + ON_CPU) == 0
        assert rd(self.rq) & 0xffff == rd(self.rq) >> 16
        assert rd(expected + ON_CPU) == 1 and rd(expected + 536) == MM
        remaining = [task + NODE for task, _ in self.entries if task != expected]
        assert rd(self.rq + LEFT) == (remaining[0] if remaining else 0)
        marked = self.live and expected == INIT
        want = ['schedule', '__schedule', 'pick_next_task_fair', 'set_next_entity',
                'picked', 'clear', 'curr']
        if marked:
            want.append('S2')
        want += ['__switch_to', 'restored', 'finish_task_switch']
        if self.live and not self.close_at_pick:
            want.append('e470s_exec_switched')
        if marked and not self.close_at_pick:
            want.append('R2')
        assert self.steps == want, self.steps
        self.cells(marked, marked and not self.close_at_pick)
        assert rd(s['e470s_sampling']) == int(self.live and not marked)
        assert rd(s['slot_pick']) == (3 if marked else 0)


class Choice(Selection, ReturnPath):
    def __init__(self, frames, entries, window, reverse):
        pair = (TIMER, RESCHED)
        super().__init__('pending', pair, pair[::-1] if reverse else pair, reverse)
        self.configure_choice(frames, entries, window)

    def install_window(self, u, s, wr):
        wr(s['ring'], RING)
        wr(RING, 0x4d474f4c)
        wr(s['slot_crc'], CRC)
        wr(s['slot_at'], 128)
        u.mem_write(CELLS, b'.' * 96)
        # Model an open sampling window or the same boot with it closed.
        # Do not inject PICK, RUN, a completion or a chosen task.
        wr(s['slot_live'], int(self.live))
        wr(s['e470s_sampling'], int(self.live))

    def interleave(self):
        rq = queue(self.u, self.s, self.rd, self.wr, 2, TASK, self.entries)
        assert self.rq == rq
        super().interleave()

    def check_requests(self):
        assert self.hits == [1] and self.scheduled == [1]


def run(raw, symbols):
    s = checked_symbols(raw, symbols)
    frames = {p: saved_frame(raw, s, p) for p in (INIT, PEER)}
    cases = [
        ('only-init', [(INIT, LOW)], INIT, 'open'),
        ('absent', [(PEER, LOW)], PEER, 'open'),
        ('peer-first', [(INIT, HIGH), (PEER, LOW)], PEER, 'open'),
        ('init-first', [(INIT, LOW), (PEER, HIGH)], INIT, 'open'),
        ('closed', [(INIT, LOW)], INIT, 'closed'),
        ('close-after-pick', [(INIT, LOW)], INIT, 'close-after-pick'),
    ]
    for name, entries, expected, window in cases:
        n = 0
        orders = (entries, entries[::-1]) if len(entries) > 1 else (entries,)
        for order in orders:
            for mode in (2, 3):
                for reverse in (False, True):
                    for veto in range(3):
                        probe = Choice(frames, order, window, reverse)
                        rows = exercise(raw, s, 'fixed', mode, 2, veto_probe=True,
                                        count_fixed=True, reject_entry=True, deadlines=probe,
                                        idle_veto=veto)
                        assert rows == [(veto, list(range(veto)))]
                        probe.check_choice(expected)
                        n += 1
        assert n == 12 * len(orders)
        print('PASS', name, n, 'PID', PIDS[expected], 'S2', 'S2' in probe.steps,
              'R2', 'R2' in probe.steps, 'stack restored')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('image', type=Path)
    parser.add_argument('system_map', type=Path)
    args = parser.parse_args()
    if not __debug__:
        parser.error('assertions required')
    run(args.image.read_bytes(), args.system_map.read_bytes())
