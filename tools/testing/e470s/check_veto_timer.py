#!/usr/bin/env python3
"""CPU2 deadline handling after a PM veto, using linked ARM code.

Time, clock devices, IRQ delivery and the final event handler are fixtures.
The broadcast scan, pending/force decisions, programming, SGI send/receive
and callback selection execute on ARM. No real interrupts or power changes.
"""
import argparse
import json
from pathlib import Path
import struct
import zlib

import unicorn as uc
from unicorn.arm_const import (
    UC_ARM_REG_CPSR, UC_ARM_REG_CP_REG, UC_ARM_REG_PC, UC_ARM_REG_LR,
    UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_SP,
)
from check_idle_abort import D, END, offset
from check_pc_balance import BC_EVT, LOCAL_EVT, exercise
from check_vboard import digest, extract

# Post-INT50 test kernel, built from 9f7c45ccc73. The changes through
# fd934436a53 touch only tests and documentation. Never use a Boot image.
RAW = 'f30b245c62715552b958a0e50b68ce5ebf7d9ea8696a56a4a38760d0a6cd477e'
MAP = '3066f586ca654a2931d1c4ca263a193f85480cc5e1b034c68bb211ddc635faec'
MAX = (1 << 63) - 1
IFACE, PEER = D + 0x2000, D + 0x1b800
SET_NEXT, HANDLER = D + 0x3a00, D + 0x3b00
CASES = ('pending', 'past', 'equal', 'future', 'none')


