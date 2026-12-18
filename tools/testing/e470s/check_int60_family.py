#!/usr/bin/env python3
"""Exercise two boot-enabled MMSS branches sharing one ARM32 MDP source.

Runs on the linked integration candidate, not the deployed INT60 kernel.
Use actual registration, lookup, handoff, orphan retry, prepare and cleanup.
Only the supplier can fail here. The parent is a configured source without
an upstream parent. The two branch registers are emulated in guest RAM.
"""
import argparse
from ctypes import c_int32
from pathlib import Path
import json

import unicorn as uc
from unicorn.arm_const import UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0
from check_idle_abort import REGS
from check_int56_phase import RING
from check_int60_live import MISSING, UP, DOWN, HIGH, NOMINAL
from check_int60_owner import Votes, NODE, ROWS, SUPPLY, config
from check_rpm_route import REQ
import check_vboard
from check_vboard import cells, digest, extract, read_boot

ARM = 'df1a2a529810303b5b913da1eef7620850e44d640739ca05c1960b0405ba1f16'
DONE, ERROR, DEFER = 0x1000, 0x2000, 0x10000
OFF = 1 << 31
PROVIDER, SPEC, DT = REQ+3000, REQ+3100, REQ+3200
ZERO, ONE = (0, 0), (1, 1)
NO_VOTES, NOM = (0, 0, 0, 0), (0, 0, 1, 0)


def clocks(path):
    root = Path(check_vboard.__file__).parent
    common = (root / 'vboard_int50.json').read_bytes()
    pins = json.loads(common)
    v = json.loads((root / 'vboard_int60.json').read_bytes())
    assert v['common_manifest'] == digest(common)
    pins['builds']['60'] = v
    image, _, trees, _ = read_boot(path.read_bytes(), '60', pins)
    for tree in trees.values():
        node = tree['/soc/qcom,gdsc@fd8c2304']
        controller = tree['/soc/qcom,mmsscc@fd8c0000']
        assert node['clock-names'] == b'core_clk\0lut_clk\0'
        assert node['status'] in (b'ok\0', b'okay\0')
        ph, core, ph2, lut = cells(node['clocks'])
        assert (ph,) == (ph2,) == cells(controller['phandle'])
        assert (core, lut) == (0x618336ac, 0x81a28e41)
    return image, (core, lut)


