#!/usr/bin/env python3
"""Run a separate CPU PM acceptance gate on a linked E470S ARM kernel.

Only the fixed profile is a passing product-code expectation. The other
profiles require the named defect(s) to be observable in this fixture.
Use check_vboard.py separately for the immutable INT49/50 release pair.
"""
import argparse
import json
from pathlib import Path
import zlib

import unicorn as uc
from unicorn.arm_const import (
    UC_ARM_REG_CPSR, UC_ARM_REG_CP_REG, UC_ARM_REG_PC, UC_ARM_REG_LR,
    UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3, UC_ARM_REG_SP,
)
from check_cluster_votes import AVAIL, Cluster
from check_idle_abort import D, END, offset
from check_pc_balance import exercise
from check_vboard import digest, extract


class SuspendControl(Cluster):
    """Isolate the non-idle caller, stubbing cluster and hardware operations."""

    def hook(self, vm, addr, size, name):
        if name == 'debug_smp_processor_id':
            return super().hook(vm, addr, size, name)
        if name == 'msm_cpu_pm_enter_sleep':
            assert vm.reg_read(UC_ARM_REG_R1) == 0
            assert vm.reg_read(UC_ARM_REG_R0) == self.selected
        elif name == 'printk':
            assert self.selected is None
        else:
            assert name in ('cluster_prepare', 'cluster_unprepare'), name
            assert vm.reg_read(UC_ARM_REG_R2) == self.selected
            assert vm.reg_read(UC_ARM_REG_R3) == 0
        self.events.append(name)
        vm.reg_write(UC_ARM_REG_R0, 1 if name == 'msm_cpu_pm_enter_sleep' else 0)
        vm.reg_write(UC_ARM_REG_PC, vm.reg_read(UC_ARM_REG_LR))

    def verify(self):
        self.core = 0
        u = self.u
        for name in ('cpu_pm_enter', 'cpu_pm_exit', 'cluster_prepare',
                     'cluster_unprepare', 'printk'):
            addr = self.s[name]
            u.hook_add(uc.UC_HOOK_CODE, self.hook, name, begin=addr, end=addr)
        stack = D + 0x4000
        self.wr(stack + 4, 1)
        for mode in (3, 2, None):
            self.events.clear()
            self.selected = mode
            for i in range(4):
                self.wr(AVAIL + 40 * i, 1 | (int(i == mode) << 8))
            u.reg_write(UC_ARM_REG_CPSR, 0xd3)
            u.reg_write(UC_ARM_REG_CP_REG, (15, 0, 0, 13, 0, 0, 4, offset(0)))
            u.reg_write(UC_ARM_REG_SP, stack + 8128)
            u.reg_write(UC_ARM_REG_LR, END)
            u.reg_write(UC_ARM_REG_R0, 3)
            u.emu_start(self.s['lpm_suspend_enter'], END, count=2000)
            assert u.reg_read(UC_ARM_REG_PC) == END, (mode, hex(u.reg_read(UC_ARM_REG_PC)))
            # Existing suspend callback also returns 0 after "Failed suspend".
            # Only the event trace distinguishes this from actual submission.
            assert u.reg_read(UC_ARM_REG_R0) == 0
            assert self.events == (['printk'] if mode is None else [
                'cluster_prepare', 'msm_cpu_pm_enter_sleep', 'cluster_unprepare']), self.events
        print('Suspend control PC, SPC, no allowed level (printk only, returns 0)')


def run(image, system_map, profile):
    pins = json.loads(Path(__file__).with_name('vboard_int50.json').read_text())
    assert digest(zlib.decompress(image.split(b'IKCFG_ST', 1)[1], 31)) == pins['config']
    syms = extract(image)
    mapped = {p[2]: int(p[0], 16) for line in system_map.splitlines()
              if len(p := line.split()) == 3}
    for name in ('_text', 'cpu_pm_enter', 'cpu_pm_exit', 'cpu_pm_notifier_chain',
                 'cpuidle_idle_call', 'lpm_cpuidle_enter', 'msm_cpu_pm_enter_sleep',
                 'cluster_prepare', 'lpm_stats_cpu_enter', 'menu_reflect',
                 'lpm_suspend_enter', 'cluster_unprepare'):
        assert syms[name] == mapped[name], name
    print(profile, 'raw SHA256', digest(image))
    SuspendControl(image, syms, 'current', 1).verify()
    count = profile in ('count', 'fixed')
    stop = profile in ('driver-only', 'fixed')

    def series(mode, peer, timer='cluster', errno=1):
        # "fixed" here refers to the earlier idle accounting correction
        # common to every kernel in this comparison, including INT50.
        rows = exercise(image, syms, 'fixed', mode, peer, veto_probe=True,
                        count_fixed=count, reject_entry=stop,
                        timer_policy=timer, veto_errno=errno)
        assert [i for i, _ in rows] == [0, 0, 1, 1, 2, 2]
        return rows

    rows = [row for mode in (2, 3) for peer in (0, 2) for row in series(mode, peer)]
    wrong = sum(undo != list(range(i)) for i, undo in rows)
    # An uninitialized counter has no portable value. Negative controls
    # must demonstrate a mismatch, without pinning a particular stack byte.
    assert (wrong == 0) == count, (profile, rows)
    print('24 refusals, 4 initial successes, 12 successful retries,',
          'wrong rollback', wrong, 'backend after refusal', 0 if stop else len(rows))
    if profile != 'fixed':
        print('KNOWN FAILURE reproduced:', profile)
        return
    # Additional synthetic layouts, not claims about the E470S board DT.
    for timer in ('none', 'explicit'):
        series(2, 2, timer, 11)  # -EAGAIN, peer vote preserved
    print('PASS fixed, plus two timer controls (12 -EAGAIN, 2 initial, 6 retries)')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('image', type=Path)
    parser.add_argument('system_map', type=Path)
    parser.add_argument('--profile', default='fixed',
                        choices=('before', 'count', 'driver-only', 'fixed'))
    args = parser.parse_args()
    if not __debug__:
        parser.error('assertions required')
    run(args.image.read_bytes(), args.system_map.read_text(), args.profile)
