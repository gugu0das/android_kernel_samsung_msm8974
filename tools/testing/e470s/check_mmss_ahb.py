#!/usr/bin/env python3
"""Replay the E470S MMSS AHB active owner and ordinary handoff in linked ARM.

Registration, device resources, transport and lock primitives are simulated.
Actual rate/prepare/enable APIs run unless that particular call is faulted.
"""
import argparse
from ctypes import c_int32
from pathlib import Path

from check_clock_late import Flow, BASE
from check_driver_image import Tree
from check_framebuffer import release_dtbs

MAX = 2147484  # DIV_ROUND_UP(INT_MAX, 1000) in the handoff, not a measurement


class Owner(Flow):
    def hook(self, name, fn):
        if name == 'e470s_diag_step':
            fn = self.diag
        super().hook(name, fn)

    def diag(self, label, x, *_):
        self.steps.append((self.string(label), c_int32(x).value))
        return 0

    def stubs(self):
        super().stubs()
        self.r = self.sym['mmssnoc_ahb_clk']
        self.a = self.sym['mmssnoc_ahb_a_clk']
        assert self.word(self.a+24) == self.r and self.word(self.r+24) == self.a
        assert self.word(self.r) == 0x316b6c63 and self.word(self.r+8) == 3
        assert self.word(self.r+4) == 0x007a484b
        for k in ('enable_rpm_scaling', 'of_msm_clock_register', '_dev_info', 'dev_err'):
            self.hook(k, lambda *_: 0)
        self.hook('platform_get_resource_byname', lambda *_: BASE+0x1000)
        self.hook('devm_ioremap', lambda *_: BASE+0x2000)
        self.hook('of_machine_is_compatible', lambda s, *_: int(self.string(s) in self.board))
        for k in ('clk_set_rate', 'clk_prepare', 'clk_enable', 'clk_unprepare'):
            self.hook(k, lambda ptr, *_, op=k: self.api(ptr, op))

    def fail(self, name):
        if self.failure == name and self.budget:
            self.budget -= 1
            return self.err
        return 0

    def api(self, ptr, op):
        if ptr not in (self.a+28, self.r+28):
            return 0  # PNOC and CXO are separate owners
        if ptr == self.a+28:
            self.ops.append(op)
            return self.fail(op) or None

    def request(self, ctx, typ, idx, kvp):
        self.responses = [self.fail(('active', 'sleep')[ctx])]
        return super().request(ctx, typ, idx, kvp)

    def run_case(self, board, old, failure=None, error=-12, repeats=1, shared=False):
        self.reset()
        self.board, self.err = board, error
        self.failure, self.budget = None, 0
        self.steps, self.calls, self.freed, self.ops = [], [], [], []
        self.put(BASE+0x1000, 0, 4095)
        c, a = self.r+28, self.a+28
        self.put(c+60, c+60, c+60)
        head = self.sym['handoff_list']
        assert self.run('__handoff_clk', c) == 0 and self.word(head) == BASE
        assert self.calls == [(0, MAX), (1, MAX)]
        self.failure, self.budget = failure, repeats
        self.calls = []
        assert self.run('msm_rpmcc_8974_probe', BASE+0x4000) == 0
        scoped = not old and 'samsung,jactivelteskt' in board
        if failure:
            assert self.budget == repeats-1
            if scoped:
                assert self.word(a+68) == self.word(a+92) == 0
                assert self.u.mem_read(self.a+17, 1)[0] == 0
                if failure == 'clk_set_rate':
                    assert self.ops == ['clk_set_rate']
                if failure == 'clk_enable':
                    assert self.ops[-1] == 'clk_unprepare'
                if failure == 'sleep':
                    assert self.calls == [(0, MAX), (1, MAX), (0, MAX)]
        else:
            assert self.calls == [(0, MAX), (1, MAX)]
            assert self.word(a+68) == self.word(a+92) == 1
        assert self.word(c+68) == self.word(c+92) == 1
        if shared:
            assert self.run('clk_prepare', c) == self.run('clk_enable', c) == 0
        self.calls = []
        retry = bool(scoped and failure and error in (-12, -11))
        recovered = retry and repeats == 1
        good = not failure or recovered
        final_error = error if scoped and not good else 0
        rc = self.run('clock_late_init')
        assert rc == final_error, (failure, repeats, self.steps, rc)
        assert self.word(head) == self.word(head+4) == head and self.freed == [BASE]
        assert self.word(c+68) == self.word(c+92) == int(shared)
        assert self.steps[-1] == ('C20_DONE', final_error)
        assert ('C20_F_MMSSNOC_AHB_CLK', 1) in self.steps
        if scoped:
            assert self.word(a+68) == self.word(a+92) == int(good)
            assert self.u.mem_read(self.a+17, 1)[0] == good
            assert ('M2_OWNER_RET', final_error) in self.steps
            assert ('M2_REFS', 1+int(shared)) in self.steps
            assert self.steps.count(('M2_RETRY', error)) == int(retry)
            assert self.ops.count('clk_set_rate') == 1+int(retry)
        else:
            assert not any(k.startswith('M2_') for k, _ in self.steps)
        if good:
            assert self.word(a+28) == 40000000
        if shared:
            assert not self.calls
            self.run('clk_disable', c)
            self.run('clk_unprepare', c)
        assert self.calls[-2:] == [(0, 40000 if good else 0), (1, 0)], self.calls
        if recovered:
            assert self.calls[:-2] == [(0, MAX), (1, MAX)]
        if not retry:
            assert len(self.calls) == 2
        if scoped and good:
            # A second late check cannot add or release a durable reference.
            snap = list(self.calls)
            assert self.run('clock_late_init') == 0 and self.calls == snap
            assert self.word(a+68) == self.word(a+92) == 1


def test(build, image, old):
    arm = Owner(build)
    for (chip, rev), blob in sorted(release_dtbs(image.read_bytes()).items()):
        dt = Tree(blob)
        for path in ('/soc/qcom,rpmcc@fc4000000', '/soc/qcom,mmsscc@fd8c0000'):
            dt.active(path)
        board = dt.nodes['/']['compatible'].decode().split('\0')
        assert board[0] == 'samsung,jactivelteskt'
        arm.run_case(board, old)
        arm.run_case(board, old, shared=True)
        for what in ('clk_set_rate', 'clk_prepare', 'clk_enable', 'active', 'sleep'):
            arm.run_case(board, old, what)
        if not old:
            for what in ('clk_set_rate', 'clk_prepare', 'clk_enable'):
                arm.run_case(board, old, what, repeats=2)
            arm.run_case(board, old, 'active', -11)
            arm.run_case(board, old, 'active', -5)
            arm.run_case(board, old, 'sleep', -22)
            arm.run_case(['qcom,msm8974'], old, 'active')
        print('BASELINE' if old else 'PASS', hex(chip), 'r%02d' % rev,
              'C1 failed votes hidden, active request 0' if old else
              '14 cases, owner, consumer, rollback, retry, errors and board guard')


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('build', type=Path)
    p.add_argument('image', type=Path)
    p.add_argument('--baseline', action='store_true')
    args = p.parse_args()
    test(args.build, args.image, args.baseline)
