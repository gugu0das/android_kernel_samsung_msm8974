#!/usr/bin/env python3
"""Replay INT20-C6/C7/C8 OCMEM voter teardown and normal RPM RX in ARM code.

The kernel's IRQ entry, notify, tasklet, parser, ACK list, completion calls,
waiter and ring formatter run separately. The SMD channel scan, transport,
locks, scheduling, completion primitive and allocations are modeled. No IRQ
timing or electrical behavior is modeled. Optional input is first-session
captures from C4, C5 and C6, in that order. Never write to the captures.
"""
import argparse
import struct
from pathlib import Path

from unicorn.arm_const import UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_SP
from check_cnoc_handoff import CNOC, BASE, END, KEY, RING, MARK
from check_driver_image import Tree, parts
from check_framebuffer import release_dtbs
from read_int20c1 import decode
from read_boot6 import load

MEM = 0x326b6c63
CLOCK = 'OCMEMGX_MSMBUS_A_CLK'
CASES = ('normal', 'other', 'early', 'empty', 'partial', 'busy', 'rescan',
         'pending', 'nack', 'allocation', 'negative', 'short', 'offboard')


def captures(paths):
    logs = []
    for v, path in zip((4, 5, 6), paths):
        data = load(path)
        rows = []
        started = False
        for i, line in enumerate(data.splitlines(), 1):
            if b'sbl1_ddr_init' in line:
                if started:
                    break
                started = True
            m = MARK.fullmatch(line)
            if m:
                rows.append((i, m[1], m[2].decode(), int(m[3])))
        assert len({r[1] for r in rows}) == 1
        assert [(n, k, x) for n, _, k, x in rows if k.startswith('I20C') and k.endswith('_BUILD')] == [
            (263, f'I20C{v}_BUILD', 0)]
        logs.append([(n, 'BUILD' if k.startswith('I20C') and k.endswith('_BUILD') else k, x)
                     for n, _, k, x in rows])
    assert len(logs[2]) == 766 and logs[2][-1] == (3412, 'X3_ACK_WAIT', 158)
    assert all(old[:766] == logs[2] for old in logs[:2])
    assert [r for r in logs[0] if r[0] <= 3464] == [r for r in logs[1] if r[0] <= 3464]
    assert logs[0][766:772] == [(3414+2*i, k, x) for i, (k, x) in enumerate([
        ('X3_DATA', 158), ('X3_TASK', 158), ('X3_RX', 158),
        ('X3_MATCH', 158), ('X3_WOKE', 158), ('X3_WAIT_RET', 0)])]
    assert (3464, 'C20_F_'+CLOCK, 36) in logs[0]
    return [(k, x) for n, k, x in logs[0] if 3370 <= n <= 3464]


