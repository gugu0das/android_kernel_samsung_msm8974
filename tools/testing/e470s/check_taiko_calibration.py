#!/usr/bin/env python3
"""Check MSM8974's borrowed default MBHC table across failed setup and SSR.

Use BOOT10 and --taiko overlays for 07/08. Allocate a separate emulated
address for each 158-byte request and watch for frees. The real board
initializer, Taiko start, SLIMbus callbacks and codec removal execute on ARM.
Clock provider, IRQ, ADC and ALSA unregister use the 07 test boundaries.
"""
import argparse
from hashlib import sha256
from pathlib import Path

from unicorn import UC_HOOK_MEM_WRITE
from check_r00_mbhc import CAL, DEV, STATE
from check_taiko_mclk import Clock, CHIPS, ERROR

SIZE = 158
DEFAULT = 'a79b2e110038eb872c4d7fee669cbc39d43040377230f1aa9082c9b3ced5ebbb'
HEAP = STATE+0x30000
GUARD = b'\xa5'*8


class Calibration(Clock):
    def __init__(self, *args):
        super().__init__(*args)
        self.ptrs, self.freed, self.writes = [], [], []
        self.slot = self.sym['mbhc_cfg']+4
        if self.cal != CAL:
            self.u.hook_add(UC_HOOK_MEM_WRITE, self.record, begin=self.cal,
                            end=self.cal+SIZE-1)

    def record(self, u, access, addr, size, value, data):
        if not self.selecting:
            assert self.cal <= addr and addr+size <= self.cal+SIZE
            self.writes.append((addr, size))

    def board(self, chip, rev):
        # The base fixture samples just the headset selector. Undo its setup
        # so the first complete msm_audrx_init really sees an empty table.
        ptr = self.word(self.slot)
        data = bytes(self.u.mem_read(self.cal, SIZE))
        super().board(chip, rev)
        self.put(self.slot, ptr)
        if self.cal != CAL:
            self.u.mem_write(self.cal, data)

    def alloc_cal(self, cache, flags, size, *args):
        if self.selecting or size != SIZE:
            return super().alloc_cal(cache, flags, size, *args)
        ptr = HEAP+256*len(self.ptrs)
        self.u.mem_write(ptr-8, GUARD+bytes(SIZE)+GUARD)
        self.ptrs.append(ptr)
        return ptr

    def release_mem(self, ptr, *args):
        if ptr in self.ptrs:
            assert ptr not in self.freed
            self.freed.append(ptr)
            return
        super().release_mem(ptr, *args)

    def table(self):
        addr = self.word(self.slot)
        if self.cal == CAL:
            assert addr == self.ptrs[-1] and addr not in self.freed
            for p in self.ptrs:
                assert self.u.mem_read(p-8, 8) == self.u.mem_read(p+SIZE, 8) == GUARD
        else:
            assert addr == self.cal and not (addr % 8) and self.writes
            assert not self.ptrs
        assert sha256(self.u.mem_read(addr, SIZE)).hexdigest() == DEFAULT
        return addr


def scenario(b, chip, rev, failures, remove_failed=False):
    fixed = b.cal != CAL
    # Fresh module state for this case. Do not reset between attempts.
    b.put(b.slot, 0)
    if fixed:
        b.u.mem_write(b.cal, bytes(SIZE))
    b.ptrs.clear()
    b.freed.clear()
    b.writes.clear()
    initialized = 0
    count = None
    attempts = list(failures)
    if not remove_failed:
        attempts.append(None)
    for i, fail in enumerate(attempts):
        if i == 0:
            rc = b.start(chip, rev, fail)
        else:
            b.fail = fail
            b.afe_count = 0
            rc = b.map_board()
        expected = -5 if fail == 'afe3' else ERROR.get(fail, 0)
        assert rc == expected, (fail, rc, expected)
        b.counts()
        assert b.clock == int(not rc)
        if not rev and fail in ('prepare', 'enable', None):
            initialized += 1
            b.table()
            if count is None:
                count = len(b.writes)
            assert len(b.writes) == count
        else:
            assert not b.word(b.slot) and not b.ptrs and not b.writes
    if remove_failed:
        assert b.call('msm8974_asoc_machine_remove', DEV-16) == 0
        assert not b.clock and b.refs[-1] == 'unregister'
        b.finish()
    else:
        assert b.map_board() == -16 and b.clock == 1  # duplicate init
        original = b.word(b.slot)
        assert not b.reset()
        assert b.word(b.slot) == original
        b.end()
    if initialized:
        b.table()
        assert len(b.writes) == count
    else:
        assert not b.word(b.slot) and not b.writes
    assert len(b.ptrs) == (0 if fixed else initialized)
    assert not b.freed
    return len(b.ptrs)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('build', 'image', 'overlay'):
        parser.add_argument(name, type=Path)
    parser.add_argument('--before', type=Path, help='07 --taiko ARM ELF')
    args = parser.parse_args()
    for old, path in ((True, args.before), (False, args.overlay)):
        if not path:
            continue
        b = Calibration(args.build, args.image, path)
        assert (b.cal == CAL) == old and b.latest
        for chip in CHIPS:
            for rev in (0, 3):
                cases = [((), False), (('defer',), False), (('missing',), False),
                         (('afe3',), False), (('defer',), True)]
                if not rev:
                    for kind in ('prepare', 'enable'):
                        cases.extend([((kind,), False), ((kind,), True),
                                      ((kind,)*8, False)])
                    cases.extend([(('prepare', 'enable', 'prepare'), False),
                                  (('prepare', 'enable')*16, False)])
                results = [scenario(b, chip, rev, seq, stop) for seq, stop in cases]
                print('BASELINE' if old else 'PASS', f'{chip:#x} r{rev:02d}',
                      len(cases), 'cases, peak outstanding default buffers',
                      max(results), flush=True)


if __name__ == '__main__':
    main()
