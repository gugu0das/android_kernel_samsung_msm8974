#!/usr/bin/env python3
"""ARM replay of E470S SSR and PIL registration only, using a Kbuild vmlinux.

All resources are bookkeeping in emulated memory. The driver core, device
nodes, power/clock resources, GPIO/IRQ, work queues and sysmon are mocks.
No firmware image or peripherals are used. Do not run the restart handlers.
"""
import argparse
import os
from ctypes import c_int32
from pathlib import Path
from struct import unpack_from, pack
from subprocess import check_output

from unicorn import Uc, UC_ARCH_ARM, UC_MODE_ARM, UC_HOOK_CODE
from unicorn.arm_const import UC_ARM_REG_LR, UC_ARM_REG_R0, UC_ARM_REG_SP, UC_ARM_REG_PC
from check_driver_image import Tree, cells, release_dtbs
from check_dhd_dt import BOOT10, sha256

BASE, END = 0xd0000000, 0xd00ff000
PDEV, Q6, NAME, NODE, HANDLE = [BASE+i*4096 for i in range(5)]
DEV = PDEV+16
GPIOS = ('err-fatal', 'stop-ack', 'err-ready', 'force-stop', 'proxy-unvote')
IRQ = {100+i: name for i, name in enumerate(GPIOS)}
IRQ[110] = 'wdog'
MSS = b'qcom,pil-q6v5-mss\0'
TZ = b'qcom,pil-tz-generic\0'


