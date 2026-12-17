#!/usr/bin/env python3
"""INT59: follow the restored PID 1 caller through argv/envp counting.

Use the linked init vectors in a private VM. The inherited fixture starts
after a modeled open_exec. Stop at the prepare_binprm entry PC or the
caller's out label. No files, credentials or user code are processed.
"""
import argparse
from hashlib import sha256
from pathlib import Path

from unicorn import UC_HOOK_MEM_WRITE
from unicorn.arm_const import (
    UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R10,
    UC_ARM_REG_SP,
)

from check_handoff_lock import layout
from check_int59_alloc import NEW
from check_int59_late import READER59
from check_int59_stack import AREA, Stack
from check_int59_wait import BPRM, NAME, StopRace
from check_irq_pick import TOP, hook, unexpected
from check_pc_balance import exercise
from check_rpm_route import pinned
from check_s7_return import after_bl
from check_stopper_wait import TI

EFAULT = (-14) & 0xffffffff
COUNT = 'count.constprop.21'


class Arguments(Stack):
    def exec_entry(self):
        start = super().exec_entry()
        s, rd, u = self.s, self.rd, self.u
        argv, envp = s['argv_init'], s['envp_init']
        # Reconstruct the two saved inputs from the linked caller ABI before
        # sched_exec. Do not replace the stack or array pointers on resume.
        caller = s['run_init_process']
        assert rd(caller + 0x68) == argv and envp == argv + 136
        assert rd(caller + 0x20) == 0xe5835000  # str r5, [r3]
        assert rd(caller + 0x3c) == 0xe2812088  # add r2, r1, #136
        assert rd(s['do_execve'] + 0x14) == 0xe58d1008
        assert rd(s['do_execve'] + 0x1c) == 0xe58d200c
        assert u.mem_read(rd(argv), 5) == b'init\0' and not rd(argv + 4)
        assert u.mem_read(rd(envp), 7) == b'HOME=/\0'
        assert u.mem_read(rd(envp + 4), 11) == b'TERM=linux\0' and not rd(envp + 8)
        assert not rd(TI + 8)
        self.wr(argv, NAME)  # run_init_process assigns argv_init[0]
        self.counts = (1, 2)
        if self.case_args == 'extra':
            # Model one additional boot argument and environment variable.
            u.mem_write(NAME + 32, b'testarg\0TESTVAR=1\0')
            self.wr(argv + 4, NAME + 32)
            self.wr(envp + 8, NAME + 40)
            self.counts = (2, 3)
        self.vectors = (argv, envp)
        for i, vector in enumerate(self.vectors):
            assert not rd(vector + 4 * self.counts[i])
            self.wr(TI + TOP + 8 + 4 * i, vector)
        return start

    def pointer(self, u, addr, size, label):
        self.task()
        vector, index = u.reg_read(UC_ARM_REG_R0), u.reg_read(UC_ARM_REG_R1)
        which = self.vectors.index(vector)
        self.lookups.append((which, index))
        if which == self.fail_vector and index == self.counts[which]:
            # Synthetic API error on the terminator lookup only. No invalid
            # pointer or access fault in the kernel init vectors is required.
            self.response(EFAULT)

    def scalar(self, u, addr, size, label):
        which, index = self.lookups[-1]
        assert u.reg_read(UC_ARM_REG_R0) == self.vectors[which] + index * 4
        self.loads.append((which, index))

    def stored(self, u, kind, addr, size, value, unused):
        assert size == 4 and addr in (BPRM + 168, BPRM + 172)
        assert u.reg_read(UC_ARM_REG_R0) == value
        self.stores.append((addr, value))

    def check_args(self, reader):
        _, before = self.stack('ok', reader)
        u, s, rd = self.u, self.s, self.rd
        start = u.reg_read(UC_ARM_REG_PC)
        assert rd(start) == 0xe59d0008 and rd(start + 24) == 0xe59d000c
        assert (rd(TI + TOP + 8), rd(TI + TOP + 12)) == self.vectors
        assert not rd(TI + 8)  # KERNEL_DS from ARM INIT_THREAD_INFO
        assert not rd(BPRM + 168) and not rd(BPRM + 172)
        pc = s['do_execve']
        length = min(a for a in s.values() if a > pc) - pc
        ret = after_bl(s, rd, 'do_execve', 'prepare_binprm', length)
        # The two signed-negative branches must point at the same out label.
        exits = []
        for offset in (0, 24):
            call = start + offset + 4
            disp = (s[COUNT] - call - 8) // 4
            assert rd(call) == (0xeb000000 | (disp & 0xffffff))
            branch = call + 16
            assert rd(branch) >> 24 == 0xba
            exits.append(branch + 8 + (rd(branch) & 0xffffff) * 4)
        out = exits[0]
        assert out == exits[1] and ret < out < pc + length and rd(out) == 0xe5942088
        self.fail_vector = {'argv_error': 0, 'envp_error': 1}.get(self.case_args)
        self.lookups, self.loads, self.stores = [], [], []
        hook(u, s['get_user_arg_ptr'], self.pointer, 'pointer')
        hook(u, s['__get_user_4'], self.scalar, 'load')
        u.hook_add(UC_HOOK_MEM_WRITE, self.stored, begin=BPRM + 168, end=BPRM + 175)
        failure = self.fail_vector is not None
        if failure:
            hook(u, s['prepare_binprm'], unexpected, 'prepare_binprm')
        else:
            hook(u, out, unexpected, 'out')
        self.execute(start, out if failure else s['prepare_binprm'])
        self.task()
        assert u.reg_read(UC_ARM_REG_SP) == TI + TOP
        assert rd(BPRM + 136) == NEW and rd(BPRM + 128) == AREA
        # The second vector must not be visited on an argv error.
        visited = self.counts[:1] if self.fail_vector == 0 else self.counts
        expected = [(i, n) for i, count in enumerate(visited) for n in range(count + 1)]
        assert self.lookups == expected
        assert self.loads == (expected[:-1] if failure else expected)
        values = list(self.counts)
        if failure:
            assert u.reg_read(UC_ARM_REG_R10) == EFAULT
            values[self.fail_vector:] = [EFAULT]
        else:
            assert u.reg_read(UC_ARM_REG_R0) == BPRM and u.reg_read(UC_ARM_REG_LR) == ret
        assert self.stores == [(BPRM + 168 + 4 * i, val) for i, val in enumerate(values)]
        assert all(rd(addr) == val for addr, val in self.stores)
        # Stack.stack already ran R2 over these exact ring bytes.
        assert self.log() == before and b'E5_READ_RET' not in before
        assert not rd(s['exec_lost']) and not rd(TI + 8)
        signed = [-14 if val == EFAULT else val for val in values]
        print('PASS', self.scenario, self.case_args, 'stored', signed,
              'out' if failure else 'prepare_binprm entry')
        return before


def compare(image, reader):
    assert sha256(reader.read_bytes()).hexdigest() == READER59
    raw, symbols = pinned(image, '59')
    reg = layout(image.read_bytes())
    for mode in ('live', 'pending'):
        logs = []
        for case in ('default', 'extra', 'argv_error', 'envp_error'):
            race = StopRace(reg, '59')
            probe = Arguments(mode, race)
            probe.case_args = case
            assert exercise(raw, symbols, 'fixed', 3, 2, handoff=race, post_resume=probe) == 1
            logs.append(probe.check_args(reader))
        assert len(set(logs)) == 1
        print('PASS', mode, 'identical ring at both caller branches')


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('image', type=Path)
    cli.add_argument('reader', type=Path)
    opts = cli.parse_args()
    if not __debug__:
        cli.error('assertions required')
    compare(opts.image, opts.reader)