class Deadlines:
    def __init__(self, case, fault=None):
        self.case, self.fault = case, fault
        self.pause_for_send = case == 'pending'
        self.hits = []

    def deadline(self, dev):
        return struct.unpack('<Q', self.u.mem_read(dev + 16, 8))[0]

    def write_time(self, addr, value):
        self.u.mem_write(addr, struct.pack('<Q', value))

    def install(self, u, s, rd, wr, other):
        self.u, self.s, self.rd, self.wr, self.other = u, s, rd, wr, other
        self.pending = s['pending_ipi'] + offset(2)
        self.peer_due = 1000000000 if other else MAX
        if other:
            assert other == 2
            wr(s['tick_cpu_device'] + offset(1), PEER)
            wr(s['tick_cpu_device'] + offset(1) + 4, 1)
            wr(PEER + 48, 1)  # CPU1 is still delegated
            self.write_time(PEER + 16, self.peer_due)
        self.write_time(BC_EVT + 16, self.peer_due)
        wr(BC_EVT, s['tick_handle_oneshot_broadcast'])
        wr(LOCAL_EVT, HANDLER)
        wr(LOCAL_EVT + 60, s['tick_broadcast'])
        for dev in (LOCAL_EVT, BC_EVT):
            wr(dev + 4, SET_NEXT)
            self.write_time(dev + 24, 2000000000)
            self.write_time(dev + 32, 1)  # 1 ns per tick, mult=1, shift=0
        wr(s['smp_cross_call'], s['gic_raise_softirq'])
        wr(s['gic_data'] + 4, D)
        wr(s['gic_data'] + 8, IFACE)
        u.mem_write(s['gic_cpu_map'], bytes([1, 2, 4, 8]))
        u.hook_add(uc.UC_HOOK_MEM_WRITE, self.bank, begin=D, end=IFACE + 16)
        for key, addr in [('next', SET_NEXT), ('callback', HANDLER)] + [
                (k, s[k]) for k in ('irq_enter', 'irq_exit', 'tick_receive_broadcast',
                                    'tick_program_event', 'handle_IPI')]:
            u.hook_add(uc.UC_HOOK_CODE, self.trace, key, begin=addr, end=addr)

    def bank(self, u, kind, addr, size, value, unused):
        if addr == D + 0xf00:  # SGIR, CPU0 -> CPU2, IPI_TIMER
            assert size == 4 and value == (4 << 16) | 1
            self.tx += 1
        if addr == IFACE + 16:
            assert size == 4 and value == 1
            self.rx.append('EOI')
            self.wr(IFACE + 12, 1023)

    def trace(self, u, addr, size, key):
        a, b = u.reg_read(UC_ARM_REG_R0), u.reg_read(UC_ARM_REG_R1)
        assert u.reg_read(UC_ARM_REG_CPSR) & 128
        if key == 'next':
            assert b in (LOCAL_EVT, BC_EVT)
            assert self.now + a == self.deadline(b)
            self.programs[b].append(self.now + a)
        elif key == 'tick_program_event':
            self.rearms += 1
            return
        else:
            self.rx.append(key)
            if key in ('handle_IPI', 'tick_receive_broadcast'):
                return
            if key == 'callback':
                assert a == LOCAL_EVT and self.now >= self.due
                self.write_time(a + 16, MAX)  # no follow-up requested
        u.reg_write(UC_ARM_REG_R0, 0)
        u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))

    def call(self, addr, cpu, arg, stack=None):
        # Interrupts run on isolated stacks, sharing the actual masks and
        # clock devices. Keep the interrupted CPU2 register frame intact.
        u = self.u
        saved = u.context_save()
        if stack is None:
            stack = D + (0x4000 if cpu == 0 else 0x6000)
        self.wr(stack + 4, 1)
        self.wr(stack + 20, cpu)
        u.reg_write(UC_ARM_REG_CPSR, 0xd3)
        u.reg_write(UC_ARM_REG_CP_REG, (15, 0, 0, 13, 0, 0, 4, offset(cpu)))
        u.reg_write(UC_ARM_REG_SP, stack + 8128)
        u.reg_write(UC_ARM_REG_LR, END)
        u.reg_write(UC_ARM_REG_R0, arg)
        u.emu_start(addr, END, count=10000)
        assert u.reg_read(UC_ARM_REG_PC) == END
        u.context_restore(saved)

    def masks(self):
        return tuple(self.rd(self.s['tick_broadcast_' + k + '_mask'])
                     for k in ('oneshot', 'pending', 'force'))

    def on_refusal(self):
        # Stopped in the simulated notifier, before CPU_PM_ENTER_FAILED.
        # CPU2's local clock has already been shut down by the real ENTER.
        assert self.masks() == (self.other | 4, 0, 0)
        assert self.rd(LOCAL_EVT + 48) == 1
        assert self.deadline(BC_EVT) == min(self.due, self.peer_due)
        assert not self.refused
        self.refused = True
        if self.case == 'future':
            self.now += (self.due - self.now) // 2
        elif self.case != 'none':
            self.now = self.due + int(self.case == 'past')
        if self.pause_for_send:
            self.u.emu_stop()

    def broadcast(self):
        assert self.deadline(BC_EVT) <= self.now
        self.call(self.rd(BC_EVT), 0, BC_EVT)
        assert self.deadline(BC_EVT) == self.peer_due

    def interleave(self):
        self.broadcast()
        assert self.tx == 1 and self.rd(self.pending) == 2
        assert self.masks() == (self.other | 4, 4, 0)

    def check_restored(self):
        # Also checked after each successful retry, including the last.
        assert self.rd(self.pending) == 0 and self.deadline(LOCAL_EVT) == MAX
        assert self.masks() == (self.other, 0, 0)
        assert self.deadline(BC_EVT) == self.peer_due
        if self.other:
            assert self.rd(self.s['tick_cpu_device'] + offset(1)) == PEER
            assert self.deadline(PEER) == self.peer_due and self.rd(PEER + 48) == 1
            assert self.rd(self.s['pending_ipi'] + offset(1)) == 0

    def run(self, start, clock, delay, stop=END):
        u = self.u
        self.now = clock
        self.due = MAX if self.case == 'none' else clock + delay
        self.tx = self.rearms = 0
        self.rx, self.refused = [], False
        self.programs = {LOCAL_EVT: [], BC_EVT: []}
        self.check_restored()
        self.write_time(LOCAL_EVT + 16, self.due)
        u.emu_start(start, stop, count=20000)
        assert self.refused
        deferred = self.case == 'pending'
        if self.pause_for_send:
            resume = u.reg_read(UC_ARM_REG_PC)
            assert resume != stop
            self.interleave()
            u.emu_start(resume, stop, count=20000)
        assert u.reg_read(UC_ARM_REG_PC) == stop and not self.rx
        force = self.case in ('past', 'equal')
        local = self.case == 'future'
        assert self.masks() == (self.other, 0, 4 if force else 0)
        assert self.rearms == int(local)
        assert self.programs[LOCAL_EVT] == ([self.due] if local else [])
        assert self.rd(LOCAL_EVT + 48) == 3
        assert self.deadline(LOCAL_EVT) == self.due
        if self.due != MAX:
            self.now = max(self.now, self.due)
        # Dispatch only from actual programming observed above. Exercise
        # both orders of the stale broadcast and local IRQ at the same time.
        devices = [LOCAL_EVT, BC_EVT]
        if len(self.hits) % 2:
            devices.reverse()
        for dev in devices:
            if self.programs[dev] and self.deadline(dev) <= self.now:
                assert self.programs[dev][-1] == self.deadline(dev)
                if dev == BC_EVT:
                    self.broadcast()
                else:
                    self.call(self.rd(dev), 2, dev)
        assert self.tx == int(force or deferred)
        self.deliver(local)
        bc = [self.due] if self.due != MAX else []
        assert self.programs[BC_EVT] == bc + ([self.peer_due] if self.other and bc else [])
        self.hits.append(self.rx.count('callback'))
        return self.now

    def deliver(self, local):
        assert self.rd(self.pending) == self.tx * 2
        for _ in range(0 if self.fault == 'drop' else self.tx):
            self.wr(IFACE + 12, 1)
            self.call(self.s['gic_handle_irq'], 2, D + 0xb000)
        if self.fault == 'duplicate':
            self.call(self.rd(LOCAL_EVT), 2, LOCAL_EVT)
        assert self.rx.count('callback') == int(self.due != MAX), 'handler count'
        want = ['EOI', 'handle_IPI', 'irq_enter', 'tick_receive_broadcast',
                'callback', 'irq_exit'] if self.tx else (['callback'] if local else [])
        assert self.rx == want, self.rx


