#!/usr/bin/env python3
"""INT59: continue the same stopper caller through mm_alloc and its result.

Only provide slab/page backing and mock the cache clean here. Reuse the
existing scheduler, task and high-vector ARM fixture. No device or MMU.
"""
import argparse
from hashlib import sha256
from pathlib import Path

from unicorn import UC_HOOK_MEM_WRITE
from unicorn.arm_const import (
    UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_SP,
)

from check_handoff_lock import layout
from check_idle_abort import D
from check_int55_reader import RECOVERY
from check_int56_phase import parse
from check_int59_late import READER59
from check_int59_wait import BPRM, FILE, StopRace, Wait
from check_irq_pick import CURR, INIT, PID, TOP, hook, unexpected
from check_pc_balance import exercise
from check_rpm_route import pinned
from check_s7_return import after_bl
from check_stopper_wait import TI

# Separate buffers for the new mm, the cache identities and two order-2
# directories. Never use the active mm or the caller's stack as backing.
NEW = D + 0x50000
CACHE, VMA = NEW + 0x1000, NEW + 0x2000
PGD, TEMPLATE = NEW + 0x4000, NEW + 0x8000
SIZE, USER = 16384, 12224
MM_SIZE = 432
PGD_INPUT = bytes(range(256)) * (SIZE // 256)
POISON = b'\xa5' * SIZE


class Allocation(Wait):
    # No release of a live mm is expected before VMA setup.
    release_event = staticmethod(unexpected)

    def task(self):
        assert self.u.reg_read(UC_ARM_REG_SP) & ~8191 == TI
        assert self.rd(TI + 20) == 2 and self.rd(TI + 12) == INIT
        assert self.rd(self.rq + CURR) == INIT and self.rd(INIT + PID) == 1
        assert not self.rd(INIT + 532) and self.rd(INIT + 536) == self.active
        assert self.rd(BPRM + 152) == FILE

    def event(self, u, addr, size, name):
        self.task()
        a, b = u.reg_read(UC_ARM_REG_R0), u.reg_read(UC_ARM_REG_R1)
        self.calls.append(name)
        if name == 'mm_init':
            assert a == NEW and u.mem_read(NEW, MM_SIZE) == bytes(MM_SIZE)
            return
        if name == 'pgd_alloc':
            assert a == NEW and self.rd(NEW + 36) == self.rd(NEW + 40) == 1
            return
        if name == 'kmem_cache_alloc':
            assert (a, b) == (CACHE, 0xd0)
            value = 0 if self.case == 'no_mm' else NEW
        elif name == '__get_free_pages':
            assert (a, b) == (0xd0, 2)
            value = 0 if self.case == 'no_pgd' else PGD
        elif name == 'cpu_v7_dcache_clean_area':
            assert (a, b) == (PGD, SIZE)
            assert u.mem_read(PGD, SIZE) == bytes(USER) + PGD_INPUT[USER:]
            value = 0
        else:
            assert name == 'kmem_cache_free' and (a, b) == (CACHE, NEW)
            assert self.case == 'no_pgd' and not self.rd(NEW + 32)
            value = 0
        u.reg_write(UC_ARM_REG_R0, value)
        u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))

    def record_assignment(self, u, kind, addr, size, value, unused):
        # A failing return still writes NULL to the initially empty field.
        assert addr == BPRM + 136 and size == 4
        assert self.rd(u.reg_read(UC_ARM_REG_PC)) == 0xe5840088  # str r0,[r4,#136]
        assert u.reg_read(UC_ARM_REG_R0) == value
        self.assignments.append(value)

    def prepare(self, case):
        u, s = self.u, self.s
        self.case, self.calls, self.assignments = case, [], []
        self.active = self.rd(INIT + 536)
        assert self.active and self.active != NEW
        self.task()
        assert not self.rd(BPRM + 136)
        assert u.reg_read(UC_ARM_REG_PC) == s['mm_alloc']
        u.mem_map(NEW, 3 * SIZE)
        u.mem_write(NEW, POISON[:MM_SIZE])
        u.mem_write(PGD, POISON)
        u.mem_write(TEMPLATE, PGD_INPUT)
        self.wr(s['mm_cachep'], CACHE)
        self.wr(s['vm_area_cachep'], VMA)
        self.wr(s['cr_alignment'], 1 << 13)  # high vectors
        self.wr(s['init_mm'] + 32, TEMPLATE)
        u.hook_add(UC_HOOK_MEM_WRITE, self.record_assignment,
                   begin=BPRM + 136, end=BPRM + 139)
        hook(u, s['mm_init.isra.48'], self.event, 'mm_init')
        for name in ('pgd_alloc', 'kmem_cache_alloc', '__get_free_pages',
                     'cpu_v7_dcache_clean_area', 'kmem_cache_free'):
            hook(u, s[name], self.event, name)
        for name in ('pgd_free', 'free_pages', '__mmdrop', 'mmput'):
            hook(u, s[name], self.release_event, name)

    def proceed(self, case, reader):
        before = self.reach_alloc()[-1][1]
        self.prepare(case)
        u, s, rd = self.u, self.s, self.rd
        ok = case == 'ok'
        # Observe the real ARM return before do_execve stores bprm->mm.
        self.execute(u.reg_read(UC_ARM_REG_PC), self.alloc_ret)
        self.task()
        assert u.reg_read(UC_ARM_REG_SP) == TI + TOP
        result = u.reg_read(UC_ARM_REG_R0)
        assert result == (NEW if ok else 0) and not rd(BPRM + 136)
        expected = ['kmem_cache_alloc']
        if case == 'no_mm':
            assert u.mem_read(NEW, MM_SIZE) == POISON[:MM_SIZE]
        else:
            expected += ['mm_init', 'pgd_alloc', '__get_free_pages',
                         'cpu_v7_dcache_clean_area' if ok else 'kmem_cache_free']
        assert self.calls == expected, self.calls
        assert u.mem_read(TEMPLATE, SIZE) == PGD_INPUT
        if ok:
            assert rd(NEW + 32) == PGD and rd(NEW + 36) == rd(NEW + 40) == 1
            assert rd(NEW + 92) == rd(NEW + 96) == NEW + 92
        else:
            assert u.mem_read(PGD, SIZE) == POISON
        assert not self.assignments and before == self.log()

        pc = s['do_execve']
        length = min(a for a in s.values() if a > pc) - pc
        if ok:
            # Stop before requesting the initial stack VMA.
            end = after_bl(s, rd, 'do_execve', 'kmem_cache_alloc', length) - 4
        else:
            # Follow the negative return to out_file, before file cleanup.
            branch = after_bl(s, rd, 'do_execve', 'e470s_exec_mm_done', length) + 4
            assert rd(branch) >> 24 == 0x1a  # forward bne
            end = branch + 8 + (rd(branch) & 0xffffff) * 4
            assert pc < end < pc + length and rd(end) == 0xe5942098
        self.execute(u.reg_read(UC_ARM_REG_PC), end)
        self.task()
        assert self.calls == expected and self.assignments == [result]
        assert rd(BPRM + 136) == result
        assert not rd(s['exec_lost'])
        if ok:
            assert u.reg_read(UC_ARM_REG_R0) == VMA
            assert self.marks()[-2:] == [('S6_ALLOC_RET', 0), ('S6_STACK_IN', 0)]
        else:
            assert self.marks()[-1] == ('S6_ALLOC_RET', -12)
        log = self.log()
        row = parse(reader, log + RECOVERY, '59', selection='restored')
        assert row['slots']['stop-return'] == 'W2'
        assert row['slots']['rx-observed'] == ('H2' if self.delivered else None)
        sync = row['sync']
        assert sync['S8_WAIT_OUT'] == 2 and sync['S6_STOP_RET'] == 0
        assert sync['S6_SCHED_OUT'] == 2 and sync['S6_MM_IN'] == 0
        assert sync['S6_ALLOC_RET'] == (0 if ok else -12)
        assert sync.get('S6_STACK_IN') == (0 if ok else None)
        assert sync.get('E5_MM_RET') == (None if ok else -12)
        assert 'S6_STACK_RET' not in sync and not row['pid1_evidence']['user_tid']
        print('PASS', self.scenario, case, 'S6_ALLOC_RET', sync['S6_ALLOC_RET'],
              'free requests', self.calls.count('kmem_cache_free'), 'stack entry', ok)
        return before, log


def compare(image, reader):
    assert sha256(reader.read_bytes()).hexdigest() == READER59
    raw, s = pinned(image, '59')
    reg = layout(image.read_bytes())
    for mode in ('live', 'pending'):
        runs = []
        for case in ('ok', 'no_mm', 'no_pgd'):
            race = StopRace(reg, '59')
            probe = Allocation(mode, race)
            assert exercise(raw, s, 'fixed', 3, 2, handoff=race, post_resume=probe) == 1
            runs.append(probe.proceed(case, reader))
        assert runs[0][0] == runs[1][0] == runs[2][0]
        assert runs[0][1] != runs[1][1] == runs[2][1]
        print('PASS', mode, 'identical failure logs, distinct cleanup')


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('image', type=Path)
    cli.add_argument('reader', type=Path)
    opts = cli.parse_args()
    if not __debug__:
        cli.error('assertions required')
    compare(opts.image, opts.reader)
