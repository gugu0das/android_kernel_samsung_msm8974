#!/usr/bin/env python3
"""Compare CPU1 across CPU2's queue and post-complete samples.

The shared VM executes both ARM paths in controlled slices. The caller,
clock/cache helpers, monitor response and the token lifetime are fixtures.
An observed token is deliberately independent of the return path.
"""
import argparse
from hashlib import sha256
from pathlib import Path
import struct
from zlib import crc32

import unicorn as uc
from unicorn.arm_const import (UC_ARM_REG_CP_REG, UC_ARM_REG_CPSR, UC_ARM_REG_LR,
                               UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_SP)

from check_handoff_lock import LOCK, PEER, PEER_TASK, layout
from check_idle_abort import BASE, CL, END, REGS, offset
from check_int56_phase import Late, RECOVERY, header, parse
from check_int56_s7_peer import OTHER, Peer
from check_int57_s7 import READER57
from check_pc_balance import MM, exercise
from check_rpm_route import pinned
from check_s7_readback import transactions
from check_s7_return import after_bl

READER58 = 'd3b4a607d69bc0db44d6ca47cc5aa51fa9629312af92417e8ea638851a04b2ed'


class Dual(Peer):
    """CPU1 takes S:7. CPU2 subsequently samples 129 and retries."""
    def __init__(self, reg, ver, result, order='retrying'):
        super().__init__(reg, order, ver)
        self.result = result
        self.returns = []

    def peer_entry(self):
        u, s = self.u, self.s
        u.reg_write(UC_ARM_REG_CPSR, 0xd3)
        u.reg_write(UC_ARM_REG_CP_REG, (15, 0, 0, 13, 0, 0, 4, offset(1)))
        u.reg_write(UC_ARM_REG_SP, PEER + 8128)
        u.reg_write(UC_ARM_REG_LR, END)
        for r in REGS:
            u.reg_write(r, 1)  # CPU1, from_idle, notify_rpm
        return s['msm_pm_spm_power_collapse']

    def install(self, u, s, rd, wr):
        Late.install(self, u, s, rd, wr)
        wr(s['cpu_cluster'] + offset(1), CL)
        wr(PEER_TASK + 536, MM)
        wr(s['idmap_pgd'], BASE)
        assert rd(CL + 692) == 2

        def helper(vm, pc, size, name):
            if not self.cpu1_active:
                return
            a, _, c = (vm.reg_read(reg) for reg in REGS)
            if name == '__cpu_suspend_save':
                self.sp = c
                wr(a + 4, c)
            if name == 'suspend_return':
                self.returns.append(a)
                return
            if name == 'debug_smp_processor_id':
                assert rd((vm.reg_read(UC_ARM_REG_SP) & ~8191) + 20) == 1
            vm.reg_write(UC_ARM_REG_R0, int(name == 'debug_smp_processor_id'))
            vm.reg_write(UC_ARM_REG_PC, vm.reg_read(UC_ARM_REG_LR))

        for name in ('debug_smp_processor_id', 'uncached_logk', 'sched_clock',
                     'is_scm_armv8', 'v7_flush_kern_cache_louis', 'cpu_v7_switch_mm',
                     'msm_spm_set_low_power_mode', 'msm_pm_boot_config_before_pc',
                     'msm_pm_boot_config_after_pc', 'msm_jtag_save_state',
                     'msm_jtag_restore_state', 'cpu_init', '__cpu_suspend_save'):
            u.hook_add(uc.UC_HOOK_CODE, helper, name, begin=s[name], end=s[name])
        pc = after_bl(s, rd, 'msm_pm_spm_power_collapse', 'cpu_suspend', 768)
        u.hook_add(uc.UC_HOOK_CODE, helper, 'suspend_return', begin=pc, end=pc)
        ctx = u.context_save()
        self.cpu1_active = True
        pc = super().advance(self.peer_entry(), s['_raw_spin_unlock'])
        assert self.peer_ops == ['write', OTHER] and self.owner == OTHER
        self.held(1)
        assert u.reg_read(UC_ARM_REG_R0) == LOCK
        if self.version == '58':
            assert rd(s['e470s_cpu1_pc']) == 256 + ord('U')
        super().advance(pc, s['scm_call_atomic1'])
        assert PEER < self.sp < PEER + 8128
        assert tuple(u.reg_read(r) for r in REGS) == (1, 2, 0)
        assert rd(LOCK) >> 16 == rd(LOCK) & 0xffff
        if self.version == '58':
            assert rd(s['e470s_cpu1_pc']) == 256 + ord('H')
        self.peer_ctx = u.context_save()
        u.context_restore(ctx)
        self.cpu1_active = False

    def advance(self, pc, stop):
        u, s = self.u, self.s
        if pc == s['e470s_s7_report'] and self.result != 'held':
            self.finish_peer()
        return super().advance(pc, stop)

    def finish_peer(self):
        u, s = self.u, self.s
        ctx = u.context_save()
        self.cpu1_active = True
        u.context_restore(self.peer_ctx)
        if self.result == 'resume':
            # Synthetic post-MMU handoff. Do not inject cpu_suspend's result.
            u.reg_write(UC_ARM_REG_SP, self.sp)
            entry = s['cpu_resume_after_mmu']
        else:
            u.reg_write(UC_ARM_REG_R0, (-5 if self.result == 'error' else 0) & 0xffffffff)
            entry = u.reg_read(UC_ARM_REG_LR)
        super().advance(entry, END)
        assert self.returns == [int(self.result != 'resume')], self.returns
        assert u.reg_read(UC_ARM_REG_R0) == int(self.result == 'resume')
        if self.result == 'next':
            # A new register-save attempt starts, before touching cluster locks.
            super().advance(self.peer_entry(), s['cpu_suspend'])
        u.context_restore(ctx)
        self.cpu1_active = False