class RX(CNOC):
    def hook(self, name, fn):
        if name == '_raw_spin_trylock':
            fn = lambda *_: int(not self.busy)
        if name == 'smd_read_avail':
            fn = lambda *_: len(self.rx)-int(self.partial)
        if name == '__tasklet_schedule':
            fn = lambda *_: self.queued.append(1) or 0
        super().hook(name, fn)

    def stubs(self):
        super().stubs()
        scan, = [n for n in self.sym if n.split('.')[0] == 'handle_smd_irq']
        self.hook(scan, lambda *_: self.scans.append(1) or 0)
        self.hook('handle_smd_irq_closing_list', lambda *_: 0)

    def write(self, u, *_):
        p, n = (u.reg_read(UC_ARM_REG_R0+i) for i in (1, 2))
        data = struct.unpack('<10I', u.mem_read(p, n))
        assert data[4:9] == (MEM, 2, 12, KEY, 4)
        self.sent.append((data[2], data[3], data[9], n))
        value = {'short': 0, 'negative': -5}.get(self.mode, n) if len(self.sent) == 1 else n
        u.reg_write(UC_ARM_REG_R0, value & 0xffffffff)
        u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))
        if self.mode == 'early':
            u.emu_stop()

    def rx_call(self, fn, a=0, b=0):
        u = self.u
        ctx = u.context_save()
        u.reg_write(UC_ARM_REG_SP, END-0x10000)
        u.reg_write(UC_ARM_REG_LR, END)
        u.reg_write(UC_ARM_REG_R0, a)
        u.reg_write(UC_ARM_REG_R0+1, b)
        u.emu_start(self.sym[fn], END, count=200000)
        assert u.reg_read(UC_ARM_REG_PC) == END
        u.context_restore(ctx)

    def edge(self, enabled):
        # ARMv7 edge_to_pid, SMD_APPS_RPM, offsetof(initialized).
        addr = self.sym['edge_to_pids'] + 15*32
        assert self.word(addr) == 0 and self.word(addr+4) == 6
        self.u.mem_write(addr+28, bytes([enabled]))
        self.rx_call('smd_rpm_irq_handler')

    def begin(self, mode, mid, session):
        self.reset()
        self.mode, self.target = 'setup', (MEM, 2, KEY)
        self.locks, self.pool = set(), set()
        self.token = self.n = self.failure = 0
        self.busy = self.partial = False
        self.queued, self.scans = [], []
        self.sent, self.waits, self.requests, self.events, self.path = [], [], [], [], []
        self.put(self.sym['msm_rpm_data']+8, BASE+256)
        self.put(self.sym['probe_status'], 0)
        self.u.mem_write(self.sym['e470s_ahb_board'], bytes([mode != 'offboard']))
        v = self.sym['ocmemgx_msmbus_a_clk']+8
        par, peer = self.sym['ocmemgx_a_clk']+28, self.sym['ocmemgx_clk']+28
        assert self.word(v+32) == par and self.word(par-4) == peer-28
        self.put(par+44, v+52, v+52)
        self.put(v+52, par+44, par+44)
        assert self.call('__handoff_clk', v) == 0
        # Synthetic enabled peer to produce the recorded rounded request.
        self.u.reg_write(UC_ARM_REG_R0+1, 1000)
        assert self.call('clk_set_rate', peer) == 0
        assert self.call('clk_prepare', peer) == self.call('clk_enable', peer) == 0
        assert self.word(par+92) == 2 and self.word(par+28) == 0x7fffffff
        self.events, self.sent, self.waits, self.requests, self.path = [], [], [], [], []
        self.put(self.sym['msm_rpm_msg_id'], mid-1)
        self.queued.clear()
        self.mode = mode
        if mode in ('allocation', 'offboard'):
            self.failure = self.n+5
        self.put(self.sym['ring'], RING)
        self.put(self.sym['seen'], 1, 0)
        self.put(self.sym['session_start'], session)
        self.put(RING, 0x4d474f4c, 0)
        self.u.reg_write(UC_ARM_REG_SP, END-0x4000)
        self.u.reg_write(UC_ARM_REG_LR, END)
        self.u.emu_start(self.sym['clock_late_init'], END, count=3000000)
        return par, peer

    def parent_release(self, mid):
        # The parent's own drop after the failed rate call is a new vote.
        u = self.u
        pc = u.reg_read(UC_ARM_REG_PC)
        assert pc == self.sym['wait_for_completion'] and not self.token
        assert self.events[-1] == ('X3_ACK_WAIT', mid+1)
        assert self.sent[-1] == (mid+1, 0, 1, 40)
        self.reply(mid)
        assert not self.token
        self.reply(mid+1)
        assert self.token
        u.emu_start(pc, END, count=3000000)
        assert u.reg_read(UC_ARM_REG_PC) == END and not self.token
        assert ('X3_MATCH', mid+1) in self.events and ('X3_WOKE', mid+1) in self.events

    def exercise(self, mode, mid, session, previous, prior):
        par, peer = self.begin(mode, mid, session)
        u = self.u
        pc = u.reg_read(UC_ARM_REG_PC)
        fail = mode in ('allocation', 'negative', 'short')
        if fail or mode == 'offboard':
            if mode == 'offboard' or (previous and mode != 'short'):
                assert pc == END and len(self.sent) == 1 and self.waits == [
                    0xfffffffb if mode == 'negative' else mid, 1]
                assert len(self.pool) == int(mode == 'negative')
                if mode == 'offboard':
                    assert not any(k.startswith(('R7_', 'X3_')) for k, _ in self.events)
                else:
                    assert ('V4_PARENT_RET', 0) in self.events
                    assert any(k == 'X3_NO_ENTRY' for k, _ in self.events)
                return
            self.parent_release(mid)
            assert self.waits == [0, mid+1, 1] and not self.pool
            assert ('V4_PARENT_RET', -12) in self.events
            assert self.word(par+28) == 0x7fffffff
            if mode == 'allocation':
                assert len(self.sent) == 1 and ('X3_QUEUE_ERR', -12) in self.events
            elif not previous:
                assert ('X3_WRITE_ERR', -5 if mode == 'negative' else 0) in self.events
        else:
            assert self.sent == [(mid, 0, 1, 40)]
            if mode != 'early':
                assert pc == self.sym['wait_for_completion']
                assert self.events[-1] == ('X3_ACK_WAIT', mid)
                u.emu_start(pc, END, count=120000)
                assert u.reg_read(UC_ARM_REG_PC) == pc and not self.token
            self.edge(False)
            assert not self.scans
            if mode != 'rescan':
                self.busy = mode == 'busy'
                self.edge(True)
                self.busy = False
                self.edge(True)
                assert len(self.scans) == 2
            if mode == 'other':
                self.reply(mid-1)
                assert not self.token
                u.emu_start(pc, END, count=120000)
                assert u.reg_read(UC_ARM_REG_PC) == pc
            if mode in ('empty', 'partial', 'pending'):
                self.rx = b'' if mode != 'partial' else bytes(20)
                self.partial = mode == 'partial'
                self.rx_call('msm_rpm_notify', self.sym['msm_rpm_data'], 1)
                if mode == 'pending':
                    self.rx_call('msm_rpm_notify', self.sym['msm_rpm_data'], 1)
                assert len(self.queued) == 1 and not self.token, (self.queued, self.token)
                self.put(self.sym['data_tasklet']+4, 0)
                self.rx_call('data_fn_tasklet')
                assert not self.token
                self.partial = False
            self.reply(mid, nack=mode == 'nack')
            assert self.token
            u.emu_start(pc, END, count=3000000)
            if mode == 'nack':
                self.parent_release(mid)
            assert u.reg_read(UC_ARM_REG_PC) == END and not self.token
            assert ('V4_PARENT_RET', -19 if mode == 'nack' else 0) in self.events
            assert not self.pool
        assert not self.locks and self.word(peer+92) == 1
        assert self.events[-3:] == [('C20_F_'+CLOCK, 2), ('C20_UNLOCK', 0), ('C20_DONE', 0)]
        if not fail:
            keys = ['X3_DATA', 'X3_TASK', 'X3_RX', 'X3_MATCH', 'X3_WOKE']
            if not previous:
                keys = ['R7_EVENT', 'X3_DATA', 'X3_TASK', 'R7_PACKET', 'X3_RX',
                        'X3_MATCH', 'R7_WAKE', 'X3_WOKE']
                assert self.events.count(('R7_IRQ', mid)) == int(mode != 'rescan')
                for k, cond in [('R7_OTHER', mode == 'other'), ('R7_AGAIN', mode == 'partial'),
                                ('R7_EMPTY', mode in ('empty', 'pending'))]:
                    assert self.events.count((k, mid)) == int(cond)
            indexes = [self.events.index((k, mid)) for k in keys]
            assert indexes == sorted(indexes)
            assert all(self.events.count((k, mid)) == 1 for k in keys)
            assert (indexes[-3] < self.events.index(('X3_SEND_RET', mid))) == (mode == 'early')
        if prior and mode == 'normal':
            start = self.events.index(('C20_D_'+CLOCK, 2))
            obs = [(k, 36 if k.endswith('_'+CLOCK) else x)
                   for k, x in self.events[start:-2] if not k.startswith('R7_')]
            assert obs == prior
        length = self.word(RING+4)
        assert 0 < length < 0x80000
        raw = bytes(u.mem_read(RING+8, length))
        records = [MARK.fullmatch(row) for row in raw.splitlines() if row]
        assert all(m and int(m[1], 16) == session for m in records)
        saved = [(m[2].decode(), int(m[3])) for m in records]
        if mode == 'busy' and not previous:
            expect = list(self.events)
            expect.remove(('R7_IRQ', mid))
            expect.insert(expect.index(('R7_EVENT', mid))+1, ('R7_LOG_LOST', 1))
            assert saved == expect
        else:
            assert saved == self.events
        version = 6 if previous else self.version
        tag = b'E470D1 3.10.84-e470s-dsi-boot6 id=%08x I20C%d_BUILD rc=0\n' % (session, version)
        lines = list(decode(tag+raw+b'\nsbl1_ddr_init\n'+tag+raw,
                            first=True, **{f'c{version}': True}))
        assert len(lines) == len(saved)+2 and lines[-1].endswith('C20_DONE rc=0')
        if not previous and mode == 'busy':
            assert sum('R7_LOG_LOST lost_samples=1' in line for line in lines) == 1
        if not previous and mode == 'normal':
            assert any(line.endswith(f'R7_IRQ watched_id={mid}') for line in lines)
            assert any(line.endswith(f'R7_WAKE message_id={mid}') for line in lines)
        previous_events = list(self.events)
        self.edge(True)
        self.reply(mid)
        assert self.events == previous_events and not self.token

