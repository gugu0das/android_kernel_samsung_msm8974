#!/usr/bin/env python3
"""Run the JACTIVE CCI platform probe and MSM close-list registration on ARM.

The DT properties are real. Platform, MMIO, IRQ, allocation, GPIO, device core,
V4L2 and child enumeration are models. No hardware or userspace I/O.
"""
import argparse
from hashlib import sha256
from pathlib import Path

from check_c8_inventory import of_tables
from check_driver_image import cells, Tree, parts, release_dtbs
from check_jactive_camera_path import CCI, PINS, ROLLBACK
from check_jactive_leds import Probe
from check_ssr_probe import BASE, PDEV, DEV, Driver, UC_ARM_REG_SP

PADS = '/soc/gpio@fd510000'
MODES = {CCI+'/qcom,i2c_'+m+'_mode' for m in ('standard', 'fast', 'custom', 'fast_plus')}
NODE, REG, IRQ, VIDEO, MAP, DATA = [BASE+i*4096 for i in range(1, 7)]
CTRL, TABLE, TEMP = [BASE+i*4096 for i in range(32, 35)]
ERRORS = dict(alloc=-12, clocks=-22, rates=-22, name=-61, mem=-19, irq=-19,
              reserve=-16, map=-12, irq_request=-22, count=-22,
              table=-12, pin=-517, flags_alloc=-12, flags=-22, label=-61,
              register=-5)