class Driver:
    def __init__(self, build):
        elf = build/'vmlinux'
        raw = elf.read_bytes()
        assert raw[:6] == b'\x7fELF\x01\x01' and unpack_from('<H', raw, 18)[0] == 40
        nm = check_output([os.getenv('CROSS_COMPILE', 'arm-eabi-')+'nm', str(elf)], text=True)
        self.sym = {sym: int(a, 16) for a, t, sym in
                    (row.split() for row in nm.splitlines() if len(row.split()) == 3)}
        u = self.u = Uc(UC_ARCH_ARM, UC_MODE_ARM)
        u.mem_map(0xc0000000, 0x2000000)
        u.mem_map(BASE, 0x100000)
        for i in range(unpack_from('<H', raw, 44)[0]):
            off = unpack_from('<I', raw, 28)[0]+i*32
            typ, start, va, pa, size, total, flags = unpack_from('<7I', raw, off)
            if typ == 1:
                assert 0xc0000000 <= pa <= 0xc2000000-total
                u.mem_write(pa, raw[start:start+size])
                if flags & 2:
                    self.data = pa, bytes(u.mem_read(pa, total))
        self.start_ctx = u.context_save()
        self.stubs()

    def put(self, addr, *val):
        self.u.mem_write(addr, pack('<'+'I'*len(val), *val))

    def word(self, addr):
        return unpack_from('<I', self.u.mem_read(addr, 4))[0]

    def string(self, addr):
        return bytes(self.u.mem_read(addr, 80)).split(b'\0')[0].decode()

    def hook(self, name, fn):
        a = self.sym[name]
        def cb(u, pc, length, data):
            regs = [u.reg_read(UC_ARM_REG_R0+i) for i in range(4)]
            out = fn(*regs)
            if out is not None:
                u.reg_write(UC_ARM_REG_R0, out & 0xffffffff)
                u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))
        self.u.hook_add(UC_HOOK_CODE, cb, begin=a, end=a)

    def take(self, item):
        assert item not in self.owned, (item, self.events)
        self.events.append('+'+item)
        self.owned.add(item)
        return 0

    def drop(self, item):
        if item not in self.owned:
            self.extra.append(item)
        self.owned.discard(item)
        self.events.append('-'+item)
        return 0

    def acquire(self, name, error, success=0):
        if self.fail == name:
            self.hit += 1
            return error
        self.take(name)
        return success

    def enter(self, name, ptr):
        self.stage = name
        if name == 'pil':
            self.desc = ptr
            assert self.word(ptr+8) == DEV
        if name == 'ssr':
            assert self.string(self.word(ptr)) == self.name
            assert self.word(ptr+264) == DEV

    def alloc(self, cache, flags, size, unused):
        assert size < 4096
        ptr = self.heap
        self.heap += 4096
        if self.stage == 'notify':
            self.stage = 'ssr'
            if self.fail == 'notify':
                self.hit += 1
                return 0
            # Shared notification heads outlive individual SSR registrations.
            assert self.name not in self.notifiers
            self.notifiers[self.name] = ptr
            return ptr
        self.allocs[ptr] = self.stage
        return self.acquire(self.stage, 0, ptr)

    def prop(self, node, key, *args):
        assert node == NODE
        return HANDLE if self.string(key) in self.props else 0

    def number(self, node, key, dst, size):
        assert node == NODE and size == 1
        value = self.props.get(self.string(key))
        if not value:
            return -22
        self.put(dst, cells(value)[0])
        return 0

    def text(self, node, key, dst, *args):
        assert node == NODE and self.string(key) == 'qcom,firmware-name'
        self.put(dst, NAME)
        return 0

    def gpio(self, node, key, *args):
        assert self.prop(node, key)
        role = self.string(key)[len('qcom,gpio-'):]
        if self.fail == 'defer-'+role:
            self.hit += 1
            return -517
        return GPIOS.index(role)+50

    def gpio_to_irq(self, pin, *_):
        if self.fail == 'map-'+GPIOS[pin-50]:
            self.hit += 1
            return -2  # SSR translates -ENOENT into -ENXIO, PIL forwards it.
        return pin+50

    def request(self, irq, token):
        key = IRQ[irq]
        if self.fail == key:
            self.hit += 1
            return -16
        self.tokens[irq] = token
        return self.take(key)

    def release(self, irq, token):
        assert self.tokens.pop(irq) == token
        return self.drop(IRQ[irq])

    def lock(self, addr, *_):
        assert addr not in self.locks
        self.locks.add(addr)
        return 0

    def unlock(self, addr, *_):
        self.locks.remove(addr)
        return 0

    def idname(self, ptr):
        if ptr == self.sym['pil_ida']:
            return 'pil-id'
        assert ptr == self.sym['subsys_ida']
        return 'ssr-id'

    def q6_init(self, *args):
        self.put(Q6+84, NAME, 0, DEV)
        return Q6

    def init_dev(self, dev, *_):
        self.dev = dev
        self.refs = 1
        return self.take('reference')

    def add_dev(self, dev, *_):
        assert self.refs == 1
        if self.fail == 'name':  # device_add rejects a missing device name
            return -22
        return self.acquire('device', -5)

    def register(self, dev, *_):
        self.init_dev(dev)
        return self.add_dev(dev)

    def get(self, dev, *_):
        assert dev == self.dev and self.refs
        self.refs += 1
        return dev

    def put_dev(self, dev, *_):
        assert self.refs and dev == self.dev
        self.refs -= 1
        if not self.refs:
            self.drop('reference')
            # A last put invokes the actual SSR release routine.
            self.u.reg_write(UC_ARM_REG_PC, self.sym['subsys_device_release'])
            return None
        return 0

    def unregister(self, dev, *_):
        self.drop('device')
        return self.put_dev(dev)

    def setname(self, *args):
        if self.fail == 'name':
            self.hit += 1
            return -12
        return 0

    def class_device(self, *_):
        return self.acquire('classdev', -12, HANDLE)

    def destroy_class(self, *_):
        return self.drop('classdev')

    def area(self, out, first, count, name):
        assert not first and count == 4
        self.put(out, 0x1d00000)
        return self.acquire('region', -12)

    def unregion(self, num, count, *_):
        if num != 0x1d00000 or count != 4:
            self.extra.append('partial-region')
            return 0
        return self.drop('region')

    def stubs(self):
        hook = self.hook
        for sym in ('printk dev_err __dynamic_pr_debug __dynamic_dev_dbg '
                    'snprintf __mutex_init mutex_destroy __raw_spin_lock_init '
                    '__init_waitqueue_head init_timer_key flush_delayed_work '
                    'wakeup_source_prepare wakeup_source_drop disable_irq '
                    'dev_set_drvdata of_read_clocks of_read_regs '
                    'regulator_set_voltage regulator_set_optimum_mode cdev_init').split():
            hook(sym, lambda *_: 0)
        for sym in ('devm_regulator_get devm_clk_get devm_ioremap '
                    'devm_request_and_ioremap msm_bus_cl_get_pdata '
                    'platform_get_resource_byname').split():
            hook(sym, lambda *_: HANDLE)
        hook('msm_bus_scale_register_client', lambda *_: 1)
        hook('of_property_match_string', lambda *_: -22)
        hook('devm_kmalloc', lambda *_: BASE+0x5000)
        hook('dev_get_drvdata', lambda *_: BASE+0x5000)
        hook('pil_q6v5_init', self.q6_init)
        hook('pil_desc_init', lambda x, *_: self.enter('pil', x))
        hook('subsys_register', lambda x, *_: self.enter('ssr', x))
        hook('kmem_cache_alloc_trace', self.alloc)
        hook('kfree', lambda p, *_: self.drop(self.allocs[p]) if p else 0)
        hook('of_find_property', self.prop)
        hook('of_get_property', self.prop)
        hook('of_property_read_u32_array', self.number)
        hook('of_property_read_string', self.text)
        hook('of_get_named_gpio_flags', self.gpio)
        hook('__gpio_to_irq', self.gpio_to_irq)
        hook('platform_get_irq', lambda *_: 110 if 'interrupts' in self.props else -6)
        hook('mutex_lock', self.lock)
        hook('mutex_unlock', self.unlock)
        hook('ida_simple_get', lambda p, *_: self.acquire(self.idname(p), -28, getattr(self, 'index', 0)))
        hook('ida_simple_remove', lambda p, *_: self.drop(self.idname(p)))
        hook('wakeup_source_add', lambda p, *_: self.take('wake-'+self.allocs[p & ~4095]))
        hook('wakeup_source_remove', lambda p, *_: self.drop(
            'wake-pil' if self.allocs.get(p & ~4095) == 'pil' else 'wake-ssr'))
        hook('srcu_init_notifier_head', lambda *_: 0)
        hook('subsys_notif_add_subsys', self.notify)
        hook('sysmon_notifier_register', lambda *_: self.acquire('sysmon', -12))
        hook('sysmon_notifier_unregister', lambda *_: self.drop('sysmon'))
        hook('debugfs_create_file', lambda *_: self.acquire('debug', 0, HANDLE))
        hook('debugfs_remove', lambda *_: self.drop('debug'))
        hook('dev_set_name', self.setname)
        hook('device_initialize', self.init_dev)
        hook('device_register', self.register)
        hook('device_add', self.add_dev)
        hook('device_del', lambda *_: self.drop('device'))
        hook('get_device', self.get)
        hook('put_device', self.put_dev)
        hook('device_unregister', self.unregister)
        hook('alloc_chrdev_region', self.area)
        hook('unregister_chrdev_region', self.unregion)
        hook('device_create', self.class_device)
        hook('device_destroy', self.destroy_class)
        hook('cdev_add', lambda *_: self.acquire('cdev', -16))
        hook('cdev_del', lambda *_: self.drop('cdev'))
        hook('request_threaded_irq', lambda irq, *_: self.request(irq, self.owner()))
        hook('devm_request_threaded_irq', lambda dev, irq, *_: self.request(irq, self.owner(8)))
        hook('free_irq', lambda irq, ptr, *_: self.release(irq, ptr))
        hook('devm_free_irq', lambda dev, irq, ptr, *_: self.release(irq, ptr))
        hook('create_ramdump_device', lambda *_: self.acquire('dump', 0, HANDLE))
        hook('destroy_ramdump_device', lambda *_: self.drop('dump'))
        hook('__alloc_workqueue_key', lambda *_: self.acquire('queue', 0, HANDLE))
        hook('destroy_workqueue', lambda *_: self.drop('queue'))

    def owner(self, offset=4):
        return self.word(self.u.reg_read(UC_ARM_REG_SP)+offset)

    def notify(self, name, *_):
        assert self.string(name) == self.name
        if self.fail == 'null-notify':  # synthetic invalid handle
            self.hit += 1
            return 0
        self.stage = 'notify'  # run the real lookup, allocation and insertion

    def reset(self, props):
        self.props = props
        self.name = props['qcom,firmware-name'].rstrip(b'\0').decode()
        self.driver = 'mss' if props['compatible'] == MSS else 'tz'
        self.u.context_restore(self.start_ctx)
        self.u.mem_write(*self.data)
        self.u.mem_write(BASE, bytes(0x30000))
        self.u.mem_write(NAME, props['qcom,firmware-name'])
        self.put(DEV+376, NODE)
        for sym in ('subsys_base_dir', 'char_class'):
            self.put(self.sym[sym], HANDLE)
        self.heap = BASE+0x10000
        self.allocs, self.tokens, self.notifiers = {}, {}, {}
        self.locks, self.owned = set(), set()
        self.refs, self.desc = 0, 0

    def run(self, stage, action='probe'):
        self.fail, self.hit = stage, 0
        # Fresh devm allocation on a retry, but no reset of kernel globals.
        if action == 'probe':
            self.u.mem_write(BASE+0x5000, bytes(4096))
            self.extra, self.events = [], []
        self.u.reg_write(UC_ARM_REG_SP, END-4096)
        self.u.reg_write(UC_ARM_REG_LR, END)
        self.u.reg_write(UC_ARM_REG_R0, PDEV)
        try:
            self.u.emu_start(self.sym['pil_'+self.driver+'_driver_'+action], END, count=50000)
            assert self.u.reg_read(UC_ARM_REG_PC) == END
            assert not self.locks
        except Exception:
            print(self.name, stage, self.events, hex(self.u.reg_read(UC_ARM_REG_PC)))
            raise
        return c_int32(self.u.reg_read(UC_ARM_REG_R0)).value

    def clean(self):
        assert not self.owned and not self.extra, (self.name, self.fail, self.events, self.extra)
        assert not self.refs and not self.tokens and not self.locks
        assert not self.word(self.desc+28)  # pil_desc.priv
        head = self.sym['subsys_list']
        assert self.word(head) == head == self.word(head+4)
        assert not self.word(self.sym['subsys_minors'])
        acquired = [e[1:] for e in self.events if e.startswith('+') and e[1:] in IRQ.values()]
        freed = [e[1:] for e in self.events if e.startswith('-') and e[1:] in IRQ.values()]
        assert freed == acquired[::-1], self.events
        if '-reference' in self.events:
            assert self.events.index('-reference') < self.events.index('-ssr')
            for item in ('-device', '-debug', '-cdev', '-classdev'):
                if item in self.events:
                    assert self.events.index(item) < self.events.index('-reference')
        if '-cdev' in self.events:
            assert self.events.index('-cdev') < self.events.index('-classdev')
            assert self.events.index('-classdev') < self.events.index('-region')

    def exercise(self, props, old):
        self.reset(props)
        assert self.run(None) == 0
        expected = {e[1:] for e in self.events if e.startswith('+')}
        assert {'ssr', 'pil', 'sysmon', 'device', 'classdev', 'cdev', 'dump'} <= expected
        lines = {'err-fatal', 'stop-ack', 'wdog', 'err-ready', 'proxy-unvote'}
        assert expected & lines == (set() if self.name == 'venus' else lines)
        assert ('queue' in expected) == (self.driver == 'mss')
        if not old:
            assert not self.run(None, 'exit')
            self.clean()
        faults = {'pil': -12, 'pil-id': -28, 'dump': -12, 'ssr': -12,
                  'notify': -22, 'null-notify': -22, 'ssr-id': -28, 'name': -12,
                  'debug': -12, 'device': -5, 'region': -12, 'classdev': -12,
                  'cdev': -16, 'sysmon': -12}
        if self.name != 'venus':
            faults.update({key: -16 for key in sorted(lines)})
            faults.update({'defer-'+key: -517 for key in GPIOS})
            faults.update({'map-'+key: -2 if key == 'proxy-unvote' else -6
                           for key in GPIOS if key != 'force-stop'})
        if self.driver == 'mss':
            faults['queue'] = -12
        for stage, code in faults.items():
            self.reset(props)
            result = self.run(stage)
            assert self.hit == 1, (stage, self.events)
            if old:
                if stage in ('notify', 'null-notify', 'classdev', 'queue'):
                    assert result == 0
                else:
                    assert result == (-22 if stage == 'name' else code), (stage, result)
                if stage == 'device':
                    assert {'device', 'ssr-id', 'ssr'} <= set(self.extra)
                if stage in ('pil-id', 'proxy-unvote', 'defer-proxy-unvote', 'map-proxy-unvote'):
                    assert self.word(self.desc+28) and 'pil' not in self.owned
                if stage == 'proxy-unvote':
                    assert 'pil-id' in self.owned
                if stage.startswith(('defer-', 'map-')) and not stage.endswith('proxy-unvote'):
                    assert {'classdev', 'cdev', 'region'} <= self.owned
                if stage == 'cdev':
                    assert 'partial-region' in self.extra
                if stage == 'err-ready':
                    assert {'err-fatal', 'stop-ack', 'wdog', 'cdev'} <= self.owned
                if stage == 'sysmon':
                    assert {'reference', 'device', 'classdev', 'cdev'} <= self.owned
                    if self.driver == 'mss':
                        assert {'queue', 'pil', 'pil-id'} <= self.owned
                continue
            assert result == code, (self.name, stage, code, result, self.events)
            self.clean()
            if stage in ('notify', 'null-notify'):
                assert not self.notifiers
            previous = self.notifiers.get(self.name)
            assert self.run(None) == 0 and self.owned == expected
            assert set(self.notifiers) == {self.name}
            if previous:
                assert self.notifiers[self.name] == previous
            assert not self.run(None, 'exit')
            self.clean()
        return len(faults)


