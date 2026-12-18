#!/usr/bin/env python3
"""INT60: run adjacent built-in late initcalls from the S1 proxy to clock entry.

Start inside kernel_init_freeable, after any earlier consumers, with one
synthetic S1 AO proxy. Use the original ARM dispatch table, cleanup and
recorders. Supply CPU2 SMD interrupts at CPU0's wait entries. This is not
a full boot, a measurement of the rails or a test of clock release.
"""
import argparse
from hashlib import sha256
from pathlib import Path
import re
import struct

import unicorn as uc
from unicorn.arm_const import (UC_ARM_REG_CP_REG, UC_ARM_REG_CPSR, UC_ARM_REG_LR,
                               UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1,
                               UC_ARM_REG_R2, UC_ARM_REG_R4,
                               UC_ARM_REG_R5, UC_ARM_REG_R6, UC_ARM_REG_SP)

from check_cluster_votes import offset
from check_int55_reader import BOOT, RECOVERY
from check_int56_phase import MARK, RING, parse
from check_int57_rpm_trace import ACK
from check_int59_late import READER61
from check_int60_order import ENTRY, Order, verify_sequence
from check_int60_s1 import (DEV, DISABLE, HI, LO, READER60, REG, RPM, SO,
                            SW, UNVOTE, UV)
from check_rpm_route import NODE, REQ, STACK, pinned

CLOCK = 'clock_late_init'


