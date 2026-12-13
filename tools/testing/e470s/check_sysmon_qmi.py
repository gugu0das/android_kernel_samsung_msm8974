#!/usr/bin/env python3
"""Replay E470S PIL -> SSR -> sysmon -> QMI registration in ARM memory.

Use check_ssr_probe's Kbuild loader and board mocks. The real ARM sysmon list,
QMI registry, notifier chain, and callbacks run here. IPC discovery, resource
allocation and the work scheduler are mocks. No client work or firmware is started.
"""
import argparse
from pathlib import Path

from unicorn.arm_const import UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_SP

from check_driver_image import Tree
from check_ssr_probe import BASE, END, HANDLE, Driver, BOOT10, cells, sha256, trees

WQ, PORT, PEER = BASE+0x7000, BASE+0x8000, BASE+0x9000
IDS = {'adsp': 20, 'modem': 18, 'wcnss': 19, 'venus': 0}
ERRORS = {'data': -12, 'qmi-wq': -12, 'port': -12, 'service': -14,
          'array': -12, 'addr1': -12, 'addr2': -12}


class Monitor(Driver):
    def hook(self, name, fn):
        # Replace the API boundary previously used in check 11.
        if name == 'sysmon_notifier_unregister':
            return
        replacement = {'sysmon_notifier_register': self.monitor,
                       'kfree': self.free, '__alloc_workqueue_key': self.queue,
                       'destroy_workqueue': self.destroy}
        super().hook(name, replacement.get(name, fn))

    def stubs(self):
        super().stubs()
        self.hook('_raw_spin_lock_irqsave', self.spin)
        self.hook('_raw_spin_unlock_irqrestore', self.unspin)
        self.hook('msm_ipc_router_create_port', self.port)
        self.hook('msm_ipc_router_bind_control_port', self.bind)
        self.hook('msm_ipc_router_lookup_server_name', self.lookup)
        self.hook('queue_work_on', self.submit)
        self.hook('kthread_should_stop', lambda *_: 1)
        self.hook('__kmalloc', self.array)
        self.hook('msm_ipc_router_read_msg', self.read_event)
        self.hook('cancel_work_sync', self.cancel)

    def cancel(self, work, *_):
        # This fixture records submissions without creating runnable jobs.
        # check_sysmon_lifetime tracks pending and active work separately.
        return 0

    def reset(self, props):
        super().reset(props)
        self.ins = IDS[self.name]
        self.service, self.instance = 43, 2+(self.ins << 8)
        self.callback = 'sysmon_svc_event_notify'
        self.fail, self.hit = None, 0
        self.sizes, self.submitted, self.lookups = {}, [], []
        self.mutexes, self.spins = set(), set()
        self.exits = []
        self.counts = (2, 2)
        self.wq, self.bound, self.in_monitor = False, False, False
        self.addr_attempts = 0
        self.events, self.extra = [], []

    def lock(self, addr, *_):
        assert not self.spins and addr not in self.mutexes
        self.mutexes.add(addr)
        return 0

    def unlock(self, addr, *_):
        assert not self.spins
        self.mutexes.remove(addr)
        return 0

    def spin(self, addr, *_):
        assert not self.spins
        self.spins.add(addr)
        return 0x80

    def unspin(self, addr, flags, *_):
        assert flags == 0x80
        self.spins.remove(addr)
        return 0

    def monitor(self, desc, *_):
        assert self.word(desc+344) == self.ins
        assert self.string(self.word(desc)) == self.name
        self.in_monitor = True

    def error(self, key):
        if self.fail == key:
            self.hit += 1
            return True
        return False

    def reserve(self, key, size):
        assert not self.spins
        if self.error(key):
            return 0
        ptr = self.heap
        self.heap += 4096
        assert self.heap < BASE+0x30000
        self.sizes[ptr] = (key, size)
        return ptr

    def alloc(self, cache, flags, size, unused):
        if not self.in_monitor:
            return super().alloc(cache, flags, size, unused)
        if size == 16:
            self.addr_attempts += 1
            return self.reserve('addr'+str(self.addr_attempts), size)
        return self.reserve({144: 'data', 84: 'service'}[size], size)

    def array(self, size, *_):
        assert size == 16*self.counts[0]
        return self.reserve('array', size)

    def free(self, ptr, *_):
        if ptr in self.sizes:
            del self.sizes[ptr]
        elif ptr:
            self.drop(self.allocs[ptr])
        return 0

    def queue(self, name, *_):
        if self.string(name) == '%s':
            assert self.string(self.owner()) == 'qmi_svc_event_wq'
            assert not self.wq
            if self.error('qmi-wq'):
                return 0
            self.wq = True
            return WQ
        assert self.string(name) == 'modem_ssr_queue'
        return self.acquire('queue', 0, HANDLE)

    def destroy(self, ptr, *_):
        if ptr == WQ:
            assert self.wq and not self.bound
            self.wq = False
            return 0
        assert ptr == HANDLE
        return self.drop('queue')

    def port(self, callback, *_):
        assert self.wq and callback == self.sym['qmi_svc_event_notify']
        return 0 if self.error('port') else PORT

    def bind(self, ptr, *_):
        assert self.wq and not self.bound and ptr == PORT
        self.bound = True
        return 0

    def lookup(self, name, dst, capacity, mask):
        assert not self.spins and self.mutexes
        assert self.word(name) == self.service and self.word(name+4) == self.instance
        assert mask == 0xffffffff
        self.lookups.append(capacity)
        if not dst:
            assert not capacity
            return self.counts[0]
        assert self.sizes[dst] == ('array', 16*capacity)
        for i in range(min(self.counts[1], capacity)):
            self.put(dst+16*i, 100+i, 200+i, self.service, self.word(name+4))
        # The router returns total matches, regardless of space in the array.
        return self.counts[1]

    def submit(self, cpu, queue, work, *_):
        assert self.spins and self.mutexes
        if self.callback == 'ngd_qmi_available':
            # The combined ADSP work item occupies the former down slot.
            offset = 12 if 'ngd_adsp_work' in self.sym else 28
            assert work == PEER+60+offset
            self.submitted.append(PEER)
        elif work-24 in self.sizes:
            self.exits.append(work-24)
        else:
            assert work-8 in self.sizes or work == PEER+8
            self.submitted.append(work-8)
        return 1  # record submission only, never dispatch client work

    def nodes(self, head, offset=0):
        link = self.word(head)
        prev, result = head, []
        while link != head:
            assert self.word(link+4) == prev and len(result) < 8
            result.append(link-offset)
            prev, link = link, self.word(link)
        assert self.word(head+4) == prev
        return result

    def state(self):
        # Offsets for jactivelteskt_defconfig on ARM EABI, checked against
        # allocation sizes, service IDs, callbacks and both list directions.
        data = self.nodes(self.sym['sysmon_list'], 136)
        servers = self.nodes(self.sym['svc_event_nb_list'], 28)
        clients, addresses = [], []
        if servers:
            server, = servers
            assert self.sizes[server] == ('service', 84)
            assert self.word(server+16) == self.service
            assert self.word(server+20) == self.instance
            ref = self.word(server+24)
            while ref:
                assert self.word(ref) == self.sym[self.callback]
                assert ref-60 not in clients
                clients.append(ref-60)
                ref = self.word(ref+4)
            addresses = self.nodes(server+76)
            for p in addresses:
                assert self.word(p+12) == 100+self.word(p+8)
        assert all(self.sizes[p] == ('data', 144) for p in data)
        assert set(self.sizes) == set(data+servers+addresses), self.sizes
        return data, clients, addresses

    def balanced(self):
        assert not self.spins and not self.mutexes
        assert self.word(self.sym['qmi_svc_event_notifier_port']) == (PORT if self.bound else 0)
        assert self.word(self.sym['qmi_svc_event_notifier_wq']) == (WQ if self.wq else 0)
        assert self.bound == self.wq

    def run(self, *args):
        self.in_monitor = False
        self.addr_attempts = 0
        return super().run(*args)

    def read_event(self, port, src, out, length):
        assert self.bound and port == PORT
        if not self.messages:
            return -42  # -ENOMSG
        cmd, i = self.messages.pop(0)
        msg = self.reserve('control', 20)
        self.put(msg, cmd, 43, (self.ins << 8)+2, 100+i, 200+i)
        self.put(out, msg)
        self.put(length, 20)
        return 0

    def replay_events(self, props, growth):
        self.reset(props)
        self.counts = (1, 2) if growth else (1, 1)
        assert not self.run(None)
        data, clients, addresses = self.state()
        assert len(data) == 1 and data == clients == self.submitted
        assert len(addresses) == 1
        self.submitted = []
        # NEW for the known server, NEW for a second port twice, REMOVE twice.
        self.messages = [(4, 0), (4, 1), (4, 1), (5, 0), (5, 0)]
        self.u.reg_write(UC_ARM_REG_SP, END-4096)
        self.u.reg_write(UC_ARM_REG_LR, END)
        self.u.reg_write(UC_ARM_REG_R0, self.sym['qmi_svc_event_work'])
        self.u.emu_start(self.sym['qmi_svc_event_worker'], END, count=50000)
        assert self.u.reg_read(UC_ARM_REG_PC) == END and not self.messages
        self.balanced()
        assert self.submitted == data and self.exits == data
        remaining, = self.state()[2]
        assert self.word(remaining+8) == 101 and self.word(remaining+12) == 201
        self.finish(1)

    def peer(self, add):
        """Use a second, independent client of the same QMI service."""
        self.in_monitor = True
        if add:
            self.put(PEER+60, self.sym[self.callback], 0, 0)
        fn = 'qmi_svc_event_notifier_' + ('register' if add else 'unregister')
        self.u.reg_write(UC_ARM_REG_SP, END-4096)
        self.u.reg_write(UC_ARM_REG_LR, END)
        args = (self.service, self.instance & 255, self.instance >> 8, PEER+60)
        for i, value in enumerate(args):
            self.u.reg_write(UC_ARM_REG_R0+i, value)
        self.u.emu_start(self.sym[fn], END, count=50000)
        assert self.u.reg_read(UC_ARM_REG_PC) == END
        assert not self.u.reg_read(UC_ARM_REG_R0)
        self.balanced()

    def finish(self, expected):
        assert self.run(None, 'exit') == 0
        self.balanced()
        self.clean()
        data, clients, addresses = self.state()
        assert not data and not clients and len(addresses) == expected

    def success(self):
        self.lookups, self.submitted = [], []
        assert self.run(None) == 0
        self.balanced()
        data, clients, addresses = self.state()
        assert len(data) == 1
        expected = min(self.counts) if self.ins else 0
        assert clients == (data if self.ins else [])
        assert self.submitted == (data if expected else [])
        assert self.lookups == (([0, self.counts[0]] if self.counts[0] else [0])
                                if self.ins else [])
        assert [self.word(p+8) for p in addresses] == list(range(100, 100+expected))
        self.finish(expected)

    def before(self, failure, result):
        data, clients, addresses = self.state()
        if failure == 'data':
            assert result == -12 and not (data or clients or addresses)
            self.balanced()
            self.clean()
        elif failure in ('port', 'qmi-wq'):
            assert not self.bound and not self.wq
            stale = self.word(self.sym['qmi_svc_event_notifier_wq'])
            assert stale == (WQ if failure == 'port' else 0)
            assert result == 0 and len(data) == 1 and clients == self.submitted == data
        elif failure == 'service':
            assert result == -14 and len(data) == 1 and not clients and not addresses
            assert not self.submitted
            self.balanced()
        elif failure == 'array':
            assert result == -12 and clients == data and len(data) == 1
            server, = self.nodes(self.sym['svc_event_nb_list'], 28)
            assert self.mutexes == {server+36} and not self.spins
            assert not addresses and not self.submitted
            # Observe leaked ownership only. Do not attempt to re-enter a held lock.
        else:
            assert failure in ('addr1', 'addr2')
            assert result == 0 and clients == data == self.submitted and len(data) == 1
            assert [self.word(p+8) for p in addresses] == ([101] if failure == 'addr1' else [100])
            self.balanced()

    def siblings(self, props, cached):
        self.reset(props)
        self.counts = (2, 2) if cached else (0, 0)
        self.peer(True)
        assert self.submitted == ([PEER] if cached else [])
        self.counts = (2, 2)
        self.lookups, self.submitted = [], []
        if not cached:
            # Fail after the first address and keep the existing listener intact.
            assert self.run('addr2') == -12 and self.hit == 1
            self.balanced()
            self.clean()
            assert self.state() == ([], [PEER], []) and not self.submitted
            self.lookups = []
        assert self.run(None) == 0
        self.balanced()
        data, clients, addresses = self.state()
        assert len(data) == 1 and sorted(clients) == sorted(data+[PEER])
        assert len(addresses) == 2
        assert self.lookups == ([] if cached else [0, 2])
        assert sorted(self.submitted) == sorted(data if cached else clients)
        assert not self.run(None, 'exit')
        self.clean()
        assert self.state() == ([], [PEER], addresses)
        self.peer(False)
        assert self.state() == ([], [], addresses)

    def slim(self, props, old):
        # ARM EABI layout of msm_slim_ctrl.qmi.nb. Stop the kthread at
        # the first loop boundary, before any actual bus work.
        nb = PEER+60
        self.reset(props)
        self.service, self.instance = 0x301, 1
        self.callback = 'ngd_qmi_available'
        self.put(nb, self.sym[self.callback], 0, 0)
        self.in_monitor = True
        for failure in ('array', None):
            self.fail, self.hit = failure, 0
            self.u.reg_write(UC_ARM_REG_SP, END-4096)
            self.u.reg_write(UC_ARM_REG_LR, END)
            self.u.reg_write(UC_ARM_REG_R0, nb-2892)
            self.u.emu_start(self.sym['ngd_notify_slaves'], END, count=50000)
            assert self.u.reg_read(UC_ARM_REG_PC) == END
            result = self.u.reg_read(UC_ARM_REG_R0)
            data, clients, addresses = self.state()
            assert not data
            if failure:
                assert result == 0xfffffff4 and self.hit == 1
                assert not addresses and not self.submitted
                if old:
                    assert clients == [PEER] and len(self.mutexes) == 1
                    return
                assert not clients
            else:
                assert not result and len(addresses) == 2
                assert self.submitted == clients == [PEER]
            self.balanced()
        self.peer(False)
        assert self.state() == ([], [], addresses)

    def exercise(self, props, old):
        self.reset(props)
        codes = ERRORS if self.ins else {'data': -12}
        for fail, code in codes.items():
            self.reset(props)
            result = self.run(fail)
            assert self.hit == 1, (self.name, fail, self.hit)
            if old:
                self.before(fail, result)
                continue
            assert result == code, (self.name, fail, result)
            self.balanced()
            self.clean()
            assert self.state() == ([], [], []) and not self.submitted
            self.success()  # immediate retry, no reset of service or driver state

        self.reset(props)
        self.success()
        if self.ins:
            self.replay_events(props, growth=not old)
            self.reset(props)
            self.counts = (2, 0)
            if old:
                assert not self.run(None) and len(self.submitted) == 1
                assert not self.state()[2]
            else:
                self.success()
                for counts in ((0, 0), (2, 1), (1, 2)):
                    self.reset(props)
                    self.counts = counts
                    self.success()
                self.siblings(props, False)
                self.siblings(props, True)
        return len(codes)


