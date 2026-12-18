#!/usr/bin/env python3
"""INT58/59/61: CPU1 resume and a late reschedule during CPU2 S:7 retries.

Use the packaged ARM images and CLI. Synthetic CPU slices, mapping, local
clock, cache, PMIC, SFPB grant, monitor and post-MMU continuation. Source
runqueue ownership and PID 1 enqueue inputs are fixtures. No hardware.
"""
import argparse
from hashlib import sha256
from pathlib import Path

import unicorn as uc
from unicorn.arm_const import (UC_ARM_REG_CP_REG, UC_ARM_REG_CPSR, UC_ARM_REG_LR,
                               UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R3, UC_ARM_REG_SP)

from check_handoff_lock import LOCK, layout
from check_idle_abort import CL, D, END, IDLE, REGS, SENDER, TASK, offset
from check_int56_phase import RECOVERY, RING, header, parse
from check_int56_s7_peer import OTHER, Peer
from check_int58_peer import Dual, READER58
from check_pc_balance import exercise
from check_rpm_route import pinned
from check_s7_readback import transactions

READER59 = 'c3a3c308ba989eb5c366d52636dd3d2d479514992b505d67cdc58f48b8f49b80'
READER61 = '79e16ca50e0527b1b4dab1a593bc2e40f554c7e0afb4bf4c8d7eacf6a0981b5a'


