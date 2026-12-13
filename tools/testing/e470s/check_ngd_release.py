#!/usr/bin/env python3
"""Characterize final NGD detach on C8. This is a baseline, not a fix.
Retain the QMI, NGD and SPS paths from checks 14-20. The RX worker join,
device core, DMA, data ports, IRQ, BAM provider and ADSP are models.
"""
import argparse
from pathlib import Path

from check_ngd_cleanup import BOOT10, CTRL, RX, TX, Cleanup, Tree, sha256, trees
from check_ngd_restart import Restart
from check_ngd_sps import BAM, NPORT, PIPES, PORTS
from check_ngd_watch import RX as RX_THREAD, Startup, WR


class Final(Cleanup):
    def hook(self, name, fn):
        if name in ('free_irq', 'slim_del_controller', '__arm_iounmap'):
            def stamp(*args):
                self.teardown.append(name)
                return 0
            return Restart.hook(self, name, stamp)
        return super().hook(name, fn)

    def begin(self, *args):
        # QMI begin(handle, service, version, instance) and SPS begin(props, dt).
        if len(args) == 4:
            return Startup.begin(self, *args)
        return super().begin(*args)

    def array(self, size, *args):
        if size == 256 and self.bam:
            return super().array(size, *args)
        return Startup.array(self, size, *args)

    def stop_thread(self, task, *args):
        if task == RX_THREAD:
            self.teardown.append('join-rx')
        return super().stop_thread(task, *args)

    def free(self, ptr, *args):
        if ptr in (WR, CTRL, PORTS):
            self.teardown.append({WR:'wr', CTRL:'ctrl', PORTS:'ports'}[ptr])
        return super().free(ptr, *args)

    def test(self, devices, dt, mode):
        self.teardown = []
        self.begin(devices['adsp'], dt)
        # The SPS fault selector otherwise shadows QMI's error(key) method.
        del self.error
        assert self.start() == 'capability'
        if mode != 'idle':
            self.flush_jobs()
            self.connected(1)
            self.attempts = 0  # separate disconnect count from QMI attempts
            if mode in ('rx', 'tx'):
                self.target = RX if mode == 'rx' else TX
                self.stage, self.block = 16, 1
            self.resume_path()
            del self.error
            if mode in ('rx', 'tx'):
                self.retained_queue(self.retained, 1, 16)
            else:
                self.online()
            if mode == 'sleep':
                self.sleep_path()
            assert self.word(BAM) and self.word(NPORT) == 2 and self.word(PIPES) == PORTS
        pending = self.attempts
        endpoints, buffers = self.live.copy(), self.dma.copy()
        self.detach()
        assert self.teardown == ['join-rx', 'free_irq', 'slim_del_controller',
                                 '__arm_iounmap', '__arm_iounmap', 'wr', 'ctrl'], self.teardown
        assert self.attempts == pending
        assert self.live == endpoints and self.dma == buffers
        assert (self.bam, len(self.live), len(self.dma)) == (
            (False, 0, 0) if mode == 'idle' else (True, 2, 4))
        assert not self.early and not self.guards and not self.faults


def main():
    if not __debug__:
        raise RuntimeError('run with assertions enabled')
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('build', type=Path)
    ap.add_argument('boot10', type=Path)
    args = ap.parse_args()
    raw = args.boot10.read_bytes()
    assert sha256(raw).hexdigest() == BOOT10
    m = Final(args.build)
    for chip, rev, devices in trees(args.build, raw):
        dt = Tree((args.build/('arch/arm/boot/dts/qcom/msm8974-sec-jactive-r%02d.dtb'%rev)).read_bytes())
        node = '/soc/slim@fe12f000'
        dt.active(node)
        assert dt.nodes[node]['compatible'] == b'qcom,slim-ngd\0'
        for name in ('idle', 'active', 'sleep', 'rx', 'tx'):
            m.test(devices, dt.nodes[node], name)
        print('BASELINE %08x/r%02d idle clean, active/suspended/pending RX/TX retain BAM, 2 EP, 4 buffers' % (chip,rev))


if __name__ == '__main__':
    main()