def main():
    if not __debug__:
        raise RuntimeError('Run without Python optimization to enable assertions')
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('build', type=Path)
    parser.add_argument('boot10', type=Path)
    parser.add_argument('--before', type=Path, help='check 11 Kbuild output')
    args = parser.parse_args()
    boot = args.boot10.read_bytes()
    assert sha256(boot).hexdigest() == BOOT10
    for old, build in ((True, args.before), (False, args.build)):
        if not build:
            continue
        config = (build/'.config').read_text().splitlines()
        assert 'CONFIG_MSM_QMI_INTERFACE=y' in config and 'CONFIG_SLIMBUS_MSM_NGD=y' in config
        mon = Monitor(build)
        for chip, rev, devices in trees(build, boot):
            for name, props in devices.items():
                instance = cells(props.get('qcom,ssctl-instance-id', bytes(4)))
                assert instance == (IDS[name],)
            dt = build/f'arch/arm/boot/dts/qcom/msm8974-sec-jactive-r{rev:02d}.dtb'
            tree = Tree(dt.read_bytes())
            tree.active('/soc/slim@fe12f000')
            assert tree.nodes['/soc/slim@fe12f000']['compatible'] == b'qcom,slim-ngd\0'
            mon.slim(devices['adsp'], old)
            result = {k: mon.exercise(p, old) for k, p in devices.items()}
            print('BASELINE' if old else 'PASS', hex(chip), f'r{rev:02d}', result, flush=True)
        if not old:
            print('PASS retries, registration and teardown, discovery count changes, event worker, peers, SLIMbus')


if __name__ == '__main__':
    main()
