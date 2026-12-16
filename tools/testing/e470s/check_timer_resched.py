#!/usr/bin/env python3
"""ARMv7 CPU2 timer and reschedule IPI order on the pinned PM-veto fix.

CPU0 and CPU2 take turns. The distributor, delivery order, isolated stacks,
runqueue lock ownership and timer device are fixtures. The GIC loop, IPI
dispatch, scheduler_ipi fast return and pending-bit operations are ARM code.
"""
import argparse
from itertools import permutations
from pathlib import Path

import unicorn as uc
from unicorn.arm_const import UC_ARM_REG_CPSR, UC_ARM_REG_R0

from check_idle_abort import D, IDLE, TASK, offset
from check_pc_balance import exercise
from check_veto_timer import Deadlines, IFACE, checked_symbols

TIMER, RESCHED = 1, 2
NEED_RESCHED = 1 << 1


def mask(kinds):
    return sum(1 << k for k in set(kinds))


class Mixed(Deadlines):
    def __init__(self, case, send, receive):
        super().__init__(case)
        self.pause_for_send = True
        self.send, self.receive = send, receive
        self.scheduled = []

    def install(self, u, s, rd, wr, other):
        super().install(u, s, rd, wr, other)
        assert rd(TASK + 4) == IDLE and rd(IDLE + 20) == 2
        assert rd(s['e470s_reschedule_ipi']) == RESCHED
        # Independent CPU3 call-single bit. No delivery to this CPU.
        self.peer = s['pending_ipi'] + offset(3)
        wr(self.peer, 1 << 4)
        addr = s['scheduler_ipi']
        u.hook_add(uc.UC_HOOK_CODE, self.trace, 'scheduler_ipi', begin=addr, end=addr)
        u.hook_add(uc.UC_HOOK_MEM_READ, self.ack, begin=IFACE + 12, end=IFACE + 12)

    def check_restored(self):
        super().check_restored()
        assert self.rd(self.peer) == 1 << 4
        assert self.rd(IDLE) == 0

    def bank(self, u, kind, addr, size, value, unused):
        if addr == D + 0xf00:
            ipi = value & 15
            assert size == 4 and value == (4 << 16) | ipi
            self.sent.append(ipi)
            assert self.sent == list(self.send[:len(self.sent)])
            assert self.rd(self.pending) == mask(self.sent)
            if ipi == RESCHED:
                assert self.rd(IDLE) == NEED_RESCHED
                return
        elif addr == IFACE + 16:
            assert size == 4 and value == self.active
            self.rx.append(('EOI', value))
            return
        super().bank(u, kind, addr, size, value, unused)

    def trace(self, u, addr, size, key):
        if key in ('handle_IPI', 'scheduler_ipi', 'tick_receive_broadcast', 'callback'):
            assert self.rd(self.pending) == self.at_entry
            if key == 'handle_IPI':
                assert u.reg_read(UC_ARM_REG_R0) == self.active
            elif key == 'scheduler_ipi':
                assert self.active == RESCHED and self.rd(IDLE) == NEED_RESCHED
                assert u.reg_read(UC_ARM_REG_CPSR) & 128
                self.rx.append(key)
                return  # Run the real empty wake-list, no-kick fast path.
            else:
                assert self.active == TIMER
        super().trace(u, addr, size, key)

    def request(self):
        # CPU2's interrupted idle thread is the destination. The source
        # issues a normal remote resched_task with the target rq lock held.
        lock = self.s['runqueues'] + offset(2)
        assert self.rd(lock) == 0 and self.rd(IDLE) == 0
        self.wr(lock, 1)
        self.call(self.s['resched_task'], 0, TASK)
        self.wr(lock, 0)
        assert self.rd(IDLE) == NEED_RESCHED

    def interleave(self):
        self.sent = []
        if self.send[0] == RESCHED:
            self.request()
        if self.case == 'pending':
            self.broadcast()
            assert self.masks() == (self.other | 4, 4, 0)
            if self.send[-1] == RESCHED:
                self.request()
        assert self.rd(self.pending) == mask(self.sent)

    def ack(self, u, kind, addr, size, value, unused):
        # Supply one modeled IAR value per actual read by gic_handle_irq.
        # The next read is after handle_IPI has returned and cleared its bit.
        assert size == 4 and self.queue
        self.active = self.queue.pop(0)
        self.at_entry = self.rd(self.pending)
        self.observed.append((self.active, self.at_entry))
        assert self.rd(self.peer) == 1 << 4
        self.wr(addr, self.active)

    def dispatch(self):
        self.call(self.s['gic_handle_irq'], 2, D + 0xb000, stack=IDLE)

    def groups(self):
        return [(k,) for k in self.receive] if len(self.hits) % 2 else [self.receive]

    def deliver(self, local):
        assert not local and self.masks() == (self.other, 0, 0)
        if self.case == 'equal' and self.send[-1] == RESCHED:
            self.request()
        assert tuple(self.sent) == self.send
        assert self.rd(self.pending) == mask(self.send)
        # Alternate one IRQ loop with two separate dispatches. In both,
        # return 1023 only when that invocation has no further SGIs.
        remaining = mask(self.send)
        want = []
        for group in self.groups():
            self.queue = [*group, 1023]
            self.observed = []
            reads = []
            for k in group:
                reads.append((k, remaining))
                remaining &= ~(1 << k)
                want += [('EOI', k), 'handle_IPI']
                if k == TIMER:
                    want += ['irq_enter', 'tick_receive_broadcast', 'callback', 'irq_exit']
                else:
                    want += ['scheduler_ipi']
            reads.append((1023, remaining))
            self.dispatch()
            assert self.observed == reads, (self.observed, reads)
            assert not self.queue and self.rx == want, (self.rx, want)
            assert self.rd(self.pending) == remaining
            assert self.rd(IDLE) == (NEED_RESCHED if RESCHED in self.send else 0)
        assert not remaining
        self.scheduled.append(self.rx.count('scheduler_ipi'))
        self.after_delivery()

    def after_delivery(self):
        # Model the scheduler consuming NEED_RESCHED only after verifying
        # both handlers. Do not clear pending_ipi or infer a task switch.
        if RESCHED in self.send:
            self.wr(IDLE, 0)


def run(raw, symbols):
    s = checked_symbols(raw, symbols)
    mixed = list(permutations((TIMER, RESCHED)))
    trials = [(case, send, receive) for case in ('pending', 'equal')
              for send in mixed for receive in mixed]
    trials += [('pending', (TIMER,), (TIMER,)), ('none', (RESCHED,), (RESCHED,))]
    for case, send, receive in trials:
        hits, scheduled = [], []
        for mode in (2, 3):
            for peer in (0, 2):
                m = Mixed(case, send, receive)
                rows = exercise(raw, s, 'fixed', mode, peer, veto_probe=True,
                                count_fixed=True, reject_entry=True, deadlines=m)
                assert len(rows) == 6
                hits.extend(m.hits)
                scheduled.extend(m.scheduled)
        assert hits == [int(TIMER in send)] * 24
        assert scheduled == [int(RESCHED in send)] * 24
        print('PASS', case, 'send', send, 'receive', receive,
              'timer', sum(hits), 'scheduler_ipi', sum(scheduled), 'retries', 12)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('image', type=Path)
    parser.add_argument('system_map', type=Path)
    args = parser.parse_args()
    if not __debug__:
        parser.error('assertions required')
    run(args.image.read_bytes(), args.system_map.read_bytes())
