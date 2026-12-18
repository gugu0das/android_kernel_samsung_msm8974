#!/usr/bin/env python3
"""Test the live MDP source across a failed handoff vote on linked ARM.

MSM clock registration, MDP handoff, reference counts, VDD accounting and
cleanup run in ARM. MDP is initially on. Hardware callbacks, peer requests,
absence of parents, allocator and other devices are fixtures. The provider
rejects the shared HIGH vote first so NOMINAL actually reaches it.
"""
import argparse
from hashlib import sha256
from pathlib import Path
import re

import unicorn as uc
from unicorn.arm_const import (UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0)
from check_int60_owner import Votes, NODE, SUPPLY, ROWS, config
from check_idle_abort import REGS
from check_int56_phase import RING
from check_rpm_route import pinned
from check_vboard import extract

BEFORE = '63bf24a93a8d3687728bd0ce2a81aefe26c677e5dfe2ae3d920095031e47958a'
LIVE = NODE + 64
NOMINAL, HIGH = 2, 3
UP, DOWN = 'vote_vdd_level', 'unvote_vdd_level'
MISSING = b'%s unable to vote for voltage!\n'
UNBALANCED = b'Reference counts are incorrect for %s level %d\n'


class Live(Votes):
    def fake(self, u, addr, size, name):
        a, b, c = (u.reg_read(r) for r in REGS)
        rc = 0
        if name == '__handoff_clk':
            if a == self.mdp:
                self.phase = 'handoff'
                return
            return super().fake(u, addr, size, name)
        if name == 'rcg_clk_set_rate':
            assert (a, b) == (self.mdp, 240000000)
            self.changed += 1
            rc = self.rate_rc
        elif name in ('clock_debug_register', 'rcg_clk_get_parent', 'rcg_clk_handoff'):
            assert a == self.mdp
            # No parent in the fixture. HANDOFF_ENABLED_CLK is zero.
            self.inputs.append(name)
        elif name == 'kmem_cache_alloc_trace' and self.phase == 'handoff':
            assert c == 12
            rc = LIVE
        elif name == 'kfree' and a == LIVE:
            self.inputs.append('free')
        elif name in ('vote_vdd_level', 'unvote_vdd_level'):
            assert a == self.vdd
            self.voting.append((self.phase, name, b))
            return
        elif name == 'vote_rate_vdd':
            assert a == self.mdp
            self.rate_votes.append((self.phase, b))
            return
        elif name == 'regulator_set_voltage':
            assert a == SUPPLY
            rc = -5 if self.phase in self.errors else 0
            self.calls.append((self.phase, b, c, rc))
        else:
            return super().fake(u, addr, size, name)
        u.reg_write(UC_ARM_REG_R0, rc & 0xffffffff)
        u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))

    def handoff(self, name, class_fix):
        self.setup(False, class_fix)
        self.inputs, self.rate_votes = [], []
        self.changed = 0
        self.rate_rc = -5 if name == 'rate-error' else 0
        high = name == 'covered'
        own = high or name.startswith('accepted')
        self.errors = set()
        if not high:
            self.errors.add('register')
        if not own:
            self.errors.add('handoff')
        if name == 'retry':
            self.errors.add('first')
        for callback in ('clock_debug_register', 'rcg_clk_get_parent',
                         'rcg_clk_handoff', 'rcg_clk_set_rate'):
            pc = self.s[callback]
            self.u.hook_add(uc.UC_HOOK_CODE, self.fake, callback, begin=pc, end=pc)

        # Use the actual MMSS table, limits and VDD object. A distinct level
        # keeps the implicit HIGH attempt separate even on the old kernel.
        clk = self.mdp
        entry = self.s['ftbl_mdss_mdp_clk'] + 28*7
        hz = self.rd(entry)
        assert hz == 200000000 and self.rd(entry+28) == 240000000
        assert self.rd(self.rd(clk+20)+4) < hz < 240000000 <= self.rd(self.rd(clk+20)+8)
        assert not any(self.rd(clk+i) for i in (12, 32, 40))
        self.wr(self.s['mdp_clk_src']+12, entry)
        self.wr(clk+28, hz)
        self.phase = 'register'
        self.invoke('msm_clock_register', self.table, ROWS)
        assert self.inputs == ['rcg_clk_get_parent', 'rcg_clk_handoff', 'clock_debug_register']
        slot = self.clocks.index(clk)
        assert self.hw == self.clocks[:slot] + [0, 0] + self.clocks[slot+1:]
        assert self.alloc == 1 and self.rd(NODE+8) == self.vdd and self.rd(LIVE+8) == clk
        for key, node in [('handoff_list', LIVE), ('handoff_vdd_list', NODE)]:
            head = self.s[key]
            assert self.rd(head) == self.rd(head+4) == node
            assert self.rd(node) == self.rd(node+4) == head
        assert self.refs() == (1, 1) and self.votes() == (0, 0, int(own), int(high))
        expected = [('register', UP, HIGH), ('handoff', UP, NOMINAL)]
        supply = [('register', 7, 7, 0 if high else -5)]
        if not high:
            supply.append(('handoff', 5, 7, 0 if own else -5))
        if own:
            supply.append(('register' if high else 'handoff', 'regulator_enable'))
        rates = [('handoff', hz)]
        warnings = [] if own else [MISSING]
        assert self.calls == supply and self.voting == expected and self.warnings == warnings

        assert self.rate_votes == rates
        return high, own, hz, expected, supply, rates, warnings

    def case(self, name, class_fix, fixed):
        high, own, hz, expected, supply, rates, warnings = self.handoff(name, class_fix)
        clk = self.mdp
        peer = name.startswith('peer')
        if peer:
            # A different owner acquires the same class and same level.
            self.phase = 'peer'
            self.invoke(UP, self.vdd, NOMINAL)
            expected.append(('peer', UP, NOMINAL))
            supply += [('peer', 5, 7, 0), ('peer', 'regulator_enable')]
        if name == 'rate-refused':
            self.phase = 'refused'
            self.errors.add('refused')
            self.invoke('clk_set_rate', clk, 240000000, expected=-5)
            assert not self.changed and self.rd(clk+28) == hz
            expected.append(('refused', UP, NOMINAL))
            rates.append(('refused', 240000000))
            supply.append(('refused', 5, 7, -5))
        elif name.startswith('rate'):
            # This rate change stays in NOMINAL. Only the peripheral callback
            # is synthetic; the pre-vote and error rollback run in clk_set_rate.
            self.phase = 'change'
            self.invoke('clk_set_rate', clk, 240000000, expected=self.rate_rc)
            assert self.changed == 1
            expected.append(('change', UP, NOMINAL))
            rates.append(('change', 240000000))
            supply += [('change', 5, 7, 0), ('change', 'regulator_enable')]
            if self.rate_rc or not fixed:
                expected.append(('change', DOWN, NOMINAL))
                supply += [('change', 1, 7, 0), ('change', 'regulator_disable')]
            if not self.rate_rc:
                hz = 240000000
                own = fixed
            assert self.rd(clk+28) == hz
        assert self.voting == expected and self.calls == supply
        assert self.refs() == (1, 1)
        assert self.votes() == (0, 0, int(own) + int(peer), int(high))

        users = 0 if name.endswith('-idle') else 2 if name == 'two' else 1
        if name == 'retry' and fixed:
            self.phase = 'first'
            self.invoke('clk_prepare', clk, expected=-5)
            expected.append(('first', UP, NOMINAL))
            rates.append(('first', hz))
            supply.append(('first', 5, 7, -5))
            assert self.voting == expected and self.calls == supply
            assert self.refs() == (1, 1) and self.votes() == (0, 0, 0, 0)
        for i in range(users):
            self.phase = 'first' if name == 'retry' and not fixed else 'driver'
            self.invoke('clk_prepare', clk)
            if fixed and not own:
                rates.append(('driver', hz))
                expected.append(('driver', UP, NOMINAL))
                if not peer:
                    supply += [('driver', 5, 7, 0), ('driver', 'regulator_enable')]
                own = True
            assert self.refs() == (i+1, i+2)
            self.invoke('clk_enable', clk)
            assert self.refs() == (i+2, i+2)
            assert self.votes() == (0, 0, int(own) + int(peer), int(high))
            assert self.voting == expected and self.calls == supply
        assert self.rate_votes == rates and self.warnings == warnings
        before = self.votes()[NOMINAL]

        self.phase = 'late'
        self.invoke('clock_late_init')
        assert self.refs() == (users, users) and self.free == 1
        assert self.inputs[-1] == 'free' and self.inputs.count('free') == 1
        for key in ('handoff_list', 'handoff_vdd_list'):
            head = self.s[key]
            assert self.rd(head) == self.rd(head+4) == head
        after = self.votes()[NOMINAL]
        assert after == (before if users or (fixed and not own) else 0)
        assert self.votes() == (0, 0, after, 0)
        if high:
            supply.append(('late', 5, 7, 0))
        if users:
            for i in reversed(range(users)):
                self.phase = 'release'
                self.invoke('clk_disable', clk)
                assert self.refs() == (i, i+1)
                self.invoke('clk_unprepare', clk)
                assert self.refs() == (i, i)
                if i:
                    assert self.votes()[NOMINAL] == before
        # With no driver, handoff_list drains before handoff_vdd_list.
        # Otherwise the driver's last release follows both lists.
        for level in ((HIGH, NOMINAL) if users else (NOMINAL, HIGH)):
            if level == HIGH and (high or not class_fix):
                expected.append(('late', DOWN, HIGH))
                if not high:
                    warnings.append(UNBALANCED)
            elif level == NOMINAL and (own or not fixed):
                release = 'release' if users else 'late'
                expected.append((release, DOWN, NOMINAL))
                if not before:
                    warnings.append(UNBALANCED)
                elif before == 1:
                    supply += [(release, 1, 7, 0), (release, 'regulator_disable')]
        remaining = self.votes()[NOMINAL]
        assert remaining == int(fixed and peer)
        if remaining:
            self.phase = 'peer-out'
            self.invoke(DOWN, self.vdd, NOMINAL)
            expected.append(('peer-out', DOWN, NOMINAL))
            supply += [('peer-out', 1, 7, 0), ('peer-out', 'regulator_disable')]
        assert self.voting == expected, (name, self.voting, expected)
        assert self.calls == supply, (name, self.calls, supply)
        assert self.warnings == warnings and self.votes() == (0, 0, 0, 0)
        if not users:
            self.cold_prepare(expected, supply, warnings)
        assert self.gcc_state() == self.gcc_initial
        n = self.rd(RING+4)
        assert 0 < n < 4096-8
        log = bytes(self.u.mem_read(RING+8, n))
        assert log.endswith(b' C20_DONE rc=0\n')
        assert re.findall(rb' C20_([DUF])_MDP_CLK_SRC ', log) == [b'D', b'U', b'F'], log
        ok = fixed or high or (class_fix and name.startswith('accepted'))
        print('PASS' if ok else 'KNOWN FAILURE', name, 'users', users, 'NOMINAL', before, '->', after,
              'after last reference', remaining, 'warn', len(warnings))

    def cold_prepare(self, expected, supply, warnings):
        # No stale pending flag: cold prepare plus a second user must
        # request one new vote, then release it just once.
        clk = self.mdp
        self.prepare()
        self.invoke('clk_prepare', clk)
        assert self.refs() == (1, 2) and self.votes() == (0, 0, 0, 1)
        self.invoke('clk_unprepare', clk)
        self.invoke('clk_disable', clk)
        self.invoke('clk_unprepare', clk)
        assert self.refs() == (0, 0) and self.votes() == (0, 0, 0, 0)
        assert self.voting == expected + [('consumer', UP, HIGH), ('consumer', DOWN, HIGH)]
        assert self.calls == supply + [('consumer', 7, 7, 0), ('consumer', 'regulator_enable'),
                                       ('consumer', 1, 7, 0), ('consumer', 'regulator_disable')]
        assert self.warnings == warnings


