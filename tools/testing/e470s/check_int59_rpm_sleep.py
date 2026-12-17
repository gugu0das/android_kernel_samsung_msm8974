#!/usr/bin/env python3
"""INT59 S1: inject a response before, during or after ARM waiter dequeue.

Synthetic initial CFS state, peer frame, CPU timing, IRQ delivery and SMD
packet. The provider's caller, completion and saved stack stay in one VM.
"""
import argparse
from hashlib import sha256
from pathlib import Path
import struct

import unicorn as uc
from unicorn.arm_const import (
    UC_ARM_REG_CP_REG, UC_ARM_REG_CPSR, UC_ARM_REG_LR, UC_ARM_REG_PC,
    UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3,
    UC_ARM_REG_R4, UC_ARM_REG_R9, UC_ARM_REG_R10, UC_ARM_REG_SP,
)

from check_idle_abort import D, END, offset
from check_int55_reader import BOOT, RECOVERY
from check_int56_phase import MARK, parse
from check_int57_rpm_trace import ACK
from check_int59_late import READER59
from check_int59_rpm_return import DELIVERY, PREFIX, PROVIDER, REG, RETURN, Provider
from check_irq_pick import (
    CFS, CFS_NR, CURR, HIGH, H_NR, INIT, LOW, NR, ON_CPU, ON_RQ, PEER, QUEUED, SAVED,
    THREAD, TOP, call, hook, queue, saved_frame, skip, unexpected,
)
from check_rpm_route import DIST, REQ, STACK, pinned
from check_s7_return import after_bl

HEAD = ACK + 20
WAIT_LOCK, PI_LOCK = ACK + 4, INIT + 1096
GROUP, ACTIVE = D + 0x32000, D + 0x33000
PEER_TI = THREAD[PEER]
PEER_RETURN = END + 4
BLOCK = ['schedule_timeout', 'dequeue_task_fair', '__switch_to']
WAKE = BLOCK + ['try_to_wake_up', 'enqueue_task_fair']
RESUME = ['__switch_to', 'restored', 'list_del', 'wait-return']


