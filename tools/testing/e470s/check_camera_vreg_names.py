#!/usr/bin/env python3
"""E470S check 34. Execute camera name parsing and selection in emulated ARM.
The only input from another board is the string/type tuple of each control.
The provider is a recording stub. It never acquires or powers a device.
"""
import argparse
import hashlib
import re
from pathlib import Path
from struct import pack
from subprocess import check_output

from unicorn.arm_const import UC_ARM_REG_SP
from check_jactive_leds import Probe
from check_ssr_probe import Driver, BASE

REF = '251c5495f8380c0d8d6c21282a83cb394fcbc41f'
SRC = 'arch/arm/boot/dts/qcom/msm8909-camera-sensor-skuc.dtsi'
BLOB = '95897da49ea06f183da7851e61e3aa6d0270cfcf'
NODE, PROPS, OUT, DEV, HANDLE = [BASE + i*4096 for i in range(1, 6)]
NAMES = 'qcom,cam-vreg-name'
CUSTOM = 'qcom,cam-custom-vreg-name'
TYPES = 'qcom,cam-vreg-type'
PAIR = ('cam_vio', 'cam_vana')


def controls():
    src = check_output(['git', 'show', REF + ':' + SRC])
    assert hashlib.sha1(b'blob %d\0' % len(src) + src).hexdigest() == BLOB
    nodes = re.findall(r'qcom,camera@(\w+)\s*\{(.*?)\n\s*\};', src.decode(), re.S)
    assert [n for n, _ in nodes] == ['42', '0', '1']
    for n, body in nodes:
        def prop(key):
            value, = re.findall(re.escape(key) + r'\s*=\s*([^;]+);', body)
            return value
        names, custom = [tuple(re.findall('"([^"]+)"', prop(k))) for k in (NAMES, CUSTOM)]
        types = tuple(map(int, prop(TYPES).strip('<> ').split()))
        assert names == custom == PAIR and types == (1, 0)
        yield n, names, custom, types


def strings(seq):
    return b''.join(s.encode() + b'\0' for s in seq)


