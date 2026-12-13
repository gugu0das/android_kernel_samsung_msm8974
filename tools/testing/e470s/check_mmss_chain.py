#!/usr/bin/env python3
"""Drive MMSS clk APIs through linked RPM SMD and an emulated peer."""
from pathlib import Path
import sys
import struct
from ctypes import c_int32
from unicorn.arm_const import UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_LR, UC_ARM_REG_SP
from check_mmss_wire import Wire, BASE, END, BUS, KEY


class Chain(Wire):
    def stubs(self):
        super().stubs()
        self.r = self.sym['mmssnoc_ahb_clk']
        self.a = self.sym['mmssnoc_ahb_a_clk']
        for k in ('enable_rpm_scaling', 'of_msm_clock_register', '_dev_info', 'dev_err',
                  'mutex_lock', 'mutex_unlock', 'clock_debug_register', '__dynamic_pr_debug'):
            self.hook(k, lambda *_: 0)
        self.hook('platform_get_resource_byname', lambda *_: BASE+0x81000)
        self.hook('devm_ioremap', lambda *_: BASE+0x82000)
        self.hook('of_machine_is_compatible', lambda s, *_: int(self.string(s) == 'samsung,jactivelteskt'))
        for k in ('clk_set_rate', 'clk_prepare', 'clk_enable', 'clk_unprepare'):
            self.hook(k, lambda ptr, *_: None if ptr in (self.a+28, self.r+28) else 0)

    def write(self, u, *_):
        p, n = (u.reg_read(UC_ARM_REG_R0+i) for i in (1, 2))
        msg = struct.unpack('<10I', u.mem_read(p, n))
        assert n == 40 and msg[3:9] == (0, BUS, 3, 12, KEY, 4)
        self.sent.append((msg[2], msg[9]))
        u.reg_write(UC_ARM_REG_R0, n)
        u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))

    def call(self, symbol, ptr=0):
        u = self.u
        u.reg_write(UC_ARM_REG_SP, END-0x4000)
        u.reg_write(UC_ARM_REG_LR, END)
        u.reg_write(UC_ARM_REG_R0, ptr)
        u.emu_start(self.sym[symbol], END, count=2000000)
        while u.reg_read(UC_ARM_REG_PC) != END:
            pc = u.reg_read(UC_ARM_REG_PC)
            assert pc == self.sym['wait_for_completion'], (symbol, hex(pc))
            mid = self.sent[-1][0]
            self.reply(mid+11)
            assert not self.token
            self.reply(mid, -5 if symbol == 'msm_rpmcc_8974_probe' and self.mode == 'nack' else 0)
            assert self.token
            u.emu_start(pc, END, count=2000000)
        assert not self.locks
        return c_int32(u.reg_read(UC_ARM_REG_R0)).value

    def check(self, mode):
        self.reset()
        old = 'e470s_ahb_board' not in self.sym
        self.mode = mode
        self.locks, self.pool = set(), set()
        self.token = self.n = self.failure = 0
        self.sent, self.events = [], []
        self.put(self.sym['msm_rpm_data']+8, BASE+256)
        self.put(self.sym['probe_status'], 0)
        self.put(self.sym['msm_rpm_msg_id'], 148)
        self.put(BASE+0x81000, 0, 4095)
        c = self.r+28
        self.put(c+60, c+60, c+60)
        assert self.call('__handoff_clk', c) == 0
        assert self.sent == [(149, 2147484)]
        if mode == 'no-entry':
            self.failure = self.n+5
        assert self.call('msm_rpmcc_8974_probe', BASE+0x84000) == 0
        if mode == 'no-entry' and not old:
            assert self.sent == [(149, 2147484)]
            assert ('M2_QUEUE_ERR', -12) in self.events
        assert self.call('clock_late_init') == (-5 if mode == 'nack' and not old else 0)
        assert not self.pool and not self.token
        assert self.word(c+68) == self.word(c+92) == 0
        held = int(mode != 'nack')
        assert self.word(self.a+28+68) == self.word(self.a+28+92) == held
        assert self.sent[-1][1] == 40000*held
        if not old:
            assert self.events.count(('M2_RETRY', -12)) == int(mode == 'no-entry')
            for mid, _ in self.sent[1:]:
                assert ('M2_MATCH', mid) in self.events and ('M2_WOKE', mid) in self.events
            assert ('M2_A_KHZ', 40000*held) in self.events
            assert ('M2_S_KHZ', 0) in self.events
        assert self.events[-1][0] == 'C20_DONE'
        print('PASS', mode, self.sent, self.events[-1])


if __name__ == '__main__':
    chain = Chain(Path(sys.argv[1]))
    for fault in ('normal', 'no-entry', 'nack'):
        chain.check(fault)
