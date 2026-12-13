#!/usr/bin/env python3
"""Linked ARM E470S late handoff, with RAM-backed SMD packets and mocked locks.

The initial board flag and ordinary clock list node are isolated from platform
registration. The XO ops, request builder, data tasklet, ACK lookup, reference
accounting and cleanup run from the supplied kernel.
"""
import argparse
import struct
from ctypes import c_int32
from pathlib import Path
from unicorn.arm_const import UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_SP
from check_mmss_wire import Wire
from check_mmss_chain import Chain, BASE, END
from check_driver_image import Tree, parts
from check_framebuffer import release_dtbs
from read_boot6 import MARK
from read_int20c1 import decode

RING = BASE+0x60000

BUF, SWEN, PIN = 0x616b6c63, 0x6e657773, 0x62636370


class NegativeMMSS(Wire):
    def write(self, u, *args):
        super().write(u, *args)
        if self.mode == 'short':
            u.reg_write(UC_ARM_REG_R0, (-5) & 0xffffffff)


class XO(Chain):
    def hook(self, name, fn):
        if name == 'e470s_diag_step':
            # Keep the wire test observer and run the linked ring formatter too.
            def observe(*args):
                fn(*args)
                return None
            return super().hook(name, observe)
        return super().hook(name, fn)

    def stubs(self):
        super().stubs()
        self.hook('_raw_spin_trylock', lambda *_: 1)
        self.hook('msm_rpm_wait_for_ack', lambda mid, *_: self.waits.append(mid))
        self.hook('msm_rpm_send_message', self.message)
        self.hook('__tasklet_schedule', lambda *_: 0)
        self.hook('smd_is_pkt_avail', lambda *_: int(bool(self.rx)))
        for name in ('smd_cur_packet_size', 'smd_read_avail'):
            self.hook(name, lambda *_: len(self.rx))
        self.hook('smd_read', self.read)

    def message(self, ctx, typ, idx, kv):
        assert (typ, idx, self.word(kv), self.word(kv+4)) == self.target+(4,)
        self.requests.append((ctx, self.word(self.word(kv+8))))

    def read(self, ch, p, n, unused):
        assert n == len(self.rx)
        self.u.mem_write(p, self.rx)
        self.rx = b''
        return n

    def reply(self, mid, nack=False):
        u = self.u
        saved = u.context_save()
        self.put(self.sym['data_tasklet']+4, 0)
        extra = b'err\0'+struct.pack('<I', 4)+b'bad\0' if nack else b''
        self.rx = struct.pack('<5I', 0, 12+len(extra), 0, 4, mid)+extra
        for name, a, b in [('msm_rpm_notify', self.sym['msm_rpm_data'], 1),
                           ('data_fn_tasklet', 0, 0)]:
            u.reg_write(UC_ARM_REG_SP, END-0x10000)
            u.reg_write(UC_ARM_REG_LR, END)
            u.reg_write(UC_ARM_REG_R0, a)
            u.reg_write(UC_ARM_REG_R0+1, b)
            u.emu_start(self.sym[name], END, count=120000)
            assert u.reg_read(UC_ARM_REG_PC) == END
            self.put(self.sym['data_tasklet']+4, 0)
        assert not self.rx
        u.context_restore(saved)

    def write(self, u, *_):
        p, n = (u.reg_read(UC_ARM_REG_R0+i) for i in (1, 2))
        msg = struct.unpack('<10I', u.mem_read(p, n))
        assert n == 40 and msg[3:9] == (0, *self.target[:2], 12, self.target[2], 4)
        self.sent.append((msg[2], msg[9]))
        written = {'short': 0, 'negative': -5}.get(self.mode, n)
        u.reg_write(UC_ARM_REG_R0, written & 0xffffffff)
        u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))
        if self.mode == 'early':
            u.emu_stop()

    def release(self):
        u = self.u
        u.reg_write(UC_ARM_REG_LR, END)
        u.reg_write(UC_ARM_REG_SP, END-0x4000)
        u.emu_start(self.sym['clock_late_init'], END, count=2000000)
        if u.reg_read(UC_ARM_REG_PC) != END:
            mid = self.sent[-1][0]
            pc = u.reg_read(UC_ARM_REG_PC)
            assert self.mode == 'early' or pc == self.sym['wait_for_completion']
            self.reply(mid+9)
            assert not self.token
            assert ('X3_MATCH', mid+9) not in self.events
            if self.mode != 'early':
                u.emu_start(pc, END, count=200000)
                assert u.reg_read(UC_ARM_REG_PC) == pc
            self.reply(mid, nack=self.mode == 'nack')
            assert self.token
            u.emu_start(pc, END, count=2000000)
        assert u.reg_read(UC_ARM_REG_PC) == END
        assert c_int32(u.reg_read(UC_ARM_REG_R0)).value == 0
        assert not self.token and not self.locks

    def run_case(self, mode, name='cxo_a2', board=True):
        self.reset()
        self.mode = 'setup'
        self.locks, self.pool = set(), set()
        self.token = self.n = self.failure = 0
        self.sent, self.events, self.waits, self.requests = [], [], [], []
        self.put(self.sym['msm_rpm_data']+8, BASE+256)
        self.put(self.sym['probe_status'], 0)
        self.put(self.sym['msm_rpm_msg_id'], 149)
        self.u.mem_write(self.sym['e470s_ahb_board'], bytes((board,)))
        self.r = self.sym[name]
        self.a = self.word(self.r+24)
        self.target = (BUF, 6 if name.startswith('cxo_a2') else 7,
                       PIN if name.endswith('_pin') else SWEN)
        assert self.word(self.a+24) == self.r
        c = self.r+28
        assert all(self.word(c+k) == 0 for k in (12, 16, 32, 36, 40))
        self.put(c+60, c+60, c+60)
        assert self.call('__handoff_clk', c) == 0
        assert self.sent == [(150, 1)]
        if mode in ('peer', 'shared'):
            user = self.a+28 if mode == 'peer' else c
            assert self.call('clk_prepare', user) == self.call('clk_enable', user) == 0
        self.mode = mode
        self.sent, self.events, self.waits, self.requests = [], [], [], []
        if mode == 'allocation':
            self.failure = self.n+5  # waiter, after handle, kvp, buffer and value
        self.put(self.sym['ring'], RING)
        self.put(self.sym['seen'], 1, 0)
        self.put(self.sym['session_start'], 5)
        self.put(RING, 0x4d474f4c, 0)
        self.release()
        size = self.word(RING+4)
        assert 0 < size < 0x80000 and self.word(RING) == 0x4d474f4c
        raw = bytes(self.u.mem_read(RING+8, size))
        marks = [MARK.fullmatch(line) for line in raw.splitlines() if line]
        assert all(m and m[1] == b'00000005' for m in marks)
        assert [(m[2].decode(), int(m[3])) for m in marks] == self.events
        old = 'e470s_a2_rpm' not in self.sym
        trace = board and not old
        strict = trace and (self.target == (BUF, 6, SWEN) or 'e470s_rpm_irq_step' in self.sym)
        assert self.word(c+68) == self.word(c+92) == int(mode == 'shared')
        head = self.sym['handoff_list']
        assert self.word(head) == self.word(head+4) == head
        assert ('C20_F_'+name.upper(), 1) in self.events
        assert self.events[-1] == ('C20_DONE', 0)
        if trace:
            tag = b'E470D1 3.10.84-e470s-dsi-boot6 id=00000005 I20C3_BUILD rc=0\n'
            c4 = 'e470s_cnoc_rpm' in self.sym
            if c4:
                tag = tag.replace(b'I20C3_BUILD', b'I20C4_BUILD')
            pair = tag+raw+b'\nsbl1_ddr_init\n'+tag+raw
            parsed = list(decode(pair, first=True, c3=not c4, c4=c4))
            assert len(parsed) == len(marks)+2
            assert parsed[-1].endswith('C20_DONE rc=0')
            assert list(decode(pair, first=True, c2=True))[0].startswith('No I20C2_BUILD')
            assert ('X3_REFS', 1+int(mode == 'shared')) in self.events
            assert ('X3_REFS_LEFT', int(mode == 'shared')) in self.events
            assert ('X3_UNPREP_OUT', 0) in self.events
            labels = [label for label, _ in self.events]
            expected = ['X3_PRE_LOCK', 'X3_REFS']
            if mode != 'shared':
                expected.extend(['X3_RPM_LOCK', 'X3_PEER_EN', 'X3_A_REQ', 'X3_TX_LOCK',
                                 'X3_TX_LOCKED', 'X3_A_RET', 'X3_RPM_OUT'])
                assert ('X3_RPM_LOCK', self.target[1]) in self.events
            expected.extend(['X3_REFS_LEFT', 'X3_UNPREP_OUT', 'C20_F_'+name.upper(), 'C20_DONE'])
            positions = [labels.index(k) for k in expected]
            assert positions == sorted(positions)
            if strict and mode != 'shared':
                assert ('X3_RPM_OUT', int(mode in ('allocation', 'negative', 'short', 'nack'))) in self.events
        else:
            assert not any(k.startswith('X3_') for k, _ in self.events)
        if mode == 'shared':
            assert not self.sent and not self.requests and not self.waits
        elif mode == 'allocation' and strict:
            assert self.waits == [0] and self.sent == []
            assert ('X3_QUEUE_ERR', -12) in self.events
        elif mode == 'allocation':
            assert self.sent == [(151, 0)] and self.waits == [151, 1]
        elif mode == 'negative' and not strict:
            assert self.waits == [0xfffffffb, 1] and len(self.pool) == 1
        elif mode in ('negative', 'short'):
            assert self.waits == [0] and not self.pool
            if strict:
                assert ('X3_WRITE_ERR', -5 if mode == 'negative' else 0) in self.events
        else:
            mid = self.sent[0][0]
            assert self.sent == [(mid, int(mode == 'peer'))]
            assert self.waits == ([mid] if mode == 'nack' else [mid, 1])
            if trace:
                for label in ('QUEUE', 'DATA', 'TASK', 'RX', 'MATCH', 'ACK_WAIT', 'WOKE'):
                    assert self.events.count(('X3_'+label, mid)) == 1, self.events
                assert ('X3_A_RET', -19 if mode == 'nack' else 0) in self.events, (mode, self.events)
                assert ('X3_WRITTEN', 40) in self.events
                assert ('X3_SEND_RET', mid) in self.events
                assert (labels.index('X3_MATCH') < labels.index('X3_SEND_RET')) == (mode == 'early')
                if mode != 'nack':
                    assert ('X3_S_RET', 0) in self.events
                    assert ('X3_BUFFER_IN', 0) in self.events
                    assert ('X3_SEND_RET', 1) in self.events
        if mode != 'negative' or strict:
            assert not self.pool, self.pool
            before = list(self.events)
            self.reply(151)
            assert self.events == before and not self.token
        if strict and mode in ('negative', 'allocation', 'short', 'nack'):
            if mode != 'nack':
                assert ('X3_A_RET', -12) in self.events
                assert ('X3_SEND_RET', 0) in self.events
            assert self.requests == [(0, 0)]
            self.mode = 'normal'
            assert self.call('clk_prepare', c) == self.call('clk_enable', c) == 0
            self.call('clk_disable', c)
            self.call('clk_unprepare', c)
            assert not self.pool and not self.token and self.word(c+92) == 0
            assert self.sent[-2][1] == 1 and self.sent[-1][1] == 0


