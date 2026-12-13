#!/usr/bin/env python3
"""Replay clock_late_init from vmlinux. Use mock providers and RAM only."""
import argparse
from ctypes import c_int32
from pathlib import Path

from check_clock_handoff import Clocks, BASE
from read_boot6 import MARK

RING = BASE+0x60000
PREFIX = b'prior session\n'
LONG = 'long-clock.label_extremely_long_123456789'


class Late(Clocks):
    def stubs(self):
        super().stubs()
        self.hook('_raw_spin_trylock', lambda *_: int(self.mode != 'busy'))
        self.hook('_raw_spin_unlock_irqrestore', lambda *_: 0)
        self.hook('e470s_diag_step', self.record)
        for name in ('clk_disable', 'clk_unprepare', 'unvote_vdd_level', 'kfree'):
            self.hook(name, lambda r, level, *_, f=name: self.action(f, r, level))
        # A callable stub for an optional clock_init_data late callback.
        self.hook('rpm_clk_is_local', lambda *_: self.trace.append('cb') or -19)

    def record(self, tag, rc, *_):
        self.markers.append((self.string(tag), c_int32(rc).value))
        # Continue into the linked formatter and writer.
        return None

    def action(self, fn, p, level):
        self.trace.append((fn, p))
        if fn == 'unvote_vdd_level':
            assert level == 3
            return self.vrc
        return 0

    def chain(self, symbol, entries):
        head = self.sym[symbol]
        links = [head]+entries+[head]
        self.put(head, links[1], links[-2])
        for a, b, c in zip(links, links[1:], links[2:]):
            self.put(b, c, a)

    def check(self, before, mode, n, v, callback, vrc):
        self.reset()
        self.mode, self.markers, self.vrc = mode, [], vrc
        self.put(self.sym['ring'], 0 if mode == 'off' else RING)
        self.put(self.sym['seen'], 1, 0)
        self.put(self.sym['session_start'], 5)
        self.put(RING, 0x4d474f4c, len(PREFIX))
        self.u.mem_write(RING+8, PREFIX)
        expect = ['printk', 'mutex_lock']
        marks = [('C20_ENTER', 0), ('C20_LOCK_IN', 0), ('C20_LOCKED', 0)]
        self.chain('initdata_list', [BASE] if callback else [])
        ret = -19 if callback else 0
        if callback:
            self.put(BASE+24, self.sym['rpm_clk_is_local'])
            expect.extend(['cb', 'printk'])
            marks.extend([('C20_CB_IN', 0), ('C20_CB_RET', ret)])
        for symbol, count, first in (('handoff_list', n, 1), ('handoff_vdd_list', v, n+1)):
            nodes = [BASE+256*(i+first) for i in range(count)]
            self.chain(symbol, nodes)
            for i, p in enumerate(nodes, 1):
                obj = p+16
                self.put(p+8, obj)
                if symbol == 'handoff_list':
                    text = 'cxo_clk_src' if i == 1 else LONG
                    self.put(obj+8, p+128)
                    expect.extend([('clk_disable', obj), ('clk_unprepare', obj)])
                    if i <= 512:
                        label = text.upper().replace('-', '_').replace('.', '_')[:25]
                        marks.extend(('C20_'+k+'_'+label, i) for k in 'DUF')
                    elif i == 513:
                        marks.append(('C20_CLK_LIMIT', i))
                else:
                    text = 'vdd_dig'
                    self.put(obj, p+128)
                    self.put(obj+28, 4)
                    expect.append(('unvote_vdd_level', obj))
                    if i <= 64:
                        marks.extend([('C20_V_VDD_DIG', i), ('C20_R_VDD_DIG', vrc)])
                    elif i == 65:
                        marks.append(('C20_VDD_LIMIT', i))
                self.u.mem_write(p+128, text.encode()+b'\0')
                expect.append(('kfree', p))
        expect.append('mutex_unlock')
        marks.extend([('C20_UNLOCK', ret), ('C20_DONE', ret)])
        budget = 100000000 if n > 512 else 3000000
        assert self.run('clock_late_init', limit=budget) == ret
        assert self.trace == expect, (self.trace[:15], expect[:15])
        for name in ('handoff_list', 'handoff_vdd_list'):
            head = self.sym[name]
            assert self.word(head) == self.word(head+4) == head
        if before:
            marks = []
        assert self.markers == marks, (self.markers[:15], marks[:15])
        assert self.word(RING) == 0x4d474f4c
        size = self.word(RING+4)
        assert len(PREFIX) <= size < 0x80000
        raw = bytes(self.u.mem_read(RING+8, size))
        assert raw.startswith(PREFIX)
        data = raw[len(PREFIX):]
        if mode == 'log':
            parsed = []
            for line in data.splitlines():
                if line:
                    m = MARK.fullmatch(line)
                    assert m and m[1] == b'00000005', line
                    parsed.append((m[2].decode(), int(m[3])))
            assert parsed == marks
        else:
            assert not data
        print('PASS', mode, n, v, ret, vrc, len(marks), 'markers', len(data), 'bytes')