class PeerIdle:
    # Independent idle call, with the S:7 provider mocked as in the original
    # balance test. Verify CPU1 cleanup before reusing the same VM.
    def __init__(self):
        self.states = []

    def run(self, u, s, start, case, veto):
        u.emu_start(start, END, count=20000)
        if 'e470s_cpu1_pc' in s:
            word, = struct.unpack('<I', u.mem_read(s['e470s_cpu1_pc'], 4))
            self.states.append((case, word >> 8, chr(word & 255)))


def check(boot, reader, ver):
    assert sha256(reader.read_bytes()).hexdigest() == (READER58 if ver == '58' else READER57)
    image, s = pinned(boot, ver)
    reg = layout(boot.read_bytes())
    transactions(ver, image, s, reg)
    for mask in (0, 4):
        idle = PeerIdle()
        assert exercise(image, s, 'fixed', 3, mask, core=1, observer=idle) == 4
        expected = [('abort', 1, 'T'), ('resume', 2, 'Z'),
                    ('nomap', 3, 'G'), ('early', 4, 'Z')]
        assert idle.states == (expected if ver == '58' else []), idle.states
        print('PASS INT' + ver, 'CPU1 cleanup', mask, idle.states)

    def run(probe):
        assert exercise(image, s, 'fixed', 3, 2, observer=probe, handoff=probe) == 4
        return probe

    def report(probe, raw):
        line = probe.head + raw + b'\n'
        data = parse(reader, line + RECOVERY, ver)
        assert not data['user'] and not data['continuation']
        cells = data['slots']
        assert len(cells) == (32 if ver == '58' else 30)
        assert all(not cells[k] for k in ('iar-source', 'rx-observed', 'resumed',
                                          'picked', 'stop-return'))
        return cells, line

    traces = {}
    for result, last in [('held', 'H1'), ('error', 'T1'), ('abort', 'T1'),
                         ('resume', 'Z1'), ('next', 'X1')]:
        p = run(Dual(reg, ver, result))
        cells, line = report(p, p.observed)
        assert [cells[k] for k in ('s7-first', 'phase-after-signal', 's7-match',
                                   'suspend-result')] == ['B2', 't2', None, None]
        assert p.returns == ([] if result == 'held' else [int(result != 'resume')])
        if ver == '58':
            assert (cells['cpu1-at-queue'], cells['cpu1-after-signal']) == ('H1', last)
        final, _ = report(p, p.saved)
        assert (final['s7-match'], final['suspend-result']) == ('L2', 'T2')
        assert p.saved[240:] == p.observed[240:]
        traces[result] = line
        print('PASS INT' + ver, result, p.returns, cells.get('cpu1-after-signal'))
    assert len(set(traces.values())) == (4 if ver == '58' else 1)
    assert traces['abort'] == traces['error']
    if ver == '57':
        return traces
    assert len({line[:-17] for line in traces.values()}) == 1
    # The same CPU1 return can accompany either a modeled early release or
    # delayed release. CPU2 records a matching read independently.
    for result in ('resume', 'error'):
        p = run(Dual(reg, ver, result, 'returned'))
        cells, _ = report(p, p.observed)
        assert cells['s7-match'] == 'A2' and cells['s7-first'] == 'B2'
        assert cells['cpu1-after-signal'] == ('Z1' if result == 'resume' else 'T1')
    # First token 129 alone cannot supply a CPU1 sample.
    p = run(Late(ver, 'abort', 'remote-busy', reg, 't'))
    cells, blank = report(p, p.observed)
    assert cells['s7-first'] == 'B2' and not cells['s7-match']
    assert not cells['cpu1-at-queue'] and not cells['cpu1-after-signal']
    for result, line in traces.items():
        assert line[-17:-1] != blank[-17:-1]
    # Explicitly synthetic capture damage and second-boot contrasts.
    line = traces['resume']
    for invalid in (line[:-17] + b'.' * 8 + line[-9:], line[:-5] + b'....\n',
                    line[:-17] + line[-9:-1] + line[-17:-9] + b'\n'):
        parse(reader, invalid + RECOVERY)
    parse(reader, blank + line + RECOVERY)  # reused session ID
    # Rebase a legitimate second frame, including all per-slot CRCs.
    head, key = header(ver, len(blank))
    body = bytearray(line[-257:-1])
    for i in range(32):
        off = 8 * i
        if body[off:off+2] != b'..':
            tag = crc32(bytes([i]) + body[off:off+2], key) & 0xffffff
            body[off+2:off+8] = f'{tag:06x}'.encode()
    first = parse(reader, blank + head + body + b'\n' + RECOVERY, ver)
    assert first['later_launches_ignored'] == 1
    assert first['cpu1_samples']['relation'] == 'unobserved'
    assert not first['slots']['cpu1-after-signal']
    print('PASS CPU2 match independent, blank, missing first, torn, swapped and later boot')
    return traces


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    for key in ('int57', 'reader57', 'int58', 'reader58'):
        cli.add_argument(key, type=Path)
    args = cli.parse_args()
    if not __debug__:
        cli.error('assertions required')
    old = check(args.int57, args.reader57, '57')
    new = check(args.int58, args.reader58, '58')
    parse(args.reader57, new['resume'] + RECOVERY)
    parse(args.reader58, old['resume'] + RECOVERY)
    print('PASS cross-version rejection')