class Sleeping(Provider):
    before_switch = BLOCK[:2]
    woken = WAKE

    def setup(self, frame):
        u, s, rd, wr = self.u, self.s, self.rd, self.wr
        u.mem_map(GROUP, 8192)
        self.core = 0
        # Route.call last used this synthetic stack for probe setup.
        # Start a new, preemptible process-context provider invocation.
        wr(STACK + 4, 0)
        for name in ('rcu_note_context_switch', 'update_rq_clock', 'sched_clock'):
            hook(u, s[name], skip, name)
        for name in ('__schedule_bug', 'dump_stack'):
            hook(u, s[name], unexpected, name)
        wr(rd(s['cpu_active_mask']), 15)
        wr(s['smp_cross_call'], s['gic_raise_softirq'])
        # Flat root group. Reserve a separate task stack, since the default
        # stack for INIT overlaps the existing RPM request and wait element.
        wr(s['root_task_group'] + 36, GROUP)
        wr(s['root_task_group'] + 40, GROUP + 64)
        wr(INIT + 536, ACTIVE)
        wr(ACTIVE + 40, 2)
        wr(s['runqueues'] + offset(0) + CURR, INIT)
        self.rq = queue(u, s, rd, wr, 0, INIT, [(INIT, LOW), (PEER, HIGH)],
                        threads={INIT: STACK, PEER: PEER_TI})
        for i in range(4):
            rq = s['runqueues'] + offset(i)
            wr(GROUP + 64 + 4 * i, rq + CFS)
            wr(rq + 1152, rq + 1152)
            wr(rq + 1156, rq + 1152)
            assert not rd(rq + 1224)  # no scheduling domains in this fixture
        wr(self.rq + 64, 2048)
        wr(INIT + 444, 4)
        wr(PEER + 444, 4)
        call(u, s['__raw_spin_lock_init'], s['nr_lock'] + offset(0), 0)
        wr(s['nr'] + offset(0), 2)
        call(u, s['__raw_spin_lock_init'], PI_LOCK, 0)
        u.mem_write(PEER_TI, frame)
        wr(REQ + 2048 + 4, STACK + 8192)  # CPU2 interrupt context
        self.setup_provider(INIT)
        self.events, self.sgir = [], []
        u.hook_add(uc.UC_HOOK_MEM_WRITE, self.send_ipi,
                   begin=DIST + 0xf00, end=DIST + 0xf03)
        for name in ('schedule_timeout', 'try_to_wake_up', 'enqueue_task_fair',
                     'dequeue_task_fair', 'list_del', '__switch_to'):
            hook(u, s[name], self.observe, name)
        ret = after_bl(s, rd, 'msm_rpm_wait_for_ack', 'wait_for_completion', 0x300)
        hook(u, ret, self.observe, 'wait-return')

    def send_ipi(self, u, kind, addr, size, value, unused):
        assert self.core == 2 and size == 4
        self.sgir.append(value)

    def fake(self, u, addr, size, name):
        if name == 'wait_for_completion':
            assert not self.waits and u.reg_read(UC_ARM_REG_R0) == ACK
            self.registered(False)
            self.waits.append(0)
            self.changes = []
            u.hook_add(uc.UC_HOOK_MEM_WRITE, self.changed, begin=ACK, end=ACK + 3)
            return  # run the original wait, including schedule_timeout
        super().fake(u, addr, size, name)

    def node(self):
        rd = self.rd
        node = rd(HEAD)
        assert STACK < node < STACK + 8192 and node == rd(HEAD + 4)
        assert rd(node) == rd(node + 4) == HEAD
        assert rd(node - 8) == INIT
        return node

    def observe(self, u, addr, size, name):
        a, b = u.reg_read(UC_ARM_REG_R0), u.reg_read(UC_ARM_REG_R1)
        if name == 'schedule_timeout':
            assert a == 0x7fffffff and self.rd(INIT) == 2
            self.wait_link = self.node()
        elif name == '__switch_to':
            if self.events == self.before_switch:
                outgoing, prev, next_ti, selected = INIT, STACK, PEER_TI, PEER
            else:
                assert self.events == self.woken
                outgoing, prev, next_ti, selected = PEER, PEER_TI, STACK, INIT
            assert self.core == 0 and self.rd(self.rq + CURR) == selected
            assert (a, b, u.reg_read(UC_ARM_REG_R2)) == (outgoing, prev, next_ti)
            assert u.reg_read(UC_ARM_REG_SP) & ~8191 == prev
        elif name == 'restored':
            assert tuple(u.reg_read(reg) for reg in SAVED) == struct.unpack('<10I', self.frame)
            assert a == PEER and self.rd(self.rq + CURR) == INIT
            assert self.node() == self.wait_link and self.rd(ACK) == 1
        elif name == 'try_to_wake_up':
            assert self.core == 2 and not self.rd(INIT + ON_CPU)
            assert not self.rd(INIT + ON_RQ)
            assert a == INIT and b == 3 and self.node() == self.wait_link
            assert self.rd(INIT) == 2 and self.rd(ACK) == 1
        elif name in ('enqueue_task_fair', 'dequeue_task_fair'):
            assert (a, b) == (self.rq, INIT)
        elif name == 'list_del':
            if a != getattr(self, 'wait_link', None):
                return
            assert self.node() == a and self.rd(ACK) == 1
        elif name == 'wait-return':
            assert self.changes == [(0, 1), (1, 0)] and self.rd(ACK) == 0
            assert self.rd(HEAD) == self.rd(HEAD + 4) == HEAD
            assert self.rd(self.rq + CURR) == INIT
            assert u.reg_read(UC_ARM_REG_SP) & ~8191 == STACK
        self.events.append(name)

    def run(self, start, end):
        try:
            self.u.emu_start(start, end, count=50000)
        except uc.UcError as exc:
            site = hex(self.u.reg_read(UC_ARM_REG_PC))
            raise RuntimeError((site, self.events)) from exc
        assert self.u.reg_read(UC_ARM_REG_PC) == end, self.events

    def begin(self, end):
        u, s = self.u, self.s
        u.reg_write(UC_ARM_REG_CP_REG, (15, 0, 0, 13, 0, 0, 4, offset(0)))
        u.reg_write(UC_ARM_REG_CPSR, 0x53)
        u.reg_write(UC_ARM_REG_SP, STACK + TOP)
        u.reg_write(UC_ARM_REG_LR, END)
        u.reg_write(UC_ARM_REG_R0, REG)
        u.reg_write(UC_ARM_REG_R1, 0)
        self.run(s[PROVIDER], end)
        assert self.attempts == PREFIX and self.waits == [0]

    def sleep(self):
        self.begin(END)
        self.save_switch()
        self.blocked()

    def save_switch(self):
        u, s = self.u, self.s
        assert u.reg_read(UC_ARM_REG_SP) == PEER_TI + TOP
        self.frame = bytes(u.mem_read(STACK + 28, 40))
        resume = self.rd(STACK + 64)
        assert resume == s['__schedule'] + 0x568
        hook(u, resume, self.observe, 'restored')
        self.peer = u.context_save()

    def blocked(self):
        rd = self.rd
        self.registered(False)
        assert self.node() == self.wait_link and not self.changes
        assert rd(self.rq + CURR) == PEER and rd(self.rq + NR) == 1
        assert rd(INIT) == 2 and not rd(INIT + ON_RQ) and not rd(INIT + ON_CPU)
        assert not rd(INIT + QUEUED)
        assert self.events == BLOCK and not self.sgir
        assert bytes(self.u.mem_read(STACK + 28, 40)) == self.frame
        assert rd(PEER + ON_CPU) and not (rd(PEER_TI) & 2)
        assert rd(self.s['s1_id']) == 148
        for lock in (self.rq, WAIT_LOCK):
            self.released(lock)

    def released(self, lock):
        word = self.rd(lock)
        assert (word & 0xffff) == word >> 16
        assert self.rd(lock + 8) == 0xffffffff

    def ready(self):
        rd = self.rd
        self.registered(True)
        assert self.node() == self.wait_link and self.changes == [(0, 1)]
        assert self.events == self.woken and self.sgir == [0x10002], (self.events, self.sgir)
        assert rd(PEER_TI) & 2 and rd(PEER + ON_CPU)
        assert rd(self.rq + CURR) == PEER and rd(self.rq + NR) == 2
        assert not rd(INIT) and not rd(INIT + ON_CPU) and not rd(STACK + 20)
        assert rd(INIT + ON_RQ) == rd(INIT + QUEUED) == 1
        assert bytes(self.u.mem_read(STACK + 28, 40)) == self.frame
        assert self.attempts == PREFIX + DELIVERY[:-1]

    def resume(self):
        self.core = 0
        u = self.u
        # Give the interrupted peer a scheduling point. No GIC reception
        # is implied. ARM chooses the next task and restores the waiter.
        u.context_restore(self.peer)
        u.reg_write(UC_ARM_REG_LR, PEER_RETURN)
        self.run(self.s['schedule'], END)
        assert self.events == self.woken + RESUME
        self.returned()

    def returned(self):
        u = self.u
        assert self.changes == [(0, 1), (1, 0)]
        assert self.attempts == PREFIX + DELIVERY + RETURN
        assert self.rd(self.rq + CURR) == INIT and self.rd(INIT + ON_CPU) == 1
        assert not self.held and not self.allocated and not self.rd(self.s['s1_id'])
        assert self.rd(self.head) == self.rd(self.head + 4) == self.head
        assert u.reg_read(UC_ARM_REG_SP) == STACK + TOP
        assert u.reg_read(UC_ARM_REG_R0) == 0


