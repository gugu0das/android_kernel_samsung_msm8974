#!/usr/bin/env python3
"""Replay actual ARM32 CCI read/write, queue recovery and interrupt dispatch.

One tuple per modeled wait, one hardware status word per synthetic IRQ.
The script models register contents, OS waits and locks, not physical timing.
"""
import argparse
from pathlib import Path

from unicorn.arm_const import UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_LR
from check_cci_users import Users, BASE, CTRL, RESUME, CLIENT, INFO, MAP, RESET_ACK, MASTER_RESET
from check_driver_image import Tree, cells

RESULT = BASE+0x56000
HALT = (0x2000000, 0x4000000)
ERR = (0x2, 0x2000)
RD = (0x1, 0x1000)
Q0 = (0x10, 0x10000)
Q1 = (0x100, 0x100000)


class Bus(Users):
    def start_bus(self, dt, master):
        self.transfer = False
        self.master = master
        self.words = {i: 0 for i in range(4)}
        self.starts = []
        self.halts = []
        self.fifo_reads = 0
        self.start(dt)
        assert self.op(master) == 0
        self.session(1)
        self.resets.clear()
        self.signals.clear()
        self.put(CLIENT+16, 1)  # byte address

    def read(self, ptr, *_):
        reg = ptr-MAP
        if reg in (0x304, 0x404, 0x504, 0x604):
            return self.words[(reg-0x304)//256]
        if reg == 0x11c + self.master*256:
            return 1
        if reg == 0x118 + self.master*256:
            self.fifo_reads += 1
            return 0x5a00
        return super().read(ptr)

    def write(self, val, ptr, *_):
        reg = ptr-MAP
        if reg in (0x310, 0x410, 0x510, 0x610):
            self.words[(reg-0x310)//256] += 1
        if reg == 0x8:
            self.starts.append(val)
            self.words[val.bit_length()-1] = 0
        if reg == 0x34:
            self.halts.append(val)
        if reg == 4 and val in MASTER_RESET:
            bus = MASTER_RESET.index(val)
            self.words[bus*2] = self.words[bus*2+1] = 0
        return super().write(val, ptr)

    def deliver(self):
        self.cause = self.events_now.pop(0)
        self.u.reg_write(UC_ARM_REG_R0, 100)
        self.u.reg_write(UC_ARM_REG_R1, CTRL)
        self.u.reg_write(UC_ARM_REG_LR, RESUME)
        self.u.reg_write(UC_ARM_REG_PC, self.sym['msm_cci_irq'])

    def wait(self, ptr, ticks, *_):
        assert not self.irq_held
        if not self.transfer:
            return super().wait(ptr, ticks)
        assert ticks and self.locks == [CTRL+508+76*self.master]
        self.waited.append(ptr)
        if self.word(ptr):
            self.preexisting += 1
            return self.consume(ptr)
        self.events_now = list(self.script.pop(0)) if self.script else []
        if not self.events_now:
            return 0
        self.saved = self.u.context_save()
        self.deliver()

    def resume(self, uc, pc, length, data):
        if not self.transfer:
            return super().resume(uc, pc, length, data)
        assert uc.reg_read(UC_ARM_REG_R0) == 1
        if self.events_now:
            self.deliver()
            return
        uc.context_restore(self.saved)
        timed_out = self.boundary and len(self.waited) == 1
        uc.reg_write(UC_ARM_REG_R0, 0 if timed_out else self.consume(self.waited[-1]))
        uc.reg_write(UC_ARM_REG_PC, uc.reg_read(UC_ARM_REG_LR))

    def issue(self, read, *script):
        self.transfer = True
        self.script = list(script)
        self.preexisting = 0
        self.waited = []
        self.put(INFO, self.sd, 0, 0, self.master)
        self.put(RESULT, 0xff)
        if read:
            rc = self.call('msm_camera_cci_i2c_read', CLIENT, 0x12, RESULT, 1)
        else:
            rc = self.call('msm_camera_cci_i2c_write', CLIENT, 0x12, 0x3a, 1)
        self.transfer = False
        self.session(1)
        return rc

    def check_transfer(self, dt, bus, read, old):
        ack = (RD if read else Q0)[bus]
        report = (Q1 if read else Q0)[bus]
        slot = 2*bus + int(read)
        halt = HALT[bus]
        reset = MASTER_RESET[bus]

        self.start_bus(dt, bus)
        self.words[slot] = 1  # validate_queue must drain before data
        assert self.issue(read, (report,), (ack,)) == 0
        assert self.starts == [1 << slot]*2 and len(self.waited) == 2
        assert not self.halts and not self.resets
        assert self.fifo_reads == int(read)
        if read:
            assert self.word(RESULT) & 255 == 0x5a

        # Delayed transfer and halt in one sample, reset not yet delivered.
        assert self.issue(read, (), (halt | ack,), ()) == -110
        assert self.halts == [1 << bus] and self.resets == [reset]
        assert len(self.waited) == (2 if old else 3)
        if not old:
            assert self.issue(read, (ack,)) == -11 and not self.waited
            assert len(self.starts) == 3 and self.op(1-bus) == -11
            self.session(1)
        self.irq(RESET_ACK)
        rc = self.issue(read, (), (halt, RESET_ACK))
        assert (rc, self.preexisting) == ((0, 1) if old else (-110, 0))
        assert self.fifo_reads == int(read)*(2 if old else 1)
        if not old:
            assert self.issue(read, (ack,)) == 0 and not self.preexisting

        self.start_bus(dt, bus)
        assert self.issue(read, (), (halt,), ()) == -110
        assert self.resets == [reset]*(2 if old else 1)
        assert self.close() == 0
        self.session(0)
        if not old:
            assert self.op(bus) == 0
            assert self.issue(read, (ack,)) == 0

        self.start_bus(dt, bus)
        rc = self.issue(read, (ERR[bus] | ack, halt, RESET_ACK))
        assert rc == (0 if old and read else -22)
        assert self.fifo_reads == int(old and read)
        assert len(self.signals) == (2 if old else 1)
        if old:
            assert self.issue(read, ()) == rc and self.preexisting == 1
            return
        assert self.issue(read, (ack,)) == 0 and not self.preexisting

        # A missing HALT_ACK triggers exactly one reset. A late halt and
        # the other bus's events must not start another one.
        self.start_bus(dt, bus)
        assert self.issue(read, (), (), (halt | HALT[1-bus], RESET_ACK)) == -110
        assert self.resets == [reset] and len(self.signals) == 1
        assert self.issue(read, (ack, ack)) == 0 and len(self.signals) == 2
        self.irq(ack | RESET_ACK)
        assert len(self.signals) == 2
        wrong = (Q1 if read else RD)[bus] | RD[1-bus] | Q0[1-bus]
        assert self.issue(read, (wrong,), (halt, RESET_ACK)) == -110
        assert len(self.signals) == 3 and not self.preexisting

        # The validation path expects a queue report, never RD_DONE.
        self.start_bus(dt, bus)
        self.words[slot] = 1
        assert self.issue(read, (RD[bus],), (halt | RESET_ACK, RESET_ACK)) == -110
        assert self.starts == [1 << slot] and self.resets == [reset]
        assert not self.fifo_reads and len(self.signals) == 1
        assert self.issue(read, (ack,)) == 0 and not self.preexisting
        assert self.close() == 0
        self.session(0)

        # Timeout has been decided when the result arrives. A read would
        # otherwise leave the unread FIFO for the next transaction.
        self.start_bus(dt, bus)
        self.boundary = True
        assert self.issue(read, (ack,), (halt, RESET_ACK)) == -110
        assert self.resets == [reset] and self.halts == [1 << bus]
        assert not self.fifo_reads and not self.preexisting
        self.boundary = False
        assert self.issue(read, (ack,)) == 0 and not self.preexisting
        assert self.close() == 0
        self.session(0)

        # Recovery itself may have finished on the same boundary.
        self.start_bus(dt, bus)
        self.boundary = True
        assert self.issue(read, (ERR[bus] | ack, halt, RESET_ACK)) == -110
        assert len(self.waited) == 1 and self.resets == [reset]
        assert self.halts == [1 << bus] and not self.fifo_reads
        self.boundary = False
        assert self.issue(read, (ack,)) == 0 and not self.preexisting
        assert self.close() == 0
        self.session(0)

    def shared_reset(self, dt, first):
        second = 1-first
        self.start_bus(dt, first)
        assert self.issue(False, (), (HALT[first],), ()) == -110
        self.master = second
        # Independent traffic on the second bus still runs.
        assert self.issue(False, (Q0[second],)) == 0
        assert self.issue(False, (), (HALT[second],), ()) == -110
        assert self.resets == [MASTER_RESET[first]] and len(self.signals) == 1
        self.irq(RESET_ACK)
        assert self.resets == [MASTER_RESET[first], MASTER_RESET[second]]
        assert len(self.signals) == 2
        assert self.op(first) == -11 and self.issue(False) == -11
        self.master = first
        assert self.issue(True, (RD[first],)) == 0 and not self.preexisting
        self.irq(RESET_ACK)
        self.master = second
        assert self.issue(False, (Q0[second],)) == 0 and not self.preexisting
        assert self.close() == 0
        self.session(0)

        # An earlier timed-out INIT owns the untagged reset ACK.
        self.start_bus(dt, first)
        assert self.op(second, 0) == -110
        assert self.issue(False, (), (HALT[first],), ()) == -110
        assert self.resets == [MASTER_RESET[second]] and not self.signals
        self.irq(RESET_ACK)
        assert self.resets == [MASTER_RESET[second], MASTER_RESET[first]]
        assert self.signals == [CTRL+792] and self.issue(False) == -11
        self.irq(RESET_ACK)
        assert self.issue(False, (Q0[first],)) == 0 and not self.preexisting
        assert self.op(second) == 0
        self.session(2)
        assert self.close() == self.close() == 0
        self.session(0)


def main():
    if not __debug__:
        raise RuntimeError('assertions required')
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('build', type=Path)
    parser.add_argument('--baseline', action='store_true', help='require FIX25 behavior')
    args = parser.parse_args()
    m = Bus(args.build)
    chips = (0x7e015201, 0xb8015201)
    for rev in (0, 3):
        dt = Tree((args.build / ('arch/arm/boot/dts/qcom/msm8974-sec-jactive-r%02d.dtb'
                                 % rev)).read_bytes())
        ids = cells(dt.nodes['/']['qcom,msm-id'])
        assert set(zip(*[iter(ids)]*3)) == {(c, rev, 0) for c in chips}
        for bus in (0, 1):
            for read in (False, True):
                m.check_transfer(dt, bus, read, args.baseline)
            if not args.baseline:
                m.shared_reset(dt, bus)
            verdict = ('FIX25 stale success, double reset, mixed IRQ reproduced'
                       if args.baseline else
                       'FIX26 ACK isolation, recovery, error, retry, close, shared reset passed')
            print(f'r{rev:02d} selectors 7e015201/b8015201 master {bus} read/write | {verdict}')


if __name__ == '__main__':
    main()
