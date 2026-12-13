#!/usr/bin/env python3
"""ARM sysmon service and client work lifetime checks on E470S.

Run the linked PIL entry points, QMI service notifier chain, sysmon workers,
callbacks and list handling. Model work submission, scheduling, IPC handles
and the client transport. Never execute an item after its owner was freed.
"""
import argparse
from ctypes import c_int32
from pathlib import Path

from unicorn.arm_const import UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_SP

from check_sysmon_qmi import Monitor, BOOT10, BASE, END, sha256, trees

WORK = {8: 'sysmon_clnt_svc_arrive', 24: 'sysmon_clnt_svc_exit',
        40: 'sysmon_clnt_recv_msg'}


class Lifetime(Monitor):
    def stubs(self):
        super().stubs()
        for name in (WORK[8], WORK[24]):
            self.hook(name, self.enter_worker)
        for name in ('sysmon_send_event', 'sysmon_send_shutdown', 'sysmon_get_reason'):
            self.hook(name+'_no_qmi', self.fallback)
        self.hook('qmi_send_req_wait', self.send)
        self.hook('wait_for_completion_timeout', self.wait)
        self.hook('complete', self.complete)
        self.hook('qmi_handle_create', self.create_client)
        self.hook('qmi_connect_to_service', self.connect)
        self.hook('qmi_register_ind_cb', self.indication)
        self.hook('qmi_handle_destroy', self.destroy_client)
        self.hook('qmi_recv_msg', self.recv)

    def reset(self, props):
        super().reset(props)
        self.counts = (1, 1)
        self.obj = self.desc_ptr = 0
        self.pending, self.running = set(), set()
        self.clients, self.destroyed, self.issues = {}, [], []
        self.trace = []
        self.mode = self.task = None
        self.suspended, self.completed = {}, False
        self.next_handle = BASE+0x70000

    def monitor(self, desc, *_):
        super().monitor(desc)
        self.desc_ptr = desc

    def reserve(self, key, size):
        ptr = super().reserve(key, size)
        if key == 'data':
            self.obj = ptr
        return ptr

    def free(self, ptr, *_):
        if ptr and ptr == self.obj:
            for offset in sorted(self.pending | self.running):
                self.issues.append(WORK[offset])
            if self.clients:
                self.issues.append('open-client')
            self.trace.append('free')
        return super().free(ptr)

    def submit(self, cpu, queue, work, *_):
        assert self.obj in self.sizes
        off = work-self.obj
        assert off in WORK and self.word(work+12) == self.sym[WORK[off]]
        if off in self.pending:
            return 0
        self.pending.add(off)
        self.trace.append('queue%d' % off)
        return 1

    def cancel(self, work, *_):
        off = work-self.obj
        assert self.obj in self.sizes and off in WORK and not self.spins
        self.trace.append('cancel%d' % off)
        queued = off in self.pending
        self.pending.discard(off)
        if off in (8, 24):
            assert self.sym['sysmon_lock'] not in self.mutexes
        else:
            assert not self.word(self.obj+56)
        if off in self.running:
            return self.stop('cancel'+str(off))
        return int(queued)

    def create_client(self, notify, priv, *_):
        assert notify == self.sym['sysmon_clnt_notify'] and priv == self.obj+8
        if self.mode == 'alloc':
            return 0
        self.next_handle += 256
        h = self.next_handle
        self.clients[h] = (notify, priv)
        self.trace.append('create')
        return h

    def connect(self, h, service, ver, instance):
        assert h in self.clients and (service, ver, instance) == (43, 2, self.ins)
        return -19 if self.mode == 'connect' else 0

    def indication(self, h, callback, priv, *_):
        assert h in self.clients and callback == self.sym['sysmon_ind_cb']
        self.ind = callback, priv
        return 0

    def destroy_client(self, h, *_):
        if not h:
            self.issues.append('null-destroy')
            return -22
        assert h in self.clients and not self.spins
        if self.mode == 'late':
            self.mode = None
            return self.stop('destroy')
        self.trace.append('destroy')
        self.destroyed.append(h)
        del self.clients[h]
        return 0

    def recv(self, h, *_):
        assert h in self.clients and not self.spins
        if self.mode in ('rx', 'shutdown'):
            self.mode = None
            return self.stop('receive')
        self.trace.append('recv')
        return -42  # -ENOMSG

    def call(self, fn, *args):
        self.u.reg_write(UC_ARM_REG_SP, END-0x4000)
        self.u.reg_write(UC_ARM_REG_LR, END)
        for i, value in enumerate(args):
            self.u.reg_write(UC_ARM_REG_R0+i, value)
        self.u.emu_start(self.sym[fn], END, count=50000)
        assert self.u.reg_read(UC_ARM_REG_PC) == END
        self.balanced()
        return c_int32(self.u.reg_read(UC_ARM_REG_R0)).value

    def work(self, off):
        self.pending.remove(off)
        self.running.add(off)
        self.call(WORK[off], self.obj+off)
        self.running.remove(off)

    def signal(self, cmd, index=0):
        self.messages = [(cmd, index)]
        self.call('qmi_svc_event_worker', self.sym['qmi_svc_event_work'])
        assert not self.messages

    def ready(self):
        assert not self.run(None)
        assert self.state()[0] == [self.obj]
        assert self.pending == ({8} if self.ins else set())

    def notify_rx(self):
        h, = self.clients
        self.call('sysmon_clnt_notify', h, 1, self.clients[h][1])
        assert 40 in self.pending

    def remove(self):
        assert not self.run(None, 'exit')
        self.balanced()
        self.clean()
        assert self.trace[-1] == 'free'
        assert self.state()[:2] == ([], [])

    def stop(self, reason):
        self.pause = reason
        self.u.emu_stop()

    def lock(self, addr, *_):
        if self.task == 'remove' and addr in self.mutexes:
            assert addr == self.sym['sysmon_lock']
            return self.stop('sender')
        return super().lock(addr)

    def enter_worker(self, ptr, *_):
        if self.mode == 'running' and self.task == 'worker':
            self.mode = None
            self.stop('enter')

    def send(self, handle, *_):
        assert handle in self.clients and self.sym['sysmon_lock'] in self.mutexes
        self.trace.append('send')
        return 0 if self.mode == 'shutdown' else -110

    def fallback(self, *_):
        assert not self.mutexes
        self.trace.append('fallback')
        return -19

    def wait(self, completion, *_):
        assert completion == self.obj+108 and self.task == 'sender'
        if not self.completed:
            return self.stop('indication')
        return 1

    def complete(self, completion, *_):
        assert completion == self.obj+108 and self.task == 'indicate'
        self.completed = True
        return 0

    def step(self, task, fn=None, *args):
        # Each task has a separate ARM context and stack, but shares memory.
        self.task, self.pause = task, None
        if fn is None:
            self.u.context_restore(self.suspended.pop(task))
        else:
            stack = END-0x8000-0x4000*len(self.suspended)
            self.u.reg_write(UC_ARM_REG_SP, stack)
            self.u.reg_write(UC_ARM_REG_LR, END)
            self.u.reg_write(UC_ARM_REG_PC, self.sym[fn])
            for i, value in enumerate(args):
                if i < 4:
                    self.u.reg_write(UC_ARM_REG_R0+i, value)
                else:
                    self.put(stack+4*(i-4), value)
        self.u.emu_start(self.u.reg_read(UC_ARM_REG_PC), END, count=50000)
        pc = self.u.reg_read(UC_ARM_REG_PC)
        self.task = None
        if self.pause:
            assert pc != END
            self.suspended[task] = self.u.context_save()
            return self.pause
        assert pc == END, (hex(pc), self.trace)
        return c_int32(self.u.reg_read(UC_ARM_REG_R0)).value

    def remove_step(self):
        self.in_monitor = False
        return self.step('remove', 'pil_'+self.driver+'_driver_exit', BASE)

    def finished(self):
        assert not self.suspended and not self.issues, (self.issues, self.trace)
        assert not self.clients and not self.pending and not self.running
        assert self.trace[-1] == 'free'
        self.balanced()
        self.clean()
        assert self.state()[:2] == ([], [])

    def overlap(self, props, off, old):
        self.reset(props)
        self.ready()
        if off != 8:
            self.work(8)
            if off == 24:
                self.signal(5)
            else:
                self.notify_rx()
        self.pending.remove(off)
        self.running.add(off)
        self.mode = 'rx' if off == 40 else 'running'
        reason = self.step('worker', WORK[off], self.obj+off)
        assert reason == ('receive' if off == 40 else 'enter')
        if old:
            assert self.remove_step() == 0
            assert WORK[off] in self.issues and self.trace[-1] == 'free'
            return  # discard the suspended worker with the fixture
        assert self.remove_step() == 'cancel'+str(off)
        assert self.obj in self.sizes and 'free' not in self.trace
        if off == 40:
            assert self.word(self.obj+56) == 0 and self.clients
        self.step('worker')
        self.running.remove(off)
        assert self.step('remove') == 0
        self.finished()

    def late(self, props):
        self.reset(props)
        self.ready()
        self.work(8)
        h, = self.clients
        self.mode = 'late'
        assert self.remove_step() == 'destroy'
        assert self.word(self.obj+56) == 0
        self.step('late', 'sysmon_clnt_notify', h, 1, self.clients[h][1])
        assert not self.pending
        assert self.step('remove') == 0
        self.finished()

    def shutdown(self, props, old):
        self.reset(props)
        self.ready()
        self.work(8)
        self.mode = 'shutdown'
        h, = self.clients
        assert self.step('sender', 'sysmon_send_shutdown', self.desc_ptr) == 'indication'
        if old:
            assert self.remove_step() == 0
            assert 'sender' in self.suspended and self.trace[-1] == 'free'
            return  # do not resume a sender after its owner is gone
        assert self.remove_step() == 'sender'
        assert self.obj in self.sizes and self.sym['sysmon_lock'] in self.mutexes
        self.step('notify', 'sysmon_clnt_notify', h, 1, self.clients[h][1])
        self.pending.remove(40)
        self.running.add(40)
        assert self.step('worker', WORK[40], self.obj+40) == 'receive'
        assert self.ind == (self.sym['sysmon_ind_cb'], self.obj)
        self.step('indicate', 'sysmon_ind_cb', h, 0x21, 0, 0, self.ind[1])
        self.step('worker')
        self.running.remove(40)
        assert self.completed and self.step('sender') == 0
        assert self.step('remove') == 0
        self.finished()

    def sends(self, result):
        # Use a separate caller-owned descriptor for name lookup after removal.
        desc = BASE+0x81000
        self.put(desc, BASE+0x2000)
        assert self.call('sysmon_send_event', desc, desc, 0) == result
        assert self.call('sysmon_get_reason', desc, BASE+0x80000, 128) == result
        assert self.call('sysmon_send_shutdown', desc) == result

    def check_one(self, props, stage, old):
        self.reset(props)
        self.ready()
        if stage not in ('waiting', 'legacy'):
            self.work(8)
        if stage == 'rx':
            self.notify_rx()
        elif stage == 'exit':
            self.signal(5)
        elif stage == 'twice':
            self.signal(4, 1)
            self.work(8)
            self.signal(5)
            self.work(24)
        elif stage == 'both':
            self.notify_rx()
            self.signal(5)
            self.signal(4)
            assert self.pending == {8, 24, 40}
        elif stage == 'restart':
            self.notify_rx()
            self.work(40)
            self.signal(5)
            self.work(24)
            assert not self.clients
            self.sends(-19)
            self.signal(4)
            self.work(8)
            self.sends(-110)
        elif stage == 'connected':
            self.sends(-110)
        elif stage in ('legacy', 'waiting'):
            self.sends(-19)
        self.remove()
        if old:
            expected = {'waiting': [WORK[8]], 'connected': ['open-client'],
                        'rx': [WORK[40], 'open-client'], 'exit': [WORK[24], 'open-client'],
                        'twice': ['open-client'], 'legacy': []}
            assert self.issues == expected[stage], (stage, self.trace, self.issues)
            return
        self.finished()
        self.sends(-22)
        if self.ins:
            assert self.trace.index('cancel8') < self.trace.index('cancel24')
        else:
            assert not any(s.startswith('cancel') for s in self.trace)
        # Keep service registry and address cache for the next probe.
        self.ready()
        if self.ins:
            self.work(8)
        self.remove()
        self.finished()

    def failures(self, props, mode):
        self.reset(props)
        self.ready()
        self.mode = mode
        self.work(8)
        assert not self.clients and not self.word(self.obj+56)
        assert len(self.destroyed) == int(mode == 'connect')
        self.sends(-19)
        self.signal(5)
        self.work(24)
        self.mode = None
        self.signal(4)
        self.work(8)
        self.notify_rx()
        self.remove()
        self.finished()

    def modem_rollback(self, props, old):
        # The modem creates its dump endpoint after registering sysmon.
        self.reset(props)
        assert self.run('dump') == -12 and self.hit == 1
        assert 'queue8' in self.trace
        if old:
            assert self.issues == [WORK[8]] and self.trace[-1] == 'free'
            return
        self.finished()
        self.ready()
        self.work(8)
        self.remove()
        self.finished()

    def exercise_lifetime(self, props, old):
        self.reset(props)
        if not self.ins:
            self.check_one(props, 'legacy', old)
            return 1
        modem = self.name == 'modem'
        if modem:
            self.modem_rollback(props, old)
        for stage in ('waiting', 'connected', 'rx', 'exit', 'twice'):
            self.check_one(props, stage, old)
        for off in WORK:
            self.overlap(props, off, old)
        self.shutdown(props, old)
        if old:
            return 9+int(modem)
        for stage in ('both', 'restart'):
            self.check_one(props, stage, False)
        for mode in ('alloc', 'connect'):
            self.failures(props, mode)
        self.late(props)
        return 14+int(modem)


def main():
    if not __debug__:
        raise RuntimeError('Run without Python optimization to enable assertions')
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('build', type=Path)
    parser.add_argument('boot10', type=Path)
    parser.add_argument('--before', type=Path, help='check 12 Kbuild output')
    args = parser.parse_args()
    boot = args.boot10.read_bytes()
    assert sha256(boot).hexdigest() == BOOT10
    for old, build in ((True, args.before), (False, args.build)):
        if not build:
            continue
        instance = Lifetime(build)
        for chip, rev, devices in trees(build, boot):
            result = {k: instance.exercise_lifetime(p, old) for k, p in devices.items()}
            print('BASELINE' if old else 'PASS', hex(chip), f'r{rev:02d}', result, flush=True)


if __name__ == '__main__':
    main()