def check(build, image, baseline):
    a = XO(build)
    assert ('e470s_a2_rpm' not in a.sym) == baseline
    if not baseline:
        m = NegativeMMSS(build)
        m.attempt('short')
        assert ('M2_WRITE_ERR', -5) in m.events
        m.attempt()
    raw = image.read_bytes()
    assert parts(raw)[0] == (build/'arch/arm/boot/zImage').read_bytes()
    dtbs = release_dtbs(raw)
    assert len(dtbs) == 4
    for (chip, rev), dt in sorted(dtbs.items()):
        t = Tree(dt)
        assert t.nodes['/']['compatible'].split(b'\0')[0] == b'samsung,jactivelteskt'
        t.active('/soc/qcom,rpmcc@fc4000000')
        assert t.nodes['/soc/qcom,wcnss-wlan@fb000000']['status'] == b'disabled\0'
        assert t.unique('nfc@77')['compatible'] == b'brcm,bcm2079x-jactive\0'
        for mode in ('normal', 'early', 'peer', 'shared', 'allocation', 'short', 'negative', 'nack'):
            a.run_case(mode)
        a.run_case('allocation', 'cxo_a2_pin')
        a.run_case('allocation', 'diff_clk')
        a.run_case('allocation', board=False)
        print('BASELINE' if baseline else 'PASS', hex(chip), 'r%02d' % rev, '11 cases')


if __name__ == '__main__':
    if not __debug__:
        raise RuntimeError('assertions required')
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('build', type=Path)
    p.add_argument('image', type=Path)
    p.add_argument('--baseline', action='store_true')
    args = p.parse_args()
    check(args.build, args.image, args.baseline)