class OnQueue(Sleeping):
    """Let the IRQ run after wait.lock is released, before schedule() runs."""

    def still_current(self, matched):
        rd = self.rd
        self.registered(matched)
        assert self.node() == self.wait_link and rd(self.rq + CURR) == INIT
        assert rd(INIT) == (0 if matched else 2)
        assert rd(INIT + ON_RQ) == rd(INIT + ON_CPU) == rd(INIT + QUEUED) == 1
        assert rd(self.rq + NR) == rd(self.rq + CFS_NR) == rd(self.rq + H_NR) == 2
        assert self.events == ['schedule_timeout'] + (['try_to_wake_up'] if matched else [])
        assert self.changes == ([(0, 1)] if matched else [])
        assert not self.sgir
        for lock in (WAIT_LOCK, self.rq, PI_LOCK):
            self.released(lock)

    def observe(self, u, addr, size, name):
        if name != 'try_to_wake_up':
            return super().observe(u, addr, size, name)
        assert self.core == 2 and u.reg_read(UC_ARM_REG_R0) == INIT
        assert u.reg_read(UC_ARM_REG_R1) == 3 and self.rd(INIT) == 2
        assert self.node() == self.wait_link and self.rd(ACK) == 1
        assert self.rd(INIT + ON_RQ) == self.rd(INIT + ON_CPU) == 1
        self.events.append(name)

    def inspect_wake(self, u, addr, size, label):
        # Inlined ttwu_remote: on_rq before and under the rq lock, then
        # its result after the unlock. All three are live ARM registers.
        assert self.core == 2 and u.reg_read(UC_ARM_REG_R4) == INIT
        assert self.rd(WAIT_LOCK + 8) == self.rd(PI_LOCK + 8) == 2
        if label == 'locked':
            assert u.reg_read(UC_ARM_REG_R9) == self.rq
            assert self.rd(self.rq + 8) == 2
        else:
            self.released(self.rq)
        reg = UC_ARM_REG_R3 if label == 'initial' else UC_ARM_REG_R10
        self.reads.append((label, u.reg_read(reg)))

    def membership(self, u, kind, addr, size, value, unused):
        assert addr == INIT + ON_RQ and size == 4
        self.rq_writes.append((self.rd(addr), value))

    def arm_wait(self):
        u, rd, s = self.u, self.rd, self.s
        self.reads = []
        wake = s['try_to_wake_up']
        for off, op, label in ((0x4c, 0xe594301c, 'initial'),
                               (0x90, 0xe594a01c, 'locked'),
                               (0xc8, 0xe35a0000, 'remote')):
            assert rd(wake + off) == op
            hook(u, wake + off + (0 if label == 'remote' else 4), self.inspect_wake, label)

        self.begin(s['schedule'])
        assert u.reg_read(UC_ARM_REG_LR) == after_bl(
            s, rd, 'schedule_timeout', 'schedule', 0x30)
        assert not u.reg_read(UC_ARM_REG_CPSR) & 0x80
        assert u.reg_read(UC_ARM_REG_SP) & ~8191 == STACK
        self.still_current(False)
        self.rq_writes = []
        u.hook_add(uc.UC_HOOK_MEM_WRITE, self.membership,
                   begin=INIT + ON_RQ, end=INIT + ON_RQ + 3)
        return u.context_save()

    def interleave(self, packets, readback):
        u, rd, s = self.u, self.rd, self.s
        waiter = self.arm_wait()
        for ident in packets:
            self.irq(ident)
            self.still_current(ident == 148)
            if ident != 148:
                assert not self.reads
                readback(self.ring(PREFIX + DELIVERY[:2]))

        # Resume exactly at the interrupted call. Never set task state,
        # release a guest lock, or select the winner on the host.
        self.core = 0
        u.context_restore(waiter)
        assert u.reg_read(UC_ARM_REG_PC) == s['schedule']
        self.run(s['schedule'], END)
        if 148 not in packets:
            assert self.events == BLOCK and self.rq_writes == [(1, 0)]
            self.save_switch()
            self.blocked()
            assert self.attempts == PREFIX + DELIVERY[:2]
            print('PASS on-rq', packets, 'still waiting after ARM switch', self.events)
            return
        assert self.reads == [('initial', 1), ('locked', 1), ('remote', 1)]
        assert self.events == ['schedule_timeout', 'try_to_wake_up', 'list_del', 'wait-return']
        assert not self.rq_writes and not self.sgir
        assert rd(INIT) == 0 and rd(INIT + ON_RQ) == rd(INIT + QUEUED) == 1
        assert rd(self.rq + NR) == rd(self.rq + CFS_NR) == rd(self.rq + H_NR) == 2
        self.returned()
        data = self.ring(PREFIX + DELIVERY + RETURN)
        readback(data)
        print('PASS on-rq', packets, self.reads, self.events, self.changes)
        return data