class Group(Driver):
    """Isolate the four character slots with several live SSR instances."""

    def area(self, out, first, count, name):
        assert not first and count == 4 and not self.region
        self.put(out, 0x1d00000)
        self.region = True
        return 0

    def unregion(self, num, count, *_):
        assert self.region and not self.live and num == 0x1d00000 and count == 4
        self.region = False
        return 0

    def class_device(self, cls, parent, number, data):
        assert self.region and number == 0x1d00000+self.index
        return self.acquire('classdev', -12, HANDLE)

    def destroy_class(self, cls, number, *_):
        assert self.region and number == 0x1d00000+self.index
        return self.drop('classdev')

    def add_dev(self, dev, *_):
        rc = super().add_dev(dev)
        if self.hold and not rc:
            self.get(dev)
        return rc

    def call(self, function, ptr):
        self.u.reg_write(UC_ARM_REG_SP, END-4096)
        self.u.reg_write(UC_ARM_REG_LR, END)
        self.u.reg_write(UC_ARM_REG_R0, ptr)
        self.u.emu_start(self.sym[function], END, count=50000)
        assert self.u.reg_read(UC_ARM_REG_PC) == END and not self.locks
        assert not self.extra, self.extra
        return self.u.reg_read(UC_ARM_REG_R0)

    def attach(self, index, fail=None, hold=False):
        self.index, self.fail, self.hold = index, fail, hold
        self.owned, self.refs, self.hit = set(), 0, 0
        desc = BASE+0xa000+512*index
        self.name = 'test'+str(index)
        self.u.mem_write(desc, bytes(512))
        self.u.mem_write(desc+400, self.name.encode()+b'\0')
        self.put(desc, desc+400)
        self.put(desc+264, DEV)
        ptr = self.call('subsys_register', desc)
        if fail:
            code = {'classdev': -12, 'cdev': -16, 'full': -28}[fail]
            assert c_int32(ptr).value == code
            if hold:
                assert self.refs == 1
                assert self.owned == {'reference', 'wake-ssr', 'ssr-id', 'ssr'}
                self.call('put_device', self.dev)
            assert not self.owned and not self.refs
        else:
            assert self.refs == 1 and index not in self.live
            assert self.owned == {'ssr', 'wake-ssr', 'ssr-id', 'reference', 'debug',
                                  'device', 'classdev', 'cdev', 'sysmon'}
            self.live[index] = ptr, self.dev, self.owned
        self.check_slots()

    def detach(self, index):
        self.index, self.fail, self.hold, self.refs = index, None, False, 1
        ptr, self.dev, self.owned = self.live.pop(index)
        self.call('subsys_unregister', ptr)
        assert not self.owned and not self.refs
        self.check_slots()

    def retire_held(self, index):
        # A removed node may still have a live device reference. A new
        # registration must not inherit its minor before the last put.
        self.index, self.fail, self.hold, self.refs = index, None, False, 1
        ptr, self.dev, self.owned = self.live[index]
        assert self.call('get_device', self.dev) == self.dev
        self.call('subsys_unregister', ptr)
        assert self.refs == 1
        assert self.owned == {'reference', 'wake-ssr', 'ssr-id', 'ssr'}
        self.check_slots()
        self.attach(4, 'full')
        self.index, self.fail, self.refs = index, None, 1
        _, self.dev, self.owned = self.live.pop(index)
        self.call('put_device', self.dev)
        assert not self.owned and not self.refs
        self.check_slots()

    def check_slots(self):
        assert self.region == bool(self.live)
        assert self.word(self.sym['subsys_minors']) == sum(1 << i for i in self.live)

    def exercise_group(self):
        self.reset({'compatible': TZ, 'qcom,firmware-name': b'test\0'})
        self.put(DEV+376, 0)  # No board GPIOs in this isolated API check.
        self.region, self.live = False, {}
        self.events, self.extra = [], []
        self.attach(0)
        self.attach(1, 'classdev')
        self.attach(1, 'cdev', hold=True)
        for index in (1, 2, 3):
            self.attach(index)
        self.attach(4, 'full')
        self.retire_held(1)
        self.attach(1)
        for index in (2, 0, 1, 3):
            self.detach(index)
        self.attach(0)
        self.detach(0)
        print('PASS shared region, failed sibling, delayed put, capacity and slot reuse')


