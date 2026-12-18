#!/usr/bin/env python3
"""INT59/60 ARM S1 proxy rollback, pending-list and retry comparison.

Use the linked regulator core, aggregation, SMD request, ACK tasklet and
completion. The consumer, initial votes, SMD packets, IRQ timing, allocation,
notifier sinks, printk and sleepable locks are fixtures. No hardware writes.
"""
import argparse
import struct
from hashlib import sha256
from pathlib import Path

import unicorn as uc
from unicorn.arm_const import (UC_ARM_REG_R0 as R0, UC_ARM_REG_R1 as R1,
                               UC_ARM_REG_R2 as R2, UC_ARM_REG_PC, UC_ARM_REG_LR)

from check_cluster_votes import D, END
from check_int55_reader import BOOT, RECOVERY
from check_int56_phase import MARK, RING, parse
from check_int57_rpm_trace import ACK, RecordingRoute
from check_rpm_route import NODE, REQ, pinned

READER60 = '64714643bafdc111a49b4b09fd21078daee86acf6b84ab964354ceffb291714d'
REG, DEV, CON, OPS, TEXT, RPM, AO, OTHER, SO = [D + 0x40000 + i * 4096 for i in range(9)]
HI, LO = 1050000, 675000  # synthetic votes, no claims about physical voltage
SW, UV = b'swen', b'uv'
DISABLE, UNVOTE = 'e470s_s1_disable', 'e470s_s1_unvote'


class S1(RecordingRoute):
    def run_call(self, start):
        self.u.emu_start(start, END, count=250000)

    def setup(self, shared=False):
        u = self.u
        u.mem_map(RING + 4096, 8192)  # room for three complete transactions
        u.mem_map(REG, 9 * 4096)
        self.commands, self.effects, self.locks = [], [], set()
        self.mode, self.park, self.changes = 'ok', False, []
        for name in ('mutex_lock', 'mutex_unlock', 'blocking_notifier_call_chain',
                     'platform_driver_register'):
            u.hook_add(uc.UC_HOOK_CODE, self.fake, name, begin=self.s[name], end=self.s[name])
        u.hook_add(uc.UC_HOOK_MEM_WRITE, self.observe, begin=ACK, end=ACK+3)
        assert not self.call(0, 'rpm_smd_regulator_driver_init')

        def put(p, *v):
            u.mem_write(p, struct.pack('<' + 'I' * len(v), *v))

        # Same GCC 4.8 layouts as check_vote, retain a real cached KVP pair.
        u.mem_write(TEXT, b'8841_s1_ao\0smpb\0')
        put(REG+52, DEV)
        put(REG+20, HI, HI, 1)
        put(DEV, AO)
        put(DEV+8, 1)
        put(DEV+28, REG+4, REG+4)
        put(REG+4, DEV+28, DEV+28)
        put(DEV+560, CON)
        put(DEV+652, AO)
        put(CON, TEXT, LO, HI)
        put(CON+28, 9)
        put(AO, TEXT)
        put(AO+20, OPS)
        for off, op in ((4, 'set_voltage'), (16, 'get_voltage'), (36, 'disable'), (40, 'is_enabled')):
            put(OPS+off, self.s['rpm_vreg_'+op])
        put(AO+96, DEV, RPM)
        links = [RPM+144, AO+104, OTHER+104, SO+104]
        for i, link in enumerate(links):
            put(link, links[(i+1) % len(links)], links[i-1])
        put(AO+112, 1)
        put(AO+120, 1, HI)
        put(OTHER+112, 0x101)
        put(OTHER+120, int(shared))
        put(SO+112, 0x100)
        put(SO+124, LO)
        put(RPM, 1, HI)
        put(RPM+64, 3)
        put(RPM+72, int(shared), LO)
        put(RPM+72+64, 3)
        put(RPM+152, TEXT+11, 1, 0)
        put(RPM+236, 1, REQ, RPM+768)
        put(REQ, 0, 0, 0, 0, 0x62706d73, 1, 0, REQ+128, 2, 2, REQ+256, 256)
        for idx, (key, val) in enumerate(((SW, 1), (UV, HI))):
            slot = REQ+192+idx*4
            put(REQ+128+idx*16, int.from_bytes(key, 'little'), 4, slot, 0)
            put(slot, val)

    def observe(self, u, kind, addr, size, value, unused):
        assert size == 4 and self.allocated
        old = self.rd(addr)
        if old != value:
            self.changes.append((old, value))

    def fake(self, u, addr, size, name):
        a, b, c = (u.reg_read(reg) for reg in (R0, R1, R2))
        result = 0
        if name in ('platform_driver_register', 'blocking_notifier_call_chain', 'printk'):
            pass
        elif name == 'mutex_lock':
            assert a not in self.locks
            self.locks.add(a)
        elif name == 'mutex_unlock':
            self.locks.remove(a)
        elif name in ('kmem_cache_alloc_trace', '__kmalloc'):
            if (c if name == 'kmem_cache_alloc_trace' else a) == 4:
                result = REQ + 208
            elif self.mode == 'alloc':
                self.effects.append('alloc-failed')
            else:
                assert not self.allocated
                self.allocated = True
                self.effects.append('allocated')
                u.mem_write(NODE, bytes(64))
                result = NODE
        elif name == 'kfree':
            if a == NODE:
                self.effects.append('free')
                assert self.allocated
                self.allocated = False
            else:
                assert a in (REQ+192, REQ+196)
        elif name == 'smd_write':
            assert bytes(u.mem_read(b+16, 4)) == b'smpb' and self.rd(b+20) == 1
            assert self.rd(b+12) == 0 and c == 28 + self.rd(b+24)
            kvp = []
            for pos in range(b+28, b+c, 12):
                assert self.rd(pos+4) == 4
                kvp.append((bytes(u.mem_read(pos, 4)).rstrip(b'\0'), self.rd(pos+8)))
            self.commands.append((self.rd(b+8), kvp))
            result = {'failed': -14, 'short': 0}.get(self.mode, c)
        elif name == 'wait_for_completion':
            assert a == ACK and self.allocated
            if self.park and not self.rd(a):
                self.park = False
                u.emu_stop()
            return
        else:
            return super().fake(u, addr, size, name)
        u.reg_write(R0, result & 0xffffffff)
        u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))

    def invoke(self, op, mode, mid=None):
        self.mode, self.park = mode, mid is not None
        self.effects, self.commands, self.changes, self.completions = [], [], [], []
        ret = self.call(0, op, REG, park=self.park)
        if mid is not None:
            assert not self.park and self.commands[0][0] == mid
            self.irq(mid + 900)
            assert self.rd(ACK) == 0 and not self.completions
            self.irq(mid)
            assert self.rd(ACK) == 1 and self.completions == [0]
            ret = self.call(0, None)
            assert self.changes == [(0, 1), (1, 0)]
        assert not self.locks and not self.held
        assert not self.rd(self.s['s1_id']) and not self.rd(self.s['s1_request'])
        pending = self.call(0, 'msm_rpm_waiting_for_ack')
        assert pending == int(self.allocated) == int(self.rd(self.head) != self.head)
        return struct.unpack('<i', struct.pack('<I', ret))[0], pending

    def state(self):
        return tuple(self.rd(a) for a in (DEV+8, AO+120, REG+28, RPM))

    def success(self, op, mid, payload):
        assert self.invoke(op, 'ok', mid) == (0, 0)
        assert self.commands == [(mid, payload)]
        assert self.effects == ['allocated', 'free']
        assert self.observed[-2:] == [('MATCH', mid), ('WOKE', mid)]


