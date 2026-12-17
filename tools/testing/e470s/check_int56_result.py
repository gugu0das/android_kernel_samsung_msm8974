#!/usr/bin/env python3
"""Decode the linked INT56 result cell before post-vector publication.

The two runs share an H2 worker sample. Only the ARM-written return cell
may differ. The interleaving, SCM fallthrough / post-MMU entry, SFPB and
LogKit envelope are modeled. No physical power transition is inferred.
"""
import argparse
from hashlib import sha256
from pathlib import Path

import unicorn as uc
from unicorn.arm_const import UC_ARM_REG_R0

from check_handoff_lock import layout
from check_int56_phase import Late, READER56, RECOVERY, RING, parse
from check_pc_balance import exercise
from check_rpm_route import pinned
from check_s7_return import after_bl

RESULT, POST = 24, 25


class ReturnFrame(Late):
    def install(self, u, s, rd, wr):
        super().install(u, s, rd, wr)
        self.returns = []
        self.frames = []

        def returned(vm, pc, size, data):
            if hasattr(self, 'observed') and self.saved is None:
                self.returns.append(vm.reg_read(UC_ARM_REG_R0))

        def before_post(vm, pc, size, data):
            if vm.reg_read(UC_ARM_REG_R0) != POST:
                return
            assert len(self.returns) == 1 and not rd(s['slot_writers'])
            assert rd(s['watched_gen']) == rd(s['e470s_cpu2_phase']) & ~255
            self.frames.append(bytes(vm.mem_read(RING + 136, self.width)))

        caller = after_bl(s, rd, 'msm_pm_spm_power_collapse', 'cpu_suspend', 640)
        for pc, callback in [(caller, returned), (s['e470s_slot_stamp'], before_post)]:
            u.hook_add(uc.UC_HOOK_CODE, callback, begin=pc, end=pc)


def check(boot, reader):
    assert sha256(reader.read_bytes()).hexdigest() == READER56
    image, symbols = pinned(boot, '56')
    reg = layout(boot.read_bytes())
    previous = None
    for case, rc, tag in [('abort', 1, 'T2'), ('resume', 0, 'Z2')]:
        probe = ReturnFrame('56', case, 'before-u', reg, 'H')
        assert exercise(image, symbols, 'fixed', 3, 2, observer=probe, handoff=probe) == 4
        assert probe.returns == [rc] and len(probe.frames) == 1
        frame, = probe.frames
        assert probe.observed[8*RESULT:8*POST] == b'.' * 8
        assert frame[8*RESULT:8*POST] == probe.saved[8*RESULT:8*POST]
        assert frame[:8*RESULT] == probe.observed[:8*RESULT]
        assert frame[8*POST:] == probe.observed[8*POST:]
        if previous is not None:
            assert (probe.head, probe.observed) == previous
        previous = probe.head, probe.observed

        row = parse(reader, probe.head + frame + b'\n' + RECOVERY, '56')
        slots = row['slots']
        assert row['post_signal_cpu2'] == slots['phase-after-signal'] == 'H2'
        assert slots['s7-first'] == 'F2' and slots['suspend-result'] == tag
        for key in ('post-vector', 'gating-result', 'spm-return', 'sleep-return',
                    'cleanup', 'iar-source', 'rx-observed', 'resumed', 'stop-return'):
            assert slots[key] is None, key
        assert row['pid1_evidence'] == dict(picked=None, restored=None,
                                            switch_record=False, wait_out=False,
                                            stop_return=None, exec_rc=None, user_tid=False)
        assert not row['continuation'] and not row['user']
        print('PASS', case, 'H2 cpu_suspend', rc, tag, 'no later evidence')
    print('PASS same H2 frame except for slot 24 and its CRC')


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('int56', type=Path)
    cli.add_argument('reader56', type=Path)
    args = cli.parse_args()
    if not __debug__:
        cli.error('assertions required')
    check(args.int56, args.reader56)