class Platform(Driver):
    call = Probe.call

    def stubs(self):
        for name in ('printk', '__dynamic_pr_debug', '__mutex_init',
                     'mutex_destroy', '__init_waitqueue_head', '__raw_spin_lock_init'):
            self.hook(name, lambda *_: 0)
        for name, fn in {
                'kmem_cache_alloc_trace': lambda cache, mask, n, *_: self.alloc(n),
                '__kmalloc': lambda n, *_: self.alloc(n),
                'kfree': self.free, 'dev_set_drvdata': self.publish,
                'of_property_read_string_helper': self.string_property,
                'of_property_read_u32_array': self.uints,
                'of_get_property': self.prop,
                'of_find_node_by_name': self.child,
                'of_get_child_by_name': self.child,
                'of_count_phandle_with_args': self.count,
                'of_get_named_gpio_flags': self.gpio,
                'platform_get_resource_byname': self.resource,
                '__request_region': self.reserve, '__release_region': self.release,
                '__arm_ioremap': self.map, '__arm_iounmap': self.unmap,
                'request_threaded_irq': self.request, 'free_irq': self.free_irq,
                'disable_irq': self.disable, 'of_platform_populate': self.populate,
                'v4l2_device_register_subdev': self.register
        }.items():
            self.hook(name, fn)

    def init(self, dt):
        self.dt = dt
        self.nodes = {NODE: dt.nodes[CCI]}
        for i, (p, n) in enumerate(dt.nodes.items()):
            if p.rpartition('/')[0] == CCI:
                self.nodes[DATA+0x4000+256*i] = n
        self.put(DEV+376, NODE)
        self.put(PDEV, DATA)
        self.u.mem_write(DATA, b'cci\x00')
        start, size = cells(self.nodes[NODE]['reg'])
        self.put(REG, start, start+size-1)
        self.put(IRQ, 100, 100)
        self.head = self.sym['ordered_sd_list']
        self.put(self.head, self.head, self.head)
        self.put(self.sym['msm_v4l2_dev'], VIDEO)
        self.put(VIDEO, DEV)
        self.put(self.sym['g_cci_subdev'], 0)
        self.owned = []
        self.published = self.drvdata = 0
        self.events = []
        self.children = set()

    def get(self, name, ptr):
        self.events.append('+'+name)
        if self.fail == name:
            return 0
        assert name not in self.owned
        self.owned.append(name)
        return ptr

    def drop(self, name):
        self.events.append('-'+name)
        if self.strict:
            assert self.owned[-1] == name, (name, self.owned)
        self.owned.remove(name)
        return 0

    def alloc(self, size):
        if size in (792, 828, 844):  # FIX24, FIX25 init completion, FIX26 IRQ lock
            self.ctrl_size = size
        elif self.fail in ('count', 'optional'):
            # Old code truncates negative counts to u8. Stop that allocation here.
            assert size == 12 * (256 - (22 if self.fail == 'count' else 2))
            self.events.append('narrowed')
            return 0
        sizes = {self.ctrl_size: ('alloc', CTRL), 48: ('table', TABLE),
                 16: ('flags_alloc', TEMP)}
        name, ptr = sizes[size]
        self.u.mem_write(ptr, bytes(size))
        return self.get(name, ptr)

    def free(self, ptr, *_):
        if not ptr:
            return 0
        return self.drop({CTRL:'alloc', TABLE:'table', TEMP:'flags_alloc'}[ptr])

    def publish(self, dev, ptr, *_):
        assert dev == DEV
        self.drvdata = ptr
        return 0

    def resource(self, pdev, kind, key, *_):
        assert pdev == PDEV and self.string(key) == 'cci'
        name, ptr = {0x200: ('mem', REG), 0x400: ('irq', IRQ)}[kind]
        return 0 if self.fail == name else ptr

    def reserve(self, root, start, size, *_):
        assert (start, size) == cells(self.nodes[NODE]['reg'])
        return self.get('reserve', DATA+128)

    def release(self, *_):
        return self.drop('reserve')

    def map(self, *_):
        return self.get('map', MAP)

    def unmap(self, ptr, *_):
        assert ptr == MAP and 'irq_request' not in self.owned
        return self.drop('map')

    def request(self, irq, handler, *_):
        assert irq == 100 and handler == self.sym['msm_cci_irq']
        return 0 if self.get('irq_request', 1) else -22

    def disable(self, irq, *_):
        assert irq == 100 and 'irq_request' in self.owned
        return 0

    def free_irq(self, irq, ctrl, *_):
        assert irq == 100 and ctrl == CTRL
        return self.drop('irq_request')

    def count(self, ptr, key, *_):
        assert ptr == NODE and self.string(key) == 'gpios'
        if self.fail == 'count':
            return -22
        if self.fail == 'optional':
            return -2
        return len(self.nodes[ptr]['gpios'])//12

    def gpio(self, ptr, key, i, *_):
        if i == 2 and self.fail == 'pin':
            return -517
        return cells(self.nodes[ptr][self.string(key)])[3*i+1]

    def prop(self, ptr, key, length, *_):
        val = self.nodes[ptr][self.string(key)]
        if self.fail == 'rates':
            val = val[:-4]
        self.put(length, len(val))
        self.u.mem_write(DATA+256, val)
        return DATA+256

    def child(self, ptr, name, *_):
        assert ptr == NODE
        path = CCI+'/'+self.string(name)
        self.children.add(path)
        return next((addr for addr,n in self.nodes.items() if n is self.dt.nodes.get(path)), 0)

    def uints(self, ptr, key, out, n):
        key = self.string(key)
        if self.fail == 'flags' and key == 'qcom,gpio-tbl-flags':
            return -22
        if key not in self.nodes[ptr]:
            return -22
        values = cells(self.nodes[ptr][key])
        assert n == len(values)
        self.put(out, *values)
        return 0

    def string_property(self, ptr, key, output, size):
        name = self.string(key)
        items = self.nodes[ptr][name].rstrip(b'\0').split(b'\0')
        if not output:
            return -22 if self.fail == 'clocks' else len(items)
        idx = self.word(self.u.reg_read(UC_ARM_REG_SP))
        if idx == 2 and self.fail == ('name' if name == 'clock-names' else 'label'):
            return -61
        addr = DATA+1024+128*idx+(0 if name == 'clock-names' else 512)
        self.u.mem_write(addr, items[idx]+b'\0')
        self.put(output, addr)
        return 1

    def register(self, video, sd, *_):
        assert video == VIDEO and not self.published
        assert 'irq_request' in self.owned
        self.events.append('register')
        if self.fail == 'register':
            return -5
        self.published = sd
        return 0

    def populate(self, ptr, _, __, dev):
        assert ptr == NODE and dev == DEV
        self.events.append('populate')
        return 0

    def attempt(self, fail):
        self.fail = fail
        self.events = []
        self.children.clear()
        return self.call('msm_cci_probe', PDEV)

    def result(self):
        return (self.owned, self.drvdata, self.published,
                self.word(self.sym['g_cci_subdev']), self.word(self.head) != self.head)


    def success(self, optional=False):
        assert self.attempt('optional' if optional else None) == 0
        owned, drv, video, glob, linked = self.result()
        assert drv == video == glob == CTRL+4 and linked
        node = self.word(self.head)
        assert self.word(self.head+4) == node
        assert self.word(node) == self.word(node+4) == self.head
        assert self.children == MODES, self.children
        assert self.events.count('register') == 1 and self.events[-1] == 'populate'
        held = ['alloc', 'reserve', 'map', 'irq_request']
        if not optional:
            held.append('table')
            for i, label in enumerate(self.nodes[NODE]['qcom,gpio-tbl-label'].split(b'\0')[:-1]):
                at = TABLE+12*i
                assert (self.word(at), self.word(at+4)) == (19+i, 1)
                assert self.string(self.word(at+8)) == label.decode()
        assert sorted(held) == sorted(owned)
        if self.strict:
            assert 'narrowed' not in self.events
        if self.strict and not optional:
            assert self.events.index('+table') < self.events.index('register')

    def peers(self, dt, baseline):
        # A CCI failure must not unlink camera clients already in the close list.
        # In struct msm_sd_subdev close_seq immediately precedes list on ARM32.
        low, high = BASE+0x38000, BASE+0x39000
        self.init(dt)
        self.put(self.head, low, high)
        self.put(low-4, 0, high, self.head)
        self.put(high-4, 0x7fffffff, self.head, low)
        rc = self.attempt('register')
        node = self.word(low)
        if baseline:
            assert rc == 0 and node != high and self.word(node) == high
            return
        assert rc == -5 and node == high and self.word(high+4) == low
        assert not self.owned and not self.drvdata and not self.published
        assert self.attempt(None) == 0
        node = self.word(low)
        assert CTRL < node < CTRL+self.ctrl_size and self.word(node) == high
        assert self.word(node+4) == low and self.word(high+4) == node
        for at, nxt, prev in ((self.head, low, high), (low, node, self.head),
                              (high, self.head, node)):
            assert self.word(at) == nxt and self.word(at+4) == prev

    def check(self, dt, baseline):
        self.strict = not baseline
        self.init(dt)
        self.success()
        self.init(dt)
        self.success(optional=True)
        self.peers(dt, baseline)
        for name, expected in ERRORS.items():
            self.init(dt)
            rc = self.attempt(name)
            owned, drv, video, glob, linked = self.result()
            if baseline:
                expected_old = {'alloc': -12, 'clocks': -14, 'name': -14}.get(name, 0)
                assert rc == expected_old, (name, rc, self.events)
                assert bool(drv) == (name != 'alloc')
                visible = name in ('count', 'table', 'pin', 'flags_alloc', 'flags',
                                   'label', 'rates', 'register')
                assert bool(glob) == linked == visible
                assert bool(video) == (visible and name != 'register')
                if name == 'irq_request':
                    assert owned == ['map']
                if name == 'count':
                    assert 'narrowed' in self.events
                if name == 'register':
                    assert linked and not video and glob and 'populate' in self.events
                continue
            assert rc == expected, (name, rc, self.events)
            assert self.result() == ([], 0, 0, 0, False), (name, self.result())
            assert self.word(self.head+4) == self.head
            assert 'populate' not in self.events and 'narrowed' not in self.events
            assert ('register' in self.events) == (name == 'register')
            # Preserve globals, list and device instance across the retry.
            self.success()


