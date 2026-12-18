#!/usr/bin/env python3
"""Replay MDSS after a one-time MDP parent rejection on the pinned ARM build.

The MDSS per-clock driver, clk API, branch RMW, HALT loop and accounting
execute unchanged. The DUT gets a synthetic mdss_res and fixed, per-phase
status nibbles. Never infer status from the request or recover an error by
changing the register. The delay and diagnostic sinks do not model elapsed
time or a physical device.
"""
import argparse
from pathlib import Path

import unicorn as uc
from unicorn.arm_const import (UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0,
                               UC_ARM_REG_R3, UC_ARM_REG_SP)
from check_idle_abort import REGS
from check_int60_family import ARM, Family, ZERO, ONE, NOM, NO_VOTES, clocks
from check_int56_phase import RING
from check_int60_owner import config
from check_rpm_route import REQ
from check_vboard import digest, extract
from check_int60_live import MISSING, DOWN, NOMINAL

MDATA = REQ + 0x3000
CORE, LUT = 3, 4
LOW = 0x0fffffff
TAGS = {'A': 0x045a5a94, 'B': 0x02834562}
STUCK = b'%s: status stuck %s'


class Gate(Family):
    def install(self, on, off):
        # mdss_res->mdp_clk[3,4] in the pinned ARM build. No SVS+ quirk.
        assert not self.rd(self.s['mdss_res'])
        self.wr(self.s['mdss_res'], MDATA)
        assert not self.rd(MDATA+144)
        self.plan = {'core-on': on, 'core-off': off, 'lut-off': 8, 'late': 8,
                     'again-on': on, 'again-off': off}
        self.rx, self.tx, self.polls, self.delays = [], [], [], []
        self.halts, self.debug_hw, self.notice, self.ops = [], [], [], []
        self.states = []
        for idx, clk in zip((CORE, LUT), self.trio[1:]):
            self.wr(MDATA+4+4*idx, clk)
            addr = self.cbcr[clk]
            # Seed unrelated bits and keep the original boot request set.
            self.wr(addr, self.rd(addr) | TAGS[self.labels[clk]])
            self.u.hook_add(uc.UC_HOOK_MEM_READ | uc.UC_HOOK_MEM_WRITE,
                            self.io, self.labels[clk], begin=addr, end=addr+3)
        self.halt = self.s['branch_clk_halt_check']
        self.limit = min(pc for pc in self.s.values() if pc > self.halt)
        for name in ('delay', 'clk_debug_print_hw', 'clk_prepare', 'clk_enable',
                     'clk_disable', 'clk_unprepare'):
            pc = self.rd(self.s['arm_delay_ops']+4) if name == 'delay' else self.s[name]
            self.u.hook_add(uc.UC_HOOK_CODE, self.fake, name, begin=pc, end=pc)

    def io(self, u, access, addr, size, value, label):
        assert size == 4
        if access == uc.UC_MEM_WRITE:
            self.tx.append((self.phase, label, value))
            return
        pc = u.reg_read(UC_ARM_REG_PC)
        target = self.polls if self.halt <= pc < self.limit else self.rx
        target.append((self.phase, label, self.rd(addr)))

    def fake(self, u, addr, size, name):
        a, b, c = (u.reg_read(r) for r in REGS)
        if name == 'branch_clk_halt_check':
            # Bypass the older fixture's automatic request-to-status echo.
            # Alter only bits 31:28 from a preselected phase, never bit 0.
            assert b == 0 and c == self.cbcr[a]
            self.halts.append((self.phase, self.labels[a], u.reg_read(UC_ARM_REG_R3)))
            self.wr(c, (self.rd(c) & LOW) | (self.plan[self.phase] << 28))
            return
        if name in ('clk_prepare', 'clk_enable', 'clk_disable', 'clk_unprepare'):
            if a == self.first:
                self.ops.append((self.phase, name, self.counts()))
            return
        if name == 'delay':
            self.delays.append((self.phase, a))
        elif name == 'clk_debug_print_hw':
            self.debug_hw.append((self.phase, self.labels[a], b))
        else:
            if name == 'warn_slowpath_fmt' and hasattr(self, 'notice'):
                clock = u.reg_read(UC_ARM_REG_R3)
                text = self.rd(u.reg_read(UC_ARM_REG_SP))
                self.notice.append((self.phase, b, bytes(u.mem_read(clock, 24)).split(b'\0')[0],
                                    bytes(u.mem_read(text, 4)).split(b'\0')[0]))
            return super().fake(u, addr, size, name)
        # Only delay and debug dump sinks are stubbed here.
        u.reg_write(UC_ARM_REG_R0, 0)
        u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))

    def step(self, phase, index, request, refs, held=True):
        self.phase = phase
        if index is None:
            self.invoke('clock_late_init')
            assert not self.handoffs()
            assert self.free == self.alloc == 1 and sorted(self.freed) == self.records
            n = self.rd(RING+4)
            assert 0 < n < 4096-8
            assert bytes(self.u.mem_read(RING+8, n)).endswith(b' C20_DONE rc=0\n')
        else:
            # invoke checks the actual r0 return. clk_disable itself is void.
            self.invoke('mdss_mdp_clk_update', index, request, expected=0)
        assert self.counts() == refs
        assert self.votes() == (NOM if held else NO_VOTES)
        if held:
            assert self.calls == self.supply and self.voting == self.up
        else:
            assert self.voting == self.up + [(phase, DOWN, NOMINAL)]
            assert self.calls == self.supply + [(phase, 1, 7, 0), (phase, 'regulator_disable')]
        self.states.append((phase, self.counts(), self.votes()[NOMINAL]))

    def check_io(self, sequence):
        rx, tx, polls, delays, halts, debug, warn, gates = [], [], [], [], [], [], [], []
        words = {k: v | 1 for k, v in TAGS.items()}
        for phase, label, bit in sequence:
            old = words[label]
            written = (old & ~1) | bit
            status = self.plan[phase]
            observed = (status << 28) | TAGS[label] | bit
            words[label] = observed
            rx.append((phase, label, old))
            tx.append((phase, label, written))
            halts.append((phase, label, 1-bit))
            gates.append((label, 'branch_clk_enable' if bit else 'branch_clk_disable'))
            good = status in (0, 2) if bit else status == 8
            polls.extend([(phase, label, observed)] * (1 if good else 500))
            if not good:
                # udelay(1) with the pinned 100 Hz UDELAY_MULT.
                delays.extend([(phase, (2199023*100) >> 11)] * 500)
                debug.append((phase, label, 0))
                warn.append((phase, 423, b'mdss_mdp_clk', b'off' if bit else b'on'))
        assert self.rx == rx and self.tx == tx
        assert self.halts == halts and self.gates == gates
        assert self.polls == polls and self.delays == delays
        assert self.notice == warn and self.debug_hw == debug
        assert self.warnings == [MISSING] + [STUCK]*len(warn)
        assert {self.labels[c]: self.rd(a) for c, a in self.cbcr.items()} == words
        assert self.gcc_state() == self.gcc_initial
        traffic = []
        for phase, label, value in self.tx:
            samples = [v for p, _, v in self.polls if p == phase]
            traffic.append('%s:%08x>%08x/%d' % (phase, value, samples[0], len(samples)))
        return ' '.join(traffic)

    def run(self, indices, on, off, lut):
        # Inherit the real registrar and both lookups. P's handoff vote
        # failed, A saw -EIO, B recovered it. P and B have boot references.
        assert self.registration('once', indices) == 'PB'
        self.install(on, off)
        flags = self.status()
        self.step('core-on', CORE, 1, ((3, 3), ONE, ONE))
        assert self.ops == [('core-on', 'clk_prepare', ((2, 2), ZERO, ONE)),
                            ('core-on', 'clk_enable', ((3, 2), (1, 0), ONE))]
        gates = [('core-on', 'A', 1)]
        if lut:
            self.step('lut-on', LUT, 1, ((3, 3), ONE, (2, 2)))
            self.step('late', None, None, ((2, 2), ONE, ONE))
            self.step('core-off', CORE, 0, (ONE, ZERO, ONE))
            gates.append(('core-off', 'A', 0))
            # First enable inherited a set request. Repeat on the same
            # objects after a real bit clear, while B holds the parent.
            self.step('again-on', CORE, 1, ((2, 2), ONE, ONE))
            self.step('again-off', CORE, 0, (ONE, ZERO, ONE))
            self.step('lut-off', LUT, 0, (ZERO, ZERO, ZERO), held=False)
            gates += [('again-on', 'A', 1), ('again-off', 'A', 0), ('lut-off', 'B', 0)]
        else:
            self.step('late', None, None, (ONE, ONE, ZERO))
            self.step('core-off', CORE, 0, (ZERO, ZERO, ZERO), held=False)
            gates += [('late', 'B', 0), ('core-off', 'A', 0)]
        assert self.status() == flags
        assert self.ops[2:4] == [
            ('core-off', 'clk_disable', ((2, 2), ONE, ONE) if lut else (ONE, ONE, ZERO)),
            ('core-off', 'clk_unprepare',
             ((2, 1), (1, 0), ONE) if lut else ((1, 0), (1, 0), ZERO))]
        traffic = self.check_io(gates)
        print('PASS', 'paired' if lut else 'core', 'state', on, off,
              'write>sample/reads', traffic, 'HALT warnings', len(self.notice),
              'driver rc=0', 'refs(P,A,B)/NOMINAL', self.states)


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
    for lut in (False, True):
        for on, off in ((0, 8), (2, 8), (8, 8), (0, 0), (2, 2), (8, 0)):
            Gate(raw, symbols).run(indices, on, off, lut)