class Chain(Order):
    def fake(self, u, addr, size, name):
        # Execute regulator_put and _regulator_put. Observe sysfs
        # unlink and frees as sinks, without a real filesystem or allocator.
        if name == 'sysfs_remove_link':
            assert u.reg_read(UC_ARM_REG_R0) == DEV+120
            assert u.reg_read(UC_ARM_REG_R1) == self.supply
            self.unlinks += 1
            u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))
            return
        if name == 'kfree' and u.reg_read(UC_ARM_REG_R0) in (REG, self.supply):
            self.frees.append(u.reg_read(UC_ARM_REG_R0))
            u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))
            return
        super().fake(u, addr, size, name)

    def observe_call(self, u, addr, size, name):
        assert self.core == 0 and STACK < u.reg_read(UC_ARM_REG_SP) < STACK + 8192
        arg = u.reg_read(UC_ARM_REG_R0)
        if name in (ENTRY, CLOCK):
            assert u.reg_read(UC_ARM_REG_LR) == self.s['do_one_initcall'] + 0xb8
        if name == 'regulator_set_voltage':
            assert u.reg_read(UC_ARM_REG_R1) == 0
            assert u.reg_read(UC_ARM_REG_R2) == 0x7fffffff
        if name == 'regulator_put':
            assert (self.rd(REG+20), self.rd(REG+24)) == (LO, HI)
            assert self.state() == (int(self.nack),) * 4
            assert self.rd(RPM+4) == LO and self.rd(DEV+12) == 1
        self.events.append((name, arg))

    def start(self, nack):
        u, s = self.u, self.s
        self.nack, self.cut, self.rc = nack, None, -22 if nack else 0
        self.delivered = self.slicing = False
        self.node, self.supply = SO + 512, SO + 640
        self.events, self.frees, self.dispose = [], [], []
        self.setup()
        self.wr(DEV+12, 1)  # open_count, distinct from use_count
        self.wr(REG, SO+1024)  # non-null device for sysfs link removal
        self.wr(REG+32, self.supply)
        self.unlinks = 0
        u.mem_write(self.supply, b'8841_s1_ao\0')
        head = s['proxy_consumer_list']
        u.mem_write(head, struct.pack('<2I', self.node, self.node))
        u.mem_write(self.node, struct.pack('<7I', head, head, REG, 1, HI, HI, 0))
        assert self.state() == (1,) * 4 and self.rd(RPM+4) == HI
        assert not (self.rd(s['proxy_consumers_removed']) & 1)
        for name in (UNVOTE, 'sysfs_remove_link'):
            u.hook_add(uc.UC_HOOK_CODE, self.fake, name, begin=s[name], end=s[name])
        for name in ('do_builtin_initcall', 'do_one_initcall', ENTRY,
                     DISABLE, UNVOTE, 'regulator_set_voltage',
                     'regulator_put', '_regulator_put', CLOCK):
            u.hook_add(uc.UC_HOOK_CODE, self.observe_call, name, begin=s[name], end=s[name])
        # Only the initial loop cursor is supplied. The next table lookup,
        # indirect calls and their return paths run in the pinned image.
        self.slot = s['__initcall_regulator_proxy_consumer_remove_all7s']
        assert self.slot == s['__initcall_start'] + (0x362-1)*4
        assert self.slot+4 == s['__initcall_clock_late_init7s']
        assert (self.rd(self.slot), self.rd(self.slot+4)) == (s[ENTRY], s[CLOCK])
        level = s['initcall_levels'] + 7*4
        assert self.rd(level) <= self.slot < self.slot+4 < self.rd(level+4)
        loop = s['kernel_init_freeable'] + 0x194
        assert self.rd(loop) == 0xe5952004  # ldr r2, [r5, #4]
        self.core = 0
        self.wr(STACK+4, 0)
        self.wr(STACK+12, REQ+1024)
        self.wr(STACK+20, 0)
        u.reg_write(UC_ARM_REG_CP_REG, (15, 0, 0, 13, 0, 0, 4, offset(0)))
        u.reg_write(UC_ARM_REG_CPSR, 0x13)
        u.reg_write(UC_ARM_REG_SP, STACK+8128)
        u.reg_write(UC_ARM_REG_R4, 7)
        u.reg_write(UC_ARM_REG_R5, level)
        u.reg_write(UC_ARM_REG_R6, self.slot)
        return loop

    def run_to(self, start, stop):
        u = self.u
        try:
            u.emu_start(start, stop, count=400000)
        except uc.UcError:
            print('pc/lr', *(hex(u.reg_read(r)) for r in (UC_ARM_REG_PC, UC_ARM_REG_LR)))
            raise
        return u.reg_read(UC_ARM_REG_PC)

    def exercise_chain(self, nack, finish):
        u, s = self.u, self.s
        start = self.start(nack)
        wait = s['wait_for_completion']
        end = s[CLOCK] + 0x18  # after the first diagnostic, before printk
        inputs = [(148, [(SW, 0)]), (149, [(UV, LO)])]
        for i, (mid, _) in enumerate(inputs):
            self.park = True
            assert self.run_to(start, end) == wait and not self.park
            assert self.commands == inputs[:i+1] and not self.rd(ACK)
            assert self.rd(self.head) == NODE and self.rd(NODE+8) == mid
            if i:
                assert self.delivered and self.state() == (int(nack),) * 4
                if not finish:
                    break
            saved = u.context_save()
            self.irq(mid)
            assert self.rd(ACK) == 1 and self.unlocked(s['msm_rpm_data']+44)
            u.context_restore(saved)
            self.core = 0
            start = u.reg_read(UC_ARM_REG_PC)
            assert start == wait

        calls = [('do_builtin_initcall', self.slot), ('do_one_initcall', s[ENTRY]),
                 (ENTRY, s[ENTRY]), (DISABLE, REG), (UNVOTE, REG),
                 ('regulator_set_voltage', REG)]
        assert self.events == calls, self.events
        head = s['proxy_consumer_list']
        if finish:
            assert self.run_to(start, end) == end
            assert self.events == calls + [('regulator_put', REG), ('_regulator_put', REG),
                                           ('do_builtin_initcall', self.slot+4),
                                           ('do_one_initcall', s[CLOCK]), (CLOCK, s[CLOCK])]
            assert self.unlinks == 1
            assert not self.rd(s['s1_device']) and not self.rd(s['s1_owner'])
            assert self.frees == [self.supply, REG] and self.dispose == [('kfree', self.node)]
            for p in (head, DEV+28, self.head):
                assert self.rd(p) == self.rd(p+4) == p
            assert self.rd(DEV+12) == 0 and self.rd(DEV+8) == int(nack)
            assert not self.allocated and not self.held and not self.locks
            assert self.effects == ['allocated', 'free'] * 2
            assert self.changes == [(0, 1), (1, 0)] * 2
        else:
            # No reply to the voltage request within this test. Stop at
            # schedule_timeout entry with a live waiter, not at expiry.
            timeout = s['schedule_timeout']
            assert self.run_to(start, timeout) == timeout
            assert u.reg_read(UC_ARM_REG_R0) == 0x7fffffff
            q = ACK+20
            node = self.rd(q)
            assert STACK < node < STACK+8192 and self.rd(q+4) == node
            assert self.rd(node) == self.rd(node+4) == q
            assert self.rd(node-8) == self.rd(STACK+12)
            assert not self.rd(ACK) and self.rd(NODE+8) == 149
            assert self.allocated and self.rd(head) == self.node
            assert self.rd(s['s1_device']) == DEV and self.rd(s['s1_owner']) == self.rd(STACK+12)
            assert self.rd(DEV+12) == 1 and not self.unlinks
            assert not self.frees and not self.dispose
            assert self.events == calls and self.changes == [(0, 1), (1, 0)]
        assert self.rd(s['proxy_consumers_removed']) & 1
        n = self.rd(RING+4)
        assert 0 < n < 12288-8 and not self.rd(s['rpm_lost'])
        return bytes(u.mem_read(RING+8, n))