def linked(build, samsung=False):
    ids = of_tables((build/'vmlinux').read_bytes())
    config = (build/'.config').read_text().splitlines()
    assert 'CONFIG_MSM_CCI=y' in config
    if samsung:
        assert 'CONFIG_IMX135=y' in config
    assert 'msm_cci_dt_match' in ids['qcom,cci']
    assert 'msm_sensor_driver_dt_match' in ids['qcom,camera']
    assert not ids.get('qcom,imx135')
    symbols = {v[2]: int(v[0],16) for line in (build/'System.map').read_text().splitlines()
               if len(v := line.split()) == 3}
    assert 'imx135_platform_probe' not in symbols
    assert (symbols['__initcall_msm_init6'] < symbols['__initcall_msm_cci_init_module6']
            < symbols['__initcall_msm_sensor_driver_init6'])


def board(old, new, chip, revision):
    ids = cells(new.nodes['/']['qcom,msm-id'])
    assert (chip, revision, 0) in set(zip(*[iter(ids)]*3))
    for dt in (old, new):
        dt.active(CCI)
        dev = dt.nodes[CCI]
        assert dev['compatible'] == b'qcom,cci\0'
        assert cells(dev['reg']) == (0xfda0c000, 4096)
        assert cells(dev['interrupts']) == (0, 50, 0)
        assert dev['reg-names'] == dev['interrupt-names'] == b'cci\0'
        assert cells(dev['qcom,gpio-tbl-flags']) == (1, 1, 1, 1)
        assert len(dev['gpios']) == 48
        for i in range(4):
            pin = dev['gpios'][12*i:12*(i+1)]
            assert dt.handles[pin[:4]] == PADS and cells(pin[4:]) == (19+i, 0)
    dev = new.nodes[CCI]
    assert dev['qcom,gpio-tbl-label'] == old.nodes[CCI]['qcom,gpio-tbl-label']
    assert dev['clock-names'].split(b'\0')[:-1] == [
        b'camss_top_ahb_clk', b'cci_src_clk', b'cci_ahb_clk', b'cci_clk']
    assert cells(dev['qcom,clock-rates']) == (0, 19200000, 0, 0, 0, 37500000, 0, 0)
    mmss = '/soc/qcom,mmsscc@fd8c0000'
    new.active(mmss)
    assert new.nodes[mmss]['compatible'] == b'qcom,mmsscc-8974v2\0'
    assert MODES <= new.nodes.keys()
    for mode in MODES:
        source = cells(new.nodes[mode].get('qcom,cci-clk-src', b''))
        assert source == ((37500000,) if 'fast_plus' in mode else ())
    assert not any('compatible' in n for p,n in new.nodes.items() if p.startswith(CCI+'/'))
    for slot in ('34', '0'):
        old.active(CCI+'/qcom,camera@'+slot)
    a, b = [old.nodes[CCI+'/qcom,camera@'+s] for s in ('34', '0')]
    assert a['compatible'] == b'qcom,imx135\0' and b['compatible'] == b'qcom,camera\0'
    assert cells(b['cell-index']) == cells(a['qcom,cci-master']) == (0,)
    for key in ('gpios', 'qcom,cci-master', 'qcom,gpio-req-tbl-num', 'qcom,cam-vreg-name',
                'qcom,cam-vreg-min-voltage', 'qcom,cam-vreg-max-voltage'):
        assert a[key] == b[key]
    for name in ('cam_vdig', 'cam_vana', 'cam_vio', 'cam_vaf'):
        key = name+'-supply'
        assert a[key] == b[key] and a[key] in old.handles
    for i, gpio in enumerate((15, 25, 12, 29, 30)):
        pin = a['gpios'][12*i:12*(i+1)]
        assert old.handles[pin[:4]] == (PINS if i else PADS)
        assert cells(pin[4:]) == (gpio, 0)
    assert 'qcom,cam-power-seq-type' in a and 'qcom,cam-power-seq-type' not in b


