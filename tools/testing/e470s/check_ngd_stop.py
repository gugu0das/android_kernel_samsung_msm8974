#!/usr/bin/env python3
"""Run the E470S NGD RX thread and its callers inside the linked ARM kernel.

Use real completion, wait queue, kthread_stop and kthread_should_stop code.
Supply task records, switch their CPU contexts at scheduler boundaries
and model the task-exit completion. No peripheral or firmware is involved.
"""
import argparse
from pathlib import Path

from check_ngd_restart import Restart
from check_ngd_watch import (BASE, BOOT10, CTRL, DOWN, END, PDEV, PM, REF, RX,
                             SLAVE, WAIT, WR, Startup, Tree, sha256, trees)

# ARM EABI offsets for jactivelteskt. Check against linked list operations,
# kthread_stop's wake, completion address, return and task refcount.
NOTICE, MODE = CTRL+2544, CTRL+2668
FLAGS, OWNER = BASE+0x79000, BASE+0x7a000
EXIT = FLAGS+40
SLAVE_FLAGS, SLAVE_EXIT = FLAGS+256, FLAGS+296
FOREVER = 0x7fffffff
MMIO = BASE+0x80000


class Receiver(Startup):
    def hook(self, name, fn):
        # Undo check 17's completion and slave wait stubs for this test.
        if name in ('complete', 'wait_for_completion', '__init_waitqueue_head',
                    'prepare_to_wait', 'finish_wait', 'kthread_should_stop'):
            return
        override = {'__arm_ioremap': lambda *_: MMIO,
                    'schedule_timeout': self.yield_task,
                    'schedule': lambda *_: self.yield_task(0),
                    'free_irq': self.release_irq,
                    'slim_del_controller': self.delete_bus,
                    '__pm_runtime_disable': self.disable_pm}
        if name in override:
            return Restart.hook(self, name, override[name])
        super().hook(name, fn)

    def stubs(self):
        super().stubs()
        self.hook('_raw_spin_lock', self.spin)
        self.hook('_raw_spin_unlock', lambda p, *_: self.unspin(p, 0x80))
        Restart.hook(self, 'prepare_to_wait', self.before_wait)
        self.hook('__might_sleep', lambda *_: 0)
        self.hook('_raw_spin_lock_irq', self.spin)
        self.hook('_raw_spin_unlock_irq', lambda p, *_: self.unspin(p, 0x80))
        self.hook('default_wake_function', self.wake_waiter)
        self.hook('ngd_slim_rx', self.parse)
        self.hook('msm_slim_rx_msgq_get', self.read_sps)
        # This receiver fixture models SPS via read_sps and mode only.
        # No SPS handle or BAM is allocated. check_ngd_release exercises
        # the linked final cleanup with both endpoints and DMA ownership.
        if 'msm_slim_ngd_release' in self.sym:
            self.hook('msm_slim_ngd_release', self.release_model)

    def release_model(self, ctrl, *_):
        from check_ngd_sps import BAM, PIPES, RX as RX_EP, TX as TX_EP
        assert ctrl == CTRL and self.deleted and self.irq_off and self.pm_off
        assert not any(self.word(x) for x in (BAM, PIPES, RX_EP, TX_EP))
        return 0

    def prepare_probe(self, props, dt):
        super().prepare_probe(props, dt)
        self.u.mem_write(RX, bytes(1024))
        self.u.mem_write(FLAGS, bytes(128))
        self.put(RX+8, 1)
        self.put(RX+684, EXIT)
        self.call('__init_waitqueue_head', EXIT+4, 0, 0)
        self.failure = self.pause_creation = None
        self.waiting, self.awakened = {}, []
        self.rx_stop = self.finished = self.irq_off = self.pm_off = False
        self.deleted = self.bus_before_join = False
        self.packets, self.sps, self.offsets = [], [], []
        self.fail_alloc = None
        self.allocations_seen = []
        self.ssr_released = self.dual = False
        self.pause_read = self.pause_wait = False

    def before_wait(self, queue, *_):
        if self.task == 'slave':
            assert self.dual and queue == WAIT
            return
        assert queue == NOTICE+4 and self.task == 'receiver'
        if self.pause_wait:
            self.pause_wait = False
            return self.stop('before wait')
        # Continue into prepare_to_wait().

    def step(self, task, fn=None, *args):
        if fn:
            top = END-0x8000-0x4000*len(self.suspended)
            current = {'receiver': RX, 'slave': SLAVE}.get(task, OWNER)
            self.put(((top-1) & ~8191)+12, current)
        return super().step(task, fn, *args)

    def start_thread(self, fn, data, *args):
        if fn == self.sym['ngd_notify_slaves'] and self.pause_creation:
            self.pause_creation = False
            return self.stop('create')
        if self.failure == fn:
            return -12
        return super().start_thread(fn, data, *args)

    def wake(self, task, *_):
        if self.dual and task == SLAVE and task in self.awake:
            assert self.word(SLAVE_FLAGS) & 2 and not self.rx_stop
            self.put(task, 0)
            return 1
        if task == RX and task in self.awake:
            assert self.word(FLAGS) & 2 and self.word(RX+8) == 2
            assert self.rx_stop
            self.put(task, 0)
            return 1
        return super().wake(task)

    def stop_thread(self, task, *_):
        if task == SLAVE:
            if self.dual:
                assert not self.subscribed and 'slave' in self.waiting
                return  # run the actual kthread_stop() for both workers
            # Model stop before the slave thread's entry point.
            assert not self.subscribed and task in self.awake
            self.joined = True
            return -4
        assert task == RX and not self.rx_stop
        self.rx_stop = True
        # Continue into the linked kthread_stop().

    def yield_task(self, ticks, *_):
        assert not self.spins and not self.mutexes
        assert ticks in ((0, 1, FOREVER) if self.task == 'slave' else (0, FOREVER))
        if self.task in self.waiting:
            assert self.waiting.pop(self.task) == ticks
            return ticks
        if self.task == 'receiver':
            task, head = RX, NOTICE+20
        elif self.task == 'slave':
            task, head = SLAVE, WAIT+16
        else:
            assert self.task in ('probe', 'remove')
            task = OWNER
            head = (SLAVE_EXIT if self.dual and not self.joined else EXIT)+20
        entry, = self.nodes(head, 12)
        assert self.word(entry+4) == task and self.word(task) == 2
        self.waiting[self.task] = ticks
        return self.stop('joining' if task == OWNER else 'idle')

    def wake_waiter(self, waiter, *_):
        task = self.word(waiter+4)
        assert task in (RX, OWNER)
        self.awakened.append(task)
        self.put(task, 0)
        return 1

    def release_irq(self, irq, dev, *_):
        assert dev == CTRL and not self.irq_off
        self.irq_off = True
        return 0

    def disable_pm(self, dev, *_):
        assert dev == PM and not self.pm_off
        self.pm_off = True
        return 0

    def delete_bus(self, dev, *_):
        assert dev == CTRL and not self.deleted
        self.bus_before_join = RX in self.awake and not self.finished
        self.deleted = True
        return 0

    def unsubscribe(self, handle, nb, *_):
        assert not self.ssr_released
        self.ssr_released = True
        return super().unsubscribe(handle, nb)

    def cancel(self, work, *_):
        assert work == DOWN and not self.subscribed
        assert not self.cancelled
        self.cancelled = True
        pending = work in self.jobs
        self.jobs.discard(work)
        return int(pending)

    def alloc(self, cache, flags, size, unused):
        ptr = super().alloc(cache, flags, size, unused)
        if self.task == 'probe':
            self.allocations_seen.append(ptr)
            if self.fail_alloc == ptr:
                return 0
        return ptr

    def free(self, ptr, *_):
        if self.fail_alloc == WR and ptr == CTRL:
            assert not self.subscribed and not self.created
            self.released.append(ptr)
            return 0
        if ptr in (WR, CTRL):
            assert self.deleted and self.irq_off
            assert RX not in self.awake or self.finished
            self.released.append(ptr)
            return 0
        return super().free(ptr)

    def parse(self, ctrl, buf, *_):
        assert self.task == 'receiver' and ctrl == CTRL
        self.packets.append(self.word(buf))
        return 0

    def read_sps(self, ctrl, buf, index, *_):
        assert self.task == 'receiver' and ctrl == CTRL
        if self.pause_read:
            self.pause_read = False
            return self.stop('read')
        self.offsets.append(index)
        data = self.sps.pop(0)
        if data is None:
            return -5
        self.put(buf+4*index, data)
        return 0

    def enter_rx(self):
        assert RX in self.awake and not self.rx_stop
        return self.step('receiver', 'ngd_slim_rx_msgq_thread', CTRL)

    def close_rx(self, caller, old):
        assert self.rx_stop and not self.finished and self.word(FLAGS) & 2
        assert self.word(RX+8) == 2
        assert not self.word(EXIT) and not self.released
        rc = self.step('receiver')
        if old:
            # The stop wake has been consumed, but the RX waiter went back
            # to sleep. Do not send an invented RX packet to unblock it.
            assert rc == 'idle' and self.waiting == {caller: FOREVER,
                                                     'receiver': FOREVER}
            assert self.nodes(NOTICE+20) and self.nodes(EXIT+20)
            return
        assert rc == 0 and not self.nodes(NOTICE+20)
        self.finished = True
        self.call('complete', EXIT)  # model the task-exit notification
        assert self.awakened[-1] == OWNER
        assert self.step(caller) == (0 if caller == 'remove' else -12)
        assert self.word(RX+8) == 1 and not self.word(EXIT)
        assert not self.nodes(EXIT+20) and not self.waiting
        assert not self.suspended and self.released == [WR, CTRL]
        self.check_cleanup()

    def check_cleanup(self):
        assert self.irq_off and self.deleted and self.pm_off
        assert self.ssr_released and not self.subscribed
        assert not self.jobs and self.cancelled and not self.bus_before_join
        assert not self.word(REF) and not self.nodes(NOTICE+20)
        self.balanced()

    def idle_remove(self, props, dt, old):
        self.probe(props, dt)
        assert self.enter_rx() == 'idle'
        assert self.step('remove', 'ngd_slim_remove', PDEV) == 'joining'
        assert self.bus_before_join == old
        self.close_rx('remove', old)
        assert not self.packets

    def interrupt(self, value):
        # Cell 1, direct register RX, no port interrupts. Cover both
        # register layouts without inferring the version from the chip ID.
        base = MMIO+(0x1000 if self.word(CTRL+2748) else 0x800)
        self.put(base+0x14, 1 << 30, 0)
        self.put(base+0x70, value)
        assert self.call('ngd_slim_interrupt', 1, CTRL) == 1
        assert self.word(base+0x18) == 1 << 30

    def allocation_failure(self, props, dt, old, target):
        self.prepare_probe(props, dt)
        self.fail_alloc = target
        rc = self.step('probe', 'ngd_slim_probe', PDEV)
        assert self.allocations_seen == ([CTRL] if target == CTRL else [CTRL, WR])
        assert rc == (0 if old and target == CTRL else -12)
        assert self.released == ([CTRL] if not old and target == WR else [])
        assert not self.created and not self.subscribed and not self.word(REF)
        assert not self.irq_off and not self.pm_off and not self.deleted
        self.balanced()

    def fail_probe(self, props, dt, old, slave, shutdown=False):
        self.prepare_probe(props, dt)
        fn = 'ngd_notify_slaves' if slave else 'ngd_slim_rx_msgq_thread'
        self.failure = self.sym[fn]
        self.pause_creation = slave
        rc = self.step('probe', 'ngd_slim_probe', PDEV)
        if slave:
            assert rc == 'create' and self.enter_rx() == 'idle'
            if shutdown:
                assert self.shutdown() == 0 and self.jobs == {DOWN}
            assert self.step('probe') == 'joining'
            self.close_rx('probe', old)
            if old:
                assert self.subscribed and not self.cancelled
                return
        else:
            assert rc == -12 and not self.rx_stop and self.released == [WR, CTRL]
            if old:
                assert self.subscribed and not self.pm_off and self.word(REF) == 1
                return
            self.check_cleanup()
        assert not self.calls and not self.joined
        assert self.released == [WR, CTRL]

    def before_entry(self, props, dt, old):
        self.prepare_probe(props, dt)
        self.failure = self.sym['ngd_notify_slaves']
        assert self.step('probe', 'ngd_slim_probe', PDEV) == 'joining'
        assert self.rx_stop and self.word(FLAGS) & 2 and not self.released
        # Model kthread() skipping the thread body when stopped before it ran.
        self.put(RX+548, (-4) & 0xffffffff)  # -EINTR from kthread()
        self.finished = True
        self.call('complete', EXIT)
        assert self.step('probe') == -12 and self.word(RX+8) == 1
        assert self.released == [WR, CTRL] and not self.packets
        if old:
            assert self.subscribed and not self.pm_off and self.word(REF) == 1
            return
        self.check_cleanup()

    def before_wait_race(self, props, dt, stopping):
        self.probe(props, dt)
        self.pause_wait = True
        assert self.enter_rx() == 'before wait'
        assert not self.nodes(NOTICE+20) and not self.word(NOTICE)
        if stopping:
            self.remove_idle()
            assert not self.packets
        else:
            self.interrupt(0x345604)
            assert not self.awakened and self.word(NOTICE) == 1
            assert self.step('receiver') == 'idle'
            assert self.packets == [0x345604] and not self.word(NOTICE)
            self.remove_idle()

    def retry_probe(self, props, dt):
        self.fail_probe(props, dt, False, True, shutdown=True)
        # Reuse the same platform and subsystem state. Only replace the
        # freed controller memory and task records, reset test counters.
        assert not self.subscribed and not self.jobs and not self.suspended
        self.u.mem_write(CTRL, bytes(4096))
        self.put(FLAGS, 0)
        self.put(RX+548, 0)
        self.failure = None
        self.released, self.created, self.awake = [], {}, set()
        self.ssr_released = self.joined = self.cancelled = False
        self.rx_stop = self.finished = self.irq_off = self.pm_off = False
        self.deleted = self.bus_before_join = False
        assert self.step('probe', 'ngd_slim_probe', PDEV) == 0
        assert self.word(REF) == 1 and self.subscribed
        assert self.enter_rx() == 'idle'
        self.interrupt(0x567804)
        assert self.step('receiver') == 'idle' and self.packets == [0x567804]
        self.remove_idle()

    def remove_idle(self):
        assert self.step('remove', 'ngd_slim_remove', PDEV) == 'joining'
        self.close_rx('remove', False)

    def empty(self, props, dt, old, sps):
        self.probe(props, dt)
        self.put(MODE, 2 if sps else 1)
        assert self.enter_rx() == 'idle'
        self.sps = [None] if sps else []
        self.call('complete', NOTICE)
        assert self.step('receiver') == 'idle'
        assert self.awakened == [RX] and not self.sps
        # On check 17 count entry to the parser, never interpret failed input.
        assert len(self.packets) == int(old)
        if old:
            return
        if sps:
            self.sps = [0x456704]
            self.call('complete', NOTICE)
        else:
            self.interrupt(0x456704)
        assert self.step('receiver') == 'idle'
        assert self.packets == [0x456704]
        self.remove_idle()

    def burst(self, props, dt, old, version):
        self.probe(props, dt)
        self.put(CTRL+2748, version)
        assert self.enter_rx() == 'idle'
        words = [(i << 16) | 4 for i in range(8)]
        for word in words:
            self.interrupt(word)
        # One slot in the eight-slot software ring distinguishes full/empty.
        assert self.word(NOTICE) == 7+int(old)
        assert self.step('receiver') == 'idle'
        assert self.packets == words[:7]+([words[6]] if old else [])
        assert not self.word(NOTICE)
        if not old:
            self.interrupt(words[-1])
            assert self.step('receiver') == 'idle' and self.packets == words
            self.remove_idle()

    def already_pending(self, props, dt):
        self.probe(props, dt)
        self.interrupt(0x123404)
        self.interrupt(0x567804)
        assert self.word(NOTICE) == 2 and not self.awakened
        assert self.enter_rx() == 'idle' and not self.word(NOTICE)
        assert self.packets == [0x123404, 0x567804]
        assert self.step('receiver') == 'idle'  # unrelated wake
        assert self.packets == [0x123404, 0x567804]
        self.remove_idle()

    def ready_at_stop(self, props, dt, sps):
        self.probe(props, dt)
        self.put(MODE, 2 if sps else 1)
        assert self.enter_rx() == 'idle'
        if sps:
            self.sps = [0x123404]
            self.call('complete', NOTICE)
        else:
            self.interrupt(0x123404)
        assert self.word(NOTICE) == 1
        self.remove_idle()
        assert not self.packets and not self.offsets

    def partial(self, props, dt):
        self.probe(props, dt)
        self.put(MODE, 2)
        assert self.enter_rx() == 'idle'
        self.sps = [0x234508, None]
        self.call('complete', NOTICE)
        assert self.step('receiver') == 'idle' and not self.packets
        self.sps = [0x6789]
        self.call('complete', NOTICE)
        assert self.step('receiver') == 'idle'
        assert self.offsets == [0, 1, 1] and self.packets == [0x234508]
        self.remove_idle()

    def busy_stop(self, props, dt):
        self.probe(props, dt)
        self.put(MODE, 2)
        self.sps, self.pause_read = [0x123408, 0x5678], True
        self.call('complete', NOTICE)
        assert self.enter_rx() == 'read'
        # The owner must join the current read before the bus is deleted.
        assert self.step('remove', 'ngd_slim_remove', PDEV) == 'joining'
        assert not self.deleted
        self.close_rx('remove', False)
        assert self.offsets == [0, 1] and self.packets == [0x123408]

    def both_workers(self, props, dt, retry):
        # No service is present. Park both actual worker bodies, then run
        # both joins in the order chosen by ngd_slim_remove().
        self.probe(props, dt)
        self.dual = True
        self.u.mem_write(SLAVE, bytes(1024))
        self.u.mem_write(SLAVE_FLAGS, bytes(128))
        self.put(SLAVE+8, 1)
        self.put(SLAVE+684, SLAVE_EXIT)
        self.call('__init_waitqueue_head', SLAVE_EXIT+4, 0, 0)
        if retry:
            self.fail = 'array'
        else:
            self.counts = (0, 0)
        assert self.start() == 'idle' and self.calls == 1
        assert self.waiting['slave'] == int(retry)
        assert self.enter_rx() == 'idle'
        assert self.step('remove', 'ngd_slim_remove', PDEV) == 'joining'
        assert self.word(SLAVE_FLAGS) & 2 and not self.rx_stop
        rc = self.step('slave')
        assert rc == (-12 if retry else 0) and not self.nodes(WAIT+16)
        self.put(SLAVE+548, rc & 0xffffffff)
        self.joined = True
        self.call('complete', SLAVE_EXIT)
        assert self.step('remove') == 'joining'
        assert self.word(SLAVE+8) == 1 and not self.nodes(SLAVE_EXIT+20)
        assert self.unregistrations == int(not retry)
        assert self.cancelled and not self.state()[1]
        self.close_rx('remove', False)
        assert self.awakened == [OWNER, OWNER]

    def check(self, props, dt, old):
        for target in (CTRL, WR):
            self.allocation_failure(props, dt, old, target)
        self.idle_remove(props, dt, old)
        self.fail_probe(props, dt, old, False)
        self.fail_probe(props, dt, old, True)
        self.fail_probe(props, dt, old, True, shutdown=True)
        self.before_entry(props, dt, old)
        for version in (0, 1):
            self.burst(props, dt, old, version)
        for sps in (False, True):
            self.empty(props, dt, old, sps)
        if not old:
            self.already_pending(props, dt)
            for sps in (False, True):
                self.ready_at_stop(props, dt, sps)
            self.partial(props, dt)
            self.busy_stop(props, dt)
            self.retry_probe(props, dt)
            for retry in (False, True):
                self.both_workers(props, dt, retry)
            for stopping in (False, True):
                self.before_wait_race(props, dt, stopping)


