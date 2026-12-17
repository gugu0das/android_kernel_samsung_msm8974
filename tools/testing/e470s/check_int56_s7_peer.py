#!/usr/bin/env python3
"""INT56 S:7 first mismatch, delayed retry vs return before u2.

The AArch32 finisher and SFPB loops run on a single, interleaved VM.
Per-CPU context, MMIO arbitration, cache work, security monitor release
and the scheduling events supplied to the ARM recorder are fixtures.
No firmware, physical IRQ delivery or timing is measured.
"""
import argparse
from hashlib import sha256
from pathlib import Path

import unicorn as uc
from unicorn.arm_const import (UC_ARM_REG_CP_REG, UC_ARM_REG_CPSR, UC_ARM_REG_LR,
                               UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_SP)

from check_handoff_lock import LOCK, PEER, TID, layout
from check_idle_abort import CL, END, REGS, SENDER, offset
from check_int56_phase import Late, READER56, RECOVERY, RING, parse
from check_pc_balance import exercise
from check_rpm_route import pinned

OTHER = 128 + 1


class Peer(Late):
    def __init__(self, reg, order, version='56'):
        super().__init__(version, 'abort', 'remote-busy', reg, 't')
        self.delayed = order == 'retrying'
        self.published = order == 'published'
        self.peer_ops = []

    def write(self, u, reg, size, value, data):
        if self.cpu1_active:
            self.held(1)
            assert (reg, size, value) == (self.reg, 4, OTHER) and not self.owner
            self.peer_ops.append('write')
            self.owner = value
            return
        super().write(u, reg, size, value, data)

    def read(self, u, reg, size, data):
        if self.cpu1_active:
            self.held(1)
            assert (reg, size) == (self.reg, 4) and self.owner == OTHER
            self.peer_ops.append(self.owner)
            return self.owner
        return super().read(u, reg, size, data)

    def advance(self, pc, stop):
        self.u.ctl_flush_tb()
        self.u.emu_start(pc, stop, count=20000)
        assert self.u.reg_read(UC_ARM_REG_PC) == stop
        return stop

    def install(self, u, s, rd, wr):
        super().install(u, s, rd, wr)
        # CPU1 is the modeled non-final peer on the same cluster. Start
        # at its linked finisher, stop before the monitor executes.
        wr(s['cpu_cluster'] + offset(1), CL)
        assert rd(CL + 692) == 2

        def auxiliary(vm, pc, size, name):
            value = 0
            if name == 'debug_smp_processor_id':
                value = rd((vm.reg_read(UC_ARM_REG_SP) & ~8191) + 20)
                assert value == 1
            vm.reg_write(UC_ARM_REG_R0, value)
            vm.reg_write(UC_ARM_REG_PC, vm.reg_read(UC_ARM_REG_LR))

        hooks = []
        for name in ('debug_smp_processor_id', 'uncached_logk', 'sched_clock',
                     'is_scm_armv8', 'v7_flush_kern_cache_louis'):
            hooks.append(u.hook_add(uc.UC_HOOK_CODE, auxiliary, name,
                                    begin=s[name], end=s[name]))
        ctx = u.context_save()
        self.cpu1_active = True
        u.reg_write(UC_ARM_REG_CPSR, 0xd3)
        u.reg_write(UC_ARM_REG_CP_REG, (15, 0, 0, 13, 0, 0, 4, offset(1)))
        u.reg_write(UC_ARM_REG_SP, PEER + 8128)
        u.reg_write(UC_ARM_REG_LR, END)
        u.reg_write(UC_ARM_REG_R0, 0)
        pc = self.advance(s['msm_pm_collapse'], s['_raw_spin_unlock'])
        assert self.peer_ops == ['write', OTHER] and self.owner == OTHER
        assert u.reg_read(UC_ARM_REG_R0) == LOCK
        self.held(1)
        self.advance(pc, s['scm_call_atomic1'])
        assert tuple(u.reg_read(r) for r in REGS) == (1, 2, 0)
        assert rd(LOCK) >> 16 == (rd(LOCK) & 0xffff) and self.owner == OTHER
        for handle in hooks:
            u.hook_del(handle)
        u.context_restore(ctx)
        self.cpu1_active = False

    def run(self, u, s, start, case, veto):
        if self.saved is not None or case != self.case or veto is not None:
            return super().run(u, s, start, case, veto)

        def sender(fn, *args):
            ctx = u.context_save()
            u.reg_write(UC_ARM_REG_CP_REG, (15, 0, 0, 13, 0, 0, 4, offset(0)))
            u.reg_write(UC_ARM_REG_SP, SENDER + 8128)
            u.reg_write(UC_ARM_REG_LR, END)
            for reg, arg in zip(REGS, args):
                u.reg_write(reg, arg)
            self.advance(s[fn], END)
            ret = u.reg_read(UC_ARM_REG_R0)
            u.context_restore(ctx)
            return ret

        def transaction(pc):
            # Pause at the existing trace hook before the next MMIO access.
            for _ in range(2):
                pc = self.advance(pc, u.reg_read(UC_ARM_REG_LR))
                pc = self.advance(pc, s['uncached_logk'])
            return pc

        u.mem_map(RING, 4096)
        for addr, val in [(s['ring'], RING), (RING, 0x4d474f4c), (s['slot_at'], 128),
                          (s['slot_crc'], self.crc), (s['slot_live'], 1),
                          (SENDER + 4, 1), (SENDER + 20, 0)]:
            self.wr(addr, val)
        u.mem_write(RING + 136, b'.' * self.width)
        pc = self.advance(start, s['_remote_spin_lock_rlock_id'])
        caller = u.reg_read(UC_ARM_REG_LR)
        pc = transaction(self.advance(pc, s['uncached_logk']))
        assert self.calls == [['write', OTHER]]
        phase = sender('e470s_idle_watch')
        assert phase >> 8 and phase & 255 == ord('t')
        # Feed the observed sender-side decisions to the ARM recorder.
        # Do not inject the first token, CPU2 phase, or return state.
        for idx, code, cpu in [(0, 'C', 0), (1, 'E', 2), (2, 'T', 2),
                               (8, 'C', 2), (10, '4', 2)]:
            sender('e470s_slot_stamp', idx, ord(code), cpu)
        sender('e470s_idle_report', phase)
        if self.delayed:
            for _ in range(15):
                pc = transaction(pc)
            assert self.calls == [['write', OTHER] * 16] and self.owner == OTHER
        else:
            self.owner = 0  # modeled peer firmware release
            pc = self.advance(pc, caller)
            assert self.calls == [['write', OTHER, 'write', TID]] and self.owner == TID
        if self.published:
            # Continue the successful retry just past phase publication.
            pc = self.advance(pc, s['_raw_spin_unlock'])
            assert u.reg_read(UC_ARM_REG_R0) == LOCK
        self.held(2)
        expected = (phase & ~255) | ord('u') if self.published else phase
        assert self.rd(s['e470s_cpu2_phase']) == expected
        if self.version in ('57', '58'):
            # One cached match only on successful readback, before 'u'.
            assert self.rd(s['e470s_s7_match']) == (0 if self.delayed else phase & ~255)
        sender('e470s_s7_report')
        self.observed = bytes(u.mem_read(RING + 136, self.width))
        if self.delayed:
            self.owner = 0  # end the bounded contrast, allow a real retry
        self.advance(pc, END)
        self.saved = bytes(u.mem_read(RING + 136, self.width))
        assert self.saved[192:194] == b'T2'
        assert self.calls[-1][-2:] == ['write', TID] and not self.owner


