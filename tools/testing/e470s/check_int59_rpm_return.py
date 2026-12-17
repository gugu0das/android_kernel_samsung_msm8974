#!/usr/bin/env python3
"""INT59 S1: compare a pending wait with a completed but unlogged ACK.

Keep the regulator's live ARM call frame and one registered RPM element.
Inherit the synthetic channel, IRQ delivery, RT mutex and CPU placement
from RecordingRoute. Only logging contention and ACK input vary.
"""
import argparse
from hashlib import sha256
from pathlib import Path
import re

from unicorn import UC_HOOK_MEM_WRITE
from unicorn.arm_const import UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1

from check_int55_reader import BOOT, RECOVERY
from check_int56_phase import MARK, RING, parse
from check_int57_rpm_trace import ACK, PRE, RX, RecordingRoute
from check_int59_late import READER59
from check_rpm_route import NODE, REQ, STACK, pinned
from check_s7_return import after_bl

REG, VREG, RDEV = NODE + 256, NODE + 512, NODE + 1024
PROVIDER = 'rpm_vreg_send_request'
PREFIX = [('P8_A_SEND_IN', 0), ('P9_QUEUE', 148), ('P8_A_ACK_IN', 148)]
PREFIX += [('P9_' + tag, 148) for tag in PRE[1:]]
DELIVERY = [('P9_' + tag, 148) for tag in RX + ['WOKE']]
RETURN = [('P8_A_ACK_RET', 0)]


class Provider(RecordingRoute):
    def fake(self, u, addr, size, name):
        if name == 'wait_for_completion' and self.waits:
            # Second visit is a resume at the same first instruction. Let
            # wait_for_common inspect done even in the no-delivery control.
            assert self.waits == [0] and u.reg_read(UC_ARM_REG_R0) == ACK
            self.waits.append(self.rd(ACK))
            return
        if name == 'kfree':
            assert u.reg_read(UC_ARM_REG_R0) == NODE
            assert self.changes == [(0, 1), (1, 0)] and self.rd(ACK) == 0
        if name == 'e470s_diag_step':
            tag = bytes(u.mem_read(u.reg_read(UC_ARM_REG_R0), 48)).split(b'\0')[0]
            self.attempts.append((tag.decode(), u.reg_read(UC_ARM_REG_R1)))
        super().fake(u, addr, size, name)

    def setup_provider(self, owner):
        self.attempts = []
        self.setup_request()
        # Active non-atomic S1 request. Supply the tracing context that
        # regulator core normally sets up before the provider runs.
        self.wr(REG + 96, RDEV)
        self.wr(REG + 100, VREG)
        self.wr(VREG + 240, REQ)
        self.wr(self.s['s1_device'], RDEV)
        self.wr(self.s['s1_owner'], owner)

    def request(self):
        self.setup_provider(REQ + 1024)
        self.call(0, PROVIDER, REG, 0, park=True)
        assert self.attempts == PREFIX and self.waits == [0]
        assert self.rd(STACK + 12) == REQ + 1024
        assert self.rd(self.s['s1_id']) == 148 and self.rd(ACK) == 0
        self.registered(False)
        self.changes = []
        self.u.hook_add(UC_HOOK_MEM_WRITE, self.changed, begin=ACK, end=ACK + 3)

    def changed(self, u, kind, addr, size, value, unused):
        assert self.allocated and addr == ACK and size == 4
        assert self.rd(NODE + 8) == 148 and self.rd(self.head) == NODE
        self.changes.append((self.rd(ACK), value))

    def registered(self, matched):
        assert self.allocated and self.rd(self.head) == self.rd(self.head + 4) == NODE
        assert self.rd(NODE + 8) == 148 and self.rd(NODE + 12) == int(matched)
        assert self.rd(NODE + 16) == int(not matched)  # INIT_ERROR -> 0
        assert self.rd(ACK) == int(matched) and len(self.held) == 1
        assert self.completions == ([0] if matched else [])

    def ring(self, expected):
        size = self.rd(RING + 4)
        assert 0 < size <= 4096 - 8
        data = bytes(self.u.mem_read(RING + 8, size))
        actual = re.findall(rb' (P[89]_\w+) rc=(-?\d+)', data)
        assert [(tag.decode(), int(value)) for tag, value in actual] == expected
        assert self.rd(self.s['rpm_lost']) == 0
        return data

    def follow(self, delivered):
        u, s = self.u, self.s
        self.core = 0
        u.context_restore(self.parked)
        assert u.reg_read(UC_ARM_REG_PC) == s['wait_for_completion']
        end = after_bl(s, self.rd, PROVIDER, 'msm_rpm_wait_for_ack', 0x150)
        if not delivered:
            end = s['schedule_timeout']
        u.emu_start(s['wait_for_completion'], end, count=20000)
        assert u.reg_read(UC_ARM_REG_PC) == end
        assert self.waits == [0, int(delivered)]
        if not delivered:
            # Stop at entry, before a schedule. No elapsed-time inference.
            self.registered(False)
            assert u.reg_read(UC_ARM_REG_R0) == 0x7fffffff
            assert u.reg_read(UC_ARM_REG_LR) == after_bl(
                s, self.rd, 'wait_for_common', 'schedule_timeout', 0x140)
            head = ACK + 20
            node = self.rd(head)
            assert STACK < node < STACK + 8192 and node == self.rd(head + 4)
            assert self.rd(node) == self.rd(node + 4) == head
            assert self.rd(node - 8) == self.rd(STACK + 12)
            assert self.attempts == PREFIX and not self.changes
            return
        assert u.reg_read(UC_ARM_REG_R0) == 0 and not self.held
        assert self.completions == [0] and not self.allocated
        assert self.changes == [(0, 1), (1, 0)]
        assert self.rd(self.head) == self.rd(self.head + 4) == self.head
        assert self.attempts == PREFIX + DELIVERY
        self.parked = u.context_save()