def check_votes(m, props, dt, old):
    # Use check 17's actual service registration and client lifecycle.
    # The separate RX task is stubbed here, as in the check 17 fixture.
    for retired in (False, True):
        m.probe(props, dt)
        assert m.start() == 'capability'
        m.flush_jobs()
        m.connected(1)
        if retired:
            assert m.shutdown() == 0
            m.flush_jobs()
        assert m.word(REF) == int(retired)
        m.put(REF, m.word(REF)+1)  # one reference owned by another consumer
        m.detach()
        assert m.word(REF) == 1+int(old and retired)


def main():
    if not __debug__:
        raise RuntimeError('Run without Python optimization to enable assertions')
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('build', type=Path)
    parser.add_argument('boot10', type=Path)
    parser.add_argument('--before', type=Path, help='check 17 Kbuild output')
    args = parser.parse_args()
    boot = args.boot10.read_bytes()
    assert sha256(boot).hexdigest() == BOOT10
    for old, build in ((True, args.before), (False, args.build)):
        if not build:
            continue
        config = (build/'.config').read_text().splitlines()
        assert all('CONFIG_'+item+'=y' in config for item in
                   ('MSM_QMI_INTERFACE', 'SLIMBUS_MSM_NGD', 'PM_RUNTIME', 'SMP'))
        m, votes = Receiver(build), Startup(build)
        for chip, rev, devices in trees(build, boot):
            dt = build/f'arch/arm/boot/dts/qcom/msm8974-sec-jactive-r{rev:02d}.dtb'
            tree = Tree(dt.read_bytes())
            path = '/soc/slim@fe12f000'
            tree.active(path)
            assert tree.nodes[path]['compatible'] == b'qcom,slim-ngd\0'
            assert 'CONFIG_HZ=100' in config
            assert 'qcom,rxreg-access' not in tree.nodes[path]
            assert 'qcom,slim-mdm' not in tree.nodes[path]
            m.check(devices['adsp'], tree.nodes[path], old)
            check_votes(votes, devices['adsp'], tree.nodes[path], old)
            print('BASELINE' if old else 'PASS', hex(chip), f'r{rev:02d}',
                  '13 cases, idle stop stalled, stale RX and probe cleanup faults' if old else
                  '23 cases, RX joined, valid messages only, cleanup balanced')


if __name__ == '__main__':
    main()