class Recheck(OnQueue):
    """CPU0 switches out between CPU2's first on_rq load and its rq lock."""

    before_switch = ['schedule_timeout', 'try_to_wake_up', 'dequeue_task_fair']
    woken = before_switch + ['__switch_to', 'enqueue_task_fair']

    def during_ack(self):
        self.registered(True)
        assert self.changes == [(0, 1)] and self.node() == self.wait_link
        assert self.reads == [('initial', 1)] and self.rd(INIT) == 2
        assert not self.sgir and self.attempts == PREFIX + DELIVERY[:3]
        for lock in (self.s['msm_rpm_list_lock'], WAIT_LOCK, PI_LOCK):
            word = self.rd(lock)
            assert (word & 0xffff) != word >> 16 and self.rd(lock + 8) == 2

    def membership(self, u, kind, addr, size, value, unused):
        super().membership(u, kind, addr, size, value, unused)
        assert self.core == self.rd(self.rq + 8) == (2 if value else 0)
        if not value:
            self.during_ack()
        else:
            assert self.reads == [('initial', 1), ('locked', 0), ('remote', 0)]
            assert not self.rd(INIT + ON_CPU)

    def run_call(self, start):
        u, rd, s = self.u, self.rd, self.s
        if start != s['tasklet_action']:
            return super().run_call(start)
        # Pause at the BL, not after it. CPU2 must not own rq while
        # CPU0 deactivates the waiter and finishes its switch.
        lock = after_bl(s, rd, 'try_to_wake_up', '_raw_spin_lock', 0x80) - 4
        self.run(start, lock)
        assert self.core == 2 and u.reg_read(UC_ARM_REG_R0) == self.rq
        self.during_ack()
        self.released(self.rq)
        assert rd(INIT + ON_RQ) == rd(INIT + ON_CPU) == 1
        assert not self.rq_writes and self.events == self.before_switch[:-1]
        receiver = u.context_save()

        self.core = 0
        u.context_restore(self.waiter)
        assert u.reg_read(UC_ARM_REG_PC) == s['schedule']
        self.run(s['schedule'], END)
        self.save_switch()
        self.during_ack()
        self.released(self.rq)
        assert self.events == self.before_switch + ['__switch_to']
        assert self.rq_writes == [(1, 0)]
        assert rd(INIT + ON_RQ) == rd(INIT + ON_CPU) == rd(INIT + QUEUED) == 0
        assert rd(self.rq + CURR) == PEER and rd(self.rq + NR) == 1

        self.core = 2
        u.context_restore(receiver)
        assert u.reg_read(UC_ARM_REG_PC) == lock and u.reg_read(UC_ARM_REG_R0) == self.rq
        self.run(lock, END)

    def check_requeue(self):
        self.waiter = self.arm_wait()
        self.irq(148)
        assert self.reads == [('initial', 1), ('locked', 0), ('remote', 0)]
        self.ready()
        for lock in (self.s['msm_rpm_list_lock'], WAIT_LOCK, PI_LOCK, self.rq):
            self.released(lock)
        self.resume()
        assert self.rq_writes == [(1, 0), (0, 1)]
        assert self.rd(self.rq + NR) == self.rd(self.rq + CFS_NR) == self.rd(self.rq + H_NR) == 2
        print('PASS recheck', self.reads, self.rq_writes, self.changes, self.events)
        return self.ring(PREFIX + DELIVERY + RETURN)


