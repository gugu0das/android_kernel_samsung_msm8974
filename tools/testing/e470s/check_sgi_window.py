#!/usr/bin/env python3
"""E470S INT48/49/50 first-exec reschedule evidence, Unicorn 2.1.4.

Execute ARM instructions from Image and System.map. IRQ banks, CPU identity,
the destination thread, the clock and sleep return are inputs. The interrupt
callback is stubbed at scheduler_ipi. This cannot measure wake or residency.
"""
import argparse
from pathlib import Path
import struct
import zlib

import unicorn as uc
from unicorn.arm_const import (
    UC_ARM_REG_CPSR, UC_ARM_REG_CP_REG, UC_ARM_REG_LR, UC_ARM_REG_PC,
    UC_ARM_REG_R0, UC_ARM_REG_SP, UC_CPU_ARM_CORTEX_A15,
)
from check_cluster_votes import Cluster
from check_idle_abort import BASE, CL, D, REGS, offset

IFACE = D + 0x2000
STACK, TASK, THREAD, END = D + 0x8000, D + 0xb000, D + 0xc000, D + 0xf000
RING = D + 0x1c000
CELLS = RING + 8 + 128
CRC = 0x31415926


def arm(vm, s, wr, before):
    wr(s['ring'], RING)
    wr(RING, 0x4d474f4c)
    wr(s['slot_at'], 128)
    wr(s['slot_crc'], CRC)
    for name in ('slot_claims', 'e470s_rx_cpu'):
        wr(s[name], 0)
    if not before:
        wr(s['e470s_tx_cpu'], 0)
    vm.mem_write(CELLS, b'.' * 96)
    wr(s['slot_live'], 1)


def verify(vm, index, tag):
    raw = bytes(vm.mem_read(CELLS + 8 * index, 8))
    want = b'........'
    if tag:
        pair = tag.encode()
        token = zlib.crc32(bytes([index]) + pair, CRC) & 0xffffff
        want = pair + b'%06x' % token
    assert raw == want, (index, raw, want)


class IdleWindow(Cluster):
    def check_votes(self):
        if self.mode and max(self.mode.values()) < 2:
            # WFI and retention do not participate in cluster votes or
            # use the broadcast timer in this four-core fixture.
            assert not self.timers and self.rd(self.sync) == 0
            assert not any(self.rd(CL + 48 + 76 * i) for i in range(3))
            return
        super().check_votes()


