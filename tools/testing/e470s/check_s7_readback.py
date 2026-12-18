"""INT54/55 S:7 samples on linked ARMv7 from pinned TWRP Boot images.

Only Unicorn RAM. Interleave the observer and idle CPU explicitly. SFPB
responses, IRQ timing, clock, cluster input and firmware are models.
"""
import argparse
from pathlib import Path
import struct
import zlib

import unicorn as uc
from unicorn.arm_const import (UC_ARM_REG_CP_REG, UC_ARM_REG_CPSR, UC_ARM_REG_LR,
                               UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1,
                               UC_ARM_REG_SP, UC_CPU_ARM_CORTEX_A15)
from check_handoff_lock import BUS, TID, Window, layout
from check_idle_abort import BASE, D, END, IDLE, SENDER, offset
from check_pc_balance import exercise
from check_rpm_route import pinned
from check_sgi_window import CRC

CELL = D + 0x30000 + 8 + 128 + 27 * 8
EMPTY = b'.' * 8


def mapping(s, wr, reg):
    assert reg % 7 == 0 and reg // 7 == 128
    for name, value in [('lock_count', 8), ('lock_offset', 0),
                        ('lock_size', reg // 7), ('hw_mutex_reg_base', BUS)]:
        wr(s[name], value)


class Sample(Window):
    def __init__(self, version, case, site, reg):
        phase = 'u' if site == '_raw_spin_unlock' else 't'
        super().__init__(version, case, site, phase, reg)
        self.version = version

    def install(self, u, s, rd, wr):
        super().install(u, s, rd, wr)
        mapping(s, wr, self.reg)

    def reach(self, u, s, start):
        # Adjacent unused bytes in the INT54 model. INT55 adds one slot.
        u.mem_write(CELL, EMPTY)
        if self.site != 'before-u':
            return super().reach(u, s, start)
        # Actual dispatcher return, before its caller stores the u phase.
        self.site = '_remote_spin_lock_rlock_id'
        addr = super().reach(u, s, start)
        self.site = 'before-u'
        caller = u.reg_read(UC_ARM_REG_LR)
        u.ctl_flush_tb()
        u.emu_start(addr, caller, count=2000)
        assert u.reg_read(UC_ARM_REG_PC) == caller
        assert self.calls[-1] == ['write', TID]
        return caller

    def after_sample(self, u, s):
        # Run the worker's report before CPU2 continues, without forcing
        # the readback or generation. Signal timing is an input here.
        want = EMPTY
        if self.version == '55':
            ctx = u.context_save()
            u.reg_write(UC_ARM_REG_CP_REG, (15, 0, 0, 13, 0, 0, 4, offset(0)))
            u.reg_write(UC_ARM_REG_SP, SENDER + 8128)
            u.reg_write(UC_ARM_REG_LR, END)
            u.emu_start(s['e470s_s7_report'], END, count=5000)
            assert u.reg_read(UC_ARM_REG_PC) == END
            u.context_restore(ctx)
            if self.site != '_remote_spin_lock_rlock_id':
                pair = b'B2' if self.contended else b'F2'
                want = pair + b'%06x' % (zlib.crc32(bytes([27]) + pair, CRC) & 0xffffff)
        self.extra = bytes(u.mem_read(CELL, 8))
        assert self.extra == want, (self.site, self.extra, want)
        super().after_sample(u, s)


def samples(version, image, s, reg):
    results = {}
    for site in ('_remote_spin_lock_rlock_id', 'remote-busy', 'before-u', '_raw_spin_unlock'):
        for case in ('abort', 'resume'):
            probe = Sample(version, case, site, reg)
            assert exercise(image, s, 'fixed', 3, 2, observer=probe, handoff=probe) == 4
            want = [['write', TID] for _ in range(3)]
            if probe.contended:
                want[int(case == 'resume')][:0] = ['write', 129] * 3
            assert probe.calls == want and probe.owner == 0
            assert bytes(probe.u.mem_read(CELL, 8)) == probe.extra
            assert probe.saved is not None
            results[site, case] = probe.snapshot + probe.extra
        assert results[site, 'abort'] == results[site, 'resume']
    t2 = [raw for (site, case), raw in results.items() if site != '_raw_spin_unlock']
    assert len(set(raw[:-8] for raw in t2)) == 1
    assert len(set(t2)) == (1 if version == '54' else 3)
    assert len(set(results.values())) == (2 if version == '54' else 4)
    print('PASS INT' + version, '8 idle windows x 4 transitions,',
          len(set(results.values())), 'distinct observations')


def transactions(version, image, s, reg):
    u = uc.Uc(uc.UC_ARCH_ARM, uc.UC_MODE_ARM)
    u.ctl_set_cpu_model(UC_CPU_ARM_CORTEX_A15)
    u.mem_map(0xc0000000, 0x2000000)
    u.mem_write(BASE, image)
    u.mem_map(D, 0x20000)
    trace, pending = [], []

    def wr(addr, val):
        u.mem_write(addr, struct.pack('<I', val))

    def write(u, addr, size, value, data):
        assert (addr, size, value) == (slot, 4, tid)
        trace.append('write')

    def read(u, addr, size, data):
        assert (addr, size) == (slot, 4)
        value = pending.pop(0)
        trace.append(value)
        return value

    def step(u, pc, size, data):
        if pc == s['uncached_logk']:
            u.reg_write(UC_ARM_REG_R0, 0)  # RTB disabled in model
            u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))
        elif bytes(u.mem_read(pc, 4)) == struct.pack('<I', 0xf57ff05b):
            trace.append('dmb ish')

    u.mmio_map(BUS, 4096, read, None, write, None)
    u.hook_add(uc.UC_HOOK_CODE, step)
    u.reg_write(UC_ARM_REG_CPSR, 0xd3)
    mapping(s, wr, reg)
    sample = s.get('e470s_s7_first')
    assert bool(sample) == (version in ('55', '56', '57', '58', '59', '60', '61'))
    match = s.get('e470s_s7_match')
    assert bool(match) == (version in ('57', '58', '59', '60', '61'))
    phase = 0x17400 | ord('t')
    cases = [([TID], TID, reg, phase, True)]
    for token in (0, 1, 22, 128, 129, 131, 255, 0x182):
        cases.append(([token, 128, 131, TID], TID, reg, phase, True))
    for tid, slot, state in [(129, reg, phase), (TID, reg - 128, phase),
                             (TID, reg, phase + 1), (TID, reg, ord('t'))]:
        cases.append(([1, tid], tid, slot, state, False))
    for seq, tid, slot, state, record in cases:
        if sample:
            wr(sample, 0)
        if match:
            wr(match, 0x17300)  # previous attempt must survive unrelated calls
        wr(s['e470s_cpu2_phase'], state)
        trace.clear()
        pending[:] = seq
        for r, value in [(UC_ARM_REG_R0, BUS + slot), (UC_ARM_REG_R1, tid),
                         (UC_ARM_REG_SP, IDLE + 8128), (UC_ARM_REG_LR, END)]:
            u.reg_write(r, value)
        u.emu_start(s['__raw_remote_sfpb_spin_lock_rlock_id'], END, count=2000)
        assert u.reg_read(UC_ARM_REG_PC) == END and not pending
        assert trace == [a for v in seq for a in ('write', 'dmb ish', v)], trace
        if sample:
            want = ((state & ~255) | min(seq[0], 255)) if record else 0
            assert struct.unpack('<I', u.mem_read(sample, 4))[0] == want
        if match:
            want = (state & ~255) if record else 0x17300
            assert struct.unpack('<I', u.mem_read(match, 4))[0] == want
    print('PASS INT' + version, len(cases), 'SFPB transaction/guard cases')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('int54', type=Path)
    parser.add_argument('int55', type=Path)
    args = parser.parse_args()
    if not __debug__:
        parser.error('assertions required')
    for ver, path in [('54', args.int54), ('55', args.int55)]:
        img, syms = pinned(path, ver)
        register = layout(path.read_bytes())
        transactions(ver, img, syms, register)
        samples(ver, img, syms, register)