if __name__ == '__main__':
    if not __debug__:
        raise RuntimeError('assertions required')
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('build', type=Path)
    p.add_argument('image', type=Path)
    p.add_argument('--c6', action='store_true')
    p.add_argument('--captures', type=Path, nargs=3)
    args = p.parse_args()
    prior = captures(args.captures) if args.captures else None
    f = args.image.read_bytes()
    assert parts(f)[0] == (args.build/'arch/arm/boot/zImage').read_bytes()
    image = (args.build/'arch/arm/boot/Image').read_bytes()
    version, = [n for n in (6, 7, 8) if b'I20C%d_BUILD' % n in image]
    assert (version == 6) == args.c6
    trees = release_dtbs(f)
    assert set(trees) == {(i, r) for i in (0x7e015201, 0xb8015201) for r in (0, 3)}
    a = RX(args.build)
    a.version = version
    for n, ((chip, rev), dt) in enumerate(sorted(trees.items())):
        t = Tree(dt)
        assert t.nodes['/']['compatible'].split(b'\0')[0] == b'samsung,jactivelteskt'
        t.active('/soc/qcom,rpmcc@fc4000000')
        for j, mode in enumerate(CASES):
            mid = 158 if mode == 'normal' else 300+n*100+j
            try:
                a.exercise(mode, mid, n*100+j+3, args.c6, prior)
            except Exception:
                print(mode, hex(a.u.reg_read(UC_ARM_REG_PC)), a.waits, a.events[-26:])
                raise
        print('BASELINE' if args.c6 else 'PASS', hex(chip), 'r%02d' % rev,
              len(CASES), 'shared ARM cases', 'captures' if prior else 'synthetic')
