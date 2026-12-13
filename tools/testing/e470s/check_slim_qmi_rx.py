#!/usr/bin/env python3
"""Exercise SLIMbus QMI receive work across close and failed selection on ARM.

The linked kernel handles the QMI event, client callback, receive, init and
shutdown paths, including queue insertion and the flush barrier. Model the
IPC port as empty and control worker scheduling.
Stop at the lifetime boundary on the old build, never run a retired client.
"""
import argparse
from pathlib import Path

from check_driver_image import Tree
from check_qmi_connect import (BASE, BOOT10, CTRL, HANDLE_SIZE, LOCK, Connection,
                               sha256, trees)

QMI, WORK, WORKER = CTRL+2752, CTRL+2792, CTRL+2832
EVENT, NOTIFY_LOCK = BASE+0x68000, 68
HEAD, DEVICES, DOWN = WORKER+16, CTRL+588, CTRL+2904


class SlimRx(Connection):
    def hook(self, name, fn):
        if name not in ('__init_kthread_worker', 'flush_kthread_worker'):
            super().hook(name, fn)

    def stubs(self):
        super().stubs()
        self.hook('queue_kthread_work', self.enqueue)
        self.hook('wait_for_completion', self.drain)

    def setup(self, props):
        self.reset(props)
        self.service, self.instance = 0x301, 1
        self.u.mem_write(CTRL, bytes(4096))
        self.put(CTRL+448, 1)
        self.held = None
        self.put(DEVICES, DEVICES, DEVICES)  # no attached devices
        self.wait_select = self.wait_rx = False
        self.busy = self.has_event = False
        self.barrier = None
        self.enqueues = self.reads = self.notices = 0
        self.destroyed_handles = []
        self.sync = []
        self.wait_lookup = self.wait_enqueue = False

    def alloc(self, cache, flags, size, unused):
        if self.fault == 'handle' and size == HANDLE_SIZE:
            return 0
        return super().alloc(cache, flags, size, unused)

    def spin(self, addr, *_):
        if self.clients and addr == next(iter(self.clients))+NOTIFY_LOCK:
            if addr in self.spins:
                assert self.task == 'close' and 'notice' in self.suspended
                return self.stop('notify lock')
            self.sync.append('notify' if self.has_event else 'owner')
        if addr == WORKER:  # queue lock nests inside notify_lock
            assert addr not in self.spins
            self.spins.add(addr)
            return 0x80
        return super().spin(addr)

    def lookup(self, *args):
        if self.wait_lookup:
            self.wait_lookup = False
            return self.stop('lookup')
        return super().lookup(*args)

    def send(self, handle, *args):
        if self.wait_select:
            self.wait_select = False
            return self.stop('select')
        return super().send(handle, *args)

    def deliver(self, pause=False):
        # A DATA event as passed from the QMI port workqueue.
        handle, = self.clients
        assert not self.has_event and not self.mutexes and not self.spins
        self.has_event = True
        self.put(EVENT, 1, 0, 0, handle)
        if pause:
            self.wait_enqueue = True
            assert self.step('notice', 'qmi_notify_event_worker', EVENT+16) == 'enqueue'
            assert self.has_event and not self.queued
        else:
            self.call('qmi_notify_event_worker', EVENT+16)
            assert not self.has_event

    @property
    def queued(self):
        return WORK in self.nodes(HEAD, 0)

    def enqueue(self, worker, work, *_):
        assert worker == WORKER and self.thread == 'running'
        if work != WORK:
            assert not self.spins and not self.mutexes and not self.barrier
            assert self.word(work+8) == self.sym['kthread_flush_work_fn']
            self.barrier = work
            return
        handle, = self.clients
        assert self.word(WORK+8) == self.sym['msm_slim_qmi_recv_msg']
        assert self.has_event
        assert self.mutexes == {handle+LOCK} and self.spins == {handle+NOTIFY_LOCK}
        if self.wait_enqueue:
            self.wait_enqueue = False
            return self.stop('enqueue')
        self.notices += 1
        if not self.queued:
            self.enqueues += 1
        # Let queue_kthread_work() insert or coalesce the job.

    def recv(self, handle, *_):
        assert self.busy and handle in self.clients and not self.spins
        if self.wait_rx:
            self.wait_rx = False
            self.held = handle
            return self.stop('receiving')
        if self.held is not None:
            assert self.held == handle
        # Continue into the real qmi_recv_msg() and its mutex.
        self.held = None

    def read_event(self, port, *_):
        handle = self.ports[port]
        assert self.busy and self.mutexes == {handle+LOCK}
        assert self.word(handle+8) == port
        self.reads += 1
        return -42  # -ENOMSG

    def free(self, ptr, *args):
        if ptr == EVENT:
            assert self.has_event and not self.mutexes and not self.spins
            self.has_event = False
            return 0
        if ptr in self.clients:
            assert not self.spins and not self.mutexes
            if self.busy or self.queued:
                return self.stop('early free')
            self.destroyed_handles.append(ptr)
        return super().free(ptr, *args)

    def pop(self, work):
        # Model list_del_init() at dispatch in kthread_worker_fn.
        assert self.nodes(HEAD, 0)[0] == work and self.word(work+36) == WORKER
        following = self.word(work)
        self.put(HEAD, following)
        self.put(following+4, HEAD)
        self.put(work, work, work)

    def complete(self, addr, *_):
        assert addr == self.barrier+40 and not self.completed
        self.completed = True
        return 0

    def drain(self, addr, *_):
        assert addr == self.barrier+40 and not self.spins and not self.mutexes
        if not self.completed:
            assert self.nodes(HEAD, 0)[-1] == self.barrier
            return self.stop('drain')
        assert not self.busy and not self.nodes(HEAD, 0)
        self.barrier, self.completed = None, False
        self.thread = 'flushed'
        return 0

    def finish_drain(self, task):
        assert not self.busy and self.nodes(HEAD, 0) == [self.barrier]
        self.pop(self.barrier)
        self.call('kthread_flush_work_fn', self.barrier)
        assert self.completed
        return self.step(task)

    def receive(self, suspend=False):
        if self.busy:
            assert self.held and not suspend
            rc = self.step('rx')
        else:
            assert self.queued
            self.pop(WORK)
            self.busy = True
            self.wait_rx = suspend
            if suspend:
                rc = self.step('rx', 'msm_slim_qmi_recv_msg', WORK)
            else:
                # A new synchronous job must not reuse the paused close stack.
                rc = self.call('msm_slim_qmi_recv_msg', WORK)
        self.balanced()
        if suspend:
            assert rc == 'receiving' and self.held == self.word(QMI)
        else:
            assert isinstance(rc, int) and self.held is None
            self.busy = False

    def start_close(self):
        # Check 16 drives the combined worker, including its event flags.
        # Keep testing the standalone receive teardown at its direct entry.
        if 'ngd_adsp_work' in self.sym:
            return self.step('close', 'msm_slim_qmi_exit', CTRL)
        return self.step('close', 'ngd_adsp_down', DOWN)

    def start_case(self, props, failed, state):
        self.setup(props)
        self.fault = 'select' if failed else None
        self.wait_select = failed
        assert self.step('close', 'msm_slim_qmi_init', CTRL, 0) == (
            'select' if failed else 0)
        handle = self.word(QMI)
        self.linked(handle)
        if state == 'callback':
            # Exit competes with an in-flight notification before queue insertion.
            self.deliver(pause=True)
            assert self.start_close() == 'notify lock'
            assert self.word(QMI) == handle and not self.barrier
            self.step('notice')
            self.balanced()
            assert self.queued and not self.has_event
            return handle, self.step('close')
        if state != 'idle':
            self.deliver()
            assert self.queued
        if state in ('running', 'requeued'):
            self.receive(suspend=True)
        if state == 'requeued':
            self.deliver()
            self.deliver()
            assert self.queued and self.enqueues == 2 and self.notices == 3
        rc = self.step('close') if failed else self.start_close()
        return handle, rc

    def finished_rx(self):
        assert not self.word(QMI) and not self.word(QMI+4)
        assert not self.queued and not self.busy and not self.has_event
        assert not self.suspended and self.held is None
        assert len(set(self.destroyed_handles)) == len(self.destroyed_handles)
        self.clean_clients([])

    def restart(self):
        # A second exit is a no-op. Reuse the controller with a new handle.
        self.call('msm_slim_qmi_exit', CTRL)
        self.finished_rx()
        self.fault = None
        assert self.call('msm_slim_qmi_init', CTRL, 0) == 0
        handle = self.word(QMI)
        assert handle not in self.destroyed_handles
        self.linked(handle)
        count = self.reads
        self.deliver()
        self.receive()
        assert self.reads == count+1
        assert self.step('exit', 'msm_slim_qmi_exit', CTRL) == 'drain'
        self.finish_drain('exit')
        assert self.destroyed_handles[-1] == handle
        self.finished_rx()

    def close_case(self, props, old, failed, state):
        handle, rc = self.start_case(props, failed, state)
        if old and state != 'idle':
            assert rc == 'early free'
            assert self.word(QMI) == (0 if failed else handle)
            if self.busy:
                assert self.held == handle
            # Stop before free. A queued-only job after failed selection
            # sees a cleared pointer, unlike an already running receiver.
            return
        assert rc == 'drain', (rc, self.sync)
        if old:
            assert handle not in self.clients
        else:
            assert self.word(QMI) == handle and handle in self.clients
            assert self.sync.count('owner') == 2 and self.sync[-1] == 'owner'
            # A real QMI callback during flush may no longer enqueue.
            notices = self.notices
            self.deliver()
            assert self.notices == notices and self.sync[-1] == 'notify'
            if self.busy:
                self.receive()
            if self.queued:
                self.receive()
            assert self.reads == self.enqueues == {
                'idle': 0, 'pending': 1, 'running': 1, 'requeued': 2, 'callback': 1}[state]
            self.deliver()
            assert self.notices == notices and not self.queued
        rc = self.finish_drain('close')
        assert isinstance(rc, int) and (not failed or rc == -110)
        assert self.destroyed_handles == [handle]
        self.finished_rx()
        self.restart()

    def early_case(self, props, old, fault):
        self.setup(props)
        self.fault = fault
        self.wait_lookup = fault == 'missing'
        rc = self.step('init', 'msm_slim_qmi_init', CTRL, 0)
        if fault == 'handle':
            assert rc == 'drain' and self.finish_drain('init') == -12
            assert not self.destroyed_handles
        else:
            assert rc == 'lookup' and not self.word(QMI)
            self.deliver()
            assert self.queued == old
            rc = self.step('init')
            if old:
                assert rc == 'early free' and self.queued and not self.word(QMI)
                return
            assert rc == 'drain' and self.finish_drain('init') == -19
            assert not self.notices and len(self.destroyed_handles) == 1
        self.finished_rx()
        self.restart()

    def check(self, props, old):
        for failed in (False, True):
            for state in ('idle', 'pending', 'running', 'requeued'):
                self.close_case(props, old, failed, state)
        if not old:
            self.close_case(props, old, False, 'callback')
        for fault in ('handle', 'missing'):
            self.early_case(props, old, fault)


