#!/usr/bin/env python3
"""Check NGD notifier startup using the linked jactivelteskt ARM kernel.

Run probe, the slave thread, QMI service discovery, callbacks and restart
work. Model scheduling, subsystem registration, the bus and PM locally.
"""
import argparse
from pathlib import Path

from check_ssr_probe import END
from check_ngd_restart import (BASE, BOOT10, CTRL, DOWN, NB, PM, QMI, REF, UP,
                                Restart, Tree, sha256, trees)

WAIT, PENDING, WATCH = QMI+12, QMI+36, 4
RECONF, STATE, PACKET = CTRL+2680, CTRL+2712, BASE+0x76000
ERRORS = {'qmi-wq': -12, 'port': -12, 'service': -14, 'array': -12,
          'addr1': -12, 'addr2': -12}
PDEV, NODE, RESOURCE = PM-16, BASE+0x6b000, BASE+0x6c000
RX, SLAVE, SUBSYS, WR = [BASE+i*4096 for i in range(109, 113)]


class Startup(Restart):
    def hook(self, name, fn):
        fixed = {'free_irq': lambda *_: 0,
                 'request_threaded_irq': lambda *_: 0,
                 'platform_get_resource_byname': lambda *_: RESOURCE,
                 'dev_get_drvdata': lambda *_: CTRL,
                 'of_property_read_u32_array': self.property_u32,
                 'of_property_read_string': lambda *_: -22,
                 'of_find_property': lambda *_: 0,
                 'kthread_should_stop': lambda *_: int(self.stopping)}
        super().hook(name, fixed.get(name, fn))

    def stubs(self):
        super().stubs()
        self.hook('of_machine_is_compatible', lambda name, *_:
                  int(self.string(name) == 'samsung,jactivelteskt'))
        self.hook('subsys_notif_register_notifier', self.subscribe)
        for name in ('ipc_log_context_create', 'sysfs_create_file',
                     '__pm_runtime_use_autosuspend', 'pm_runtime_set_autosuspend_delay',
                     '__pm_runtime_set_status', 'pm_runtime_enable'):
            self.hook(name, lambda *_: 0)
        self.hook('slim_add_numbered_controller', self.add_bus)
        self.hook('__arm_ioremap', lambda *_: RESOURCE+512)
        self.hook('qmi_svc_event_notifier_register', self.registering)
        self.hook('qmi_svc_event_notifier_unregister', self.unregistering)
        self.hook('subsys_notif_unregister_notifier', self.unsubscribe)
        self.hook('prepare_to_wait', self.prepare)
        self.hook('finish_wait', self.finish)
        self.hook('schedule_timeout', self.sleep)
        self.hook('ngd_xfer_msg', self.respond)
        for name in ('uncached_logk', 'msm_slim_sps_init', 'msm_slim_connect_endp'):
            self.hook(name, lambda *_: 0)
        self.hook('schedule', lambda *_: self.sleep(0))
        self.hook('__wake_up', self.wake_wait)
        for name in ('sysfs_remove_file', '__pm_runtime_disable',
                     'slim_del_controller', '__arm_iounmap'):
            self.hook(name, lambda *_: 0)
        for name in ('of_register_slim_devices', 'slim_ctrl_add_boarddevs',
                     'slim_framer_booted'):
            self.hook(name, lambda ctrl, *_, op=name: self.enumerate_bus(op, ctrl))

    def prepare(self, queue, waiter, state, *_):
        assert queue == WAIT and self.task == 'slave' and state == 2
        assert self.waiter in (None, waiter)
        self.waiter = waiter
        return 0

    def finish(self, queue, waiter, *_):
        assert queue == WAIT and waiter == self.waiter
        self.waiter = None
        return 0

    def sleep(self, delay, *_):
        assert self.waiter and self.task == 'slave'
        assert not self.spins and not self.mutexes
        # HZ=100. Model a timeout, an explicit wake or a spurious wake.
        reason = {0: 'capability', 1: 'delay', 0x7fffffff: 'power'}[delay]
        if self.parked:
            assert self.parked == reason
            self.parked = None
            return 0 if reason == 'delay' and not self.wakes else delay
        self.parked = reason
        return self.stop(reason)

    def wake_wait(self, queue, *_):
        assert queue == WAIT and self.task in ('powerup', 'packet')
        if self.task == 'packet':
            self.ready_wakes += 1
        else:
            self.wakes += 1
        return 0

    def respond(self, ctrl, txn, *_):
        assert ctrl == CTRL and self.task == 'packet'
        assert self.word(txn) & 255 == 8
        self.responses += 1
        return self.reply

    def packet(self, state, reply=0):
        self.reply = reply
        self.put(STATE, state)
        self.put(PACKET, (6 << 5) | 8, 0)  # MASTER_CAPABILITY
        rc = self.step('packet', 'ngd_slim_rx', CTRL, PACKET)
        assert isinstance(rc, int)

    def complete(self, addr, *_):
        if addr == WAIT:  # 16 used a counted completion
            assert self.task == 'packet'
            self.ready_wakes += 1
            self.put(WAIT, self.word(WAIT)+1)
            return 0
        if addr == RECONF:
            assert self.task == 'packet'
            self.reconfigs += 1
            return 0
        return super().complete(addr)

    def drain(self, addr, *_):
        if addr == WAIT and self.task == 'slave':
            if not self.word(WAIT):
                return self.stop('capability')
            self.put(WAIT, self.word(WAIT)-1)
            return 0
        return super().drain(addr)

    def enumerate_bus(self, op, ctrl):
        assert self.task == 'slave' and ctrl == CTRL
        self.bus.append(op)
        return 0

    def unsubscribe(self, handle, nb, *_):
        assert self.subscribed and handle == SUBSYS and nb == self.dsp
        self.subscribed = False
        return 0

    def stop_thread(self, task, *_):
        if task == SLAVE:
            assert not self.subscribed and not self.joined
            if 'slave' in self.suspended:
                return self.stop('join')
            self.joined = True
            return self.result
        if task == RX:  # separate hardware receive thread is a stub
            assert self.joined and self.cancelled
            return 0
        return super().stop_thread(task)

    def unregistering(self, service, version, instance, nb):
        assert (service, version, instance, nb) == (0x301, 1, 0, NB)
        assert self.joined and self.state()[1] == [NB-60]
        self.unregistrations += 1

    def cancel(self, work, *_):
        assert work == DOWN and self.joined and not self.state()[1]
        assert not self.cancelled and not self.ssr_owner
        self.cancelled = True
        pending = work in self.jobs
        self.jobs.discard(work)
        return int(pending)

    def free(self, ptr, *_):
        if ptr in (CTRL, WR):
            assert self.cancelled and not self.jobs and not self.clients
            self.released.append(ptr)
            return 0
        return super().free(ptr)

    def property_u32(self, node, name, dest, count):
        assert node == NODE and count == 1
        self.put(dest, int.from_bytes(self.dt[self.string(name)], 'big'))
        return 0

    def add_bus(self, ctrl, *_):
        assert ctrl == CTRL and self.word(CTRL+448) == 1
        self.put(CTRL+588, CTRL+588, CTRL+588)
        return 0

    def subscribe(self, name, nb, *_):
        assert self.string(name) == 'adsp' and nb == self.dsp
        assert self.word(nb) == self.sym['dsp_ssr_notify_cb']
        self.subscribed = True
        return SUBSYS

    def registering(self, service, version, instance, nb):
        assert self.task == 'slave' and nb == NB
        assert (service, version, instance) == (0x301, 1, 0)
        if self.pause_register:
            self.pause_register = False
            return self.stop('register')
        self.addr_attempts = 0
        self.calls += 1

    def alloc(self, cache, flags, size, unused):
        if self.task == 'probe':
            ctrl_bytes = 3040 if 'msm_slim_ngd_release' in self.sym else 3032
            return {ctrl_bytes: CTRL, 128: WR}[size]
        return super().alloc(cache, flags, size, unused)

    def start_thread(self, fn, data, *args):
        if self.task == 'probe':
            assert data == CTRL
            task = {self.sym['ngd_slim_rx_msgq_thread']: RX,
                    self.sym['ngd_notify_slaves']: SLAVE}[fn]
            assert task not in self.created
            self.created[task] = fn
            return task
        return super().start_thread(fn, data, *args)

    def wake(self, task, *_):
        if task in self.created:
            self.awake.add(task)
            return 1
        return super().wake(task)

    def prepare_probe(self, props, dt):
        self.setup(props)
        self.dt = dt
        self.in_monitor = True
        self.callback = 'ngd_qmi_available'
        self.stopping = self.subscribed = False
        self.ready_wakes = self.responses = self.reconfigs = 0
        self.calls = self.wakes = self.unregistrations = 0
        self.joined = self.cancelled = self.pause_register = False
        self.waiter = self.parked = None
        self.released, self.bus = [], []
        self.created, self.awake = {}, set()
        self.u.mem_write(CTRL, bytes(4096))
        self.put(REF, 0)
        self.put(PM+376, NODE)
        self.put(RESOURCE, 1, 4095)

    def probe(self, props, dt):
        self.prepare_probe(props, dt)
        assert self.step('probe', 'ngd_slim_probe', PDEV) == 0
        assert self.awake == {RX, SLAVE} and self.subscribed and not self.calls
        assert self.word(QMI+8) == SLAVE and self.word(REF) == 1
        assert self.word(NB) == self.sym['ngd_qmi_available']
        assert self.word(DOWN+12) == self.sym['ngd_adsp_work']
        self.balanced()

    def powerup(self):
        assert self.subscribed
        assert self.step('powerup', 'dsp_ssr_notify_cb', self.dsp, 3, 0) == 0

    def start(self):
        # ARM thread_info.task for check 16's set_current_state().
        assert not self.suspended
        self.put(((END-0x8000-1) & ~8191)+12, SLAVE)
        assert self.created[SLAVE] == self.sym['ngd_notify_slaves']
        return self.step('slave', 'ngd_notify_slaves', CTRL)

    def flush_jobs(self):
        # Unlike check 16, the slave remains alive in its own ARM context.
        while self.jobs:
            job, = self.jobs
            rc = self.dispatch(job)
            while rc == 'drain':
                if self.queued:
                    self.receive()
                rc = self.finish_drain(self.callbacks[job])
            assert isinstance(rc, int), rc
        assert set(self.suspended) == {'slave'} and not self.ssr_owner
        assert self.word(UP) in (0, WATCH)
        self.balanced()

    def detach(self, result=0):
        assert self.step('remove', 'ngd_slim_remove', PDEV) == 'join'
        self.stopping = True
        self.result = self.step('slave')
        assert self.result == result and not self.waiter and not self.parked
        assert not self.word(UP) & WATCH
        rc = self.step('remove')
        if rc == 'drain':
            if self.queued:
                self.receive()
            rc = self.finish_drain('remove')
        assert rc == 0 and self.released == [WR, CTRL]
        assert self.unregistrations == int(not result)
        assert not self.state()[1] and not self.jobs and not self.thread
        if self.bound:
            self.signal(4, 2)
            assert not self.jobs
        if self.starts:
            self.finished_rx()
        self.balanced()

    def verify_client(self, attempts, wakes):
        assert self.calls == attempts and self.wakes == wakes
        assert self.state()[1] == [NB-60] and self.jobs == {DOWN}
        self.flush_jobs()
        first = self.connected(1)
        self.powerup()
        self.powerup()
        assert self.wakes == wakes and not self.word(UP)
        assert not self.bus and not self.word(PENDING)
        self.signal(4, 0)
        assert not self.jobs and self.starts == 1 and self.calls == attempts
        assert self.shutdown() == 0
        self.flush_jobs()
        assert self.destroyed_handles == [first]
        for index in range(len(self.state()[2])):
            self.signal(5, index)
        self.powerup()
        self.signal(4, 0)
        self.flush_jobs()
        assert self.connected(2) != first and self.starts == 2
        assert self.state()[1] == [NB-60] and self.calls == attempts
        assert not self.bus and self.wakes == wakes
        self.deliver()  # leave one QMI RX job queued for the teardown
        self.detach()

    def failed_start(self, props, dt, fault, old, persistent=False):
        self.probe(props, dt)
        self.fail = fault
        self.counts = (2, 2) if fault == 'addr2' else (1, 1)
        assert self.start() == (ERRORS[fault] if old else 'delay')
        assert self.hit == self.calls == 1 and not self.jobs
        assert self.state() == ([], [], [])
        if old:
            self.fail = None
            assert self.shutdown() == 0
            self.run_jobs()
            self.powerup()
            self.run_jobs()
            if self.bound:
                self.signal(4, 0)
            assert not self.jobs and not self.state()[1] and not self.starts
            assert self.calls == 1 and not self.suspended
            return
        assert self.word(UP) == WATCH
        if persistent:
            assert self.step('slave') == 'power' and self.hit == 2
            assert self.step('slave') == 'power' and self.calls == 2
            assert self.shutdown() == 0
            self.flush_jobs()
            assert self.word(UP) == WATCH and not self.wakes
            self.powerup()
            assert not self.word(UP) and self.wakes == 1
        self.fail = None
        assert self.step('slave') == 'capability'
        self.verify_client(2+int(persistent), int(persistent))

    def interrupt_lookup(self, props, dt):
        self.probe(props, dt)
        self.pause_register = True
        self.fail = 'array'
        assert self.start() == 'register' and self.word(UP) == WATCH
        self.powerup()
        # First request still fails. The already delivered power-up must
        # cause a second attempt without sleeping through another restart.
        assert self.step('slave') == 'power' and self.hit == self.calls == 2
        self.powerup()
        self.fail = None
        assert self.step('slave') == 'capability'
        self.verify_client(3, 2)

    def cached_arrival(self, props, dt, departed):
        self.probe(props, dt)
        self.fail = 'array'
        assert self.start() == 'delay'
        self.fail = None
        # The shared registry can hear the service before our retry.
        self.signal(4, 0)
        assert len(self.state()[2]) == 1 and not self.state()[1]
        assert not self.jobs and not self.starts
        if departed:
            self.signal(5, 0)
            self.counts = (0, 0)
        self.powerup()
        self.powerup()  # one wake for one armed registration
        assert self.wakes == 1 and self.step('slave') == 'capability'
        if departed:
            assert not self.jobs
            self.signal(4, 0)
        self.verify_client(2, 1)

    def no_server(self, props, dt):
        self.probe(props, dt)
        self.counts = (0, 0)
        assert self.start() == 'capability'
        self.powerup()
        assert not self.wakes and not self.jobs and self.calls == 1
        self.signal(4, 0)
        self.verify_client(1, 0)

    def capability(self, props, dt, old):
        counter = WAIT if old else PENDING
        self.probe(props, dt)
        assert self.start() == 'capability'
        self.flush_jobs()
        self.connected(1)
        self.powerup()
        assert not self.wakes and not self.word(counter)
        assert self.step('slave') == 'capability' and not self.bus
        # Use the linked RX handler. Model the transfer result, registers
        # and BAM. Only successful DOWN handshake queues device discovery.
        self.packet(3, -110)
        self.packet(2)
        assert self.responses == 2 and self.reconfigs == 1
        assert not self.ready_wakes and not self.word(counter)
        self.packet(3)
        self.packet(3)
        assert self.ready_wakes == self.word(counter) == 2
        assert self.responses == 4 and self.reconfigs == 3
        assert self.step('slave') == 'capability' and not self.word(counter)
        assert self.bus == ['of_register_slim_devices', 'slim_ctrl_add_boarddevs',
                            'slim_framer_booted']
        if not old:
            self.detach()

    def check(self, props, dt, old):
        for fault in ERRORS:
            self.failed_start(props, dt, fault, old)
            if not old:
                self.failed_start(props, dt, fault, old, persistent=True)
        self.capability(props, dt, old)
        if old:
            return
        self.interrupt_lookup(props, dt)
        self.no_server(props, dt)
        for departed in (False, True):
            self.cached_arrival(props, dt, departed)
        for fault in (None, 'array'):
            self.probe(props, dt)
            self.pause_register = True
            self.fail = fault
            assert self.start() == 'register'
            self.detach(-12 if fault else 0)
            assert not self.starts and self.calls == 1
        for parked in ('delay', 'power', 'capability'):
            self.probe(props, dt)
            if parked == 'capability':
                assert self.start() == parked and self.jobs == {DOWN}
                self.detach()
                assert not self.starts
            else:
                self.fail = 'array'
                assert self.start() == 'delay'
                if parked == 'power':
                    assert self.step('slave') == parked
                self.fail = None
                self.detach(-12)