def checked_symbols(raw, symbols):
    if digest(raw) != RAW or digest(symbols) != MAP:
        raise ValueError('expected the pinned post-INT50 ARM kernel and map')
    pins = json.loads(Path(__file__).with_name('vboard_int50.json').read_text())
    assert digest(zlib.decompress(raw.split(b'IKCFG_ST', 1)[1], 31)) == pins['config']
    s = extract(raw)
    print('ARM', digest(raw))
    return s


def run(raw, symbols):
    s = checked_symbols(raw, symbols)

    def check(timer, mode, peer):
        rows = exercise(raw, s, 'fixed', mode, peer, veto_probe=True,
                        count_fixed=True, reject_entry=True, deadlines=timer)
        assert len(rows) == len(timer.hits) == 6

    for case in CASES:
        total = []
        for mode in (2, 3):
            for peer in (0, 2):
                timer = Deadlines(case)
                check(timer, mode, peer)
                total.extend(timer.hits)
        assert total == [int(case != 'none')] * 24
        print('PASS', case, 'callbacks', sum(total), 'vetoes', len(total), 'retries', 12)
    for case, fault in [('pending', 'drop'), ('future', 'duplicate')]:
        try:
            check(Deadlines(case, fault), 3, 2)
        except AssertionError as error:
            if error.args != ('handler count',):
                raise
            print('PASS rejected modeled', fault)
        else:
            raise AssertionError(fault)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('image', type=Path)
    parser.add_argument('system_map', type=Path)
    args = parser.parse_args()
    if not __debug__:
        parser.error('assertions required')
    run(args.image.read_bytes(), args.system_map.read_bytes())