def main():
    if not __debug__:
        raise RuntimeError('Run without Python optimization to enable assertions')
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('build', type=Path)
    parser.add_argument('boot10', type=Path)
    parser.add_argument('--before', type=Path, help='check 14 Kbuild output')
    args = parser.parse_args()
    boot = args.boot10.read_bytes()
    assert sha256(boot).hexdigest() == BOOT10
    for old, build in ((True, args.before), (False, args.build)):
        if not build:
            continue
        config = (build/'.config').read_text().splitlines()
        assert 'CONFIG_MSM_QMI_INTERFACE=y' in config and 'CONFIG_SLIMBUS_MSM_NGD=y' in config
        m = SlimRx(build)
        for chip, rev, devices in trees(build, boot):
            dt = build/f'arch/arm/boot/dts/qcom/msm8974-sec-jactive-r{rev:02d}.dtb'
            tree = Tree(dt.read_bytes())
            path = '/soc/slim@fe12f000'
            tree.active(path)
            assert tree.nodes[path]['compatible'] == b'qcom,slim-ngd\0'
            m.check(devices['adsp'], old)
            print('BASELINE' if old else 'PASS', hex(chip), f'r{rev:02d}',
                  '10 cases, early release observed' if old else
                  '11 cases, drained, closed and restarted')


if __name__ == '__main__':
    main()
