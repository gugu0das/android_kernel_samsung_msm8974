#!/usr/bin/env python3
"""INT60 S1: separate delivery/return status from P9 writer order.

Use two ARM contexts and the actual proxy removal path. CPU0 stops at
wait_for_completion entry, before testing the credit. CPU2 executes the
tasklet from a synthetic SMD interrupt and can pause just after unlocking
the list, before entering the MATCH writer. No kernel instruction is
replaced to force a match, return code, spin unlock or completion.
"""
import argparse
from hashlib import sha256
from pathlib import Path
import re
import struct

import unicorn as uc
from unicorn.arm_const import UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1

from check_int55_reader import BOOT, RECOVERY
from check_int56_phase import MARK, RING, parse
from check_int57_rpm_trace import ACK
from check_int60_s1 import HI, LO, Proxy, READER60, REG, SO, SW, UNVOTE, UV
from check_rpm_route import NODE, pinned

ENTRY = 'regulator_proxy_consumer_remove_all'
RETURNS = ('P8_A_ACK_RET', 'P8_AGG_RET', 'P8_PROVIDER_RET',
           'P8_CORE_RET', 'P7_S1_DIS_RET')


class Order(Proxy):
    paused = False  # run_call is also used during fixture initialization

    def unlocked(self, addr):
        word = self.rd(addr)
        return (word & 0xffff) == (word >> 16)  # ARM little-endian ticket lock

    def fake(self, u, addr, size, name):
        if name == self.scan and self.nack and self.rx:
            # Normal unsupported-resource error recognized by the INT60 decoder.
            packet, = self.rx
            if packet == struct.pack('<5I', 0, 12, 0, 4, 148):
                msg = b'resource does not exist\0'
                ext = struct.pack('<4sI', b'err\0', len(msg)) + msg
                self.rx[0] = struct.pack('<5I', 0, 12 + len(ext), 0, 4, 148) + ext
        if name == 'e470s_diag_step':
            tag = bytes(u.mem_read(u.reg_read(UC_ARM_REG_R0), 48)).split(b'\0')[0]
            value = u.reg_read(UC_ARM_REG_R1)
            if tag == b'P9_MATCH' and value == 148:
                # A later marker may be written after credit consumption,
                # so don't use RecordingRoute's synchronous-only assertion.
                assert self.core == 2 and self.unlocked(self.s['msm_rpm_list_lock'])
                assert not self.unlocked(self.s['msm_rpm_data'] + 44)
                if not self.delivered:
                    assert self.completions == [0] and self.changes == [(0, 1)]
                    assert self.rd(ACK) == 1 and self.rd(NODE+8) == 148
                    assert self.rd(NODE+16) == (self.rc & 0xffffffff)
                    self.delivered = True
                    if self.cut:
                        self.paused = True
                        u.emu_stop()
                        return
                self.observed.append(('MATCH', 148))
                return  # the real ARM writer still runs
            if self.core == 0 and self.slicing and tag == self.cut:
                self.slicing = False
                u.emu_stop()
                return
        super().fake(u, addr, size, name)

    def run_call(self, start):
        super().run_call(start)
        if not self.paused:
            return
        self.paused = False
        u = self.u
        step = self.s['e470s_diag_step']
        assert self.core == 2 and u.reg_read(UC_ARM_REG_PC) == step
        rx = u.context_save()
        self.core, self.slicing = 0, True
        u.context_restore(self.parked)
        assert u.reg_read(UC_ARM_REG_PC) == self.s['wait_for_completion']
        super().run_call(self.s['wait_for_completion'])
        assert not self.slicing and u.reg_read(UC_ARM_REG_PC) == step
        assert self.changes == [(0, 1), (1, 0)] and not self.allocated
        assert self.rd(self.head) == self.head and not self.held
        self.parked = u.context_save()
        self.core = 2
        u.context_restore(rx)
        super().run_call(step)

    def exercise(self, nack, cut):
        self.nack, self.cut = nack, cut
        self.rc = -22 if nack else 0
        self.delivered = self.paused = self.slicing = False
        self.node, self.dispose = SO + 512, []
        self.setup()
        head = self.s['proxy_consumer_list']
        self.u.mem_write(head, struct.pack('<2I', self.node, self.node))
        self.u.mem_write(self.node, struct.pack('<7I', head, head, REG, 1, HI, HI, 0))
        for name in ('regulator_put', UNVOTE):
            pc = self.s[name]
            self.u.hook_add(uc.UC_HOOK_CODE, self.fake, name, begin=pc, end=pc)

        self.park = True
        self.call(0, ENTRY, park=True)
        assert self.commands == [(148, [(SW, 0)])] and not self.park
        assert self.rd(ACK) == 0 and self.rd(self.head) == NODE
        self.irq(148)
        assert self.delivered and self.unlocked(self.s['msm_rpm_data'] + 44)
        assert self.rd(ACK) == int(not cut)
        self.park = True
        self.call(0, None, park=True)
        assert self.commands[1:] == [(149, [(UV, LO)])], self.commands
        assert self.state() == (int(nack),) * 4
        self.irq(149)
        assert self.call(0, None) == 0
        assert self.state() == (int(nack),) * 4
        assert self.changes == [(0, 1), (1, 0)] * 2
        assert self.effects == ['allocated', 'free'] * 2
        assert self.dispose == [('regulator_put', REG), ('kfree', self.node)]
        assert self.rd(head) == self.rd(head+4) == head
        assert not self.allocated and not self.locks and not self.held
        assert not self.call(0, 'msm_rpm_waiting_for_ack')
        n = self.rd(RING+4)
        assert 0 < n < 12288 - 8 and not self.rd(self.s['rpm_lost'])
        return bytes(self.u.mem_read(RING+8, n))


