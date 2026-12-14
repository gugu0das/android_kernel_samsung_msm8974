#!/usr/bin/env python3
"""ARM V4L2 sensor-init dispatch using local build outputs and typed camera records.

Unicorn only. Model memory, device registration, logging and locks. Never
open a system device. The probe stub stands in for a successful sensor.
"""
import argparse
from ctypes import c_int32
import json
from pathlib import Path
from unicorn import UC_HOOK_CODE
from unicorn.arm_const import UC_ARM_REG_LR, UC_ARM_REG_R0
from check_jactive_leds import Probe
from check_ssr_probe import BASE, END, Driver

FILE, VDEV, SD, FH, INIT, BUF, DESC = [BASE+i*4096 for i in range(1, 8)]
USER, DATA = 0x100000, 0x101000


class Sensor(Driver):
    call = Probe.call

    def stubs(self):
        self.u.mem_map(USER, 8192)
        # Model a 3G/1G ARM task with two mapped low-address pages.
        # These are private Unicorn records, not pointers into a running OS.
        self.put(((END-4096-64) & ~8191)+8, 0xbf000000)
        self.probe_lr = None
        for symbol in ('video_usercopy', 'subdev_ioctl', 'subdev_do_ioctl',
                       'msm_sensor_init_subdev_ioctl', 'msm_sensor_driver_probe'):
            assert symbol in self.sym
        hooks = {
            'video_devdata': self.file_data,
            'dev_get_drvdata': self.dev_data,
            'printk': lambda *_: 0,
            '__dynamic_pr_debug': lambda *_: 0,
            '___ratelimit': lambda *_: 0,
            '__copy_from_user': self.copy_in,
            '__copy_to_user_std': self.copy_out,
            '__kmalloc': self.alloc,
            'kmem_cache_alloc_trace': lambda cache, flags, n, unused: self.alloc(n),
            'kfree': self.release,
            '__wake_up': self.signal, 'schedule_timeout': self.forbidden,
            'mutex_lock': self.lock, 'mutex_unlock': self.unlock,
            'msm_sensor_driver_probe': self.probe,
            'msm_sensor_init_subdev_ioctl': self.observe,
            'regulator_get': self.forbidden, 'gpio_request': self.forbidden,
            'msm_camera_power_up': self.forbidden, 'msm_camera_fill_vreg_params': self.forbidden
        }
        for name, fn in hooks.items():
            if name in self.sym:
                self.hook(name, fn)

    def forbidden(self, *_):
        raise AssertionError('unexpected power path or blocking wait')

    def signal(self, queue, *_):
        assert self.mode == 'done' and queue == INIT+self.abi['waitqueue']
        self.wakes += 1
        return 0

    def file_data(self, f, *_):
        assert f == FILE
        return VDEV

    def dev_data(self, d, *_):
        assert d == VDEV+self.abi['vdev']
        return SD

    def lock(self, key, *_):
        assert self.locked is None and INIT <= key < INIT+4096
        self.locked = key
        return 0

    def unlock(self, key, *_):
        assert self.locked == key
        self.locked = None
        return 0

    def copy_in(self, dst, src, size, _):
        assert src in (USER, DATA)
        assert size == (self.incoming['init_len'] if src == USER else self.abi['slave_len'])
        self.u.mem_write(dst, bytes(self.u.mem_read(src, size)))
        self.copies.append(size)
        return 0

    def copy_out(self, dst, src, size, _):
        assert dst == USER and size == self.incoming['init_len']
        self.u.mem_write(dst, bytes(self.u.mem_read(src, size)))
        self.outputs += 1
        return 0

    def alloc(self, size, *_):
        if size == self.abi['slave_len']:
            if self.mode == 'no-memory':
                return 0
            p = DESC
        else:
            assert size == self.incoming['init_len'], size
            p = BUF
        assert p not in self.live
        self.live.add(p)
        self.u.mem_write(p, bytes(size))
        return p

    def release(self, p, *_):
        if p:
            self.live.remove(p)
        return 0

    def observe(self, sd, command, arg, _):
        assert sd == SD and command == self.incoming['command']
        self.dispatched += 1

    def record(self, u, pc, size, _):
        self.returned.append(c_int32(u.reg_read(UC_ARM_REG_R0)).value)

    def probe(self, data, info, name, _):
        assert data == DATA and self.incoming == self.abi
        assert self.old or self.locked is not None
        if not self.old:
            assert self.word(INIT+self.abi['status']) == 0
        self.probes += 1
        lr = self.u.reg_read(UC_ARM_REG_LR)
        if self.probe_lr is None:
            self.probe_lr = lr
            self.u.hook_add(UC_HOOK_CODE, self.record, begin=lr, end=lr)
        assert self.probe_lr == lr
        if self.mode == 'ready':
            if not self.old:
                assert info == BUF+self.abi['info'] and name == BUF+self.abi['entity']
                self.u.mem_write(name, b'mock-sensor\0')
            return 0
        # Real probe for allocation failure or a board with no registered slot.
        assert self.mode in ('no-memory', 'no-slot')

    def run(self, abi, mode, slot=0):
        self.mode = mode
        self.incoming = abi
        self.live, self.locked = set(), None
        # Every previous request must already have balanced allocation and lock events.
        self.copies, self.returned = [], []
        self.probes = self.dispatched = self.outputs = self.wakes = 0
        self.u.mem_write(USER, bytes(8192))
        self.put(FILE+self.abi['fh'], FH)
        self.put(SD+self.abi['ops'], self.sym['msm_sensor_init_subdev_ops'])
        self.put(SD+self.abi['priv'], INIT)
        self.put(USER, abi[mode] if mode in ('done', 'wait') else abi['probe'])
        self.put(USER+abi['init_setting'], DATA)
        self.put(DATA+abi['camera_id'], slot)
        assert not self.word(self.sym['g_sctrl']+4*slot)
        rc = self.call('subdev_ioctl', FILE, abi['command'], USER)
        print(self.label, mode, 'slot', slot, hex(abi['command']), 'dispatch', self.dispatched,
              'probe', self.probes, 'inner', self.returned, 'outer', rc, 'copy', self.copies,
              'copyout', self.outputs, 'live', len(self.live))
        assert not self.live and self.locked is None and self.dispatched == 1
        assert self.wakes == int(mode == 'done')
        if mode in ('done', 'wait'):
            assert self.word(INIT+self.abi['status']) == 1
        if mode == 'ready' and not self.old:
            assert self.string(USER+abi['entity']) == 'mock-sensor'
        expect_inner = {'ready': [0], 'no-slot': [-22], 'no-memory': [-12]}.get(mode, [])
        expect_rc = {'legacy': -25, 'no-slot': -22, 'no-memory': -12}.get(mode, 0)
        if self.label != 'fixed':
            expect_rc = 0
        assert self.probes == len(expect_inner) and self.returned == expect_inner
        assert rc == expect_rc and self.outputs == int(rc == 0), (mode, rc, expect_rc)
        assert self.copies == [abi['init_len']] + ([abi['slave_len']] if mode == 'no-slot' else [])


def run(build, label, layouts):
    m = Sensor(build)
    m.label, m.old = label, label == 's34'
    m.abi = layouts['s34' if m.old else 's310']
    for slot in (0, 2):
        m.run(m.abi, 'ready', slot)
        if not m.old:
            m.run(layouts['s34'], 'legacy', slot)
            for mode in ('no-slot', 'ready', 'no-memory', 'ready', 'done', 'wait'):
                m.run(m.abi, mode, slot)
    print('PASS', label, 2 if m.old else 16, 'dispatch cases')


if __name__ == '__main__':
    if not __debug__:
        raise RuntimeError('assertions required')
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('build', type=Path)
    ap.add_argument('layout', type=Path)
    ap.add_argument('label', choices=('s34', 'baseline', 'fixed'))
    a = ap.parse_args()
    run(a.build, a.label, json.loads(a.layout.read_text()))
