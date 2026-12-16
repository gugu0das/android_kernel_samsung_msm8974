"""INT55 S:7 handoff, SCM fallthrough and post-MMU resume on pinned ARM.

MMIO arbitration, firmware, passage of time and the interleaved observer
are synthetic. No SMC is executed. A retained token is a counterexample
to inference from a trace, not a claim about the E470S firmware.
"""
import argparse
from pathlib import Path

import unicorn as uc
from unicorn.arm_const import UC_ARM_REG_R0

from check_handoff_lock import LOCK, TID, layout
from check_pc_balance import exercise
from check_rpm_route import pinned
from check_s7_readback import CELL, Sample
from check_suspend_frame import expected


def after_bl(s, rd, caller, callee, size):
    """Find the single linked ARM BL to the expected destination."""
    matches = []
    for pc in range(s[caller], s[caller] + size, 4):
        insn = rd(pc)
        if insn >> 24 == 0xeb:
            disp = ((insn & 0xffffff) ^ 0x800000) - 0x800000
            if pc + 8 + 4 * disp == s[callee]:
                matches.append(pc + 4)
    assert len(matches) == 1, (caller, callee, matches)
    return matches[0]


class Handoff(Sample):
    def __init__(self, reg, rc, release):
        case = 'resume' if rc is None else 'abort'
        super().__init__('55', case, 'scm_call_atomic1', reg)
        self.expected = expected(case, 'H')
        self.rc, self.release = rc, release
        self.observed, self.owners, self.grants = [], [], []
        self.target = int(case == 'resume')

    def install(self, u, s, rd, wr):
        super().install(u, s, rd, wr)
        sites = {
            'scm-return': after_bl(s, rd, 'msm_pm_collapse', 'scm_call_atomic1', 512),
            'abort-in': s['cpu_suspend_abort'],
            'resume-in': s['cpu_resume_after_mmu'],
            'suspend-return': after_bl(s, rd, 'msm_pm_spm_power_collapse', 'cpu_suspend', 640),
        }

        def observe(vm, addr, size, site):
            value = vm.reg_read(UC_ARM_REG_R0)
            signed = value if value < 1 << 31 else value - (1 << 32)
            self.observed.append((site, None if site == 'resume-in' else signed))

        for key, addr in sites.items():
            u.hook_add(uc.UC_HOOK_CODE, observe, key, begin=addr, end=addr)

    def write(self, u, reg, size, value, data):
        # Window.write grants only if unowned. If the old token survives,
        # the *same* CPU can read its value without a fresh modeled grant.
        self.grants.append(self.owner == 0)
        super().write(u, reg, size, value, data)

    def monitor(self):
        assert self.rd(LOCK) >> 16 == self.rd(LOCK) & 0xffff
        assert self.calls[-1] == ['write', TID] and self.owner == TID
        index = len(self.owners)
        if index != self.target or self.release:
            super().monitor()
        self.owners.append(self.owner)
        if index == self.target:
            return self.rc

    def check(self):
        # Existing fixture runs abort, post-MMU resume, idmap rejection,
        # then early resume. The idmap rejection never calls the monitor.
        rc = 0 if self.rc is None else self.rc
        assert self.observed == [
            ('scm-return', rc), ('abort-in', 0), ('suspend-return', 1),
            ('resume-in', None), ('suspend-return', 0),
            ('suspend-return', -22),
            ('resume-in', None), ('suspend-return', 0),
        ], self.observed
        owners, grants = [0] * 3, [True] * 3
        if not self.release:
            owners[self.target] = TID
            grants[self.target + 1] = False
        assert self.owners == owners and self.grants == grants
        assert self.owner == 0 and self.calls == [['write', TID]] * 3
        assert self.saved is not None and self.extra[:2] == b'F2'
        frame = bytes(self.u.mem_read(CELL - 27 * 8, 28 * 8))
        assert frame == self.saved + self.extra
        assert frame[96:98] == frame[104:106] == b'H2'
        code = frame[192:194]
        assert code == (b'Z2' if self.rc is None else b'T2')
        print('PASS', self.case, 'SCM result', self.rc, 'modeled release', self.release,
              'fresh grants', self.grants, 'suspend', code.decode())
        return frame


def compare(path):
    image, s = pinned(path, '55')
    reg = layout(path.read_bytes())
    frames = {}
    for rc in (0, -5, None):
        for release in (True, False):
            probe = Handoff(reg, rc, release)
            assert exercise(image, s, 'fixed', 3, 2, observer=probe, handoff=probe) == 4
            frames[rc, release] = probe.check()
        assert frames[rc, True] == frames[rc, False]
    assert frames[0, True] == frames[-5, True] != frames[None, True]
    print('PASS 6 cases, 24 transitions, 2 distinct 28-cell frames')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('int55', type=Path)
    args = parser.parse_args()
    if not __debug__:
        parser.error('assertions required')
    compare(args.int55)
