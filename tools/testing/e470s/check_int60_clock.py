#!/usr/bin/env python3
"""INT60: continue the S1 initcall trace through MMSS and a VDD handoff.

Run the linked uncontended mutexes and unvote_vdd_level/update_vdd. The
provider result and initial MMSS votes are fixtures, not measured power.
"""
import argparse
from hashlib import sha256
from pathlib import Path
import re
import struct

import unicorn as uc
from unicorn.arm_const import (UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0,
                               UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_SP)

from check_int55_reader import BOOT, RECOVERY
from check_int56_phase import MARK, RING, parse
from check_int60_next import CLOCK, Chain
from check_int60_s1 import READER60, SO
from check_rpm_route import STACK, pinned

HANDOFF, SUPPLY = SO + 1536, SO + 1664


class Clock(Chain):
    clock_phase = False

    def start(self, nack):
        start = super().start(nack)
        u, s = self.u, self.s
        # Supply the synthetic task's thread_info link for DEBUG_MUTEXES.
        self.wr(self.rd(STACK+12)+4, STACK)
        # Model the probe flags/status only. No active-owner acquisition here.
        for name in ('e470s_ahb_board', 'e470s_ahb_ready'):
            u.mem_write(s[name], b'\1')
        assert not self.rd(s['e470s_ahb_status'])
        # GCC and MMSS both have vdd_dig. Follow the linked MMSS reference.
        self.vdd = v = self.rd(s['mdp_clk_src'] + 32)
        assert bytes(u.mem_read(self.rd(v), 8)) == b'vdd_dig\0'
        assert self.rd(v+8) == 1 and self.rd(v+28) == 4
        assert not self.rd(v+20) and not self.rd(v+32)
        table = self.rd(v+16)
        assert struct.unpack('<4I', u.mem_read(table, 16)) == (1, 4, 5, 7)
        self.votes = self.rd(v+24)
        self.wr(self.rd(v+4), SUPPLY)
        self.wr(v+36, 3)
        u.mem_write(self.votes, struct.pack('<4I', 0, 0, 1, 1))
        self.head_vdd = h = s['handoff_vdd_list']
        for p in (h, s['handoff_list'], s['initdata_list']):
            assert self.rd(p) == self.rd(p+4) == p
        u.mem_write(HANDOFF, struct.pack('<3I', h, h, v))
        u.mem_write(h, struct.pack('<2I', HANDOFF, HANDOFF))
        self.mutexes = [s['e470s_ahb_lock'], s['msm_clock_init_lock'], v+40]
        self.steps = []
        self.held_at = {}
        self.votes_at = {}
        return start

    def observe_clock(self):
        u, s = self.u, self.s
        for name in ('e470s_mmss_late', 'e470s_ahb_acquire', 'unvote_vdd_level',
                     'update_vdd', 'regulator_disable', 'regulator_enable',
                     'debug_locks_off', 'warn_slowpath_fmt', 'schedule'):
            pc = s[name]
            u.hook_add(uc.UC_HOOK_CODE, self.observe_call, name, begin=pc, end=pc)
        # Both return addresses belong to the pinned non-debug initcall path.
        pc = s[CLOCK]+0x28
        assert self.rd(pc) == 0xe1a06000  # mov r6, r0
        u.hook_add(uc.UC_HOOK_CODE, self.observe_call, 'owner-return', begin=pc, end=pc)
        pc = s['do_one_initcall'] + 0xb8
        u.hook_add(uc.UC_HOOK_CODE, self.observe_call, 'clock-return', begin=pc, end=pc)

    def record(self, name):
        assert self.core == 0 and name not in self.held_at
        assert STACK < self.u.reg_read(UC_ARM_REG_SP) < STACK+8192
        current = self.rd(STACK+12)
        held = []
        for i, m in enumerate(self.mutexes):
            count, owner = self.rd(m), self.rd(m+28)
            assert (count, owner) in ((1, 0), (0, current)), (name, i, count, owner)
            if not count:
                held.append(i)
        self.held_at[name] = tuple(held)
        self.votes_at[name] = (struct.unpack('<4I', self.u.mem_read(self.votes, 16)),
                               self.rd(self.vdd+36))
        self.steps.append(name)

    def observe_call(self, u, addr, size, name):
        if not self.clock_phase:
            return super().observe_call(u, addr, size, name)
        arg = u.reg_read(UC_ARM_REG_R0)
        if name == 'regulator_set_voltage':
            assert arg == SUPPLY
            assert (u.reg_read(UC_ARM_REG_R1), u.reg_read(UC_ARM_REG_R2)) == (5, 7)
            # The VDD arguments are corner codes, not microvolt measurements.
            self.record('provider')
            u.reg_write(UC_ARM_REG_R0, self.provider_rc & 0xffffffff)
            u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))
        else:
            if name == 'e470s_mmss_late':
                assert u.reg_read(UC_ARM_REG_LR) == self.s[CLOCK]+0x28
            if name in ('owner-return', 'clock-return'):
                assert arg == 0
            if name in ('unvote_vdd_level', 'update_vdd'):
                assert arg == self.vdd
            if name in ('e470s_ahb_acquire', 'regulator_disable', 'regulator_enable',
                        'debug_locks_off', 'warn_slowpath_fmt', 'schedule'):
                raise AssertionError('unexpected clock path: ' + name)
            if name == 'unvote_vdd_level':
                assert u.reg_read(UC_ARM_REG_R1) == 3
            self.record(name)

    def fake(self, u, addr, size, name):
        if self.clock_phase:
            arg = u.reg_read(UC_ARM_REG_R0)
            if name in ('mutex_lock', 'mutex_unlock'):
                # Leave PC untouched so ARM executes the mutex body.
                self.record((name, self.mutexes.index(arg)))
                return
            if name == 'kfree' and arg == HANDOFF:
                assert self.rd(self.head_vdd) == self.rd(self.head_vdd+4) == self.head_vdd
                self.record('free-request')
                u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))
                return
            if name == 'e470s_diag_step':
                tag = bytes(u.mem_read(arg, 32)).split(b'\0')[0].decode()
                if tag == 'C20_R_VDD_DIG':
                    assert self.rd(self.head_vdd) == self.rd(self.head_vdd+4) == HANDOFF
                self.record(tag)
        super().fake(u, addr, size, name)

    def clock(self, rc):
        self.provider_rc = rc
        trace = self.exercise_chain(False, True)
        assert b' P7_DONE rc=0\n-362=0\n+363\n' in trace
        assert trace.endswith(b' C20_ENTER rc=0\n')
        self.observe_clock()
        self.clock_phase = True
        start = self.u.reg_read(UC_ARM_REG_PC)
        assert start == self.s[CLOCK]+0x18
        end = self.s['kernel_init_freeable'] + 0x1b0
        assert self.rd(end) == 0xeafffff7  # back edge after do_builtin_initcall
        self.u.hook_add(uc.UC_HOOK_CODE, lambda u, *_: u.emu_stop(), begin=end, end=end)
        assert self.run_to(start, end) == end
        n = self.rd(RING+4)
        assert len(trace) < n < 12288-8
        buf = bytes(self.u.mem_read(RING+8, n))
        assert buf.startswith(trace)
        self.verify(rc)
        tags = [(k.decode(), int(v)) for k, v in
                re.findall(rb' (\w+) rc=(-?\d+)\n', buf[len(trace):])]
        assert tags == [('M2_OWNER_RET', 0), ('C20_LOCK_IN', 0), ('C20_LOCKED', 0),
                        ('C20_V_VDD_DIG', 1), ('C20_R_VDD_DIG', rc),
                        ('C20_UNLOCK', 0), ('C20_DONE', 0)]
        assert buf.endswith(b' C20_DONE rc=0\n-363=0\n') and b'+364' not in buf
        return buf

    def verify(self, rc):
        # 0 = active-only owner, 1 = init list, 2 = MMSS VDD.
        lock, unlock = 'mutex_lock', 'mutex_unlock'
        sequence = [
            ('e470s_mmss_late', ()), ((lock, 0), ()), ('M2_OWNER_RET', (0,)),
            ((unlock, 0), (0,)), ('owner-return', ()), ('C20_LOCK_IN', ()),
            ((lock, 1), ()), ('C20_LOCKED', (1,)), ('C20_V_VDD_DIG', (1,)),
            ('unvote_vdd_level', (1,)), ((lock, 2), (1,)), ('update_vdd', (1, 2)),
            ('provider', (1, 2)), ((unlock, 2), (1, 2)), ('C20_R_VDD_DIG', (1,)),
            ('free-request', (1,)), ('C20_UNLOCK', (1,)), ((unlock, 1), (1,)),
            ('C20_DONE', ()), ('clock-return', ())]
        assert self.steps == [step for step, _ in sequence], self.steps
        assert self.held_at == dict(sequence), self.held_at
        assert self.votes_at['unvote_vdd_level'] == ((0, 0, 1, 1), 3)
        assert self.votes_at['update_vdd'] == self.votes_at['provider'] == ((0, 0, 1, 0), 3)
        expected = ((0, 0, 1, 1), 3) if rc else ((0, 0, 1, 0), 2)
        for step in ((unlock, 2), 'C20_R_VDD_DIG', 'free-request', 'C20_DONE', 'clock-return'):
            assert self.votes_at[step] == expected
        assert self.rd(self.head_vdd) == self.rd(self.head_vdd+4) == self.head_vdd
        # DEBUG_MUTEXES, pinned ARM layout: task_struct.blocked_on at 0x464.
        assert not self.rd(STACK+4) and not self.rd(self.rd(STACK+12)+0x464)


def check(boot, reader):
    assert sha256(reader.read_bytes()).hexdigest() == READER60
    image, syms = pinned(boot, '60')
    MARK['60'] = 'I60_97D2918F'
    prefix = b''.join(
        f'\nE470D1 3.10.84-e470s-dsi-boot6 id={len(BOOT):08x} {tag} rc=0\n'.encode()
        for tag in ('PRE_IRQ', 'BEGIN', MARK['60']))
    results = []
    for rc in (0, -5):
        vm = Clock(image, syms)
        trace = vm.clock(rc)
        row = parse(reader, BOOT + prefix + trace + RECOVERY, '60')
        assert row['frame'] == 'absent' and not row['loss_observed']
        results.append(trace.replace(b' C20_R_VDD_DIG rc=%d\n' % rc, b''))
        votes, level = vm.votes_at['clock-return']
        print('PASS MMSS 0, lock acquired, C20_R_VDD_DIG', rc,
              'votes', votes, 'level', level, 'list empty, C20_DONE 0, -363=0')
    assert results[0] == results[1]


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('int60', type=Path)
    cli.add_argument('reader60', type=Path)
    args = cli.parse_args()
    if not __debug__:
        cli.error('assertions required')
    check(args.int60, args.reader60)
