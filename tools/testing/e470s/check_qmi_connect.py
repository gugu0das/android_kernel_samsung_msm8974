#!/usr/bin/env python3
"""Replay QMI destination ownership in the E470S ARM kernel.

Use the real QMI create, connect, indication registration and destroy routines.
IPC ports, service lookup, allocation, locks and scheduling are local models.
No messages, firmware or external endpoints are used.
"""
import argparse
from pathlib import Path

from check_driver_image import Tree
from check_sysmon_lifetime import BASE, BOOT10, Lifetime, sha256, trees

# jactivelteskt arm-eabi layout. Assert the pointer, allocation, lock and
# assigned service/address against the actual instructions on each run.
HANDLE_SIZE, DEST_SIZE = 316, 12
CTRL, THREAD = BASE+0x62000, BASE+0x64000
FAILURES = {'alloc': -12, 'missing': -19, 'reset': -102}
LOCK, RESET, DEST, SERVICE = 28, 92, 196, 200


class Connection(Lifetime):
    def hook(self, name, fn):
        if name in ('qmi_handle_create', 'qmi_register_ind_cb', 'qmi_handle_destroy'):
            return
        if name == 'qmi_connect_to_service':
            # Observe the real entry, replacing the check 13 transport mock.
            fn = self.begin
        super().hook(name, fn)

    def stubs(self):
        super().stubs()
        self.hook('__init_kthread_worker', lambda *_: 0)
        self.hook('kthread_create_on_node', self.start_thread)
        self.hook('wake_up_process', self.wake)
        self.hook('flush_kthread_worker', self.flush_worker)
        self.hook('kthread_stop', self.stop_thread)
        self.hook('flush_workqueue', self.flush)
        self.hook('msm_ipc_router_close_port', self.close)

    def reset(self, props):
        super().reset(props)
        self.mem, self.ports, self.queues = {}, {}, set()
        self.freed, self.allocations, self.matches = [], [], []
        self.cursor = BASE+0x40000
        self.fault = self.active = self.temp = None
        self.reset_pending = False
        self.thread = None
        self.selects = self.attempts = 0

    def new(self):
        self.cursor += 512
        assert self.cursor < BASE+0x60000
        self.u.mem_write(self.cursor, bytes(512))
        return self.cursor

    def begin(self, handle, svc, ver, ins):
        assert svc == self.service and (ins << 8 | ver) == self.instance
        assert not handle or handle in self.clients
        self.active = handle
        self.temp = None
        self.attempts += 1

    def alloc(self, cache, flags, size, unused):
        if size not in (HANDLE_SIZE, DEST_SIZE):
            return super().alloc(cache, flags, size, unused)
        assert not self.spins
        if size == DEST_SIZE and self.fault == 'alloc':
            return 0
        ptr = self.new()
        self.mem[ptr] = size
        if size == HANDLE_SIZE:
            self.clients[ptr] = True
        else:
            assert self.active in self.clients and self.temp is None
            self.temp = ptr
            self.allocations.append(ptr)
        return ptr

    def free(self, ptr, *_):
        if not ptr or ptr < BASE+0x40000:
            return super().free(ptr)
        size = self.mem.pop(ptr)
        if size == DEST_SIZE:
            assert not self.spins and self.active+LOCK not in self.mutexes
            self.freed.append(ptr)
        else:
            assert size == HANDLE_SIZE and self.word(ptr+RESET) == 1
            assert not self.word(ptr+DEST) or self.word(ptr+DEST) in self.freed
            assert ptr not in self.ports.values() and self.word(ptr+24) not in self.queues
            del self.clients[ptr]
        return 0

    def queue(self, name, *args):
        if self.string(name) == '%s' and self.string(self.owner()).startswith('qmi_hndl'):
            ptr = self.new()
            self.queues.add(ptr)
            return ptr
        return super().queue(name, *args)

    def flush(self, queue, *_):
        assert queue in self.queues
        return 0

    def destroy(self, ptr, *_):
        if ptr in self.queues:
            self.queues.remove(ptr)
            return 0
        return super().destroy(ptr)

    def port(self, callback, priv, *args):
        if callback != self.sym['qmi_event_notify']:
            return super().port(callback, priv, *args)
        assert priv in self.clients
        port = self.new()
        self.ports[port] = priv
        return port

    def close(self, ptr, *_):
        assert self.ports.pop(ptr) in self.clients
        return 0

    def bind(self, ptr, *args):
        if ptr in self.ports:
            return 0
        return super().bind(ptr, *args)

    def lookup(self, name, dst, capacity, mask):
        if not dst or dst in self.sizes:
            return super().lookup(name, dst, capacity, mask)
        assert self.active in self.clients and self.mem[self.temp] == DEST_SIZE
        assert capacity == 1 and mask == 0xffffffff
        assert self.word(name) == self.service and self.word(name+4) == self.instance
        self.matches.append(self.temp)
        if self.fault == 'missing':
            return 0
        self.put(dst, 100, 200, self.service, self.instance)
        self.reset_pending = self.fault == 'reset'
        return 2 if self.fault == 'multiple' else 1

    def lock(self, addr, *_):
        if self.reset_pending:
            # Model a reset observed on acquisition after successful lookup.
            assert addr == self.active+LOCK
            self.put(self.active+RESET, 1)
            self.reset_pending = False
        return super().lock(addr)

    def create(self):
        ptr = self.call('qmi_handle_create', self.sym['sysmon_clnt_notify'], BASE+8)
        ptr &= 0xffffffff
        assert self.mem[ptr] == HANDLE_SIZE and not self.word(ptr+DEST)
        assert self.word(ptr+24) in self.queues
        assert self.ports[self.word(ptr+8)] == self.ports[self.word(ptr+12)] == ptr
        return ptr

    def attempt(self, ptr, fault=None):
        self.fault = fault
        result = self.call('qmi_connect_to_service', ptr, self.service,
                           self.instance & 255, self.instance >> 8)
        assert not self.reset_pending
        return result

    def drop_client(self, ptr):
        assert self.call('qmi_handle_destroy', ptr) == 0
        assert ptr not in self.clients

    def linked(self, ptr):
        assert ptr in self.clients and self.word(ptr+RESET) == 0
        dest = self.word(ptr+DEST)
        assert dest == self.temp and self.mem[dest] == DEST_SIZE
        assert self.word(ptr+SERVICE) == self.service
        assert self.word(dest) == 2  # MSM_IPC_ADDR_ID in a zeroed allocation
        assert (self.word(dest+4), self.word(dest+8)) == (100, 200)
        assert dest not in self.freed
        return dest

    def clean_clients(self, leftovers):
        self.balanced()
        assert not self.clients and not self.ports and not self.queues
        assert not self.thread
        table = self.sym['handle_hash_tbl']
        assert not self.word(table) and not self.word(table+4)
        assert self.mem == {p: DEST_SIZE for p in leftovers}, self.mem
        assert sorted(self.freed+leftovers) == sorted(self.allocations)
        assert self.allocations == self.matches

    def lost(self, fault, old):
        if fault == 'alloc':
            assert self.temp is None
            return []
        assert self.temp and self.temp in self.allocations
        assert (self.temp in self.mem) == old
        return [self.temp] if old else []

    def check_direct(self, props, old):
        self.reset(props)
        assert self.attempt(0) == -22 and not self.allocations
        self.clean_clients([])
        for fault in (None, 'multiple'):
            self.reset(props)
            ptr = self.create()
            assert self.attempt(ptr, fault) == 0
            self.linked(ptr)
            self.drop_client(ptr)
            self.clean_clients([])

        for fault, rc in FAILURES.items():
            for existing in (False, True):
                self.reset(props)
                ptr = self.create()
                if existing:
                    assert self.attempt(ptr) == 0
                    self.linked(ptr)
                before = self.word(ptr+DEST), self.word(ptr+SERVICE)
                assert self.attempt(ptr, fault) == rc
                assert (self.word(ptr+DEST), self.word(ptr+SERVICE)) == before
                if existing:
                    assert self.mem[before[0]] == DEST_SIZE
                failed = self.lost(fault, old)
                if existing or fault == 'reset':
                    # Never clear a reset bit or overwrite a live binding.
                    self.drop_client(ptr)
                    self.clean_clients(failed)
                    ptr = self.create()
                assert self.attempt(ptr) == 0
                self.linked(ptr)
                self.drop_client(ptr)
                self.clean_clients(failed)

    def check_sysmon(self, props, old):
        self.reset(props)
        if not self.ins:
            self.ready()
            self.remove()
            self.finished()
            assert not self.attempts
            self.clean_clients([])
            return 1
        for fault in FAILURES:
            self.reset(props)
            self.ready()
            self.fault = fault
            self.work(8)
            assert self.attempts == 1 and not self.word(self.obj+56)
            failed = self.lost(fault, old)
            self.clean_clients(failed)
            self.signal(5)
            self.work(24)
            self.fault = None
            self.signal(4)
            self.work(8)
            assert self.attempts == 2
            ptr = self.word(self.obj+56)
            self.linked(ptr)
            assert self.word(ptr+212) == self.sym['sysmon_ind_cb']
            assert self.word(ptr+216) == self.obj
            self.remove()
            self.finished()
            self.clean_clients(failed)
        return len(FAILURES)

    def start_thread(self, fn, worker, *_):
        assert not self.thread and fn == self.sym['kthread_worker_fn']
        assert worker == CTRL+2832
        self.thread = 'created'
        return THREAD

    def wake(self, task, *_):
        assert task == THREAD and self.thread == 'created'
        self.thread = 'running'
        return 1

    def flush_worker(self, worker, *_):
        assert worker == CTRL+2832 and self.thread == 'running'
        self.thread = 'flushed'
        return 0

    def stop_thread(self, task, *_):
        assert task == THREAD and self.thread == 'flushed'
        self.thread = None
        return 0

    def send(self, handle, *_):
        # Emulate only the SLIMbus selection response after a real connect.
        assert self.thread == 'running' and self.word(CTRL+2752) == handle
        self.linked(handle)
        self.selects += 1
        if self.fault == 'select':
            return -110
        self.put(self.owner(), 0, 0)
        return 0

    def check_slim(self, props, old):
        for fault, rc in dict(FAILURES, select=-110).items():
            self.reset(props)
            self.service, self.instance = 0x301, 1
            self.u.mem_write(CTRL, bytes(4096))
            self.put(CTRL+448, 1)
            self.fault = fault
            assert self.call('msm_slim_qmi_init', CTRL, 0) == rc
            assert not self.word(CTRL+2752) and not self.word(CTRL+2756)
            assert self.selects == int(fault == 'select')
            failed = [] if fault == 'select' else self.lost(fault, old)
            self.clean_clients(failed)
            self.fault = None
            assert self.call('msm_slim_qmi_init', CTRL, 0) == 0
            assert self.selects == 1+int(fault == 'select')
            self.linked(self.word(CTRL+2752))
            self.call('msm_slim_qmi_exit', CTRL)
            assert not self.word(CTRL+2752) and not self.word(CTRL+2756)
            self.clean_clients(failed)


