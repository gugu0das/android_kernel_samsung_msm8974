#!/usr/bin/env python3
"""ARM E470S NGD client registration and ADSP restart tests.

Drive the two NGD callbacks and the linked QMI routines. Model system_wq
dispatch, external PM operations, IPC and the BAM hardware locally.
"""
import argparse
from pathlib import Path

from check_sysmon_qmi import PORT
from check_slim_qmi_rx import BASE, BOOT10, CTRL, DOWN, QMI, SlimRx, Tree, sha256, trees

NB, UP, PM = CTRL+2892, CTRL+2920, BASE+0x6a000
REF, READY, SERIAL = PM+268, CTRL+2864, CTRL+2924


class Restart(SlimRx):
    def stubs(self):
        super().stubs()
        self.hook('msm_slim_qmi_init', self.opening)
        self.hook('msm_slim_sps_exit', self.disconnect)
        self.hook('__pm_runtime_resume', self.resume)
        self.hook('__pm_runtime_idle', self.idle)

    def setup(self, props):
        super().setup(props)
        self.ssr_owner = None
        self.combined = 'ngd_adsp_work' in self.sym
        self.put(self.sym['system_wq'], PM+1024)
        self.jobs = set()
        self.starts = self.resumes = self.stops = self.completions = 0
        self.put(CTRL+1832, PM)
        self.put(REF, 1)  # pm_runtime_get_noresume at probe
        self.put(PM+276, 0)
        self.put(PM+284, 2)  # RPM_SUSPENDED
        # ARM EABI layout. Verify addresses at callback, dispatch and lock.
        self.dsp = CTRL+(2996 if self.combined else 2968)
        self.up = DOWN if self.combined else UP
        self.callbacks = ({DOWN: 'ngd_adsp_work'} if self.combined else
                          {DOWN: 'ngd_adsp_down', UP: 'ngd_adsp_up'})
        self.put(NB, self.sym['ngd_qmi_available'])
        self.put(self.dsp, self.sym['dsp_ssr_notify_cb'])
        for addr, fn in self.callbacks.items():
            self.put(addr+12, self.sym[fn])

    def lock(self, ptr, *_):
        if not self.combined or ptr != SERIAL:
            return super().lock(ptr)
        assert self.task and self.task != self.ssr_owner
        if self.ssr_owner:
            return self.stop('serial')
        assert not self.spins and not self.mutexes
        self.ssr_owner = self.task
        return 0

    def unlock(self, ptr, *_):
        if not self.combined or ptr != SERIAL:
            return super().unlock(ptr)
        assert self.ssr_owner == self.task and not self.mutexes and not self.spins
        self.ssr_owner = None
        return 0

    def opening(self, dev, master, *_):
        assert not self.ssr_owner
        assert dev == CTRL and not master
        if self.word(QMI) or self.thread or self.clients:
            return self.stop('overlap')
        self.starts += 1

    def disconnect(self, ctrl, full, *_):
        assert ctrl == CTRL and not full and CTRL+2584 in self.mutexes
        assert not self.combined or self.ssr_owner == 'shutdown'
        self.stops += 1
        return 0

    def complete(self, addr, *_):
        if addr == READY:
            assert self.word(QMI) in self.clients
            assert not self.combined or self.ssr_owner == self.task
            self.completions += 1
            return 0
        return super().complete(addr)

    def resume(self, dev, flags, *_):
        assert dev == PM and not flags and self.completions == self.resumes+1
        self.resumes += 1
        return 0

    def idle(self, dev, flags, *_):
        assert dev == PM and flags == 5 and self.word(REF)
        self.put(REF, self.word(REF)-1)
        return 0

    def read_event(self, port, src, out, length):
        if port != PORT:
            return super().read_event(port, src, out, length)
        assert self.bound
        if not self.messages:
            return -42
        cmd, index = self.messages.pop(0)
        msg = self.reserve('control', 20)
        self.put(msg, cmd, self.service, self.instance, 100+index, 200+index)
        self.put(out, msg)
        self.put(length, 20)
        return 0

    def submit(self, cpu, queue, work, *_):
        assert queue == self.word(self.sym['system_wq'])
        assert self.word(work+12) == self.sym[self.callbacks[work]]
        if work in self.jobs:
            return 0
        self.jobs.add(work)
        return 1

    def arrive(self):
        return self.step('arrival', 'ngd_qmi_available', NB, 2, 0)

    def shutdown(self):
        return self.step('shutdown', 'dsp_ssr_notify_cb', self.dsp, 0, 0)

    def dispatch(self, job):
        self.jobs.remove(job)
        name = self.callbacks[job]
        assert name not in self.suspended  # one work item cannot run twice
        return self.step(name, name, job)

    def run_jobs(self):
        # Kthread flush waits for pending RX and its marker in FIFO order.
        while self.jobs:
            job, = self.jobs
            rc = self.dispatch(job)
            while rc == 'drain':
                if self.queued:
                    self.receive()
                rc = self.finish_drain(self.callbacks[job])
            assert isinstance(rc, int), rc
        assert not self.suspended and not self.ssr_owner
        assert not self.combined or self.word(UP) == 0  # ssr_events
        self.balanced()

    def connected(self, count, refs=0):
        assert self.completions == self.resumes == count
        assert self.word(REF) == refs, (self.word(REF), refs)
        assert len(self.clients) == 1 and self.thread == 'running'
        h = self.word(QMI)
        self.linked(h)
        assert self.word(QMI+4) and h not in self.destroyed_handles
        self.deliver()
        self.receive()
        return h

    def first(self, props):
        self.setup(props)
        assert self.arrive() == 0 and self.arrive() == 0
        assert self.jobs == {self.up}
        self.run_jobs()
        assert self.starts == 1
        return self.connected(1)

    def retire(self):
        count = self.stops
        assert self.shutdown() == 0 and self.stops == count+1
        self.run_jobs()
        self.finished_rx()

    def registration(self, props):
        self.setup(props)
        self.in_monitor = True
        self.fail = 'array'
        assert self.call('ngd_notify_slaves', CTRL) == -12 and self.hit == 1
        # The empty shared service record belongs to the QMI registry.
        self.callback = 'ngd_qmi_available'
        assert not self.jobs and self.state() == ([], [], [])
        self.fail = None
        assert self.call('ngd_notify_slaves', CTRL) == 0
        assert self.state()[1] == [NB-60]
        self.run_jobs()
        h = self.connected(1)
        self.signal(4, 0)  # existing address is filtered by common QMI
        assert not self.jobs
        self.signal(4, 1)  # a distinct address generates a second ARRIVE
        assert self.jobs == {self.up}
        if not self.combined:
            assert self.dispatch(UP) == 'overlap'
            return
        self.run_jobs()
        assert self.connected(1) == h and self.starts == 1
        self.retire()
        self.signal(5, 0)
        self.signal(5, 1)
        assert not self.jobs
        self.signal(4, 0)
        self.run_jobs()
        assert self.connected(2) != h
        self.retire()
        assert self.call('qmi_svc_event_notifier_unregister', 0x301, 1, 0, NB) == 0
        assert not self.state()[1]
        self.signal(4, 1)
        assert not self.jobs
        self.balanced()

    def notifier_retry(self, props):
        # Keep the same real service notifier through a failed selection.
        self.setup(props)
        self.in_monitor = True
        self.callback = 'ngd_qmi_available'
        self.fault = 'select'
        assert self.call('ngd_notify_slaves', CTRL) == 0
        self.run_jobs()
        self.finished_rx()
        assert self.starts == 1 and not self.resumes and self.word(REF) == 1
        self.retire()
        self.signal(5, 0)
        assert self.state() == ([], [NB-60], []) and not self.jobs
        self.fault = None
        self.signal(4, 0)
        self.run_jobs()
        self.connected(1, refs=int(not self.combined))
        assert self.starts == 2 and self.state()[1] == [NB-60]
        self.retire()
        self.signal(5, 0)
        assert self.call('qmi_svc_event_notifier_unregister', 0x301, 1, 0, NB) == 0
        assert self.state() == ([], [], []) and not self.jobs

    def duplicate(self, props):
        h = self.first(props)
        assert self.arrive() == 0
        if not self.combined:
            # Stop on entry, before any second worker is initialized.
            assert self.dispatch(UP) == 'overlap'
            return
        self.run_jobs()
        assert self.connected(1) == h and self.starts == 1
        self.retire()

    def arriving_during_close(self, props):
        h = self.first(props)
        self.deliver()  # RX pending
        assert self.shutdown() == 0
        assert self.dispatch(DOWN) == 'drain' and self.queued
        assert self.arrive() == 0
        if not self.combined:
            assert self.dispatch(UP) == 'overlap'
            return
        assert self.jobs == {DOWN} and self.starts == 1
        self.receive()
        assert isinstance(self.finish_drain(self.callbacks[DOWN]), int)
        self.run_jobs()
        assert self.destroyed_handles == [h] and self.starts == 2
        assert self.connected(2) != h
        self.retire()

    def retry(self, props, fault):
        self.setup(props)
        self.fault = fault
        assert self.arrive() == 0
        self.run_jobs()
        assert self.starts == 1 and self.completions == self.resumes == 0
        self.finished_rx()
        assert self.word(REF) == 1
        self.retire()
        # The failed registration still owns the original PM reference.
        extra = int(not self.combined)
        assert self.word(REF) == 1+extra
        self.fault = None
        assert self.arrive() == 0
        self.run_jobs()
        assert self.starts == 2
        self.connected(1, refs=extra)
        self.retire()
        assert self.word(REF) == 1+extra

    def sequential(self, props):
        self.first(props)
        for i in range(3):
            self.retire()
            assert self.word(REF) == 1 and self.arrive() == 0
            self.run_jobs()
            self.connected(i+2)
        self.retire()
        assert self.starts == len(self.destroyed_handles) == 4

    def coalesced(self, props, last_up):
        h = self.first(props)
        assert self.shutdown() == self.arrive() == 0
        if not last_up:
            assert self.shutdown() == 0
        assert self.jobs == {DOWN} and self.word(REF) == 1
        self.run_jobs()
        assert self.destroyed_handles == [h]
        if not last_up:
            self.finished_rx()
            assert self.starts == 1 and self.arrive() == 0
            self.run_jobs()
        self.connected(2)
        self.retire()

    def in_selection(self, props, closing, replace=False, timeout=False):
        self.setup(props)
        self.wait_select = True
        assert self.arrive() == 0 and self.dispatch(self.up) == 'select'
        first = self.word(QMI)
        assert first in self.clients
        if closing:
            # Shutdown must not wait for the outstanding selection response.
            assert self.shutdown() == 0 and self.stops == 1
            assert self.word(REF) == 1 and self.jobs == {DOWN}
            if replace:
                assert self.arrive() == 0
        else:
            assert self.arrive() == 0 and self.jobs == {self.up}
        self.fault = 'select' if timeout else None
        job = self.callbacks[self.up]
        rc = self.step(job)
        if closing:
            assert rc == 'drain' and self.resumes == self.completions == 0
            rc = self.finish_drain(job)
            assert self.destroyed_handles == [first]
            assert not self.thread and self.word(REF) == 1
        assert isinstance(rc, int)
        self.fault = None
        self.run_jobs()
        if closing and not replace:
            self.finished_rx()
            assert self.word(REF) == 1 and self.arrive() == 0
            self.run_jobs()
        current = self.connected(1)
        assert (current != first) == closing
        assert self.starts == 1+int(closing)
        self.retire()

    def check(self, props, old):
        assert ('ngd_adsp_work' in self.sym) != old
        self.registration(props)
        self.notifier_retry(props)
        self.sequential(props)
        self.duplicate(props)
        self.arriving_during_close(props)
        for fault in ('handle', 'alloc', 'missing', 'reset', 'select'):
            self.retry(props, fault)
        if not old:
            for state in (False, True):
                self.coalesced(props, state)
                self.in_selection(props, state)
                self.in_selection(props, True, replace=True, timeout=state)