def check(image, s, before, boundary=False):
    vm = uc.Uc(uc.UC_ARCH_ARM, uc.UC_MODE_ARM)
    vm.ctl_set_cpu_model(UC_CPU_ARM_CORTEX_A15)
    assert s['_text'] == BASE and len(image) < 0x1600000
    vm.mem_map(0xc0000000, 0x2000000)
    vm.mem_write(BASE, image)
    vm.mem_map(D, 0x20000)
    events = []

    def wr(addr, value):
        vm.mem_write(addr, struct.pack('<I', value))

    def rd(addr):
        return struct.unpack('<I', vm.mem_read(addr, 4))[0]

    def call(name, cpu, *args):
        wr(STACK + 20, cpu)
        wr(STACK + 4, 1)
        vm.reg_write(UC_ARM_REG_CPSR, 0xd3)
        vm.reg_write(UC_ARM_REG_CP_REG, (15, 0, 0, 13, 0, 0, 4, offset(cpu)))
        vm.reg_write(UC_ARM_REG_SP, STACK + 8128)
        vm.reg_write(UC_ARM_REG_LR, END)
        for reg, arg in zip(REGS, args):
            vm.reg_write(reg, arg)
        vm.emu_start(s[name], END, count=10000)
        assert vm.reg_read(UC_ARM_REG_PC) == END, (name, events)

    def trace(u, addr, size, name):
        if name == 'e470s_slot_stamp':
            events.append(('stamp', u.reg_read(UC_ARM_REG_R0)))
            return
        if name == 'handle_IPI':
            events.append(name)
            return
        if name == 'scheduler_ipi':
            events.append(name)
        u.reg_write(UC_ARM_REG_R0, 0)
        u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))

    def bank(u, kind, addr, size, value, unused):
        assert size == 4
        if addr == D + 0xf00:
            events.append(('SGIR', value))
        if addr == IFACE + 16:
            events.append(('EOI', value))
            wr(IFACE + 12, 1023)
        if addr == IFACE + 12 and kind == uc.UC_MEM_READ:
            events.append('IAR')

    for name in ('e470s_slot_stamp', 'uncached_logk', 'handle_IPI', 'scheduler_ipi'):
        vm.hook_add(uc.UC_HOOK_CODE, trace, name, begin=s[name], end=s[name])
    vm.hook_add(uc.UC_HOOK_MEM_WRITE | uc.UC_HOOK_MEM_READ, bank,
                begin=D, end=IFACE + 32)
    wr(s['nr_cpu_ids'], 4)
    wr(rd(s['cpu_online_mask']), 15)
    wr(s['smp_cross_call'], s['gic_raise_softirq'])
    wr(s['gic_data'] + 4, D)
    wr(s['gic_data'] + 8, IFACE)
    for i in range(4):
        wr(s['__per_cpu_offset'] + i * 4, offset(i))
        wr(s['__cpu_logical_map'] + i * 4, i)
        wr(s['runqueues'] + offset(i), 1)
    wr(TASK + 4, THREAD)

    def run(src, dst, mask, mode):
        arm(vm, s, wr, before)
        events.clear()
        vm.mem_write(s['gic_cpu_map'] + dst, bytes([mask]))
        wr(s['exec_resched_target'], 0 if mode == 'untraced' else TASK)
        pending = s['pending_ipi'] + offset(dst)
        wr(pending, 0)
        wr(THREAD + 20, dst)
        wr(THREAD, 2 if mode == 'pending' else 0)
        # Model a nonblank cell without suppressing the actual IPI.
        if mode == 'busy-tx' and not before:
            wr(CELLS + 64, 0x21212121)
        if boundary:
            # Fixed INT49 first-attempt inputs, not observed migration in this VM.
            call('e470s_slot_stamp', src, 0, ord('C'), src)
            call('e470s_slot_stamp', src, 1, ord('E'), dst)
        call('resched_task', src, TASK)
        if boundary:
            call('e470s_slot_stamp', src, 10, ord('4'), dst)
        assert rd(THREAD) & 2
        sent = src != dst and mode != 'pending'
        traced = mode != 'untraced'
        decision = 'D' if mode == 'pending' else 'T' if sent else 'L'
        verify(vm, 2, decision + str(dst) if traced else None)
        sgir = ('SGIR', (mask << 16) | 2)
        assert [e for e in events if e[0] == 'SGIR'] == ([sgir] if sent else [])
        assert rd(pending) == (4 if sent else 0)
        if not before:
            if sent and traced:
                assert events.index(sgir) < events.index(('stamp', 8))
            if mode == 'busy-tx':
                assert bytes(vm.mem_read(CELLS + 64, 8)) == b'!!!!....'
            else:
                target = ('Z' if not mask else 'X' if mask & (mask - 1)
                          else chr(64 + mask.bit_length()))
                verify(vm, 8, target + str(dst) if sent and traced else None)
        if mode == 'closed':
            call('e470s_slot_end', src, 0)
        if mode == 'busy-rx' and not before:
            wr(CELLS + 72, 0x21212121)
        deliver = sent and mask != 0 and mode != 'no-delivery'
        if deliver:
            stat = (src << 10) | 2
            wr(IFACE + 12, stat)
            call('gic_handle_irq', dst, D + 0xd000)
            assert events.count(('EOI', stat)) == events.count('scheduler_ipi') == 1
            assert events.index(('EOI', stat)) < events.index('handle_IPI')
            assert events.index('handle_IPI') < events.index('scheduler_ipi')
            assert rd(pending) == 0
        assert events.count('IAR') == (2 if deliver else 0)
        seen = deliver and traced and mode != 'closed'
        verify(vm, 3, 'H%d' % dst if seen else None)
        if not before:
            if seen:
                assert events.index(('EOI', stat)) < events.index(('stamp', 9))
                assert events.index(('stamp', 9)) < events.index('handle_IPI')
            if mode == 'busy-rx':
                assert bytes(vm.mem_read(CELLS + 72, 8)) == b'!!!!....'
            else:
                verify(vm, 9, chr(65 + src) + str(dst) if seen else None)
        assert rd(s['slot_writers']) == 0
        if boundary:
            for idx, tag in [(0, 'C0'), (1, 'E2'), (10, '42')]:
                verify(vm, idx, tag)
            for idx in [4, 5, 6, 7, 11]:
                verify(vm, idx, None)
            return bytes(vm.mem_read(CELLS, 96)), events.count('scheduler_ipi')

    if boundary:
        assert not before
        absent, no_irq = run(0, 2, 4, 'no-delivery')
        late, late_irq = run(0, 2, 4, 'closed')
        received, irq = run(0, 2, 4, 'normal')
        assert (no_irq, late_irq, irq) == (0, 1, 1)
        assert absent == late and received != late
        print('PASS CPU2 C0 E2 T2 C2 42: identical 96 bytes without IRQ and with '
              'dispatch after slot closure, distinct with live RX')
        return

    tests = [(src, dst, 1 << dst, 'normal') for src in range(4) for dst in range(4)]
    tests += [(0, 2, 4, m) for m in ('pending', 'untraced', 'closed',
                                    'no-delivery', 'busy-tx', 'busy-rx')]
    tests += [(0, 2, mask, 'no-delivery') for mask in (0, 5, 128)]
    for case in tests:
        run(*case)
    print('PASS ARM resched_task through SGIR and modeled IRQ dispatch', len(tests))

    returns = 0
    for idx in range(4):
        for ok in (True, False):
            c = IdleWindow(image, s, 'current', 15)
            arm(c.u, s, c.wr, before)
            c.enter(2, idx)
            c.wr(s['e470s_rx_cpu'], 3)
            verify(c.u, 11, None)
            c.leave(2, ok)
            tag = None if before else ('Y2' if ok else 'N2')
            verify(c.u, 11, tag)
            c.enter(2, idx)
            c.leave(2, not ok)
            verify(c.u, 11, tag)
            returns += 1
    print('PASS ARM first sleep return retained on opposite retry', returns)
    print('PASS SGI suite', 'INT48' if before else 'INT49+', len(tests) + returns)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('image', type=Path)
    parser.add_argument('symbols', type=Path)
    parser.add_argument('--before', action='store_true', help='INT48 control')
    a = parser.parse_args()
    if not __debug__:
        parser.error('assertions required')
    sym = {p[2]: int(p[0], 16) for p in
           (line.split() for line in a.symbols.read_text().splitlines()) if len(p) == 3}
    binary = a.image.read_bytes()
    assert (b'I48_60CD29E5' if a.before else b'I49_60CD29E5') in binary
    check(binary, sym, a.before)