def check(boot, reader):
    assert sha256(reader.read_bytes()).hexdigest() == READER56
    image, s = pinned(boot, '56')
    reg = layout(boot.read_bytes())
    samples = []
    for order in ('returned', 'retrying', 'published'):
        probe = Peer(reg, order)
        assert exercise(image, s, 'fixed', 3, 2, observer=probe, handoff=probe) == 4
        payload = probe.head + probe.observed + b'\n' + RECOVERY
        result = parse(reader, payload, '56')
        cells = result['slots']
        late = 'u2' if probe.published else 't2'
        assert len(cells) == 29
        assert {k: v for k, v in cells.items() if v is not None} == {
            'worker': 'C0', 'queue': 'E2', 'resched': 'T2', 'sgir-target': 'C2',
            'enqueue-state': '42', 'phase-at-queue': 't2', 'phase-after-decision': 't2',
            's7-first': 'B2', 'phase-after-signal': late}
        assert result['s7_first_read'] == 'mismatch' and result['s7_token'] == OTHER
        assert result['post_signal_cpu2'] == late and not result['continuation']
        assert result['pid1_evidence'] == dict(picked=None, restored=None,
                                               switch_record=False, wait_out=False,
                                               stop_return=None, exec_rc=None, user_tid=False)
        samples.append(probe.observed)
        print('PASS', order, 'B2', late, 'later modeled abort')
    assert samples[0] == samples[1] and len(samples[0]) == 232
    assert samples[0][:224] == samples[2][:224] and samples[0][224:] != samples[2][224:]
    print('PASS identical 29 cells before u2, only slot 28 changes after publication')


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('int56', type=Path)
    cli.add_argument('reader56', type=Path)
    args = cli.parse_args()
    if not __debug__:
        cli.error('assertions required')
    check(args.int56, args.reader56)
