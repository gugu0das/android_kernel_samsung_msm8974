#!/usr/bin/env python3
"""Compare C8 and fixed ARM final NGD detach, including a rebind.
Retain the QMI, NGD and SPS paths from checks 14-20. The RX worker join,
device core, DMA, data ports, IRQ, BAM provider and ADSP are models.
"""
import argparse
from pathlib import Path

from check_ngd_cleanup import BOOT10, CTRL, RX, TX, Cleanup, Tree, sha256, trees
from check_ngd_restart import Restart
from check_ngd_sps import BAM, NPORT, PIPES, PORTS
from check_ngd_watch import RX as RX_THREAD, Startup, WR, PDEV, PM, RESOURCE


class Final(Cleanup):
    def hook(self, name, fn):
        if name == 'platform_get_resource_byname':
            def resource(*args):
                if self.retry:
                    assert not self.holds and not self.bam and self.released == [WR, CTRL]
                    self.next_probe = True
                    return 0  # stop after old owner cleanup, before new allocation
                return RESOURCE
            return Restart.hook(self, name, resource)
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
        if ptr == PORTS:
            assert not self.bam and not self.live and not self.dma
            self.teardown.append('ports')
            return 0
        if ptr in (WR, CTRL):
            self.teardown.append({WR:'wr', CTRL:'ctrl'}[ptr])
        return super().free(ptr, *args)

    def get(self, dev, *_):
        assert dev == PM and not self.holds
        self.holds = 1
        return dev

    def put_dev(self, dev, *_):
        assert dev == PM and self.holds == 1
        self.holds = 0
        return 0

    def populate_ports(self):
        # Two 128-byte ARM endpoints. First connected, second allocated
        # but disconnected. Model a previous ADSP shutdown clearing count.
        for ep in (PORTS, PORTS+128):
            h = self.new_ep()
            self.live[h] = ep
            self.put(ep,h)
            self.put(ep+32,ep+4096,ep+8192,64,0)
            self.dma[ep+32] = 64
            if ep==PORTS:
                self.put(ep+120,1)
                self.bound_events[h] = {}
                self.posts[h] = 0
        self.put(NPORT,0)

    def disconnect_ep(self, handle, *args):
        if self.live[handle] == PORTS:
            assert handle in self.bound_events and PORTS+32 in self.dma
            if self.fail_port:
                return -16
            del self.bound_events[handle]
            del self.posts[handle]
            return 0
        return super().disconnect_ep(handle,*args)

    def free_ep(self, handle, *args):
        if self.live[handle] in (PORTS,PORTS+128):
            assert handle not in self.bound_events and self.live[handle]+32 in self.dma
            del self.live[handle]
            return 0
        if self.fail_free and self.live[handle] == TX:
            assert handle not in self.bound_events
            return -16
        return super().free_ep(handle, *args)

    def free_dma(self, dev, addr, *args):
        if self.removing:
            assert not any(addr in (ep+32, ep+104) for ep in self.live.values())
        return super().free_dma(dev, addr, *args)

    def deregister_bam(self, handle, *args):
        assert not self.live and not self.dma and not self.bound_events
        assert '__arm_iounmap' not in self.teardown
        if self.fail_bam:
            return -16
        self.teardown.append('bam')
        return super().deregister_bam(handle, *args)

    def test(self, devices, dt, mode, fixed):
        self.teardown = []
        self.fail_port = mode == "port-retry"
        self.retry = self.next_probe = self.removing = False
        self.holds = 0
        self.fail_free = self.fail_bam = False
        self.begin(devices['adsp'], dt)
        # The SPS fault selector otherwise shadows QMI's error(key) method.
        del self.error
        assert self.start() == 'capability'
        if mode != 'idle':
            self.flush_jobs()
            self.connected(1)
            self.attempts = 0  # separate disconnect count from QMI attempts
            if mode.startswith(('rx', 'tx')):
                self.target = RX if mode.startswith('rx') else TX
                self.stage, self.block = 16, 1
            self.resume_path()
            del self.error
            if mode.startswith(('rx', 'tx')):
                self.retained_queue(self.retained, 1, 16)
            else:
                self.online()
            if mode == 'sleep':
                self.sleep_path()
            assert self.word(BAM) and self.word(NPORT) == 2 and self.word(PIPES) == PORTS
            if mode.startswith('port'):
                self.populate_ports()
            if mode=='adsp-down':
                assert self.shutdown()==0
                self.flush_jobs()
        pending = self.attempts
        endpoints, buffers = self.live.copy(), self.dma.copy()
        self.removing = True
        first = ['join-rx', 'free_irq', 'slim_del_controller']
        last = ['__arm_iounmap', '__arm_iounmap', 'wr', 'ctrl']
        if mode.endswith('retry'):
            self.block = 2
            self.fail_free = mode == 'free-retry'
            self.fail_bam = mode == 'bam-retry'
            assert self.step('remove', 'ngd_slim_remove', PDEV) == 'join'
            self.stopping = True
            self.result = self.step('slave')
            assert self.result == 0
            rc = self.step('remove')
            if rc == 'drain':
                if self.queued:
                    self.receive()
                rc = self.finish_drain('remove')
            assert rc < 0 and self.teardown == first and self.holds == 1
            assert self.bam and not self.released and not self.thread
            self.retry = True
            assert self.step('probe', 'ngd_slim_probe', PDEV) == rc
            assert not self.next_probe and self.holds == 1 and self.bam
            if mode.startswith(('rx','tx')):
                assert self.attempts == 3 and self.rejects == 3
                assert len(self.dma) == 2 and len(self.live) == 1
            if self.fail_port:
                assert len(self.live)==len(self.dma)==2 and len(self.bound_events)==1
                self.fail_port = False
            self.fail_free = self.fail_bam = False
            assert self.step('probe', 'ngd_slim_probe', PDEV) < 0
            assert self.next_probe and not self.holds
        else:
            self.detach()
        if fixed:
            assert not self.live and not self.dma and not self.bam
            assert not self.bound_events and not self.posts
            assert self.teardown == first + ([] if mode == 'idle' else ['bam','ports']) + last
            if mode.startswith(('rx','tx')):
                assert self.successes == 1 and self.attempts == self.rejects+1
        else:
            assert self.teardown == first+last
            assert self.attempts == pending
            assert self.live == endpoints and self.dma == buffers
            assert (self.bam, len(self.live), len(self.dma)) == (
                (False, 0, 0) if mode == 'idle' else (True, 2, 4))
        assert not self.early and not self.guards and not self.faults
        self.balanced()