def main():
    if not __debug__:
        raise RuntimeError('Run without Python optimization to enable assertions')
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('build', type=Path)
    parser.add_argument('boot10', type=Path)
    parser.add_argument('--before', type=Path, help='check 15 Kbuild output')
    args = parser.parse_args()
    boot = args.boot10.read_bytes()
    assert sha256(boot).hexdigest() == BOOT10
    for old, build in ((True, args.before), (False, args.build)):
        if not build:
            continue
        config = (build/'.config').read_text().splitlines()
        assert all('CONFIG_'+item+'=y' in config for item in
                   ('MSM_QMI_INTERFACE', 'SLIMBUS_MSM_NGD', 'PM_RUNTIME', 'SMP'))
        m = Restart(build)
        for chip, rev, devices in trees(build, boot):
            dt = build/f'arch/arm/boot/dts/qcom/msm8974-sec-jactive-r{rev:02d}.dtb'
            tree = Tree(dt.read_bytes())
            path = '/soc/slim@fe12f000'
            tree.active(path)
            assert tree.nodes[path]['compatible'] == b'qcom,slim-ngd\0'
            m.check(devices['adsp'], old)
            print('BASELINE' if old else 'PASS', hex(chip), f'r{rev:02d}',
                  '10 cases, duplicate init, overlap, surplus PM reference' if old else
                  '16 cases, serialized client, balanced retry, no queued jobs')


if __name__ == '__main__':
    main()