def check(boot, reader):
    assert sha256(reader.read_bytes()).hexdigest() == READER59
    image, syms = pinned(boot, '59')
    frame = saved_frame(image, syms, PEER)
    envelope = b''.join(
        f'\nE470D1 3.10.84-e470s-dsi-boot6 id={len(BOOT):08x} {tag} rc=0\n'.encode()
        for tag in ('PRE_IRQ', 'BEGIN', MARK['59']))

    def readback(data):
        row = parse(reader, BOOT + envelope + data + RECOVERY, '59')
        assert row['frame'] == 'absent' and not row['loss_observed']

    completed = []
    for first in (None, 149, 148):
        vm = Sleeping(image, syms)
        vm.setup(frame)
        vm.sleep()
        before = vm.ring(PREFIX)
        vm.irq(first)
        if first != 148:
            vm.blocked()
            # DATA and TASK report the watched ID even for another packet.
            expected = PREFIX if first is None else PREFIX + DELIVERY[:2]
            assert vm.attempts == expected
            data = vm.ring(expected)
            assert (data == before) == (first is None)
            readback(data)
            print('PASS', first, 'still blocked, last saved', expected[-1])
            if first == 149:
                vm.irq(148)  # same waiter, after the unrelated response
        if first is not None:
            vm.ready()
            vm.resume()
            data = vm.ring(PREFIX + DELIVERY + RETURN)
            completed.append(data)
            readback(data)
            print('PASS', first, 'then matched' if first == 149 else 'matched',
                  vm.events, vm.changes)
    assert completed[0] == completed[1]
    print('PASS identical saved trace for 149 then 148 and 148 alone')

    for packets in ((149,), (148,), (149, 148)):
        vm = OnQueue(image, syms)
        vm.setup(frame)
        result = vm.interleave(packets, readback)
        assert result == (completed[0] if 148 in packets else None)
    vm = Recheck(image, syms)
    vm.setup(frame)
    data = vm.check_requeue()
    readback(data)
    assert data == completed[0]
    print('PASS identical completed P8/P9 records before, during and after dequeue')


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('boot', type=Path)
    cli.add_argument('reader', type=Path)
    args = cli.parse_args()
    if not __debug__:
        cli.error('assertions required')
    check(args.boot, args.reader)
