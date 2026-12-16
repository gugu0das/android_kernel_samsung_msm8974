#!/usr/bin/env python3
"""INT52, one CPU2 idle generation in the first PID 1 trace.

Run the pinned ARM idle, notification, suspend, clock and timer call sites.
Pause CPU2 and run the ARM observer as CPU0. Hardware, GIC delivery, time,
firmware and the relative timing of the two CPUs remain synthetic.
"""
import argparse
import json
from pathlib import Path
import struct
import zlib

import unicorn as uc
from unicorn.arm_const import (UC_ARM_REG_CP_REG, UC_ARM_REG_CPSR, UC_ARM_REG_LR,
                               UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_SP)
import check_init_handoff as handoff
import check_pc_balance as pc
import check_stopper_race as stopper
import check_sgi_window as sgi
from check_idle_abort import D, END, REGS, SENDER, offset
from check_vboard import digest, read_boot


class Observer:
    def __init__(self, case, site, expected):
        self.case, self.site, self.expected = case, site, expected
        self.saved = None
        self.snapshot = None
        self.width = 8 * (11 + len(expected))

    def reach(self, u, s, start):
        u.emu_start(start, s[self.site], count=20000)
        return s[self.site]

    def after_sample(self, u, s):
        pass

    def run(self, u, s, start, case, veto):
        def read(addr):
            return struct.unpack('<I', u.mem_read(addr, 4))[0]

        def write(addr, v):
            u.mem_write(addr, struct.pack('<I', v))

        def call(name, *args):
            u.reg_write(UC_ARM_REG_SP, SENDER + 8128)
            u.reg_write(UC_ARM_REG_LR, END)
            for r, v in zip(REGS, args):
                u.reg_write(r, v)
            u.emu_start(s[name], END, count=5000)
            assert u.reg_read(UC_ARM_REG_PC) == END
            return u.reg_read(UC_ARM_REG_R0)

        # Keep the clockevent devices intact. Use separate simulated RAM.
        ring = D + 0x30000
        cells = ring + 8 + 128
        if self.saved is not None or self.case != ('veto' if veto is not None else case):
            u.emu_start(start, END, count=20000)
            if self.saved is not None:
                # Legacy cell 11 can capture the next return after a veto
                # or a late watch. It is not scoped to the watched attempt.
                later = bytes(u.mem_read(cells, self.width))
                assert later[:88] == self.saved[:88]
                assert later[96:] == self.saved[96:]
                if self.saved[88:96] != b'........':
                    assert later[88:96] == self.saved[88:96]
                elif self.case == 'veto' and veto is None:
                    assert later[88:90] == b'Y2'
            return
        u.mem_map(ring, 4096)
        write(s['ring'], ring)
        write(ring, 0x4d474f4c)
        write(s['slot_at'], 128)
        write(s['slot_crc'], sgi.CRC)
        u.mem_write(cells, b'.' * self.width)
        write(s['slot_live'], 1)
        # Stop before any existing mocked callbacks can redirect the PC.
        # Invalidate previously translated blocks at the temporary stop,
        # including loop iterations executed on an earlier retry.
        u.ctl_flush_tb()
        addr = self.reach(u, s, start)
        u.ctl_flush_tb()
        assert u.reg_read(UC_ARM_REG_PC) == addr, self.site
        assert u.reg_read(UC_ARM_REG_CPSR) & 128
        ctx = u.context_save()
        write(SENDER + 4, 1)
        write(SENDER + 20, 0)
        u.reg_write(UC_ARM_REG_CP_REG, (15, 0, 0, 13, 0, 0, 4, offset(0)))
        sample = call('e470s_idle_watch')
        for index, code, cpu in [(0, 'C', 0), (1, 'E', 2), (2, 'T', 2)]:
            call('e470s_slot_stamp', index, ord(code), cpu)
        call('e470s_idle_report', sample)
        # Capture the additional cells before releasing CPU2. No forced
        # slot values: both samples were taken by the linked ARM observer.
        self.snapshot = bytes(u.mem_read(cells + 96, self.width - 96))
        assert self.snapshot[16:] == b'.' * (self.width - 112)
        u.context_restore(ctx)
        self.after_sample(u, s)
        u.emu_start(addr, END, count=20000)
        assert u.reg_read(UC_ARM_REG_PC) == END
        assert read(s['slot_writers']) == 0
        self.saved = bytes(u.mem_read(cells, self.width))
        # Old first-return cell, two phase samples and watched milestones.
        assert len(self.expected) in (10, 16)
        for i, tag in enumerate(self.expected, 11):
            raw = self.saved[8*i:8*i+8]
            want = b'........'
            if tag != '.':
                pair = (tag + '2').encode()
                crc = zlib.crc32(bytes([i]) + pair, sgi.CRC) & 0xffffff
                want = pair + b'%06x' % crc
            assert raw == want, (case, self.site, i, raw, want)
        print('PASS', self.case, self.site, self.expected)