def main():
    if not __debug__:
        raise RuntimeError('Run without Python optimization to enable assertions')
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('build', type=Path)
    parser.add_argument('boot10', type=Path)
    parser.add_argument('--before', type=Path, help='check 13 Kbuild output')
    args = parser.parse_args()
    boot = args.boot10.read_bytes()
    assert sha256(boot).hexdigest() == BOOT10
    for old, build in ((True, args.before), (False, args.build)):
        if not build:
            continue
        config = (build/'.config').read_text().splitlines()
        assert 'CONFIG_MSM_QMI_INTERFACE=y' in config and 'CONFIG_SLIMBUS_MSM_NGD=y' in config
        instance = Connection(build)
        direct = False
        for chip, rev, devices in trees(build, boot):
            if not direct:
                instance.check_direct(devices['adsp'], old)
                direct = True
                print('BASELINE' if old else 'PASS', 'direct 9, temporary addresses',
                      'retained on missing/reset' if old else 'released on missing/reset')
            dt = build/f'arch/arm/boot/dts/qcom/msm8974-sec-jactive-r{rev:02d}.dtb'
            tree = Tree(dt.read_bytes())
            tree.active('/soc/slim@fe12f000')
            assert tree.nodes['/soc/slim@fe12f000']['compatible'] == b'qcom,slim-ngd\0'
            instance.check_slim(devices['adsp'], old)
            results = {k: instance.check_sysmon(p, old) for k, p in devices.items()}
            print('BASELINE' if old else 'PASS', hex(chip), f'r{rev:02d}', results, 'SLIMbus 4')


if __name__ == '__main__':
    main()