class Proxy(S1):
    """Drive the actual late initcall, including its unconditional unvote."""

    def fake(self, u, addr, size, name):
        arg = u.reg_read(R0)
        if name == UNVOTE:
            self.mode = 'ok'  # Only the disable operation receives the injected failure.
            self.completions = []
            return
        if name == 'regulator_put' or (name == 'kfree' and arg == self.node):
            self.dispose.append((name, arg))
            u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))
        else:
            super().fake(u, addr, size, name)

    def remove(self, mode, fixed):
        self.node, self.dispose = SO + 512, []
        self.setup()
        head = self.s['proxy_consumer_list']
        self.u.mem_write(head, struct.pack('<2I', self.node, self.node))
        self.u.mem_write(self.node, struct.pack('<7I', head, head, REG, 1, HI, HI, 0))
        put = self.s['regulator_put']
        self.u.hook_add(uc.UC_HOOK_CODE, self.fake, 'regulator_put', begin=put, end=put)
        vote = self.s[UNVOTE]
        self.u.hook_add(uc.UC_HOOK_CODE, self.fake, UNVOTE, begin=vote, end=vote)
        self.mode = mode
        self.park = True
        self.call(0, 'regulator_proxy_consumer_remove_all', park=True)
        if mode == 'ok':
            assert self.commands == [(148, [(SW, 0)])]
            self.irq(148)
            self.park = True
            self.call(0, None, park=True)
        expected = [(UV, LO)]
        if mode == 'short' and not fixed:
            expected.insert(0, (SW, 0))
        assert self.commands[-1] == (149, expected)
        assert len(self.commands) == (1 if mode == 'alloc' else 2)
        assert not self.park and self.rd(ACK) == 0
        self.irq(149)
        assert not self.call(0, None)
        assert self.changes == [(0, 1), (1, 0)] * (2 if mode == 'ok' else 1)
        assert not self.allocated and not self.held and not self.locks
        assert not self.call(0, 'msm_rpm_waiting_for_ack')
        assert self.dispose == [('regulator_put', REG), ('kfree', self.node)]
        assert self.rd(head) == self.rd(head+4) == head
        n = self.rd(RING+4)
        log = bytes(self.u.mem_read(RING+8, n))
        rc = 0 if mode == 'ok' else -12
        assert log.index(b' P7_S1_DIS_RET rc=%d\n' % rc) < log.index(b' P7_S1_VOTE_RET rc=0\n')
        print('PASS proxy remove_all', mode, 'disable', rc, 'vote 0', self.commands)


