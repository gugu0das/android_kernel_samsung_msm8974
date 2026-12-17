#!/usr/bin/env python3
"""INT57 S1 ACK vs P9 visibility on the linked ARM image.

Route supplies synthetic SMD, IRQ delivery, RT mutex, allocation and CPU
contexts. Pause just before the wait, then let the real complete() and
the waiter's credit fast path execute. This does not model a sleeping
task or measure how long a competing writer could hold the ring lock.
"""
import argparse
from hashlib import sha256
from pathlib import Path
import re

import unicorn as uc
from unicorn.arm_const import UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0

from check_int55_reader import BOOT, RECOVERY
from check_int56_phase import MARK, RING, parse
from check_int57_s7 import READER57
from check_rpm_route import NODE, Route, pinned

ACK = NODE + 20
PRE = ['QUEUE', 'LOOKUP', 'LOCK_IN', 'LOCKED']
RX = ['DATA', 'TASK', 'RX', 'MATCH']


class RecordingRoute(Route):
    def __init__(self, image, symbols):
        super().__init__(image, symbols, 15, 4)
        assert self.target == 4
        self.u.mem_map(RING, 4096)
        self.wr(symbols['ring'], RING)
        self.wr(symbols['seen'], 1)
        self.wr(symbols['session_start'], len(BOOT))
        self.wr(RING, 0x4d474f4c)
        self.completions = []
        self.waits = []
        for name in ('uncached_logk', '__might_sleep'):
            self.u.hook_add(uc.UC_HOOK_CODE, self.fake, name,
                            begin=symbols[name], end=symbols[name])

    def fake(self, u, addr, size, name):
        arg = u.reg_read(UC_ARM_REG_R0)
        if name in ('uncached_logk', '__might_sleep'):
            # No RTB or sleep-context diagnostics on the synthetic stacks.
            u.reg_write(UC_ARM_REG_R0, 0)
            u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))
        elif name == 'e470s_diag_step':
            tag = bytes(u.mem_read(arg, 48)).split(b'\0')[0].decode()
            if tag.startswith('P9_'):
                self.observed.append((tag[3:], u.reg_read(UC_ARM_REG_R0 + 1)))
                if tag == 'P9_MATCH':
                    assert self.completions == [0] and self.rd(ACK) == 1
            # Use the linked writer, including raw_spin_trylock_irqsave.
        elif name == 'complete':
            assert arg == ACK and self.allocated
            self.completions.append(self.rd(arg))
        elif name == 'wait_for_completion':
            assert arg == ACK and self.allocated and len(self.held) == 1
            self.waits.append(self.rd(arg))
            if not self.rd(arg):
                u.emu_stop()  # interleave before the first ARM instruction
        else:
            super().fake(u, addr, size, name)

    def snapshot(self, reader, tags):
        n = self.rd(RING + 4)
        assert 0 < n < 4096 - 8
        trace = bytes(self.u.mem_read(RING + 8, n))
        expected = [(name.encode(), b'148') for name in tags]
        assert re.findall(rb' P9_(\w+) rc=(\d+)', trace) == expected, trace
        assert self.rd(self.s['rpm_lost']) == 0
        # Surround the ARM-generated P9 lines with a synthetic boot envelope.
        prefix = b''.join(f'\nE470D1 3.10.84-e470s-dsi-boot6 id={len(BOOT):08x} {tag} rc=0\n'.encode()
                          for tag in ('PRE_IRQ', 'BEGIN', MARK['57']))
        row = parse(reader, BOOT + prefix + trace + RECOVERY, '57')
        assert row['frame'] == 'absent' and not row['loss_observed']
        assert row['s7_acquire'] == 'unobserved' and not row['continuation']
        return trace


def check(boot, reader):
    assert sha256(reader.read_bytes()).hexdigest() == READER57
    image, syms = pinned(boot, '57')
    lock = syms['ring_lock']
    for window in ('clear', 'through-match', 'through-woke'):
        busy = window != 'clear'
        vm = RecordingRoute(image, syms)
        vm.send()
        vm.call(0, 'msm_rpm_wait_for_ack', 148, park=True)
        assert vm.waits == [0] and vm.rd(ACK) == 0 and not vm.completions
        before = vm.snapshot(reader, PRE)
        if busy:
            assert vm.call(1, '_raw_spin_trylock', lock, irq=1) == 1
        vm.irq(148)
        assert vm.observed == [(tag, 148) for tag in PRE + RX]
        assert vm.rd(ACK) == 1 and vm.completions == [0]
        visible = PRE if busy else PRE + RX
        current = vm.snapshot(reader, visible)
        assert (current == before) == busy
        if window == 'through-match':
            vm.call(1, '_raw_spin_unlock', lock, irq=1)
        assert vm.call(0, None) == 0 and vm.waits == [0, 1]
        assert vm.rd(ACK) == 0 and not vm.held and not vm.allocated
        assert vm.rd(vm.head) == vm.head and vm.observed[-1] == ('WOKE', 148)
        if window == 'through-woke':
            vm.call(1, '_raw_spin_unlock', lock, irq=1)
            assert vm.snapshot(reader, PRE) == before
        else:
            vm.snapshot(reader, visible + ['WOKE'])
        print('PASS', window, 'done 0->1->0, rc=0, saved RX', not busy,
              'saved WOKE', window != 'through-woke')


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('boot', type=Path)
    cli.add_argument('reader', type=Path)
    args = cli.parse_args()
    if not __debug__:
        cli.error('assertions required')
    check(args.boot, args.reader)