def main():
    if not __debug__:
        raise RuntimeError('run with assertions enabled')
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('build', type=Path)
    ap.add_argument('boot10', type=Path)
    ap.add_argument('--before', type=Path)
    args = ap.parse_args()
    raw = args.boot10.read_bytes()
    assert sha256(raw).hexdigest() == BOOT10
    for build in (args.before, args.build):
        if not build:
            continue
        m = Final(build)
        fixed = 'msm_slim_ngd_release' in m.sym
        assert fixed == (build == args.build)
        for chip, rev, devices in trees(build, raw):
            dt = Tree((build/('arch/arm/boot/dts/qcom/msm8974-sec-jactive-r%02d.dtb'%rev)).read_bytes())
            node = '/soc/slim@fe12f000'
            dt.active(node)
            assert dt.nodes[node]['compatible'] == b'qcom,slim-ngd\0'
            cases = ['idle', 'active', 'sleep', 'rx', 'tx']
            if fixed:
                cases.extend(['rx-retry','tx-retry','free-retry','bam-retry','ports','port-retry','adsp-down'])
            for name in cases:
                m.test(devices, dt.nodes[node], name, fixed)
            print('PASS' if fixed else 'BASELINE', '%08x/r%02d'%(chip,rev), len(cases),
                  'balanced, retries before rebind' if fixed else 'nonidle left BAM, 2 EP, 4 buffers')


if __name__ == '__main__':
    main()
