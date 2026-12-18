#!/usr/bin/env python3
"""Compare implicit boot and independent MDP HIGH votes on linked ARM.

The original must reproduce the two failed-acquisition outcomes. Optionally
compare an independently linked, hash-pinned uncompressed test kernel.
No hardware is accessed. The clock table and VDD accounting are real, but
the clock's starting rate, the provider and peripheral discovery are fixtures.
"""
import argparse
from hashlib import sha256
from pathlib import Path
import re
import struct
import zlib

import unicorn as uc
from unicorn.arm_const import (UC_ARM_REG_CP_REG, UC_ARM_REG_CPSR, UC_ARM_REG_LR,
                               UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_SP)
from check_idle_abort import END, REGS, offset
from check_int56_phase import RING
from check_int57_rpm_trace import RecordingRoute
from check_rpm_route import REQ, STACK, pinned
from check_vboard import extract

NODE, SUPPLY = REQ + 2304, REQ + 2560
ROWS = 190


class Votes(RecordingRoute):
    def setup(self, fail, fixed):
        self.fixed = fixed
        u, s = self.u, self.s
        self.fail = fail
        self.calls, self.voting, self.hw, self.warnings = [], [], [], []
        callers = ('msm_clock_register', 'clk_prepare', 'clock_late_init', 'clk_unprepare')
        self.ends = {fn: min(x for x in s.values() if x > s[fn]) for fn in callers}
        self.alloc = self.free = 0
        self.mdp = clk = s['mdp_clk_src'] + 16
        assert self.rd(clk+4) == s['clk_ops_rcg']
        # The shared name vdd_dig is ambiguous. Take the MMSS object
        # through the MDP source rather than looking up that name.
        self.vdd = v = self.rd(clk+16)
        self.levels = self.rd(v+24)
        gcc = self.rd(s['usb_hs_system_clk_src']+32)
        assert gcc != v and self.rd(gcc+24) != self.levels
        for item in (v, gcc):
            assert bytes(u.mem_read(self.rd(item), 8)) == b'vdd_dig\0'
        self.gcc = gcc
        self.gcc_initial = self.gcc_state()
        self.table = s['msm_clocks_mmss_8974']
        self.clocks = [self.rd(self.table + 24*i+20) for i in range(ROWS)]
        assert clk in self.clocks
        assert {self.rd(c+16) for c in self.clocks} == {0, v}
        assert sum(self.rd(c+16) == v for c in self.clocks) == 22
        assert self.rd(v+28) == 4 and self.rd(v+8) == 1
        assert self.rd(v+36) == 4 and self.votes() == (0, 0, 0, 0)
        assert struct.unpack('<4I', u.mem_read(self.rd(v+16), 16)) == (1, 4, 5, 7)
        self.wr(self.rd(v+4), SUPPLY)
        # The board and probing flags are fixtures, with owner result 0.
        for name in ('e470s_ahb_ready', 'e470s_ahb_board'):
            u.mem_write(s[name], b'\1')
        self.wr(STACK+4, 0)
        self.wr(STACK+12, REQ+1024)
        self.wr(REQ+1028, STACK)
        self.core = 0
        u.reg_write(UC_ARM_REG_CPSR, 0x13)
        u.reg_write(UC_ARM_REG_CP_REG, (15, 0, 0, 13, 0, 0, 4, offset(0)))
        for name in ('__handoff_clk', 'clkdev_add_table', 'rcg_clk_prepare',
                     'vote_vdd_level', 'unvote_vdd_level', 'vote_rate_vdd',
                     'regulator_set_voltage', 'regulator_disable', 'regulator_enable',
                     'warn_slowpath_fmt', 'warn_slowpath_null', 'debug_locks_off'):
            pc = s[name]
            u.hook_add(uc.UC_HOOK_CODE, self.fake, name, begin=pc, end=pc)

    def gcc_state(self):
        return self.rd(self.gcc+36), bytes(self.u.mem_read(self.rd(self.gcc+24), 16))

    def votes(self):
        return struct.unpack('<4I', self.u.mem_read(self.levels, 16))

    def fake(self, u, addr, size, name):
        a, b, c = (u.reg_read(r) for r in REGS)
        rc = 0
        if name == '__handoff_clk':
            # No register reads or handoff operations by the individual devices.
            self.hw.append(a)
        elif name == 'clkdev_add_table':
            assert (a, b) == (self.table, ROWS)
        elif name == 'kmem_cache_alloc_trace':
            assert c == (16 if self.fixed else 12) and not self.alloc
            self.alloc += 1
            rc = NODE
        elif name == 'kfree':
            assert a == NODE and not self.free
            self.free += 1
        elif name == 'rcg_clk_prepare':
            assert a == self.mdp and self.phase == 'consumer'
            self.rcg_entered = True
            return
        elif name in ('vote_vdd_level', 'unvote_vdd_level'):
            assert (a, b) == (self.vdd, 3)
            caller = {'register': 'msm_clock_register', 'consumer': 'clk_prepare',
                      'late': 'clock_late_init', 'release': 'clk_unprepare'}[self.phase]
            lr = u.reg_read(UC_ARM_REG_LR)
            assert self.s[caller] < lr <= self.ends[caller], (caller, hex(lr))
            self.voting.append((self.phase, name))
            return
        elif name == 'vote_rate_vdd':
            assert a == self.mdp and b == 320000000
            return
        elif name == 'regulator_set_voltage':
            assert a == SUPPLY
            if self.phase == 'register' and self.fail:
                rc = -5
            self.calls.append((self.phase, b, c, rc))
        elif name in ('regulator_enable', 'regulator_disable'):
            assert a == SUPPLY
            self.calls.append((self.phase, name))
        elif name == 'warn_slowpath_fmt':
            # Record the WARN sink without executing console infrastructure.
            self.warnings.append(bytes(u.mem_read(c, 70)).split(b'\0')[0])
        elif name == 'printk':
            pass
        elif name in ('warn_slowpath_null', 'debug_locks_off'):
            raise AssertionError(name)
        else:
            return super().fake(u, addr, size, name)
        u.reg_write(UC_ARM_REG_R0, rc & 0xffffffff)
        u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))

    def invoke(self, name, *args, expected=0):
        u = self.u
        u.reg_write(UC_ARM_REG_SP, STACK+8128)
        u.reg_write(UC_ARM_REG_LR, END)
        for reg, arg in zip(REGS, args):
            u.reg_write(reg, arg)
        try:
            u.emu_start(self.s[name], END, count=800000)
        except uc.UcError:
            print(name, 'PC/LR', *(hex(u.reg_read(r)) for r in (UC_ARM_REG_PC, UC_ARM_REG_LR)))
            raise
        assert u.reg_read(UC_ARM_REG_PC) == END and not self.rd(STACK+4)
        if name not in ('clk_disable', 'clk_unprepare'):
            got = u.reg_read(UC_ARM_REG_R0)
            assert got == (expected & 0xffffffff), (name, hex(got), expected)

    def refs(self):
        return self.rd(self.mdp+68), self.rd(self.mdp+92)  # count, prepare_count

    def prepare(self):
        self.phase = 'consumer'
        # Model a configured source with no parent in this isolated test.
        entry = self.s['ftbl_mdss_mdp_clk'] + 28*10
        rate = self.rd(entry)
        assert rate == self.rd(self.rd(self.mdp+20)+12) == 320000000
        assert not self.rd(self.mdp+32) and not self.rd(self.mdp+12)
        self.wr(self.s['mdp_clk_src']+12, entry)
        self.wr(self.mdp+28, rate)
        self.rcg_entered = False
        self.invoke('clk_prepare', self.mdp)
        self.invoke('clk_enable', self.mdp)
        assert self.rcg_entered and self.refs() == (1, 1)

    def release(self, voting, calls):
        warnings = self.warnings.copy()
        self.phase = 'release'
        self.invoke('clk_disable', self.mdp)
        self.invoke('clk_unprepare', self.mdp)
        assert self.refs() == (0, 0) and self.votes() == (0, 0, 0, 0)
        assert self.voting == voting + [('release', 'unvote_vdd_level')]
        assert self.calls == calls + [('release', 1, 7, 0), ('release', 'regulator_disable')]
        assert not self.rd(self.vdd+36) and self.warnings == warnings

    def check(self, fail, active, fixed):
        self.setup(fail, fixed)
        self.phase = 'register'
        self.invoke('msm_clock_register', self.table, ROWS)
        assert self.hw == self.clocks and self.alloc == 1
        h = self.s['handoff_vdd_list']
        assert self.rd(h) == self.rd(h+4) == NODE
        assert self.rd(NODE) == self.rd(NODE+4) == h and self.rd(NODE+8) == self.vdd
        if fixed:
            assert self.rd(NODE+12) == (0xfffffffb if fail else 0)
        assert self.votes() == (0, 0, 0, int(not fail))
        assert self.rd(self.vdd+36) == (4 if fail else 3)
        assert self.refs() == (0, 0)
        calls = [('register', 7, 7, -5 if fail else 0)]
        if not fail:
            calls.append(('register', 'regulator_enable'))
        voting = [('register', 'vote_vdd_level')]
        assert self.calls == calls and self.voting == voting
        if active:
            self.prepare()
            voting.append(('consumer', 'vote_vdd_level'))
            if fail:
                calls += [('consumer', 7, 7, 0), ('consumer', 'regulator_enable')]
            assert self.rd(self.vdd+36) == 3
        assert self.calls == calls and self.voting == voting and not self.warnings
        before = int(not fail) + int(active)
        assert self.votes() == (0, 0, 0, before)
        self.phase = 'late'
        self.invoke('clock_late_init')
        attempted = not (fixed and fail)
        if attempted:
            voting.append(('late', 'unvote_vdd_level'))
        if attempted and before == 1:
            calls += [('late', 1, 7, 0), ('late', 'regulator_disable')]
        assert self.voting == voting and self.calls == calls
        assert self.rd(h) == self.rd(h+4) == h and self.free == 1
        assert self.refs() == (int(active),)*2
        after = int(active and (fixed or not fail))
        assert self.votes() == (0, 0, 0, after)
        assert self.rd(self.vdd+36) == (3 if after else (4 if not before else 0))
        warning = b'Reference counts are incorrect for %s level %d\n'
        assert self.warnings == ([warning] if attempted and not before else [])
        n = self.rd(RING+4)
        assert 0 < n < 4096-8
        log = bytes(self.u.mem_read(RING+8, n))
        vr = re.findall(rb' (C20_[VR]_VDD_DIG) rc=(-?\d+)\n', log)
        assert vr == ([(b'C20_V_VDD_DIG', b'1'), (b'C20_R_VDD_DIG', b'0')]
                      if attempted else [])
        assert log.endswith(b' C20_DONE rc=0\n')
        if active and after:
            # The independent owner now drops its own reference, once.
            self.release(voting, calls)
        elif not active:
            # A consumer can also first request HIGH after the list is drained.
            self.prepare()
            assert self.votes() == (0, 0, 0, 1) and self.rd(self.vdd+36) == 3
            self.release(voting + [('consumer', 'vote_vdd_level')],
                         calls + [('consumer', 7, 7, 0), ('consumer', 'regulator_enable')])
        assert self.gcc_state() == self.gcc_initial
        label = 'KNOWN FAILURE' if fail and not fixed else 'PASS'
        print(label, 'init', -5 if fail else 0, 'active', int(active),
              'HIGH', before, '->', after, 'warn', len(self.warnings),
              'late_disable', int(('late', 'regulator_disable') in calls))
        # Kernel release strings can differ in an out-of-tree test build.
        lines = [line for line in log.splitlines() if line]
        marks = re.findall(rb'E470D1 \S+ id=([0-9a-f]{8}) (\w+) rc=(-?\d+)\n', log)
        assert len(marks) == len(lines)
        return marks


def config(image):
    return zlib.decompress(image.split(b'IKCFG_ST', 1)[1], 31)


def suite(inputs, fixed):
    return [Votes(*inputs).check(fail, active, fixed)
            for fail in (False, True) for active in (False, True)]


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('int60', type=Path)
    cli.add_argument('--candidate', type=Path)
    cli.add_argument('--sha256')
    args = cli.parse_args()
    if not __debug__ or bool(args.candidate) != bool(args.sha256):
        cli.error('assertions required; provide both --candidate and --sha256 or neither')
    original = pinned(args.int60, '60')
    old = suite(original, False)
    if args.candidate:
        raw = args.candidate.read_bytes()
        assert sha256(raw).hexdigest() == args.sha256
        assert config(raw) == config(original[0])
        assert raw != original[0]
        print('Candidate', args.sha256)
        new = suite((raw, extract(raw)), True)
        assert old[:2] == new[:2]
