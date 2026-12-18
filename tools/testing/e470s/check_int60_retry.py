#!/usr/bin/env python3
"""INT60 S1 cancellation, waiter reuse and an older outstanding reply.

A rejected SMD header did not deliver a request body. Never fabricate its
ACK. Use an earlier successful independent send for delayed channel traffic.
S1 supplies the regulator graph, allocation, transport and CPU fixtures.
"""
import argparse
from hashlib import sha256
from pathlib import Path
import re
import struct

from unicorn.arm_const import (UC_ARM_REG_PC, UC_ARM_REG_LR, UC_ARM_REG_R0,
                               UC_ARM_REG_R1, UC_ARM_REG_R2)

from check_int55_reader import BOOT, RECOVERY
from check_int56_phase import MARK, RING, parse
from check_int57_rpm_trace import ACK
from check_int60_s1 import DISABLE, LO, READER60, REG, S1, SO, SW, UNVOTE, UV
from check_rpm_route import NODE, STACK, pinned

OTHER_REQ = SO + 512
OTHER_NODE = SO + 1024
OTHER_ACK = OTHER_NODE + 20


class Retry(S1):
    peer_send = False

    def fake(self, u, addr, size, name):
        a = u.reg_read(UC_ARM_REG_R0)
        if self.peer_send and name in ('kmem_cache_alloc_trace', '__kmalloc'):
            assert not self.peer_live
            self.peer_live = True
            result = OTHER_NODE  # pre-zeroed fixture memory
        elif self.peer_send and name == 'smd_write':
            p = u.reg_read(UC_ARM_REG_R1)
            result = u.reg_read(UC_ARM_REG_R2)
            assert result == 40 and self.rd(p+8) == 148
            assert bytes(u.mem_read(p+16, 24)) == struct.pack(
                '<4sII4sII', b'smpb', 2, 12, b'swen', 4, 1)
            self.peer_sent = True
        elif name in ('complete', 'wait_for_completion') and a == OTHER_ACK:
            assert self.peer_live and self.rd(OTHER_NODE+8) == 148
            assert self.rd(a) == int(name == 'wait_for_completion')
            self.peer_calls.append(name)
            return  # keep executing the actual ARM completion primitives
        elif name == 'kfree' and a == OTHER_NODE:
            assert self.peer_live and not self.rd(OTHER_ACK)
            self.peer_live = False
            result = 0
        else:
            return super().fake(u, addr, size, name)
        u.reg_write(UC_ARM_REG_R0, result)
        u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))

    def lookup(self, mid):
        # Use the fixture's separate IRQ stack between slices. CPU0's
        # parked sender stack must not be overwritten by an inspection.
        return self.call(1, 'msm_rpm_get_entry_from_msg_id', mid, irq=256)

    def send_peer(self):
        # Public send and wait are distinct operations. Delay the other
        # client's wait. The resource number is synthetic, not a board vote.
        p = OTHER_REQ
        self.u.mem_write(p, struct.pack('<12I', 0, 0, 0, 0, 0x62706d73, 2, 12,
                                        p+128, 1, 1, p+256, 256))
        self.u.mem_write(p+128, struct.pack('<4sIII', b'swen', 4, p+160, 1))
        self.wr(p+160, 1)
        self.peer_send = True
        assert self.call(1, 'msm_rpm_send_request', p) == 148
        self.peer_send = False
        assert self.peer_sent and self.lookup(148) == OTHER_NODE
        assert not self.rd(OTHER_ACK) and not self.held

    def sample_ids(self):
        return tuple(self.rd(self.s['s1_events'] + i * 4) for i in range(3))

    def pending(self, mid):
        assert self.lookup(mid-1) == 0 and self.lookup(mid) == NODE
        assert self.rd(NODE+8) == self.rd(self.s['s1_id']) == mid
        assert (self.rd(NODE+12), self.rd(NODE+16), self.rd(ACK)) == (0, 1, 0)
        assert not self.completions and not self.changes and self.allocated
        assert len(self.held) == 1

    def wait_without_match(self, mid):
        self.core = 0
        self.u.context_restore(self.parked)
        assert self.u.reg_read(UC_ARM_REG_PC) == self.s['wait_for_completion']
        end = self.s['schedule_timeout']
        self.u.emu_start(self.s['wait_for_completion'], end, count=20000)
        assert self.u.reg_read(UC_ARM_REG_PC) == end
        assert self.u.reg_read(UC_ARM_REG_R0) == 0x7fffffff
        head = ACK + 20
        node = self.rd(head)
        assert STACK < node < STACK+8192 and self.rd(head+4) == node
        assert self.rd(node) == self.rd(node+4) == head
        assert self.rd(node-8) == self.rd(STACK+12)
        assert self.rd(NODE+8) == mid and not self.rd(ACK)
        assert not self.completions and not self.changes
        # End this independent control before a schedule. No timeout elapsed.

    def run_case(self, op, when, reply):
        peer = when != 'none'
        self.setup()
        self.peer_sent = self.peer_live = False
        self.peer_calls = []
        # SMD_RPM == SMEM_RPM == 6, sizeof(struct interrupt_stat) == 24.
        count = self.s['interrupt_stats'] + 6 * 24
        before = self.rd(count)
        if peer:
            self.send_peer()
        canceled = 148 + int(peer)
        mid = canceled + 1
        self.mode = 'failed'  # synthetic smd_write -EFAULT at header failure
        assert self.call(0, DISABLE, REG) == 0xfffffff4
        assert self.commands == [(canceled, [(SW, 0)])]
        assert self.effects == ['allocated', 'free'] and not self.allocated
        assert not self.lookup(canceled) and not self.rd(self.s['s1_id'])
        assert self.state() == (1, 1, 1, 1) and not self.held and not self.locks
        assert self.observed == [('QUEUE', canceled)]
        assert self.call(0, 'msm_rpm_waiting_for_ack') == int(peer)

        if when == 'before':
            self.irq(148)
            assert self.peer_calls == ['complete'] and self.rd(OTHER_ACK) == 1
            assert self.observed == [('QUEUE', canceled)]

        # Explicit test retry or the proxy's next, voltage-only operation.
        self.mode, self.park = 'ok', True
        self.call(0, op, REG, park=True)
        key = (SW, 0) if op == DISABLE else (UV, LO)
        assert self.commands[1:] == [(mid, [key])]
        assert self.effects == ['allocated', 'free', 'allocated']
        self.pending(mid)
        assert self.sample_ids() == (mid, mid, mid)
        assert self.rd(count) == before + int(when == 'before')
        if when == 'during':
            assert self.lookup(148) == OTHER_NODE
            self.irq(148)
            assert self.rd(count) == before+1
            assert self.peer_calls == ['complete'] and self.rd(OTHER_ACK) == 1
            assert self.rd(OTHER_NODE+12) == 1 and self.rd(OTHER_NODE+16) == 0
            self.pending(mid)
            assert self.sample_ids() == (0, 0, mid)
            assert self.observed[-2:] == [('DATA', mid), ('TASK', mid)]
        if not reply:
            assert when == 'during'
            self.wait_without_match(mid)
        else:
            self.irq(mid)
            assert self.rd(ACK) == 1 and self.rd(NODE+16) == 0
            assert self.completions == [0] and self.sample_ids() == (0, 0, 0)
            assert self.call(0, None) == 0
            assert self.changes == [(0, 1), (1, 0)]
            assert self.effects == ['allocated', 'free'] * 2
            assert not self.allocated and not self.locks and not self.held
            assert not self.lookup(mid) and not self.lookup(canceled)
            assert self.state() == (int(op == UNVOTE),) * 4
            if peer:
                assert self.call(0, 'msm_rpm_waiting_for_ack') == 1
                assert self.call(1, 'msm_rpm_wait_for_ack', 148) == 0
                assert self.peer_calls == ['complete', 'wait_for_completion']
                assert not self.held and not self.peer_live
            assert not self.call(0, 'msm_rpm_waiting_for_ack')
            assert self.rd(self.head) == self.rd(self.head+4) == self.head

        assert self.rd(count) - before == int(peer) + int(reply)
        n = self.rd(RING+4)
        assert 0 < n < 12288 - 8 and not self.rd(self.s['rpm_lost'])
        data = bytes(self.u.mem_read(RING+8, n))
        records = [(k.decode(), int(v)) for k, v in
                   re.findall(rb' (P9_\w+|P8_A_ACK_IN|P8_A_ACK_RET) rc=(-?\d+)\n', data)]
        expected = [('P9_QUEUE', canceled), ('P8_A_ACK_IN', 0), ('P8_A_ACK_RET', -12)]
        expected += [(k, mid) for k in ('P9_QUEUE', 'P8_A_ACK_IN', 'P9_LOOKUP',
                                       'P9_LOCK_IN', 'P9_LOCKED', 'P9_DATA', 'P9_TASK')]
        if reply:
            expected += [('P9_RX', mid), ('P9_MATCH', mid), ('P9_WOKE', mid),
                         ('P8_A_ACK_RET', 0)]
        assert records == expected, records
        print('PASS', op, 'cancel', canceled, 'new', mid, 'older reply', when,
              'own reply', reply, 'IRQ count delta', self.rd(count)-before)
        return data, records


def check(boot, reader):
    assert sha256(reader.read_bytes()).hexdigest() == READER60
    image, syms = pinned(boot, '60')
    MARK['60'] = 'I60_97D2918F'
    prefix = b''.join(
        f'\nE470D1 3.10.84-e470s-dsi-boot6 id={len(BOOT):08x} {tag} rc=0\n'.encode()
        for tag in ('PRE_IRQ', 'BEGIN', MARK['60']))
    for op in (DISABLE, UNVOTE):
        samples = {}
        for when, reply in (('none', True), ('before', True),
                            ('during', False), ('during', True)):
            data, records = Retry(image, syms).run_case(op, when, reply)
            samples[when, reply] = records
            row = parse(reader, BOOT + prefix + data + RECOVERY, '60')
            assert row['frame'] == 'absent' and not row['loss_observed']
        assert samples['before', True] == samples['during', True]
        assert samples['during', False] == samples['during', True][:-4]
        print('PASS same P8 ACK and P9 records for both timings', op)


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('int60', type=Path)
    cli.add_argument('reader60', type=Path)
    args = cli.parse_args()
    if not __debug__:
        cli.error('assertions required')
    check(args.int60, args.reader60)