def check(boot, reader, ver='60'):
    assert sha256(reader.read_bytes()).hexdigest() == {'60': READER60, '61': READER61}[ver]
    image, syms = pinned(boot, ver)
    prefix = b''.join(
        f'\nE470D1 3.10.84-e470s-dsi-boot6 id={len(BOOT):08x} {tag} rc=0\n'.encode()
        for tag in ('PRE_IRQ', 'BEGIN', MARK[ver]))
    for finish in (True, False):
        for nack in (False, True):
            vm = Chain(image, syms)
            trace = vm.exercise_chain(nack, finish)
            tags = [(k.decode(), int(v)) for k, v in re.findall(rb' (\w+) rc=(-?\d+)\n', trace)]
            steps = [('P7_S1_USERS_PRE', 1), ('P7_S1_DIS_IN', 0),
                     ('P7_S1_DIS_RET', vm.rc), ('P7_S1_USERS_POST', int(nack)),
                     ('P7_S1_VOTE_IN', 0)]
            assert trace.startswith(b'+362\n') and b'-363=' not in trace
            assert [v for k, v in tags if k == 'P8_A_ACK_IN'] == [148, 149]
            assert [v for k, v in tags if k == 'P8_A_ACK_RET'] == (
                [vm.rc, 0] if finish else [vm.rc])
            if finish:
                verify_sequence(tags, None, vm.rc)
                steps += [('P7_S1_VOTE_RET', 0), ('P7_S1_PUT_IN', 0),
                          ('P7_S1_PUT_OUT', 0), ('P7_UNLOCK_IN', 0),
                          ('P7_DONE', 0), ('C20_ENTER', 0)]
                assert b' P7_DONE rc=0\n-362=0\n+363\n' in trace
                assert trace.endswith(b' C20_ENTER rc=0\n')
            else:
                assert trace.endswith(b' P9_LOCKED rc=149\n')
                assert b'-362=' not in trace and b'+363' not in trace
            keep = ('P7_S1_', 'P7_UNLOCK', 'P7_DONE', 'C20_')
            assert [t for t in tags if t[0].startswith(keep)] == steps
            row = parse(reader, BOOT + prefix + trace + RECOVERY, ver)
            assert row['frame'] == 'absent' and not row['loss_observed']
            print('PASS disable', vm.rc, 'use_count', vm.rd(DEV+8),
                  'open_count', vm.rd(DEV+12), 'unvote',
                  'ACK -> C20_ENTER' if finish else 'pending -> wait node only')


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('int60', type=Path)
    cli.add_argument('reader60', type=Path)
    args = cli.parse_args()
    if not __debug__:
        cli.error('assertions required')
    check(args.int60, args.reader60)