def trial(image, symbols, mode):
    vm = Provider(image, symbols)
    lock = symbols['ring_lock']
    vm.request()
    before = vm.ring(PREFIX)
    busy = mode in ('hide-p9', 'hide-return')
    if busy:
        assert vm.call(1, '_raw_spin_trylock', lock, irq=1) == 1
    delivered = mode != 'no-ack'
    if delivered:
        vm.irq(148)
        vm.registered(True)
    vm.follow(delivered)
    middle = vm.ring(PREFIX + (DELIVERY if mode == 'clear' else []))
    assert (before == middle) == (mode != 'clear')
    if mode == 'hide-p9':
        vm.call(1, '_raw_spin_unlock', lock, irq=1)
    if delivered:
        assert vm.call(0, None) == 0
        assert not vm.rd(symbols['s1_id']) and not vm.rd(symbols['s1_request'])
        assert vm.attempts == PREFIX + DELIVERY + RETURN
    if mode == 'hide-return':
        vm.call(1, '_raw_spin_unlock', lock, irq=1)
    visible = list(PREFIX)
    if mode == 'clear':
        visible += DELIVERY
    if mode in ('clear', 'hide-p9'):
        visible += RETURN
    trace = vm.ring(visible)
    print('PASS', mode, 'done changes', vm.changes, 'last saved', visible[-1])
    return trace


def check(boot, reader):
    assert sha256(reader.read_bytes()).hexdigest() == READER59
    image, syms = pinned(boot, '59')
    runs = {mode: trial(image, syms, mode)
            for mode in ('no-ack', 'clear', 'hide-p9', 'hide-return')}
    assert runs['no-ack'] == runs['hide-return']
    prefix = runs['no-ack']
    assert runs['hide-p9'].startswith(prefix)
    suffix = runs['hide-p9'][len(prefix):]
    assert suffix.count(b'E470D1 ') == 1 and suffix.endswith(b' P8_A_ACK_RET rc=0\n')
    assert runs['clear'].endswith(suffix)
    # Only the P8/P9 lines come from the actual INT59 ARM log writer.
    envelope = b''.join(f'\nE470D1 3.10.84-e470s-dsi-boot6 id={len(BOOT):08x} {tag} rc=0\n'.encode()
                        for tag in ('PRE_IRQ', 'BEGIN', MARK['59']))
    for data in runs.values():
        row = parse(reader, BOOT + envelope + data + RECOVERY, '59')
        assert row['frame'] == 'absent' and not row['loss_observed']
    print('PASS identical no-ack/hidden-return bytes, first visible return after hidden P9')


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('boot', type=Path)
    cli.add_argument('reader', type=Path)
    args = cli.parse_args()
    if not __debug__:
        cli.error('assertions required')
    check(args.boot, args.reader)