def main():
    if not __debug__:
        raise RuntimeError('Run without Python optimization to enable assertions')
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('build', type=Path)
    parser.add_argument('boot10', type=Path)
    parser.add_argument('--before', type=Path, help='check 16 Kbuild output')
    args = parser.parse_args()
    boot = args.boot10.read_bytes()
    assert sha256(boot).hexdigest() == BOOT10
    for old, build in ((True, args.before), (False, args.build)):
        if not build:
            continue
        config = (build/'.config').read_text().splitlines()
        assert all('CONFIG_'+item+'=y' in config for item in
                   ('MSM_QMI_INTERFACE', 'SLIMBUS_MSM_NGD', 'PM_RUNTIME', 'SMP'))
        m = Startup(build)
        for chip, rev, devices in trees(build, boot):
            dt = build/f'arch/arm/boot/dts/qcom/msm8974-sec-jactive-r{rev:02d}.dtb'
            tree = Tree(dt.read_bytes())
            path = '/soc/slim@fe12f000'
            tree.active(path)
            assert tree.nodes[path]['compatible'] == b'qcom,slim-ngd\0'
            assert 'CONFIG_HZ=100' in config
            m.check(devices['adsp'], tree.nodes[path], old)
            print('BASELINE' if old else 'PASS', hex(chip), f'r{rev:02d}',
                  '6 failed registrations without recovery, 1 capability control' if old else
                  '22 cases, retry, restart, capability and notifier removal')


if __name__ == '__main__':
    main()