class FrameRace(stopper.Race):
    def install_frames(self):
        super().install_frames()
        self.idle_stamps = []

    def observe(self, u, addr, size, key):
        if key == 'e470s_slot_stamp':
            i, code, cpu = (u.reg_read(r) for r in REGS)
            if i in (14, 20):
                assert cpu == 2 and self.masked()
                self.idle_stamps.append((i, chr(code)))
                return
        super().observe(u, addr, size, key)

    def verify(self):
        super().verify()
        assert self.idle_stamps == [(14, 'F'), (20, 'V')]
        for i, code in [(12, b'P2'), (13, b'P2'), (14, b'F2'), (20, b'V2')]:
            self.cell(i, True, code)
        for i in range(15, 20):
            self.cell(i, False, b'--')


def test(boot):
    root = Path(__file__).parent
    common = (root / 'vboard_int50.json').read_bytes()
    manifest = json.loads((root / 'vboard_int52.json').read_bytes())
    assert digest(common) == manifest['common_manifest']
    pins = json.loads(common)
    pins['builds']['52'] = manifest
    image, syms, _, _ = read_boot(boot, '52', pins)
    # Sample on both sides of the suspend call, including a normal
    # cancellation. The clock helper is outside the SPM window.
    overlap = []
    for case, site, expected in [
            ('veto', 'cpu_pm_enter', '.PPF.....V'),
            ('resume', 'cpu_pm_enter', 'YPPABCYKRD'),
            ('abort', 'cpu_pm_enter', 'NPPABCNKrd'),
            ('early', 'cpu_pm_enter', 'YPPABCYKRD'),
            ('nomap', 'cpu_pm_enter', 'NPPABCNKrd'),
            ('resume', 'msm_pm_spm_power_collapse', 'YCC...YKRD'),
            ('resume', 'msm_spm_set_low_power_mode', 'YCC...YKRD'),
            ('resume', 'msm_pm_boot_config_before_pc', 'YCC...YKRD'),
            ('resume', 'cpu_suspend', 'YCC...YKRD'),
            ('abort', 'cpu_suspend', 'NCC...NKrd'),
            ('resume', 'msm_pm_collapse', 'YCC...YKRD'),
            ('resume', 'scm_call_atomic1', 'YCC...YKRD'),
            ('resume', 'cpu_resume_after_mmu', 'YCC...YKRD'),
            ('abort', 'cpu_suspend_abort', 'NCC...NKrd'),
            ('resume', 'msm_pm_boot_config_after_pc', 'YCC...YKRD'),
            ('abort', 'msm_pm_boot_config_after_pc', 'NCC...NKrd'),
            ('nomap', 'msm_pm_boot_config_after_pc', 'NCC...NKrd'),
            ('resume', 'clk_enable', 'YYY....KRD'),
            ('abort', 'clk_enable', 'NNN....Krd'),
            ('resume', 'lpm_stats_cpu_exit', '.RR......D'),
            ('abort', 'lpm_stats_cpu_exit', '.rr......d')]:
        observer = Observer(case, site, expected)
        refuse = case == 'veto'
        pc.exercise(image, syms, 'fixed', 3, 2, veto_probe=refuse,
                    count_fixed=refuse, reject_entry=refuse, observer=observer)
        assert observer.saved is not None
        # The two cells are write-once. Compare them to the verified
        # tokens, then compare complete snapshots under one fixture CRC.
        assert observer.snapshot[:16] == observer.saved[96:112]
        if expected[1:3] == 'CC':
            overlap.append(observer.snapshot)
        elif overlap:
            assert observer.snapshot != overlap[0]
    assert len(overlap) == 12 and len(set(overlap)) == 1
    print('PASS pre-return snapshots identical at', len(overlap), 'case/site pairs')
    sgi.check(image, syms, False)
    sgi.check(image, syms, False, boundary=True)
    body = handoff.payload(boot)[1]
    for usp in (0x700fe000, 0x706ab000):
        for pending in (False, True):
            trace = handoff.trial(image, body, False, usp, pending, linked=syms)
            print('PASS init register handoff', hex(usp), trace)
    stopper.run_orders(image, syms, probe_type=FrameRace)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('boot', type=Path)
    args = parser.parse_args()
    if not __debug__:
        parser.error('assertions required')
    test(args.boot.read_bytes())