def verify_sequence(tags, cut, rc):
    # The return lines carry errno, not a request id. Bind them by their
    # synchronous call window, then verify all ID-bearing records separately.
    names = [name for name, _ in tags]
    assert names.count('P7_S1_DIS_IN') == names.count('P7_S1_VOTE_IN') == 1
    i, j = names.index('P7_S1_DIS_IN'), names.index('P7_S1_VOTE_IN')
    assert i < j
    disable, unvote = tags[i:j], tags[j:]
    for seq, mid in ((disable, 148), (unvote, 149)):
        for name in ('P9_QUEUE', 'P8_A_ACK_IN', 'P9_LOOKUP', 'P9_LOCKED',
                     'P9_RX', 'P9_MATCH', 'P9_WOKE'):
            assert [v for k, v in seq if k == name] == [mid], (name, seq)
    steps = [('P8_A_ACK_IN', 148), ('P9_LOCKED', 148), ('P9_RX', 148),
             ('P9_WOKE', 148)] + [(k, rc) for k in RETURNS]
    steps.append(('P7_S1_USERS_POST', int(rc != 0)))
    before = cut.decode() if cut else 'P9_WOKE'
    where = next(i for i, (k, _) in enumerate(steps) if k == before)
    steps.insert(where, ('P9_MATCH', 148))
    keep = {k for k, _ in steps}
    assert [t for t in disable if t[0] in keep] == steps, disable
    assert [t for t in unvote if t[0] in ('P8_A_ACK_IN', 'P8_A_ACK_RET',
                                         'P7_S1_VOTE_RET')] == [
        ('P8_A_ACK_IN', 149), ('P8_A_ACK_RET', 0), ('P7_S1_VOTE_RET', 0)]
    return [t for t in disable if t[0].startswith('P9_')]


def check(boot, reader):
    assert sha256(reader.read_bytes()).hexdigest() == READER60
    image, syms = pinned(boot, '60')
    MARK['60'] = 'I60_97D2918F'
    prefix = b''.join(
        f'\nE470D1 3.10.84-e470s-dsi-boot6 id={len(BOOT):08x} {tag} rc=0\n'.encode()
        for tag in ('PRE_IRQ', 'BEGIN', MARK['60']))
    for cut in (None, b'P8_A_ACK_RET', b'P7_S1_USERS_POST'):
        traces = []
        for nack in (False, True):
            vm = Order(image, syms)
            trace = vm.exercise(nack, cut)
            row = parse(reader, BOOT + prefix + trace + RECOVERY, '60')
            assert row['frame'] == 'absent' and not row['loss_observed']
            tags = [(k.decode(), int(v)) for k, v in
                    re.findall(rb' (\w+) rc=(-?\d+)\n', trace)]
            traces.append(verify_sequence(tags, cut, vm.rc))
            print('PASS MATCH before', (cut or b'P9_WOKE').decode(),
                  'disable 148', vm.rc, 'unvote 149', 0)
        assert traces[0] == traces[1]  # P9 records alone cannot classify success.
    print('PASS 3 writer orders x ACK/NACK, distinct returns despite identical P9')


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('int60', type=Path)
    cli.add_argument('reader60', type=Path)
    args = cli.parse_args()
    if not __debug__:
        cli.error('assertions required')
    check(args.int60, args.reader60)