class Replay(Driver):
    call = Probe.call

    def stubs(self):
        self.live = set()
        self.heap = BASE + 0x20000
        self.hook('of_find_property', self.find)
        self.hook('warn_slowpath_null', self.warn)
        # Both readers run without replacing their ARM instructions.
        self.hook('of_property_read_string_helper', self.observe)
        self.hook('of_property_read_u32_array', self.observe_cells)
        self.hook('__kmalloc', self.allocate)
        self.hook('kfree', self.release)
        self.hook('__dynamic_pr_debug', lambda *_: 0)
        self.hook('printk', lambda *_: 0)
        self.hook('regulator_get', self.record)
        for name in ('regulator_count_voltages', 'regulator_set_voltage',
                     'regulator_set_optimum_mode', 'regulator_enable',
                     'regulator_disable', 'regulator_put'):
            self.hook(name, self.forbidden)

    def warn(self, file, line, *_):
        where = self.string(file)
        assert where.endswith('include/linux/of.h') and line == 616, (where, line)
        self.warnings += 1
        return 0  # record the warning call without needing a running task for printk

    def forbidden(self, *_):
        raise AssertionError('unexpected operation after provider lookup')

    def find(self, node, key, sizeptr, _):
        assert node == NODE
        name = self.string(key)
        if name == CUSTOM and name not in self.props:
            return 0
        assert name in self.props, name
        v = self.props[name]
        p = PROPS + 256*list(self.props).index(name)
        assert len(v) < 240
        self.put(p, key, len(v), p+16 if v else 0)
        if v:
            self.u.mem_write(p+16, v)
        if sizeptr:
            self.put(sizeptr, len(v))
        return p

    def observe(self, node, key, dst, count):
        if self.string(key) == CUSTOM:
            assert node == NODE and dst and count == 1
            self.events.append('name%d' % self.word(self.u.reg_read(UC_ARM_REG_SP)))

    def observe_cells(self, node, key, dst, count):
        if self.string(key) == TYPES:
            assert node == NODE and dst and count == 2
            self.events.append('type')

    def allocate(self, size, *_):
        assert size in (56, 8)
        p = self.heap
        self.heap += 4096
        self.live.add(p)
        self.u.mem_write(p, bytes(size))
        return p

    def release(self, p, *_):
        self.live.remove(p)
        return 0

    def record(self, dev, key, *_):
        assert dev == DEV
        self.lookups.append(self.string(key))
        return -517

    def case(self, label, names, custom, types, expected):
        assert not self.live
        self.lookups, self.events, self.warnings = [], [], 0
        self.props = {NAMES: strings(names), TYPES: pack('>II', *types)}
        if custom is not None:
            self.props[CUSTOM] = strings(custom)
        for k in ('min-voltage', 'max-voltage', 'op-mode'):
            self.props['qcom,cam-vreg-' + k] = bytes(8)  # parse-only placeholders
        self.put(OUT, 0, 0)
        rc = self.call('msm_camera_get_dt_vreg_data', NODE, OUT, OUT+4)
        expected_warn = int(self.baseline and bool(custom))
        assert self.warnings == expected_warn, (label, self.warnings, expected_warn)
        count = self.word(OUT+4)
        if expected is None:
            attempted = ['name0', 'name1'] if custom else ['name0']
            assert (rc, count, self.events) == (-61, 0, attempted)
            assert not self.live and not self.lookups
        else:
            reads = ['name0', 'name1'] if custom is not None else []
            assert (rc, count, self.events) == (0, 2, reads + ['type'])
            table = self.word(OUT)
            assert self.live == {table} and not self.lookups
            for i in range(count):
                entry = table + 28*i
                assert self.string(self.word(entry)) == names[i]
                if custom is None:
                    assert self.word(entry+20) == 0
                else:
                    assert self.string(self.word(entry+20)) == custom[i]
                assert self.word(entry+24) == types[i]
                # Two independent observations, not a sequential power transaction.
                self.put(HANDLE, 0)
                res = self.call('msm_camera_config_single_vreg', DEV, entry, HANDLE, 1)
                assert res == -517 and self.word(HANDLE) == 0
            assert tuple(self.lookups) == expected, self.lookups
            self.release(table)  # caller ownership
        assert not self.live and self.warnings == expected_warn
        print('PASS', label, 'type_input=%s' % (types,), 'rc=%d count=%d' % (rc, count),
              'warn=%d' % self.warnings, 'read=' + ','.join(self.events),
              'by_slot=' + (','.join(self.lookups) or '-'))


def main(build, baseline):
    if not __debug__:
        raise RuntimeError('run without python -O')
    digest = hashlib.sha256((build/'vmlinux').read_bytes()).hexdigest()
    fixtures = list(controls())
    print('vmlinux', digest)
    print('fixture', REF, SRC, BLOB)
    model = Replay(build)
    model.baseline = baseline
    for n, names, custom, types in fixtures:
        model.case('CAF@' + n, names, custom, types, PAIR)
    _, names, custom, types = fixtures[0]
    model.case('empty-property', names, (), types, None)
    model.case('short', names, custom[:1], types, None)
    model.case('retry', names, custom, types, PAIR)
    model.case('reversed', names, custom[::-1], types, ('cam_vana', 'cam_vana'))
    independent = ('aliasA', 'aliasB')
    model.case('alias-first', names, independent, (1, 0), ('aliasA', 'cam_vana'))
    model.case('alias-second', names, independent, (0, 1), ('cam_vio', 'aliasB'))
    model.case('default-only', names, None, (0, 0), PAIR)
    print('PASS 10 cases, no hardware, no regulator operations beyond lookup')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('build', type=Path)
    parser.add_argument('--baseline', action='store_true',
                        help='require the eight pre-fix OF warnings')
    args = parser.parse_args()
    main(args.build, args.baseline)
