#!/usr/bin/env python3
"""E470S RPM sleep entry and rollback, ARMv7 Unicorn 2.1.4.

Use the matching GCC 4.8 Image and System.map. Only CPU0 is online.
Run the real cluster, RPM entry/exit, notifier and stats functions. Model
the clock, low-level hardware and ordinary API errors, not RPM firmware.
"""
import argparse
import hashlib
from pathlib import Path
import struct

import unicorn as uc
from unicorn.arm_const import (
    UC_ARM_REG_CPSR, UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1,
)
from check_cluster_votes import Cluster, CL, OPS, D, REGS

STATS, CHILD, LEVELS = D + 0x1a000, D + 0x1a200, D + 0x1a400
BLOCK, OBSERVER = D + 0x1b000, D + 0x1b400


class Probe(Cluster):
    def __init__(self, image, symbols, profile, veto_index=1):
        super().__init__(image, symbols, profile, 1)
        self.veto_index = veto_index
        self.clock = 0
        self.masked = False
        self.fail = None
        self.history = []
        self.notified = []
        self.rollback = []
        self.rc = []
        self.attempts = self.successes = self.failures = 0
        self.hooks = ['printk', 'smd_mask_receive_interrupt']
        if not self.old:
            # Model one stats child for CPU0 and the PC level at index 2.
            self.wr(self.sync + 8, STATS)
            self.wr(STATS + 256, LEVELS)
            self.wr(STATS + 260, 3)
            self.pc_stats = LEVELS + 2 * 240
            self.wr(self.pc_stats + 8, 62500)
            for delta in (0, 4):
                self.wr(STATS + 284 + delta, CHILD + 276)
                self.wr(CHILD + 276 + delta, STATS + 284)
            self.wr(CHILD + 292, 1)
            # Observe actual CPU PM notifier events in the isolated VM.
            self.wr(self.s['cpu_pm_notifier_chain'], BLOCK)
            # On refusal only listeners before the refusing one roll back.
            self.wr(BLOCK, OBSERVER)
            self.wr(BLOCK + 4, BLOCK + 16)
            self.wr(BLOCK + 16, OBSERVER)
            self.wr(BLOCK + 20, BLOCK + 32)
            self.wr(BLOCK + 32, OBSERVER)
            self.u.hook_add(uc.UC_HOOK_CODE, self.hook, 'observer',
                            begin=OBSERVER, end=OBSERVER)
            self.hooks += ['sched_clock', 'msm_rpm_flush_requests']
        for name in self.hooks:
            addr = self.s[name]
            self.u.hook_add(uc.UC_HOOK_CODE, self.hook, name, begin=addr, end=addr)

    def hook(self, vm, addr, size, name):
        a, b, c = (vm.reg_read(reg) for reg in REGS)
        ret = 0
        if name == 'observer':
            assert vm.reg_read(UC_ARM_REG_CPSR) & 128
            assert a in (BLOCK, BLOCK + 16, BLOCK + 32) and b in range(6)
            index = (a - BLOCK) // 16
            self.notified.append((b, index))
            if b == 4:
                self.rollback.append(index)
            veto = index == self.veto_index and self.fail == 'veto' and b == 3
            ret = 0x8002 if veto else 1
        elif name == 'msm_spm_config_low_power_mode' and self.fail == 'spm' and b == 4:
            self.events.append((self.core, 'l2', b, c))
            ret = -22
        elif name == 'printk':
            if self.fail in ('mask', 'flush'):
                self.rc.append(b)
        elif name == 'sched_clock':
            self.clock += 10000
            ret = self.clock
            vm.reg_write(UC_ARM_REG_R1, 0)
        elif name == 'smd_mask_receive_interrupt':
            assert bool(b) != self.masked
            self.history.append('mask' if b else 'unmask')
            if b and self.fail == 'mask':
                ret = -19
            else:
                self.masked = bool(b)
        elif name == 'msm_rpm_flush_requests':
            self.history.append('flush')
            if self.fail != 'flush':
                return
            ret = -11
        elif name in ('msm_rpm_enter_sleep', 'msm_rpm_exit_sleep',
                      'cpu_cluster_pm_enter', 'cpu_cluster_pm_exit',
                      'lpm_stats_cluster_enter', 'lpm_stats_cluster_exit'):
            assert vm.reg_read(UC_ARM_REG_CPSR) & 128
            if name == 'cpu_cluster_pm_enter':
                assert self.events[-1] == (0, 'l2', 4, 1)
            if name == 'cpu_cluster_pm_exit':
                assert not self.masked and self.events[-1] == (0, 'l2', 2, 0)
            self.history.append(name)
            return
        else:
            if name == 'msm_cpu_pm_enter_sleep':
                self.history.append('cpu')
            return super().hook(vm, addr, size, name)
        vm.reg_write(UC_ARM_REG_R0, ret & 0xffffffff)
        vm.reg_write(UC_ARM_REG_PC, vm.reg_read(UC_ARM_REG_LR))

    def stats(self):
        if self.old:
            return None
        # last_in, first_out, successful, failed, total time, open timestamp
        return (self.rd(CHILD + 264), self.rd(CHILD + 268),
                *struct.unpack('<IIQQ', self.u.mem_read(self.pc_stats + 216, 24)))

    def step(self, fault):
        self.fail = fault
        self.history.clear()
        self.events.clear()
        self.rc.clear()
        self.notified.clear()
        self.rollback.clear()

        fixed = self.profile in ('fixed', 'driver-only')
        rpm = fault != 'spm' and not (fixed and fault == 'veto')
        # Before the driver fix, a listener veto still led to RPM entry.
        accepted = fault is None or (not fixed and fault == 'veto')

        self.enter(0, 3)
        assert self.masked == accepted
        if self.old:
            assert self.rd(self.s['sys_state'] + 20) == (1 if accepted else 0xffffffff)
        else:
            assert self.rd(CL + 660) == (2 if accepted else 0)
            assert self.rd(OPS + 8) == int(accepted)
        # Model a successful local CPU backend, even after L2 falls back.
        # The base harness checks timer, IRQ, vote and lock balance.
        self.leave(0, True)
        assert not self.masked and not self.active

        expected = []
        pm = []
        if not self.old:
            expected.append('lpm_stats_cluster_enter')
            pm.append(0)  # CPU_PM_ENTER
            if fault != 'spm':
                expected.append('cpu_cluster_pm_enter')
                pm.append(3)  # CPU_CLUSTER_PM_ENTER
            if fault == 'veto':
                pm.append(4)  # CPU_CLUSTER_PM_ENTER_FAILED
        if rpm:
            expected += ['msm_rpm_enter_sleep', 'mask']
            if not self.old and fault != 'mask':
                expected.append('flush')
            if fault == 'flush':
                expected.append('unmask')  # RPM owns this unwind
        if fault in ('mask', 'flush'):
            errno = -19 if fault == 'mask' else -11
            assert self.rc == [errno & 0xffffffff], self.rc

        if accepted:
            expected.append('cpu')
            if not self.old:
                expected.append('lpm_stats_cluster_exit')
            expected += ['msm_rpm_exit_sleep', 'unmask']
            if not self.old:
                expected.append('cpu_cluster_pm_exit')
                pm.append(5)
        else:
            if fixed:
                expected.append('lpm_stats_cluster_exit')
                if rpm:
                    expected.append('cpu_cluster_pm_exit')
                    pm.append(5)
            expected.append('cpu')
        if not self.old:
            pm.append(2)  # CPU_PM_EXIT
        assert self.history == expected, (fault, self.history, expected)
        if fault == 'veto':
            if self.profile == 'fixed':
                assert self.rollback == list(range(self.veto_index)), self.rollback
            else:
                # Old nr_calls depended on stack contents. Report, do not
                # require a particular stale value for other toolchains.
                print('baseline ENTER_FAILED listener indexes', self.rollback)
        else:
            assert not self.rollback
        delivery = []
        for event in pm:
            listeners = range(3)
            if event == 3 and fault == 'veto':
                listeners = range(self.veto_index + 1)
            if event == 4:
                listeners = self.rollback
            delivery.extend((event, i) for i in listeners)
        assert self.notified == delivery, (fault, self.notified, delivery)

        l2 = [(0, 'l2-old', 4)] if self.old else [(0, 'l2', 4, 1)]
        if accepted:
            l2.append((0, 'msm_mpm_enter_sleep'))
            if not self.old:
                l2.append((0, 'lpm_wa_cx_unvote_send'))
        if self.old:
            l2.append((0, 'l2-old', 1))
        if accepted:
            l2.append((0, 'msm_mpm_exit_sleep'))
        if not self.old:
            l2.append((0, 'l2', 2, 0))
        assert self.events == l2, (fault, self.events, l2)

        if not self.old:
            self.attempts += 1
            self.successes += int(accepted)
            self.failures += int(fixed and not accepted)
            closed = self.successes + self.failures
            stamp = 0 if fixed or accepted else self.clock
            want = (self.attempts, closed, self.successes, self.failures,
                    self.successes * 10000, stamp)
            assert self.stats() == want, (fault, self.stats(), want)


def suite(image, symbols, profile):
    if not __debug__:
        raise RuntimeError('Run without -O')
    print(profile, hashlib.sha256(image).hexdigest())
    # Samsung 3.4 flushes an empty request tree inline before masking.
    faults = ('mask',) if profile == 'samsung34' else ('mask', 'flush', 'veto', 'spm')
    cases = [(f, 1) for f in faults]
    if profile == 'fixed':
        cases.extend([('veto', 0), ('veto', 2)])
    for fault, listener in cases:
        probe = Probe(image, symbols, profile, listener)
        for step in (None, fault, fault, None):
            probe.step(step)
        label = f'veto[{listener}]' if fault == 'veto' else fault
        print('PASS', label, 'normal / two injected errors / retry', probe.stats())


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('image', type=Path)
    parser.add_argument('system_map', type=Path)
    parser.add_argument('--profile', default='fixed',
                        choices=('fixed', 'driver-only', 'before', 'int47', 'caf', 'samsung34'))
    args = parser.parse_args()
    symbols = {p[2]: int(p[0], 16) for p in
               (line.split() for line in args.system_map.read_text().splitlines())
               if len(p) == 3}
    suite(args.image.read_bytes(), symbols, args.profile)