def check(boot, version, reader):
    raw, symbols = pinned(boot, version)
    fixed = version in ('60', '61')
    for fault in (('ok', 'short', 'alloc', 'failed') if fixed else ('ok', 'short')):
        Proxy(raw, symbols).remove(fault, fixed)
    off, drop = [(SW, 0)], [(UV, LO)]
    alive, inactive = (1, 1, 1, 1), (0, 0, 0, 0)

    def fresh(shared=False):
        vm = S1(raw, symbols)
        vm.setup(shared)
        assert vm.state() == alive
        return vm

    def trace(vm, rc, locked):
        end = vm.rd(RING + 4)
        assert 0 < end < 12288 - 8 and not vm.rd(symbols['rpm_lost'])
        buf = bytes(vm.u.mem_read(RING + 8, end))
        assert (b' P9_LOCKED rc=148\n' in buf) == locked
        assert b' P8_A_ACK_RET rc=%d\n' % rc in buf
        if fixed:
            prefix = b''.join(
                f'\nE470D1 3.10.84-e470s-dsi-boot6 id={len(BOOT):08x} {tag} rc=0\n'.encode()
                for tag in ('PRE_IRQ', 'BEGIN', MARK[version]))
            row = parse(reader, BOOT + prefix + buf + RECOVERY, version)
            assert row['frame'] == 'absent' and not row['loss_observed']

    vm = fresh()
    vm.success(DISABLE, 148, off)
    trace(vm, 0, True)
    assert vm.state() == inactive
    vm.success(UNVOTE, 149, drop)
    assert vm.state() == inactive

    vm = fresh(True)
    assert vm.invoke(DISABLE, 'ok') == (0, 0)
    assert not vm.commands and not vm.effects
    assert vm.state() == (0, 0, 0, 1)
    vm.success(UNVOTE, 148, drop)
    assert vm.state() == (0, 0, 0, 1)
    print('PASS serial disable/unvote, shared active vote, unrelated ACK before match')

    for mode in ('alloc', 'failed', 'short'):
        vm = fresh()
        result = vm.invoke(DISABLE, mode)
        trace(vm, result[0], False)
        print(version, mode, 'return, pending', result, vm.effects, vm.commands)
        if not fixed and mode != 'short':
            assert result == (0, int(mode == 'failed')) and vm.state() == inactive
            assert vm.commands == [(148, off)]
            assert vm.effects == (['allocated'] if mode == 'failed' else ['alloc-failed'])
            continue
        assert result == (-12, 0) and vm.state() == alive
        assert vm.commands == ([] if mode == 'alloc' else [(148, off)])
        assert vm.effects == (['alloc-failed'] if mode == 'alloc' else ['allocated', 'free'])
        # The proxy continues to its voltage operation on a failed disable.
        vm.success(UNVOTE, 149, drop if fixed else off + drop)
        print(version, mode, 'following transaction', vm.commands)
        assert vm.state() == alive
        if fixed:
            # An independent, explicit retry by the test, not a new kernel retry.
            vm = fresh()
            assert vm.invoke(DISABLE, mode) == (-12, 0)
            vm.success(DISABLE, 149, off)
            assert vm.state() == inactive
            vm.success(UNVOTE, 150, drop)
            assert vm.state() == inactive

    if fixed:
        for mode in ('alloc', 'failed', 'short'):
            vm = fresh()
            vm.success(DISABLE, 148, off)
            assert vm.invoke(UNVOTE, mode) == (-12, 0)
            assert vm.state() == inactive and vm.rd(RPM+4) == HI
            vm.success(UNVOTE, 150, drop)
            assert vm.state() == inactive and vm.rd(RPM+4) == LO
        print('PASS no unsent disable, error rollback, voltage-only failure and explicit retries')
    else:
        print('KNOWN INT59 false success, orphan waiter and stale disable reproduced')


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('int59', type=Path)
    cli.add_argument('int60', type=Path)
    cli.add_argument('reader60', type=Path)
    args = cli.parse_args()
    if not __debug__:
        cli.error('assertions required')
    assert sha256(args.reader60.read_bytes()).hexdigest() == READER60
    MARK['60'] = 'I60_97D2918F'
    check(args.int59, '59', None)
    check(args.int60, '60', args.reader60)