class Race(Dual):
    def __init__(self, reg, ver, timing='early', release=False, board=True):
        super().__init__(reg, ver, 'resume')
        self.timing, self.release, self.board = timing, release, board
        self.sgir = []
        self.withdraw = ver in ('59', '61') and board and not release

    def install(self, u, s, rd, wr):
        u.mem_write(s['jactive_idle'], bytes([int(self.board)]))
        super().install(u, s, rd, wr)
        wr(s['smp_cross_call'], s['gic_raise_softirq'])
        wr(s['gic_data'] + 4, D)
        wr(s['gic_data'] + 8, D + 0x2000)
        u.mem_write(s['gic_cpu_map'], bytes([1, 2, 4, 8]))
        u.hook_add(uc.UC_HOOK_MEM_WRITE, lambda vm, kind, addr, size, v, d:
                   self.sgir.append(v), begin=D + 0xf00, end=D + 0xf03)

    def issue(self, sender):
        # The standalone test models the locked destination runqueue.
        s = self.s
        self.wr(s['runqueues'] + offset(2), 1)
        gen = sender('e470s_idle_watch')
        assert gen & 255 == ord('t')
        for idx, code, cpu in [(0, 'C', 0), (1, 'E', 2), (10, '4', 2)]:
            sender('e470s_slot_stamp', idx, ord(code), cpu)
        self.wr(s['exec_resched_target'], TASK)
        self.wr(s['e470s_rx_cpu'], 3)
        self.wr(s['e470s_tx_cpu'], 1)
        assert not self.rd(IDLE) & 2
        sender('resched_task', TASK)
        assert self.rd(IDLE) & 2 and self.sgir == [0x40002]
        self.wr(s['exec_resched_target'], 0)
        self.wr(s['e470s_tx_cpu'], 0)
        sender('e470s_idle_report', gen)
        sender('e470s_s7_report')

    def prepare_window(self, u, s):
        u.mem_map(RING, 4096)
        for addr, val in [(s['ring'], RING), (RING, 0x4d474f4c), (s['slot_at'], 128),
                          (s['slot_crc'], self.crc), (s['slot_live'], 1),
                          (SENDER + 4, 1), (SENDER + 20, 0)]:
            self.wr(addr, val)
        u.mem_write(RING + 136, b'.' * self.width)

    def drive_contention(self, u, s, start):
        def advance(pc, end):
            return Peer.advance(self, pc, end)

        def sender(name, *args):
            ctx = u.context_save()
            u.reg_write(UC_ARM_REG_CP_REG, (15, 0, 0, 13, 0, 0, 4, offset(0)))
            u.reg_write(UC_ARM_REG_SP, SENDER + 8128)
            u.reg_write(UC_ARM_REG_LR, END)
            for reg, val in zip((*REGS, UC_ARM_REG_R3), args):
                u.reg_write(reg, val)
            advance(s[name], END)
            ret = u.reg_read(UC_ARM_REG_R0)
            u.context_restore(ctx)
            return ret

        def resume_one():
            self.finish_peer()
            assert self.returns == [0] and self.owner == OTHER
            assert self.rd(s['e470s_cpu1_pc']) == (256 | ord('Z'))

        self.prepare_window(u, s)
        # Pause at the entry to the existing MMIO trace hook.
        pc = advance(start, s['uncached_logk'])
        if self.timing in ('early', 'before'):
            resume_one()

        def probe():
            for _ in range(2):
                advance(pc, u.reg_read(UC_ARM_REG_LR))
                advance(u.reg_read(UC_ARM_REG_PC), pc)
        initial = int(self.timing != 'before')
        if initial:
            probe()
        assert self.calls == [['write', OTHER] * initial], self.calls
        if self.timing == 'late':
            resume_one()
        self.held(2)
        self.issue(sender)
        base = self.rd(s['ring']) + 8 + self.rd(s['slot_at'])
        self.observed = bytes(u.mem_read(base, self.width))
        self.held(2)
        assert u.reg_read(UC_ARM_REG_CPSR) & 128
        if self.release:
            self.owner = 0
        if not self.release and not self.withdraw:
            for _ in range(64 - initial):
                probe()
            self.held(2)
            assert self.calls[0] == ['write', OTHER] * 64
            assert self.rd(IDLE) & 2 and u.reg_read(UC_ARM_REG_CPSR) & 128
            print('BASELINE', self.timing, '64 busy transactions, IRQ masked, resched pending')
            self.owner = 0  # end bounded observation with a modeled grant
        return pc, initial

    def run(self, u, s, start, case, veto):
        if case != 'abort':
            Peer.advance(self, start, END)
            return
        pc, initial = self.drive_contention(u, s, start)
        Peer.advance(self, pc, END)
        self.saved = bytes(u.mem_read(RING + 136, self.width))
        assert self.rd(IDLE) & 2 and not u.reg_read(UC_ARM_REG_CPSR) & 128
        assert self.rd(LOCK) >> 16 == self.rd(LOCK) & 0xffff
        if self.withdraw:
            assert self.owner == OTHER and self.calls[0] == ['write', OTHER] * (initial + 1), self.calls
            assert self.saved[192:194] == b'b2', self.saved
            self.owner = 0  # synthetic firmware grant for the next idle iteration
        else:
            assert self.saved[192:194] == b'T2', self.saved
        # Deliver only after actual IRQ-enabled return. The IAR queue
        # and IRQ exception entry are fixtures, not evidence of reception.
        self.deliver()
        # A separate synthetic scheduler step services the request only
        # after checking the real ARM handler and its retained flag.
        self.wr(IDLE, self.rd(IDLE) & ~2)

    def deliver(self):
        u, s = self.u, self.s
        irq, pending = D + 0x2000, s['pending_ipi'] + offset(2)
        assert self.rd(pending) == 4, self.rd(pending)
        ctx = u.context_save()
        observed, queue = [], [2, 1023]

        def ack(vm, kind, addr, size, value, extra):
            assert size == 4 and queue
            self.wr(addr, queue.pop(0))

        def record(vm, addr, size, name):
            assert vm.reg_read(UC_ARM_REG_CPSR) & 128
            if name == 'handle_IPI':
                assert vm.reg_read(UC_ARM_REG_R0) == 2
            observed.append(name)

        hooks = [u.hook_add(uc.UC_HOOK_MEM_READ, ack, begin=irq+12, end=irq+12)]
        for name in ('handle_IPI', 'scheduler_ipi'):
            hooks.append(u.hook_add(uc.UC_HOOK_CODE, record, name, begin=s[name], end=s[name]))
        u.reg_write(UC_ARM_REG_CPSR, 0xd3)
        u.reg_write(UC_ARM_REG_LR, END)
        u.reg_write(UC_ARM_REG_SP, IDLE + 8128)
        u.reg_write(UC_ARM_REG_R0, D + 0xb000)
        Peer.advance(self, s['gic_handle_irq'], END)
        assert not queue and observed == ['handle_IPI', 'scheduler_ipi'], (queue, observed)
        assert self.rd(irq + 16) == 2 and not self.rd(pending) and self.rd(IDLE) & 2
        for hook in hooks:
            u.hook_del(hook)
        u.context_restore(ctx)


    def guards(self):
        """Drive callbacks on synthetic masks, using the actual pending bit.

        A modeled grant is given on retry for non-cancellable paths. In
        particular a final core must reach the handoff even with late work.
        """
        u, s = self.u, self.s
        w, r = self.wr, self.rd
        original = r(CL + 28)
        assert original and r(CL + 688) == 15 and r(s['cpu_cluster'] + offset(2)) == CL
        u.reg_write(UC_ARM_REG_CPSR, 0xd3)
        u.reg_write(UC_ARM_REG_CP_REG, (15, 0, 0, 13, 0, 0, 4, offset(2)))
        # Caller, pending bit and cluster inputs only, never force lock state.
        for flag, device, mask, idle, pending, owned in (
                (3, original, 15, True, True, True),
                (1, 0, 4, True, True, True),
                (0, original, 4, False, True, True),
                (0, original, 4, True, False, True),
                (0xfffffff5, original, 4, True, True, False)):
            w(CL + 28, device)
            w(original + 8, 3)
            w(CL + 692, mask)
            w(IDLE, (r(IDLE) & ~2) | (2 if pending else 0))
            self.owner = OTHER
            u.reg_write(UC_ARM_REG_LR, END)
            u.reg_write(UC_ARM_REG_SP, IDLE + 8128)
            u.reg_write(UC_ARM_REG_R0, 2)
            path = 'lpm_cpu_pre_pc_idle' if idle else 'lpm_cpu_pre_pc_cb'
            pc = Peer.advance(self, s[path], s['uncached_logk'])
            if owned:
                for _ in range(2):
                    Peer.advance(self, pc, u.reg_read(UC_ARM_REG_LR))
                    Peer.advance(self, u.reg_read(UC_ARM_REG_PC), pc)
                assert self.calls[-1] == ['write', OTHER]
                self.owner = 0
            Peer.advance(self, pc, END)
            result = u.reg_read(UC_ARM_REG_R0)
            assert result == flag, (result, flag)
            assert r(LOCK) >> 16 == r(LOCK) & 0xffff
            assert self.calls[-1] == ['write', OTHER] + (['write', 130] if owned else [])
            if owned:
                self.monitor()
            else:
                assert self.owner == OTHER
        print('PASS final core, missing provider, generic callback, no work, busy + work')


