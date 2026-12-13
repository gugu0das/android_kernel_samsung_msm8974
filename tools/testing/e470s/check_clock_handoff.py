#!/usr/bin/env python3
"""E470S ARMv7 Kbuild replay. No peripheral or physical clock access."""
import argparse
from ctypes import c_int32
from pathlib import Path
from unicorn.arm_const import UC_ARM_REG_LR, UC_ARM_REG_R0, UC_ARM_REG_SP, UC_ARM_REG_PC
from check_ssr_probe import Driver, BASE, END


class Clocks(Driver):
    # Offsets verified with offsetof under jactivelteskt_defconfig (GCC 4.8).
    def stubs(self):
        self.hook('msm_rpm_send_message', self.request)
        for name in ('rt_mutex_lock', 'rt_mutex_unlock', 'mutex_lock',
                     'mutex_unlock', 'printk', '___ratelimit', '__ratelimit'):
            if name in self.sym:
                self.hook(name, lambda *_, n=name: self.trace.append(n) or 0)

    def request(self, ctx, typ, idx, kvp):
        assert (typ, idx) == (self.word(self.r), self.word(self.r+8))
        assert self.word(kvp) == self.word(self.r+4) and self.word(kvp+4) == 4
        self.calls.append((ctx, self.word(self.word(kvp+8))))
        return self.responses.pop(0)

    def reset(self):
        self.u.mem_write(*self.data)
        self.u.context_restore(self.start_ctx)
        self.trace = []

    def run(self, symbol, arg=0, limit=500000):
        u = self.u
        u.reg_write(UC_ARM_REG_SP, END-0x4000)
        u.reg_write(UC_ARM_REG_LR, END)
        u.reg_write(UC_ARM_REG_R0, arg)
        u.emu_start(self.sym[symbol], END, count=limit)
        assert u.reg_read(UC_ARM_REG_PC) == END
        return c_int32(u.reg_read(UC_ARM_REG_R0)).value

    def case(self, branch, active, peer_on, results, fn):
        self.reset()
        a = self.sym['cxo_a_clk_src' if branch else 'bimc_a_clk']
        b = self.word(a+24)
        assert self.word(b+24) == a
        r, peer = (a, b) if active else (b, a)
        assert bytes(self.u.mem_read(r+16, 3)) == bytes((active, 0, branch))
        assert self.word(r+20) == self.sym['clk_rpmrs_data_smd']
        self.r = r
        self.put(peer+56, 19200000 if branch else 24000000)
        self.u.mem_write(peer+17, bytes((peer_on,)))
        self.put(r+56, 19200000 if branch else 36000000)
        value = 1 if branch else (2147484 if fn == 'rpm_clk_handoff' else 36000)
        other = (1 if branch else 24000) if peer_on else 0
        expected = [(0, value), (1, other if active else value), (0, other)]
        self.calls, self.responses = [], list(results)
        rc = self.run(fn, r+28)
        assert not self.responses and self.trace[0] == 'rt_mutex_lock'
        assert self.trace[-1] == 'rt_mutex_unlock'
        assert self.u.mem_read(peer+17, 1)[0] == peer_on
        enabled = self.u.mem_read(r+17, 1)[0]
        err = results[0] or results[1]
        correct = (int(bool(err)) if fn == 'rpm_clk_handoff' else err, int(not err),
                   expected[:len(results)])
        actual = (rc, enabled, self.calls)
        if actual != correct:
            return actual, correct
        if err:
            self.calls, self.responses = [], [0, 0]
            assert self.run(fn, r+28) == 0 and self.u.mem_read(r+17, 1)[0] == 1
            assert self.calls == expected[:2]
        return None


def rpm(build, before):
    arm = Clocks(build)
    n, bad = 0, []
    for fn in ('rpm_clk_prepare', 'rpm_clk_handoff'):
        for branch in (False, True):
            for active in (False, True):
                for peer in (False, True):
                    for resp in ((0, 0), (-12,), (0, -12, 0), (0, -12, -5)):
                        mismatch = arm.case(branch, active, peer, resp, fn)
                        n += 1
                        if mismatch:
                            bad.append((fn, branch, active, peer, resp, mismatch))
    print('ARM RPM', build, 'cases', n, 'mismatches', len(bad))
    if before:
        print(*[r for r in bad if r[1:5] == (True, False, True, (0, -12, 0))], sep='\n')
        assert sum(r[4] == (0, -12, 0) for r in bad) == 16
        assert all(len(r[4]) == 3 for r in bad)
    else:
        assert not bad, bad[:1]


if __name__ == '__main__':
    ap = argparse.ArgumentParser()
    ap.add_argument('build', type=Path)
    ap.add_argument('--baseline', action='store_true')
    args = ap.parse_args()
    rpm(args.build, args.baseline)
