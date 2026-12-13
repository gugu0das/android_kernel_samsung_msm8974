#!/usr/bin/env python3
"""Linked RPM message/send/completion replay. Only emulated SMD, RAM and locks."""
import argparse
import struct
from ctypes import c_int32
from pathlib import Path

from unicorn import UC_HOOK_CODE
from unicorn.arm_const import UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_LR, UC_ARM_REG_SP
from check_clock_handoff import Clocks, BASE, END

BUS, KEY = 0x316b6c63, 0x007a484b


class Wire(Clocks):
    def stubs(self):
        for nm in ('_raw_spin_lock_irqsave', '_raw_spin_unlock_irqrestore', '_raw_spin_lock',
                   '_raw_spin_unlock', 'printk', '__init_waitqueue_head', 'atomic_notifier_call_chain'):
            self.hook(nm, lambda *_: 0)
        self.hook('rt_mutex_lock', self.lock)
        self.hook('rt_mutex_unlock', self.unlock)
        for nm in ('kmem_cache_alloc_trace', '__kmalloc'):
            self.hook(nm, self.alloc)
        self.hook('kfree', self.free)
        self.hook('smd_write_avail', lambda *_: 512)
        self.hook('complete', self.complete)
        self.hook('msm_rpm_smd_buffer_request', lambda *_: 0)
        self.hook('e470s_diag_step', lambda tag, n, *_:
                  self.events.append((self.string(tag), c_int32(n).value)) or 0)
        for name, f in [('smd_write', self.write), ('wait_for_completion', self.wait)]:
            addr = self.sym[name]
            self.u.hook_add(UC_HOOK_CODE, f, begin=addr, end=addr)

    def lock(self, p, *_):
        assert p not in self.locks
        self.locks.add(p)
        return 0

    def unlock(self, p, *_):
        self.locks.remove(p)
        return 0

    def alloc(self, *_):
        self.n += 1
        if self.n == self.failure:
            return 0
        p = BASE+4096*self.n
        self.u.mem_write(p, bytes(4096))
        self.pool.add(p)
        return p

    def free(self, p, *_):
        if p:
            self.pool.remove(p)
        return 0

    def complete(self, p, *_):
        assert p-20 in self.pool and not self.token
        self.token = p
        return 0

    def write(self, u, *_):
        p, n = (u.reg_read(UC_ARM_REG_R0+i) for i in (1, 2))
        assert n == 40
        msg = struct.unpack('<10I', u.mem_read(p, n))
        assert msg[4:] == (self.typ, self.idx, 12, self.key, 4, 40000)
        assert msg[2] == 150 and not self.sent
        self.sent.append(msg[2])
        u.reg_write(UC_ARM_REG_R0, 0 if self.mode == 'short' else n)
        u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))
        if self.mode == 'early':
            u.emu_stop()

    def wait(self, u, *_):
        if self.token:
            assert u.reg_read(UC_ARM_REG_R0) == self.token
            self.token = 0
            u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))
        else:
            u.emu_stop()

    def reply(self, mid, errno=0):
        ctx = self.u.context_save()
        self.u.reg_write(UC_ARM_REG_SP, END-0x10000)
        self.u.reg_write(UC_ARM_REG_R0, mid)
        self.u.reg_write(UC_ARM_REG_R0+1, errno & 0xffffffff)
        self.u.reg_write(UC_ARM_REG_LR, END)
        self.u.emu_start(self.sym['msm_rpm_process_ack'], END, count=100000)
        assert self.u.reg_read(UC_ARM_REG_PC) == END
        self.u.context_restore(ctx)

    def attempt(self, mode='normal', board=True, typ=BUS, idx=3, key=KEY):
        self.reset()
        self.mode = mode
        self.locks, self.pool = set(), set()
        self.token = self.n = 0
        self.failure = 5 if mode == 'no-entry' else 0
        self.sent, self.events = [], []
        self.typ, self.idx, self.key = typ, idx, key
        self.put(self.sym['msm_rpm_data']+8, BASE+256)
        self.put(self.sym['probe_status'], 0)
        self.put(self.sym['msm_rpm_msg_id'], 149)
        old = 'e470s_ahb_board' not in self.sym
        scoped = not old and board and (typ, idx, key) == (BUS, 3, KEY)
        # INT20-C4 adds validation for CNOC (bus 2), without MMSS markers.
        cnoc = ('e470s_cnoc_rpm' in self.sym and board and
                (typ, idx, key) == (BUS, 2, KEY))
        blocked = mode == 'no-entry' and (scoped or cnoc)
        if not old:
            self.u.mem_write(self.sym['e470s_ahb_board'], bytes((board,)))
        self.put(BASE, key, 4, BASE+16, 0, 0 if mode == 'sleep' else 40000)
        self.put(END-0x4000, 1)
        u = self.u
        u.reg_write(UC_ARM_REG_SP, END-0x4000)
        u.reg_write(UC_ARM_REG_LR, END)
        for i, x in enumerate((int(mode == 'sleep'), typ, idx, BASE)):
            u.reg_write(UC_ARM_REG_R0+i, x)
        u.emu_start(self.sym['msm_rpm_send_message'], END, count=200000)
        if mode not in ('no-entry', 'short', 'sleep'):
            pc = u.reg_read(UC_ARM_REG_PC)
            if mode == 'early':
                assert pc != END
            else:
                assert pc == self.sym['wait_for_completion'], hex(pc)
            self.reply(151)
            assert not self.token and ('M2_MATCH', 151) not in self.events
            self.reply(150, -5 if mode == 'nack' else 0)
            assert self.token
            u.emu_start(pc, END, count=200000)
        assert u.reg_read(UC_ARM_REG_PC) == END
        ret = c_int32(u.reg_read(UC_ARM_REG_R0)).value
        prev = list(self.events)
        self.reply(150)
        assert not self.token and prev == self.events
        assert not self.locks and not self.pool
        head = self.sym['msm_rpm_wait_list']
        assert self.word(head) == self.word(head+4) == head
        if mode == 'no-entry':
            assert self.n == 5
        if mode == 'sleep' or blocked:
            assert not self.sent
        else:
            assert self.sent == [150]
        expected = -5 if mode == 'nack' else 0
        if mode == 'short' or blocked:
            expected = -12
        assert ret == expected, (ret, self.events)
        if scoped:
            assert ('M2_WAIT_RET', ret) in self.events
            if mode == 'sleep':
                assert ('M2_SEND_RET', 1) in self.events
            if mode in ('short', 'sleep', 'no-entry'):
                assert ('M2_MATCH', 150) not in self.events
            else:
                assert ('M2_QUEUE', 150) in self.events
                assert self.events.count(('M2_MATCH', 150)) == 1
                assert ('M2_WOKE', 150) in self.events
        elif cnoc and blocked:
            assert self.events == [('X3_QUEUE_ERR', -12)]
        else:
            assert not self.events
        print('PASS', mode, 'scoped', scoped, 'sent', self.sent, 'rc', ret, self.events)


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('build', type=Path)
    w = Wire(p.parse_args().build)
    for case in ('no-entry', 'normal', 'early', 'nack', 'short', 'sleep'):
        w.attempt(case)
    for other in ({'idx': 2}, {'idx': 2, 'board': False}, {'idx': 2, 'key': 1},
                  {'idx': 2, 'typ': BUS+1}, {'idx': 1}, {'key': 1}, {'typ': BUS+1}, {'board': False}):
        w.attempt('no-entry', **other)