def trees(build, boot):
    config = (build/'.config').read_text().splitlines()
    for name in ('MSM_SUBSYSTEM_RESTART', 'MSM_PIL', 'MSM_PIL_SSR_GENERIC',
                 'MSM_PIL_MSS_QDSP6V5', 'MSM_SYSMON_COMM', 'DEBUG_FS'):
        assert 'CONFIG_'+name+'=y' in config
    entries = release_dtbs(boot)
    assert set(entries) == {(i, r) for i in (0x7e015201, 0xb8015201) for r in (0, 3)}
    for (chip, rev), original in sorted(entries.items()):
        path = build/f'arch/arm/boot/dts/qcom/msm8974-sec-jactive-r{rev:02d}.dtb'
        dt, old = Tree(path.read_bytes()), Tree(original)
        ids = cells(dt.nodes['/']['qcom,msm-id'])
        assert (chip, rev, 0) in zip(ids[::3], ids[1::3], ids[2::3])
        devices = {}
        for node, props in dt.nodes.items():
            if props.get('compatible') not in (TZ, MSS):
                continue
            dt.active(node)
            assert 'qcom,restart-group' not in props and 'qcom,is-not-loadable' not in props
            old.active(node)
            # DTS additions can renumber every later phandle. Compare the
            # actual provider path and keep every GPIO argument byte exact.
            prev = old.nodes[node]
            assert props.keys() == prev.keys(), node
            for key, data in props.items():
                if key.startswith('qcom,gpio-') or key.endswith('-supply'):
                    assert dt.handles[data[:4]] == old.handles[prev[key][:4]], (node,key)
                    assert data[4:] == prev[key][4:], (node,key)
                else:
                    assert data == prev[key], (node,key)
            name = props['qcom,firmware-name'].rstrip(b'\0').decode()
            assert (props['compatible'] == MSS) == (name == 'modem')
            roles = {key[10:] for key in props if key.startswith('qcom,gpio-')}
            assert roles == (set() if name == 'venus' else set(GPIOS))
            assert name not in devices
            devices[name] = props
        assert set(devices) == {'adsp', 'modem', 'venus', 'wcnss'}
        yield chip, rev, devices