class Flow(Clocks):
    def stubs(self):
        super().stubs()
        self.hook('kmem_cache_alloc_trace', lambda *_: BASE)
        self.hook('kfree', lambda p, *_: self.freed.append(p) or 0)
        for k in ('clock_debug_register', '__dynamic_pr_debug',
                  '_raw_spin_lock_irqsave', '_raw_spin_unlock_irqrestore'):
            self.hook(k, lambda *_: 0)
        self.hook('e470s_diag_step', lambda p, rc, *_: self.steps.append(self.string(p)) or 0)

    def replay(self, before, active_name, sleep_error):
        self.reset()
        self.calls, self.freed, self.steps = [], [], []
        self.responses = [0, sleep_error] + ([0] if sleep_error else [])
        self.r = self.word(self.sym[active_name]+24)
        c = self.r+28
        self.put(c+60, c+60, c+60)
        head = self.sym['handoff_list']
        assert self.word(head) == head
        assert self.run('__handoff_clk', c) == 0 and not self.responses
        queued = not sleep_error or before
        assert self.word(head) == (BASE if queued else head)
        assert self.word(c+68) == self.word(c+92) == queued
        assert self.u.mem_read(self.r+17, 1)[0] == queued
        self.responses = [0, 0] if queued else []
        assert self.run('clock_late_init') == 0 and not self.responses
        assert self.word(head) == self.word(head+4) == head
        assert self.freed == ([BASE] if queued else [])
        assert self.word(c+68) == self.word(c+92) == 0
        assert self.u.mem_read(self.r+17, 1)[0] == 0
        if not before:
            assert ('C20_RPM_FAIL' in self.steps) == bool(sleep_error)
            assert any(x.startswith('C20_F_') for x in self.steps) == queued
            assert self.steps[-1] == 'C20_DONE'
        # A later legitimate user can prepare, enable and release the clock.
        calls = list(self.calls)
        self.responses = [0, 0, 0, 0]
        assert self.run('clk_prepare', c) == self.run('clk_enable', c) == 0
        assert self.word(c+68) == self.word(c+92) == 1
        self.run('clk_disable', c)
        self.run('clk_unprepare', c)
        assert not self.responses and self.word(c+68) == self.word(c+92) == 0
        assert self.calls[-4:] == calls[:2]+[(0, 0), (1, 0)]
        print('PASS', active_name, 'sleep_rc', sleep_error, 'queued', queued,
              'votes', calls, 'steps', self.steps)


if __name__ == '__main__':
    ap = argparse.ArgumentParser()
    ap.add_argument('build', type=Path)
    ap.add_argument('--baseline', action='store_true')
    args = ap.parse_args()
    flow = Flow(args.build)
    for name in ('bimc_a_clk', 'cxo_a_clk_src'):
        for err in (0, -12):
            flow.replay(args.baseline, name, err)
    arm = Late(args.build)
    for case in [('log', 0, 0, False, 0), ('log', 2, 2, False, 0),
                 ('log', 2, 1, True, -5), ('log', 0, 1, False, -12),
                 ('busy', 2, 1, True, -5), ('off', 2, 1, False, 0),
                 ('log', 513, 65, False, 0)]:
        arm.check(args.baseline, *case)