class Family(Votes):
    def prepare_case(self, mode):
        self.setup(False, True)
        self.mode = mode
        self.failed_first = False
        children = (self.s['mdss_mdp_clk']+4, self.s['mdss_mdp_lut_clk']+4)
        self.first = children[0]
        self.trio = (self.mdp,) + children
        self.labels = dict(zip(self.trio, 'PAB'))
        self.cbcr = {}
        for clk, offset in zip(children, (0x231c, 0x2320)):
            assert self.rd(clk+4) == self.s['clk_ops_branch']
            assert self.rd(clk+32) == self.mdp and self.rd(clk+148) == offset
            assert not self.rd(clk+12) and not self.rd(clk+16)
            # Redirect only the emulated MMSS base. CBCR inputs start on.
            self.wr(self.rd(clk+176), REQ)
            self.cbcr[clk] = REQ + offset
            self.wr(REQ+offset, 1)
        rows = [self.labels[c] for c in self.clocks if c in self.trio]
        assert rows == list('AAAAABP'), rows
        entry = self.s['ftbl_mdss_mdp_clk'] + 28*7
        assert self.rd(entry) == 200000000
        self.wr(self.s['mdp_clk_src']+12, entry)
        self.wr(self.mdp+28, self.rd(entry))
        self.branch, self.records, self.results, self.rates = [], [], [], []
        self.debug, self.gates, self.freed = [], [], []
        self.phase = 'class'
        self.table_arg = None
        self.sites = []
        for name in ('of_clk_add_provider', 'clock_debug_register',
                     'rcg_clk_get_parent', 'rcg_clk_handoff',
                     'branch_clk_handoff', 'branch_clk_enable', 'branch_clk_disable',
                     'branch_clk_halt_check'):
            pc = self.s[name]
            self.u.hook_add(uc.UC_HOOK_CODE, self.fake, name, begin=pc, end=pc)
        # Both original ARM BL sites in the registrar (table, orphan retry).
        start = self.s['msm_clock_register']
        end = min(x for x in self.s.values() if x > start)
        self.returns = []
        for pc in range(start, end, 4):
            disp = (self.s['__handoff_clk'] - pc - 8) // 4
            if self.rd(pc) == (0xeb000000 | (disp & 0xffffff)):
                self.returns.append(pc+4)
        assert len(self.returns) == 2
        for pc in self.returns:
            self.u.hook_add(uc.UC_HOOK_CODE, self.returned, begin=pc, end=pc)

    def status(self):
        return tuple(self.rd(c) & (ERROR | DONE | DEFER) for c in self.trio)

    def counts(self):
        return tuple((self.rd(c+92), self.rd(c+68)) for c in self.trio)

    def handoffs(self):
        head = self.s['handoff_list']
        result = []
        p = self.rd(head)
        while p != head:
            assert p in self.records and p not in self.freed and len(result) < 3
            result.append(self.labels[self.rd(p+8)])
            p = self.rd(p)
        return ''.join(result)

    def snapshot(self):
        return (self.status(), self.handoffs(), self.counts(), self.votes())

    def returned(self, u, pc, size, data):
        if self.table_arg is not None:
            rc = c_int32(u.reg_read(UC_ARM_REG_R0)).value
            self.sites.append(self.returns.index(pc))
            self.results.append((self.labels[self.table_arg], rc, self.snapshot()))
            self.table_arg = None

    def fake(self, u, addr, size, name):
        a, b, c = (u.reg_read(r) for r in REGS)
        rc = 0
        if name == '__handoff_clk':
            if a not in self.trio:
                return super().fake(u, addr, size, name)
            if u.reg_read(UC_ARM_REG_LR) in self.returns:
                assert self.table_arg is None
                self.table_arg = a
            return
        if name == 'clkdev_add_table':
            self.pre_orphan = self.snapshot()
            self.orphan = self.rd(self.s['orphan_clk_list'])
            assert (a, b) == (self.table, ROWS)
            return  # execute the real clkdev_add_table
        if name == 'kmem_cache_alloc_trace' and c == 8:
            rc = PROVIDER
        elif name == 'of_clk_add_provider':
            assert (a, b, c) == (DT, self.s['of_clk_src_get'], PROVIDER)
            self.provider = c
        elif name == 'clock_debug_register':
            self.debug.append(self.labels[a])
        elif name in ('rcg_clk_get_parent', 'rcg_clk_handoff'):
            assert a == self.mdp
            self.phase = 'P'
        elif name == 'branch_clk_handoff':
            self.phase = self.labels[a]
            self.branch.append(self.phase)
            return
        elif name in ('branch_clk_disable', 'branch_clk_enable'):
            self.gates.append((self.labels[a], name))
            return
        elif name == 'branch_clk_halt_check':
            assert c == self.cbcr[a]
            # Model only hardware status following the ARM enable-bit write.
            self.wr(c, 1 if self.rd(c) & 1 else OFF)
            return
        elif name == 'kmem_cache_alloc_trace' and c == 12:
            rc = NODE + 32 + 16*len(self.records)
            assert rc < SUPPLY
            self.records.append(rc)
        elif name == 'kfree' and a != NODE:
            assert a in self.records and a not in self.freed
            self.freed.append(a)
        elif name in (UP, DOWN):
            assert a == self.vdd
            self.voting.append((self.phase, name, b))
            return
        elif name == 'vote_rate_vdd':
            self.rates.append((self.phase, self.labels[a], b))
            return
        elif name == 'regulator_set_voltage':
            assert a == SUPPLY
            if self.mode != 'normal':
                if self.phase in ('class', 'P') or self.mode == 'persist':
                    rc = -5
                elif self.phase == 'A' and not self.failed_first:
                    rc = -517 if self.mode == 'defer' else -5
                    self.failed_first = True
            self.calls.append((self.phase, b, c, rc))
        else:
            return super().fake(u, addr, size, name)
        u.reg_write(UC_ARM_REG_R0, rc & 0xffffffff)
        u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))

    def lookup(self, indices):
        # Validate both provider paths against their original table rows.
        for clk, idx, name in zip(self.trio[1:], indices, (b'core_clk', b'lut_clk')):
            self.wr(SPEC, DT)
            self.wr(SPEC+4, 1)
            self.wr(SPEC+8, idx)
            self.invoke('of_clk_src_get', SPEC, self.provider, expected=clk)
            entries = (self.table + 24*i for i, c in enumerate(self.clocks) if c == clk)
            row, = [r for r in entries if self.u.mem_read(self.rd(r+8), 6) == b'mdp.0\0']
            assert self.u.mem_read(self.rd(row+12), len(name)+1) == name + b'\0'
            assert self.rd(row+16) == idx
            self.invoke('clk_get_sys', self.rd(row+8), self.rd(row+12), expected=clk)

    def registration(self, mode, indices):
        self.prepare_case(mode)
        self.invoke('of_msm_clock_register', DT, self.table, ROWS)
        self.lookup(indices)

        # A is aliased five times in the table, all before B. The first
        # error and four cached results are distinct from an orphan retry.
        normal, persist, defer = mode == 'normal', mode == 'persist', mode == 'defer'
        first_rc = 0 if normal else -517 if defer else -5
        cached = first_rc if normal or defer else -6
        first_state = DONE if normal else DEFER if defer else ERROR
        initial = ((DONE, first_state, 0), 'PA' if normal else 'P',
                   ((2, 2), ONE, ZERO) if normal else (ONE, ZERO, ZERO),
                   (0, 0, 1, 1) if normal else NO_VOTES)
        assert self.sites == [0]*7 + ([1] if defer else [])
        assert self.results[:5] == [('A', first_rc, initial)] + [('A', cached, initial)]*4
        assert self.results[5:7] == [('B', -5 if persist else 0, self.pre_orphan),
                                     ('P', 0, self.pre_orphan)]
        head = self.s['orphan_clk_list']
        assert self.orphan == (self.first+60 if defer else head)
        assert self.rd(head) == self.rd(head+4) == head
        if defer:
            assert self.pre_orphan == ((DONE, DEFER, DONE), 'PB', ((2, 2), ZERO, ONE), NOM)
            assert self.results[7:] == [('A', 0, self.snapshot())]
        else:
            assert len(self.results) == 7 and self.pre_orphan == self.snapshot()

        adopted = {'normal': 'PAB', 'once': 'PB', 'persist': 'P', 'defer': 'PBA'}[mode]
        n = len(adopted)
        flags = (DONE, DONE if 'A' in adopted else ERROR, ERROR if persist else DONE)
        votes = NO_VOTES if persist else (0, 0, 1, 1) if normal else NOM
        refs = ((n, n), ONE if 'A' in adopted else ZERO, ZERO if persist else ONE)
        assert self.snapshot() == (flags, adopted, refs, votes)
        assert ''.join(self.debug) == adopted and self.branch == list('ABA' if defer else 'AB')
        assert self.warnings == ([] if normal else [MISSING])
        assert len(self.freed) == (0 if normal else 2 if persist else 1)
        assert not self.gates and all(self.rd(x) == 1 for x in self.cbcr.values())
        self.up = [('class', UP, HIGH), ('P', UP, NOMINAL)]
        if normal:
            self.supply = [('class', 7, 7, 0), ('class', 'regulator_enable')]
        else:
            self.up.extend([('A', UP, NOMINAL), ('B', UP, NOMINAL)])
            self.supply = [('class', 7, 7, -5), ('P', 5, 7, -5),
                           ('A', 5, 7, first_rc), ('B', 5, 7, -5 if persist else 0)]
            if not persist:
                self.supply.append(('B', 'regulator_enable'))
        assert self.voting == self.up and self.calls == self.supply
        assert [phase for phase, label, rate in self.rates if label == 'P'] == (
            ['P'] if normal else ['P', 'A', 'B'])
        assert all(rate == 200000000 for _, label, rate in self.rates if label == 'P')
        return adopted

    def check(self, mode, action, indices):
        adopted = self.registration(mode, indices)
        flags, _, refs, votes = self.snapshot()
        recall = prepare = None
        if action != 'prepare':
            self.phase = 'recall'
            recall = 0 if 'A' in adopted else -6
            self.invoke('__handoff_clk', self.first, expected=recall)
            assert self.snapshot() == (flags, adopted, refs, votes)
            assert self.voting == self.up and self.calls == self.supply
        if action != 'recall':
            self.phase = 'driver'
            prepare = -5 if mode == 'persist' else 0
            self.invoke('clk_prepare', self.first, expected=prepare)
            if prepare:
                self.supply.append(('driver', 5, 7, -5))
                self.up.append(('driver', UP, NOMINAL))
            elif 'A' in adopted:
                refs = (refs[0], (2, 1), ONE)
            else:
                refs = ((3, 2), (1, 0), ONE)
            assert self.snapshot() == (flags, adopted, refs, votes)
            assert self.voting == self.up and self.calls == self.supply
        assert not self.gates
        held = prepare == 0
        self.phase = 'late'
        self.invoke('clock_late_init')
        after = ((1, 0), (1, 0), ZERO) if held else (ZERO, ZERO, ZERO)
        assert self.snapshot() == (flags, '', after, NOM if held else NO_VOTES)
        assert self.gates == [(x, 'branch_clk_disable') for x in adopted[1:]]
        assert self.alloc == self.free == 1 and sorted(self.freed) == self.records
        for key in ('handoff_vdd_list', 'handoff_list'):
            head = self.s[key]
            assert self.rd(head) == self.rd(head+4) == head

        # No explicit driver enable. An untracked boot gate has no disable
        # callback. This says nothing about a real downstream clock signal.
        gates = tuple(self.rd(x) for x in self.cbcr.values())
        assert gates == tuple(OFF if x in adopted else 1 for x in 'AB')
        if mode != 'persist' and not held:
            self.up.append(('late', DOWN, NOMINAL))
        if mode == 'normal':
            self.up.append(('late', DOWN, HIGH))
            if held:
                self.supply.append(('late', 5, 7, 0))
        if held:
            self.phase = 'release'
            self.invoke('clk_unprepare', self.first)
            self.up.append(('release', DOWN, NOMINAL))
        if mode != 'persist':
            phase = 'release' if held else 'late'
            self.supply += [(phase, 1, 7, 0), (phase, 'regulator_disable')]
        assert self.calls == self.supply and self.voting == self.up
        assert self.counts() == (ZERO, ZERO, ZERO) and self.votes() == NO_VOTES
        assert self.warnings == ([] if mode == 'normal' else [MISSING])
        assert self.gcc_state() == self.gcc_initial
        n = self.rd(RING+4)
        assert 0 < n < 4096-8
        assert bytes(self.u.mem_read(RING+8, n)).endswith(b' C20_DONE rc=0\n')
        print('PASS', mode, action, 'register=0', adopted, 'recall', recall, 'prepare', prepare,
              'parent prep/en', refs[0], '->', after[0], '-> (0, 0)', 'untracked',
              ''.join(x for x, value in zip('AB', gates) if value == 1) or '-')


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('int60', type=Path)
    cli.add_argument('arm', type=Path)
    args = cli.parse_args()
    if not __debug__:
        cli.error('assertions required')
    original, indices = clocks(args.int60)
    raw = args.arm.read_bytes()
    assert digest(raw) == ARM and config(raw) == config(original)
    symbols = extract(raw)
    for mode in ('once', 'normal', 'persist', 'defer'):
        for action in ('recall', 'prepare', 'both'):
            Family(raw, symbols).check(mode, action, indices)