def compare_samsung(reference, boot):
    """Compare the original four QCDT selections and resolve SMP2P providers."""
    assert sha256(reference).hexdigest() == (
        'c033d6cfdcf75597ec8f4be83e49949d3116012af12fd7aacd200c175821115f')
    a, b = release_dtbs(reference), release_dtbs(boot)
    assert set(a) == set(b)
    bindings = {'adsp': b'qcom,pil-q6v5-lpass\0', 'modem': MSS,
                'wcnss': b'qcom,pil-pronto\0', 'venus': b'qcom,pil-venus\0'}
    for key in a:
        original, current = Tree(a[key]), Tree(b[key])
        found = set()
        for path, props in current.nodes.items():
            if props.get('compatible') not in (TZ, MSS):
                continue
            original.active(path)
            prev = original.nodes[path]
            name = props['qcom,firmware-name'].rstrip(b'\0').decode()
            found.add(name)
            assert prev['compatible'] == bindings[name]
            assert prev['qcom,firmware-name'] == (b'mba\0' if name == 'modem'
                                                  else props['qcom,firmware-name'])
            common = {k for k in prev if k.startswith('qcom,gpio-')}
            extra = {'qcom,gpio-stop-ack'} if name in ('adsp', 'wcnss') else set()
            assert common.isdisjoint(extra)
            assert common | extra == {k for k in props if k.startswith('qcom,gpio-')}
            for k in common:
                src, dst = prev[k], props[k]
                assert original.handles[src[:4]] == current.handles[dst[:4]]
                assert original.gpio(src) == current.gpio(dst)
            for k in extra:
                assert props[k][:4] == props['qcom,gpio-err-ready'][:4]
                assert cells(props[k][4:]) == (3, 0)
        assert found == set(bindings)
    print('PASS Samsung 3.4 and BOOT10, four QCDT choices, PIL nodes and SMP2P GPIOs')


def main():
    if not __debug__:
        raise RuntimeError('Run without Python optimization to enable assertions')
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('build', type=Path)
    parser.add_argument('boot10', type=Path)
    parser.add_argument('--before', type=Path, help='check-10 Kbuild output')
    parser.add_argument('--booted34', type=Path, help='original Samsung 3.4 rollback image')
    args = parser.parse_args()
    boot = args.boot10.read_bytes()
    assert sha256(boot).hexdigest() == BOOT10
    if args.booted34:
        compare_samsung(args.booted34.read_bytes(), boot)
    for old, build in ((True, args.before), (False, args.build)):
        if not build:
            continue
        if not old:
            Group(build).exercise_group()
        driver = Driver(build)
        for chip, rev, devices in trees(build, boot):
            count = {key: driver.exercise(props, old) for key, props in devices.items()}
            print('BASELINE' if old else 'PASS', hex(chip), f'r{rev:02d}', count, flush=True)


if __name__ == '__main__':
    main()
