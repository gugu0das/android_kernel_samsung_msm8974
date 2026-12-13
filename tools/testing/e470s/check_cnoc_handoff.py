#!/usr/bin/env python3
"""Replay C3/C4 CNOC parent and voter release in the linked ARM code.

Mock SMD transport, sleep cache, allocation, locks and completion scheduling.
Use the real packet parser and ACK list. The observed sequence is reduced to
two entries. IDs and the optional active-only peer rate are synthetic.
"""
import argparse
import struct
from pathlib import Path

from unicorn.arm_const import UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_SP
from check_driver_image import Tree, parts
from check_framebuffer import release_dtbs
from check_mmss_wire import Wire, BASE, END, BUS, KEY
from check_xo_handoff import XO, RING
from read_boot6 import MARK
from read_int20c1 import decode

CASES = ('normal', 'early', 'peer', 'retained', 'allocation', 'short',
         'negative', 'nack', 'sleep_wire', 'sleep_nack', 'offboard', 'sibling', 'sibling_nack')


class CNOC(XO):
    def hook(self, name, fn):
        if name == 'msm_rpm_smd_buffer_request':
            return super().hook(name, self.buffer)
        return super().hook(name, fn)

    def stubs(self):
        # Chain's MMSS-only clock filter must not hide voter or parent calls.
        Wire.stubs(self)
        self.hook('_raw_spin_trylock', lambda *_: 1)
        self.hook('mutex_lock', self.lock)
        self.hook('mutex_unlock', self.unlock)
        for k in ('clock_debug_register', '__dynamic_pr_debug', '__ratelimit', '___ratelimit'):
            if k in self.sym:
                self.hook(k, lambda *_: 0)
        self.hook('msm_rpm_wait_for_ack', lambda mid, *_: self.waits.append(mid))
        self.hook('msm_rpm_send_message', self.message)
        self.hook('__tasklet_schedule', lambda *_: 0)
        self.hook('smd_is_pkt_avail', lambda *_: int(bool(self.rx)))
        for k in ('smd_cur_packet_size', 'smd_read_avail'):
            self.hook(k, lambda *_: len(self.rx))
        self.hook('smd_read', self.read)
        self.hook('voter_clk_unprepare', lambda ptr, *_: self.path.append(('drop', ptr)))
        self.hook('rpm_clk_set_rate', lambda ptr, hz, *_: self.path.append(('rate', ptr, hz)))
        self.hook('rpm_clk_unprepare', lambda ptr, *_: self.path.append(('release', ptr)))

    def buffer(self, *_):
        return -12 if self.mode in ('sleep_wire', 'sleep_nack') else 0

    def write(self, u, *_):
        p, n = (u.reg_read(UC_ARM_REG_R0+i) for i in (1, 2))
        msg = struct.unpack('<10I', u.mem_read(p, n))
        assert msg[4:9] == (BUS, 2, 12, KEY, 4)
        self.sent.append((msg[2], msg[3], msg[9]))
        # Fail only the initial rate change. The parent's own unprepare
        # is a separate call, not a retry manufactured by the test.
        written = n
        if len(self.sent) == 1:
            written = {'short': 0, 'negative': -5}.get(self.mode, n)
        u.reg_write(UC_ARM_REG_R0, written & 0xffffffff)
        u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))
        if self.mode == 'early':
            u.emu_stop()

    def release(self, traced):
        u = self.u
        u.reg_write(UC_ARM_REG_SP, END-0x4000)
        u.reg_write(UC_ARM_REG_LR, END)
        u.emu_start(self.sym['clock_late_init'], END, count=3000000)
        replies = []
        while u.reg_read(UC_ARM_REG_PC) != END:
            pc = u.reg_read(UC_ARM_REG_PC)
            assert self.mode == 'early' or pc == self.sym['wait_for_completion']
            mid, ctx, value = self.sent[-1]
            assert mid not in replies and len(replies) < 5
            replies.append(mid)
            if not traced:
                assert self.events[-1] == ('C20_U_CNOC_MSMBUS_CLK', 2)
            elif self.mode != 'early':
                assert self.events[-1] == ('X3_ACK_WAIT', mid), self.events
            self.reply(mid+23)
            assert not self.token and ('X3_MATCH', mid+23) not in self.events
            if self.mode != 'early':
                u.emu_start(pc, END, count=100000)
                assert u.reg_read(UC_ARM_REG_PC) == pc
            self.reply(mid, nack=(self.mode in ('nack', 'sibling_nack') and len(replies) == 1 or
                                  self.mode == 'sleep_nack' and ctx == 1 and len(replies) == 2))
            assert self.token
            u.emu_start(pc, END, count=3000000)
        assert u.reg_read(UC_ARM_REG_R0) == 0 and not self.token and not self.locks
        if traced:
            for key in ('X3_QUEUE', 'X3_RX', 'X3_MATCH', 'X3_WOKE'):
                ids = [n for k, n in self.events if k == key]
                if key == 'X3_QUEUE' and self.mode in ('short', 'negative'):
                    assert ids.pop(0) == 152
                assert ids == replies, (key, ids, replies)
        return replies

    def run_case(self, mode, baseline):
        self.reset()
        self.mode, self.target = 'setup', (BUS, 2, KEY)
        self.locks, self.pool = set(), set()
        self.token = self.n = self.failure = 0
        self.sent, self.waits, self.requests, self.events, self.path = [], [], [], [], []
        self.put(self.sym['msm_rpm_data']+8, BASE+256)
        self.put(self.sym['probe_status'], 0)
        self.u.mem_write(self.sym['e470s_ahb_board'], bytes((mode != 'offboard',)))
        v = self.sym['cnoc_msmbus_clk']+8
        par, peer = self.sym['cnoc_clk']+28, self.sym['cnoc_a_clk']+28
        assert self.word(v+32) == par and self.word(v+4) == self.sym['clk_ops_voter']
        assert self.word(par+4) == self.sym['clk_ops_rpm'] and self.word(par-4) == peer-28
        assert self.word(self.sym['cnoc_msmbus_a_clk']+8+32) == peer
        # Restore the ordinary child list normally installed at registration.
        self.put(par+44, v+52, v+52)
        self.put(v+52, par+44, par+44)
        sibling = mode.startswith('sibling')
        target = 12000000 if sibling else 0
        if sibling:
            # An additional low-rate child is a host fixture, not a DT claim.
            child = BASE+0x90008
            self.u.mem_write(child-8, bytes(self.u.mem_read(v-8, 160)))
            self.put(child+28, target)
            self.put(child+44, child+44, child+44)
            self.put(child+60, child+60, child+60)
            self.put(child+52, par+44, v+52)
            self.put(v+52, child+52)
            self.put(par+48, child+52)
        assert self.call('__handoff_clk', v) == 0
        if sibling:
            assert self.call('clk_prepare', child) == self.call('clk_enable', child) == 0
        if mode == 'peer':
            self.u.reg_write(UC_ARM_REG_R0+1, 24000000)
            assert self.call('clk_set_rate', peer) == 0
            assert self.call('clk_prepare', peer) == self.call('clk_enable', peer) == 0
        if mode == 'retained':
            assert self.call('clk_prepare', v) == self.call('clk_enable', v) == 0
        assert self.word(par+92) == 2+int(sibling)
        before = self.word(par+28)
        assert before == self.word(v+28) == 0x7fffffff
        self.events, self.sent, self.waits, self.requests, self.path = [], [], [], [], []
        self.put(self.sym['msm_rpm_msg_id'], 151)
        self.mode = mode
        if mode in ('allocation', 'offboard'):
            self.failure = self.n+5
        self.put(self.sym['ring'], RING)
        self.put(self.sym['seen'], 1, 0)
        self.put(self.sym['session_start'], 5)
        self.put(RING, 0x4d474f4c, 0)
        traced = not baseline and mode != 'offboard'
        replies = self.release(traced)
        assert ('C20_F_CNOC_CLK', 1) in self.events
        assert self.events[-3:] == [('C20_F_CNOC_MSMBUS_CLK', 2),
                                    ('C20_UNLOCK', 0), ('C20_DONE', 0)]
        assert self.word(v+92) == int(mode == 'retained')
        assert self.word(par+92) == int(mode == 'retained' or sibling)
        assert self.u.mem_read(v-4, 1)[0] == int(mode == 'retained')
        if mode == 'retained':
            assert not self.path and not self.sent and not self.requests
        elif sibling:
            assert self.path == [('drop', v), ('rate', par, target)]
            assert self.requests[0] == (0, target//1000)
            assert self.word(child+92) == 1 and self.u.mem_read(child-4, 1)[0] == 1
        else:
            assert self.path == [('drop', v), ('rate', par, 0), ('release', par)]
            assert self.requests[0] == (0, 24000 if mode == 'peer' else 0)
        if mode == 'peer':
            assert self.word(peer+92) == 1 and self.word(peer+28) == 24000000
            assert self.sent == [(152, 0, 24000)] and self.requests[-1] == (1, 0)
        if mode == 'sleep_wire':
            assert replies == [152, 153] and self.sent[-1] == (153, 1, 0)
        if mode == 'offboard' or (baseline and mode == 'allocation'):
            assert not replies and self.waits == [152, 1] and len(self.sent) == 1
        if baseline and mode == 'negative':
            assert self.waits == [0xfffffffb, 1] and len(self.pool) == 1
        else:
            assert not self.pool
        failed = mode in ('nack', 'sibling_nack', 'sleep_nack', 'short') or (traced and mode in ('negative', 'allocation'))
        assert self.word(par+28) == (before if failed or mode == 'retained' else target)
        if traced and mode != 'retained':
            rc = -19 if mode in ('nack', 'sibling_nack', 'sleep_nack') else -12 if failed else 0
            for event in [('V4_OLD_HZ', before), ('V4_NEW_HZ', target), ('V4_CACHE_HZ', before),
                          ('V4_SET_HZ', target), ('V4_RPM_ID', 2), ('V4_PARENT_RET', rc),
                          ('V4_PEER_EN', int(mode == 'peer')), ('V4_OUT', 0)]:
                assert self.events.count(event) == 1, (event, self.events)
            if mode in ('allocation', 'negative', 'short'):
                assert self.waits == [0, 153, 1] and replies == [153], (mode, self.waits)
                if mode == 'allocation':
                    assert self.sent == [(153, 0, 0)] and ('X3_QUEUE_ERR', -12) in self.events
                else:
                    assert ('X3_WRITE_ERR', -5 if mode == 'negative' else 0) in self.events
            if mode == 'early':
                assert self.events.index(('X3_MATCH', 152)) < self.events.index(('X3_SEND_RET', 152))
        else:
            assert not any(k.startswith('V4_') for k, _ in self.events)
        size = self.word(RING+4)
        assert 0 < size < 0x80000
        raw = bytes(self.u.mem_read(RING+8, size))
        parsed = [MARK.fullmatch(line) for line in raw.splitlines() if line]
        assert [(m[2].decode(), int(m[3])) for m in parsed] == self.events
        if traced:
            tag = b'E470D1 3.10.84-e470s-dsi-boot6 id=00000005 I20C4_BUILD rc=0\n'
            results = list(decode(tag+raw+b'\nsbl1_ddr_init\n'+tag+raw, c4=True, first=True))
            assert len(results) == len(parsed)+2 and results[-1].endswith('C20_DONE rc=0')
            prev = list(self.events)
            self.reply(152)
            assert prev == self.events and not self.token
            if sibling:
                self.mode = 'cleanup'
                self.put(self.sym['ring'], 0)
                self.call('clk_disable', child)
                self.call('clk_unprepare', child)
                assert self.word(par+92) == self.word(child+92) == 0
                assert not self.pool and not self.locks and not self.token
            if failed:
                self.mode = 'retry'
                self.put(self.sym['ring'], 0)
                assert self.call('clk_prepare', v) == self.call('clk_enable', v) == 0
                self.call('clk_disable', v)
                self.call('clk_unprepare', v)
                assert self.word(par+92) == self.word(v+92) == 0
                assert not self.pool and not self.locks and not self.token
        return size


def check(build, image, baseline):
    a = CNOC(build)
    assert ('e470s_cnoc_rpm' not in a.sym) == baseline
    raw = image.read_bytes()
    assert parts(raw)[0] == (build/'arch/arm/boot/zImage').read_bytes()
    tables = release_dtbs(raw)
    assert set(tables) == {(i, r) for i in (0x7e015201, 0xb8015201) for r in (0, 3)}
    for (chip, rev), dt in sorted(tables.items()):
        tree = Tree(dt)
        tree.active('/soc/qcom,rpmcc@fc4000000')
        tree.active('/soc/msm-config-noc@fc480000')
        node = tree.unique('msm-config-noc@fc480000')
        assert node['label'] == b'msm_config_noc\0' and 'qcom,rpm-en' in node
        assert node['qcom,fabclk-dual'] == b'bus_clk\0'
        assert node['qcom,fabclk-active'] == b'bus_a_clk\0'
        sizes = [a.run_case(m, baseline) for m in CASES]
        print('BASELINE' if baseline else 'PASS', hex(chip), 'r%02d' % rev,
              len(sizes), 'cases, max simulated log', max(sizes))


if __name__ == '__main__':
    if not __debug__:
        raise RuntimeError('assertions required')
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('build', type=Path)
    p.add_argument('image', type=Path)
    p.add_argument('--baseline', action='store_true')
    args = p.parse_args()
    check(args.build, args.image, args.baseline)
