#!/usr/bin/env python3
"""Continue INT59 from the live PID 1 caller through initial stack setup.

Use the inherited mm_alloc fixture. Supply zeroed VMA storage or NULL,
model the insert_vm_struct result and observe the ARM release requests.
Stop at the caller branch before argument counting or out_file cleanup.
"""
import argparse
from hashlib import sha256
from pathlib import Path

from unicorn import UC_HOOK_MEM_WRITE
from unicorn.arm_const import (
    UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_SP,
)

from check_handoff_lock import layout
from check_int55_reader import RECOVERY
from check_int56_phase import parse
from check_int59_alloc import Allocation, CACHE, NEW, PGD, VMA
from check_int59_late import READER59
from check_int59_wait import BPRM, StopRace
from check_irq_pick import INIT, TOP, hook, unexpected
from check_pc_balance import exercise
from check_rpm_route import pinned
from check_s7_return import after_bl
from check_stopper_wait import TI

AREA = NEW + 0x3000  # separate zeroed page in the allocation fixture
LIMIT = 0xbf000000


class Stack(Allocation):
    started = False

    def record_assignment(self, u, kind, addr, size, value, unused):
        if not self.started:
            return super().record_assignment(u, kind, addr, size, value, unused)
        assert addr == BPRM + 136 and size == 4 and self.rd(addr) == NEW and not value
        assert self.rd(u.reg_read(UC_ARM_REG_PC)) == 0xe5842088
        self.assignments.append(value)
        self.stages.append('clear-mm')

    def ref(self, u, kind, addr, size, value, unused):
        # Only the mmdrop STREX writes mm_count. mm_users stays at one.
        assert addr == NEW + 40 and size == 4 and self.rd(NEW + 36) == 1
        assert self.rd(u.reg_read(UC_ARM_REG_PC)) == 0xe1820f91
        assert self.rd(addr) == 1 and not value and not self.rd(BPRM + 136)
        self.stages.append('count-0')

    def response(self, value):
        # Model slab/page operations and the insert_vm_struct API result.
        self.u.reg_write(UC_ARM_REG_R0, value)
        self.u.reg_write(UC_ARM_REG_PC, self.u.reg_read(UC_ARM_REG_LR))

    def release_event(self, u, addr, size, name):
        if not self.started:
            return super().release_event(u, addr, size, name)
        self.task()
        assert self.fail and not self.rd(BPRM + 136)
        assert self.rd(NEW + 40) == 0 and self.rd(NEW + 32) == PGD
        a, b = u.reg_read(UC_ARM_REG_R0), u.reg_read(UC_ARM_REG_R1)
        self.stages.append(name)
        if name == '__mmdrop':
            assert a == NEW
        elif name == 'pgd_free':
            assert (a, b) == (NEW, PGD)
        else:
            assert name == 'free_pages' and (a, b) == (PGD, 2)
            self.response(0)

    def event(self, u, addr, size, name):
        if not self.started:
            return super().event(u, addr, size, name)
        self.task()
        a, b = u.reg_read(UC_ARM_REG_R0), u.reg_read(UC_ARM_REG_R1)
        self.stages.append(name)
        if name == 'kmem_cache_alloc':
            assert (a, b) == (VMA, 0x80d0) and self.rd(BPRM + 136) == NEW
            assert u.mem_read(AREA, 4096) == bytes(4096)
            self.response(0 if self.null_vma else AREA)
        elif name == 'kmem_cache_free':
            if (a, b) == (VMA, AREA):
                assert self.fail and not self.null_vma and not self.rd(BPRM + 128)
                assert self.rd(BPRM + 136) == NEW and self.rd(NEW + 40) == 1
                assert not self.rd(NEW + 64)
                self.stages[-1] = 'free-vma'
                self.response(0)
                return
            assert self.fail and (a, b) == (CACHE, NEW)
            assert not self.rd(NEW + 40) and not self.rd(BPRM + 136)
            self.response(0)
        elif name in ('down_write', 'up_write'):
            assert a == NEW + 64 and bool(self.rd(a)) == (name == 'up_write')
        elif name == 'insert_vm_struct':
            assert (a, b) == (NEW, AREA)
            assert self.rd(AREA + 32) == NEW and self.rd(NEW + 64)
            assert self.rd(AREA) == LIMIT - 4096 and self.rd(AREA + 4) == LIMIT
            # As in check_exec_window, model the result at the insertion API.
            # The isolated caller lacks the full initialized kernel environment.
            self.response(0xfffffff4 if self.fail else 0)
        else:
            assert name == 'e470s_exec_mm_done'
            assert a == (0xfffffff4 if self.fail else 0)

    def trace_wait(self, u, addr, size, key):
        if self.started and key == 'e470s_exec_step':
            label = bytes(u.mem_read(u.reg_read(UC_ARM_REG_R0), 24)).split(b'\0', 1)[0]
            assert u.reg_read(UC_ARM_REG_R1) == (0xfffffff4 if self.fail else 0)
            if label == b'S6_STACK_RET':
                assert not self.rd(NEW + 64)
                assert self.rd(BPRM + 136) == NEW and self.rd(NEW + 40) == 1
                assert self.rd(BPRM + 128) == (0 if self.fail else AREA)
            self.stages.append(label.decode())
        super().trace_wait(u, addr, size, key)

    def stack(self, case, reader):
        _, before = self.proceed('ok', reader)
        fail = case != 'ok'
        self.null_vma = case == 'no_vma'
        self.fail, self.stages, self.started = fail, [], True
        u, s, rd = self.u, self.s, self.rd
        start = u.reg_read(UC_ARM_REG_PC)
        pc = s['do_execve']
        length = min(a for a in s.values() if a > pc) - pc
        assert start + 4 == after_bl(s, rd, 'do_execve', 'kmem_cache_alloc', length)
        branch = after_bl(s, rd, 'do_execve', 'e470s_exec_mm_done', length) + 4
        assert rd(branch) >> 24 == 0x1a  # forward bne out_file
        out_file = branch + 8 + (rd(branch) & 0xffffff) * 4
        assert branch < out_file < pc + length and rd(out_file) == 0xe5942098
        for name in ('down_write', 'up_write', 'insert_vm_struct',
                     'e470s_exec_mm_done'):
            hook(u, s[name], self.event, name)
        hook(u, s['__free_pages'], unexpected, '__free_pages')
        u.hook_add(UC_HOOK_MEM_WRITE, self.ref, begin=NEW + 36, end=NEW + 43)
        u.hook_add(UC_HOOK_MEM_WRITE, unexpected_write, begin=INIT + 532, end=INIT + 539)
        self.execute(start, out_file if fail else branch + 4)
        self.task()
        assert u.reg_read(UC_ARM_REG_SP) == TI + TOP and not rd(s['exec_lost'])
        assert self.assignments == ([NEW, 0] if fail else [NEW])
        if fail:
            events = ['S6_STACK_RET', 'clear-mm', 'count-0', '__mmdrop',
                      'pgd_free', 'free_pages', 'kmem_cache_free']
            if not self.null_vma:
                events[:0] = ['down_write', 'insert_vm_struct', 'up_write', 'free-vma']
            assert not rd(BPRM + 128) and not rd(BPRM + 136)
        else:
            events = ['down_write', 'insert_vm_struct', 'up_write', 'S6_STACK_RET']
            assert rd(BPRM + 128) == AREA and rd(BPRM + 136) == NEW
            assert rd(NEW + 32) == PGD and rd(NEW + 36) == rd(NEW + 40) == 1
            assert rd(NEW + 108) == rd(NEW + 128) == 1
            assert not rd(NEW + 64)
            assert rd(AREA) == LIMIT - 4096 and rd(AREA + 4) == LIMIT
            assert rd(AREA + 32) == NEW and rd(BPRM + 140) == LIMIT - 4
        assert self.stages == ['kmem_cache_alloc'] + events + ['e470s_exec_mm_done', 'E5_MM_RET']
        log = self.log()
        assert log.startswith(before)
        row = parse(reader, log + RECOVERY, '59', selection='restored')
        sync = row['sync']
        assert sync['S6_ALLOC_RET'] == sync['S6_STACK_IN'] == 0
        assert sync['S6_STACK_RET'] == sync['E5_MM_RET'] == (-12 if fail else 0)
        assert row['slots']['stop-return'] == 'W2' and not row['pid1_evidence']['user_tid']
        assert row['slots']['rx-observed'] == ('H2' if self.delivered else None)
        print('PASS', self.scenario, case, 'stack rc', sync['S6_STACK_RET'], self.stages)
        return before, log


def unexpected_write(u, kind, addr, size, value, unused):
    raise AssertionError('current mm or active_mm changed')


def compare(image, reader):
    assert sha256(reader.read_bytes()).hexdigest() == READER59
    raw, s = pinned(image, '59')
    reg = layout(image.read_bytes())
    for mode in ('live', 'pending'):
        runs = []
        for case in ('ok', 'no_vma', 'no_insert'):
            race = StopRace(reg, '59')
            probe = Stack(mode, race)
            assert exercise(raw, s, 'fixed', 3, 2, handoff=race, post_resume=probe) == 1
            runs.append(probe.stack(case, reader))
        assert runs[0][0] == runs[1][0] == runs[2][0]
        assert runs[0][1] != runs[1][1] == runs[2][1]
        print('PASS', mode, 'identical failure logs, only failed insertion returns a VMA')


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('image', type=Path)
    cli.add_argument('reader', type=Path)
    opts = cli.parse_args()
    if not __debug__:
        cli.error('assertions required')
    compare(opts.image, opts.reader)