def check(boot, app, ver):
    reader = {'58': READER58, '59': READER59, '61': READER61}[ver]
    assert sha256(app.read_bytes()).hexdigest() == reader
    im, s = pinned(boot, ver)
    reg = layout(boot.read_bytes())
    transactions(ver, im, s, reg)
    traces = {}
    for timing, release, board in [('early', False, True), ('late', False, True),
                                   ('early', True, True), ('late', True, True),
                                   ('early', False, False), ('before', False, True),
                                   ('before', True, True)]:
        r = Race(reg, ver, timing, release, board)
        assert exercise(im, s, 'fixed', 3, 2, observer=r, handoff=r) == 4
        print('INT' + ver, timing, 'grant', release, 'board', board, 'reads',
              len(r.calls[0]) // 2, 'result', r.saved[192:194].decode())
        assert r.calls[1:] == [['write', 130], ['write', 130]], r.calls
        assert not r.owner
        def report(buf):
            return parse(app, r.head + buf + b'\n' + RECOVERY, ver)
        early, final = report(r.observed), report(r.saved)
        # All 32 slots, including unobserved fields. No physical log
        # contents, boot metadata or identifiers are needed for the fixture.
        expected = dict(worker='C0', queue='E2', resched='T2')
        expected.update({'sgir-target': 'C2', 'enqueue-state': '42',
                         'phase-at-queue': 't2', 'phase-after-decision': 't2',
                         'phase-after-signal': 't2', 'cpu1-at-queue': 'Z1',
                         'cpu1-after-signal': 'Z1'})
        if timing != 'before':
            expected['s7-first'] = 'B2'
        assert len(early['slots']) == 32
        assert {k: v for k, v in early['slots'].items() if v} == expected, early['slots']
        assert early['s7_token'] == (None if timing == 'before' else 129)
        assert not early['slots']['suspend-result'] and not early['slots']['s7-match']
        assert final['cpu1_samples'] == dict(queue='Z1', signal='Z1', relation='same_cpu1_attempt')
        assert not any(final['pid1_evidence'].values())
        cells = final['slots']
        assert [cells[k] for k in ('spm-return', 'sleep-return', 'cleanup')] == ['N2', 'r2', 'd2']
        assert not cells['rx-observed'] and not cells['iar-source']
        assert cells['s7-match'] == (None if r.withdraw else 'L2')
        if ver in ('59', '61'):
            assert final['idle_withdrawn'] == r.withdraw
            assert not early['idle_withdrawn']
        traces[timing, release, board] = r.head + r.saved + b'\n'
        if timing == 'early' and r.withdraw:
            r.guards()
            # A missing result is unknown, even if the first read mismatched.
            blank = r.saved[:192] + b'.' * 8 + r.saved[200:]
            assert not report(blank)['idle_withdrawn']
            torn = r.saved[:194] + b'.' * 6 + r.saved[200:]
            parse(app, r.head + torn + b'\n' + RECOVERY)
            first = r.head + blank + b'\n'
            parse(app, first + traces[timing, release, board] + RECOVERY)
            second = Race(reg, ver, timing, release, board)
            second.head, second.crc = header(ver, len(first))
            assert exercise(im, s, 'fixed', 3, 2, observer=second, handoff=second) == 4
            combined = first + second.head + second.saved + b'\n' + RECOVERY
            assert not parse(app, combined, ver)['idle_withdrawn']
    for grant in (False, True):
        assert traces['early', grant, True] == traces['late', grant, True]
    assert (traces['early', False, True] == traces['early', True, True]) == (ver == '58')
    assert traces['early', False, False] == traces['early', True, True]
    if ver in ('59', '61'):
        # Mix two individually CRC-valid cells from incompatible outcomes.
        a, b = traces['early', False, True], traces['early', True, True]
        index = len(a) - 257 + 29 * 8
        assert b[index:index+2] == b'L2'
        parse(app, a[:index] + b[index:index+8] + a[index+8:] + RECOVERY)
    print('PASS INT' + ver, '7 races, retry, SGIR and synthetic delivery to linked handler')
    return traces['early', False, True]


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    for key in ('int58', 'reader58', 'int59', 'reader59'):
        cli.add_argument(key, type=Path)
    args = cli.parse_args()
    if not __debug__:
        cli.error('assertions required')
    old = check(args.int58, args.reader58, '58')
    new = check(args.int59, args.reader59, '59')
    parse(args.reader59, old + RECOVERY)
    parse(args.reader58, new + RECOVERY)
    print('PASS cross-version rejection')