def suite(inputs, class_fix, fixed):
    for name in ('covered', 'accepted', 'accepted-idle', 'rejected-idle', 'rejected',
                 'peer', 'peer-idle', 'retry', 'two', 'rate-ok', 'rate-error', 'rate-refused'):
        Live(*inputs).case(name, class_fix, fixed)


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('int60', type=Path)
    cli.add_argument('previous', type=Path, nargs='?', help='Optional pinned class-only control')
    cli.add_argument('--candidate', type=Path)
    cli.add_argument('--sha256')
    args = cli.parse_args()
    if not __debug__ or bool(args.candidate) != bool(args.sha256):
        cli.error('assertions required and candidate needs an independent digest')
    original = pinned(args.int60, '60')
    suite(original, False, False)
    if args.previous:
        raw = args.previous.read_bytes()
        assert sha256(raw).hexdigest() == BEFORE and config(raw) == config(original[0])
        print('Class-only fix', BEFORE)
        suite((raw, extract(raw)), True, False)
    if args.candidate:
        new = args.candidate.read_bytes()
        assert sha256(new).hexdigest() == args.sha256 and new != original[0]
        assert args.sha256 != BEFORE
        assert config(new) == config(original[0])
        print('Candidate', args.sha256)
        suite((new, extract(new)), True, True)