def main():
    if not __debug__:
        raise RuntimeError('assertions required')
    ap = argparse.ArgumentParser(description=__doc__)
    for key in ('samsung', 'rollback', 'build'):
        ap.add_argument(key, type=Path)
    ap.add_argument('--baseline', action='store_true', help='require FIX23 failure signatures')
    args = ap.parse_args()
    image = args.rollback.read_bytes()
    assert sha256(image).hexdigest() == ROLLBACK
    assert parts(image)[0] == (args.samsung/'arch/arm/boot/zImage').read_bytes()
    linked(args.samsung, True)
    linked(args.build)
    model = Platform(args.build)
    refs = release_dtbs(image)
    assert set(refs) == {(c,r) for c in (0x7e015201, 0xb8015201) for r in (0,3)}
    for (chip, rev), raw in sorted(refs.items()):
        path = 'arch/arm/boot/dts/qcom/msm8974-sec-jactive-r%02d.dtb' % rev
        dt = Tree((args.build/path).read_bytes())
        board(Tree(raw), dt, chip, rev)
        model.check(dt, args.baseline)
        result = 'FIX23 reproduced' if args.baseline else 'errors, unwind, retry passed'
        print(f'{chip:#x} r{rev:02d} CCI ARM | normal, optional pins, peers, {len(ERRORS)} {result}')


if __name__ == '__main__':
    main()
