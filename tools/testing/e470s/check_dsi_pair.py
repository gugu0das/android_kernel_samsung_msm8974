#!/usr/bin/env python3
"""Exercise the C8 ARM probe wrapper and default DSI lookup for every QCDT.
No board IO. MDP is ready, no explicit panel override. Final panel init and
registration, GPIO and pin providers, kernel API and diagnostic sink are mocks.
"""
import argparse
from ctypes import c_int32
from pathlib import Path

from check_driver_image import Tree, cells, release_dtbs
from check_ssr_probe import BASE, END, PDEV, DEV, Driver
from unicorn.arm_const import UC_ARM_REG_LR, UC_ARM_REG_R0, UC_ARM_REG_SP, UC_ARM_REG_PC

UTIL, INTF, STATE, PANEL = [BASE + i * 4096 for i in range(1, 5)]
PREF = 'qcom,dsi-pref-prim-pan'


class Pair(Driver):
    def stubs(self):
        # C8 Kbuild ABI. Execute MOV r0,0 / BX lr for panel_intf_type().
        self.put(INTF, 0xe3a00000, 0xe12fff1e)
        self.put(UTIL, 1)
        self.put(UTIL+52, INTF)
        self.hook('mdss_get_util_intf', lambda *_: UTIL)
        self.hook('dev_get_drvdata', lambda *_: self.data_ptr)
        self.hook('dev_set_drvdata', self.set_data)
        self.hook('devm_kmalloc', self.allocate)
        self.hook('devm_kfree', self.release)
        for name in ('printk', '__dynamic_pr_debug', 'dev_err', 'of_platform_populate',
                     'mdss_panel_get_boot_cfg'):
            self.hook(name, lambda *_: 0)
        for name in ('devm_pinctrl_get', 'pinctrl_lookup_state'):
            self.hook(name, lambda *_: STATE)
        self.hook('of_machine_is_compatible', lambda k,*_: int(self.string(k) == 'samsung,jactivelteskt'))
        self.hook('of_get_named_gpio_flags', self.gpio)
        for name in ('of_get_property', 'of_find_property'):
            self.hook(name, self.prop)
        self.hook('of_get_child_by_name', self.child)
        self.hook('of_get_next_child', self.next_child)
        self.hook('of_property_read_u32_array', self.number)
        self.hook('of_property_read_string', self.text)
        self.hook('of_parse_phandle', self.resolve)
        self.hook('mdss_dsi_panel_init', self.panel_init)
        self.hook('dsi_panel_device_register', self.register)
        self.hook('e470s_diag_mark', self.mark)

    def mark(self, kind, rc, *_):
        self.marks.append((kind, c_int32(rc).value))
        return 0

    def set_data(self, dev, ptr, *_):
        assert dev == DEV
        self.data_ptr = ptr
        return 0

    def allocate(self, dev, size, *_):
        assert dev == DEV and 0 < size < 0x8000
        ptr = self.heap
        self.heap += 0x8000
        assert self.heap < BASE+0xe0000
        self.owned.add(ptr)
        self.u.mem_write(ptr, bytes(size))
        return ptr

    def release(self, dev, ptr, *_):
        assert dev == DEV
        if ptr:
            self.owned.remove(ptr)
        return 0

    def gpio(self, node, key, index, *_):
        assert index == 0
        ref = self.props[node][self.string(key)]
        self.tree.active(self.tree.handles[ref[:4]])
        return -517 if self.mode == 'defer' else cells(ref)[1]

    def prop(self, node, key, *_):
        raw = self.props[node].get(self.string(key))
        if raw is None:
            return 0
        ptr = node+128
        assert len(raw) < 128
        self.u.mem_write(ptr, raw+b'\0')
        return ptr

    def child(self, node, key, *_):
        return self.ids.get(self.paths[node]+'/'+self.string(key), 0)

    def next_child(self, node, last, *_):
        kids = [i for p, i in self.ids.items() if p.rpartition('/')[0] == self.paths[node]]
        return (kids+[0])[kids.index(last)+1 if last else 0]

    def number(self, node, key, dst, count):
        assert count == 1
        raw = self.props[node].get(self.string(key))
        if raw is None:
            return -22
        self.put(dst, *cells(raw))
        return 0

    def text(self, node, key, dst, *_):
        addr = self.prop(node, key)
        if not addr:
            return -22
        self.put(dst, addr)
        return 0

    def resolve(self, node, key, index, *_):
        assert node == self.ids[self.ctrl] and self.string(key) == PREF and index == 0
        self.events.append('lookup')
        if self.mode == 'missing' or PREF not in self.props[node]:
            return 0
        panel = self.tree.ref(self.props[node][PREF])
        assert panel['compatible'] == b'samsung,e470s-s6d6fa0\0'
        assert self.tree.ref(panel['qcom,mdss-dsi-panel-controller']) is self.props[node]
        return PANEL

    def panel_init(self, node, data, *_):
        assert node == PANEL and data == self.data_ptr
        self.events.append('init')
        return -5 if self.mode == 'init-fail' else 0

    def register(self, node, data, *_):
        assert node == PANEL and data == self.data_ptr
        self.events.append('register')
        return 0

    def replay(self, dt, path, mode, expected, steps):
        self.u.context_restore(self.start_ctx)
        self.mode, self.tree, self.ctrl = mode, dt, path
        self.data_ptr, self.heap = 0, BASE+0x20000
        self.owned, self.marks, self.events = set(), [], []
        self.ids = {p: BASE+0x8000+i*256 for i, p in enumerate(
            p for p in dt.nodes if p == path or p.startswith(path+'/'))}
        self.paths = {v: k for k, v in self.ids.items()}
        self.props = {k: dt.nodes[p] for k, p in self.paths.items()}
        self.u.mem_write(PDEV, bytes(1024))
        self.put(PDEV+392, self.ids[path])  # pdev->dev.of_node
        for reg, val in ((UC_ARM_REG_R0,PDEV),(UC_ARM_REG_SP,END-4096),(UC_ARM_REG_LR,END)):
            self.u.reg_write(reg, val)
        self.u.emu_start(self.sym['mdss_dsi_ctrl_probe'], END, count=250000)
        assert self.u.reg_read(UC_ARM_REG_PC) == END
        rc = c_int32(self.u.reg_read(UC_ARM_REG_R0)).value
        assert (rc, self.events) == (expected, steps), (path, mode, rc, self.events)
        assert len(self.marks) == 2 and self.marks[-1][1] == rc
        assert self.word(PDEV+4) == 1+cells(dt.nodes[path]['cell-index'])[0]
        if rc:
            assert not self.data_ptr and not self.owned, (self.data_ptr, self.owned)
        else:
            assert self.data_ptr in self.owned
        return self.marks[-1][0]


def controllers(tree, legacy=False):
    result = {}
    for p, n in tree.nodes.items():
        if b'qcom,mdss-dsi-ctrl' in n.get('compatible',b'').split(b'\0'):
            tree.active(p)
            idx, = cells(n['cell-index'])
            assert idx not in result and (PREF in n) == (idx == 0)
            if idx == 0:
                if legacy:
                    assert tree.ref(n[PREF]).get("status") == b"disable\0"
                else:
                    tree.active(tree.handles[n[PREF]])
                assert tree.ref(tree.ref(n[PREF])['qcom,mdss-dsi-panel-controller']) is n
            result[idx] = p
    assert set(result) == {0, 1}
    return result


def main():
    if not __debug__:
        raise RuntimeError('run with assertions enabled')
    ap = argparse.ArgumentParser(description=__doc__)
    for arg in ('build', 'image', 'rollback'):
        ap.add_argument(arg, type=Path)
    args = ap.parse_args()
    arm = Pair(args.build)
    old = release_dtbs(args.rollback.read_bytes())
    new = release_dtbs(args.image.read_bytes())
    assert set(old) == set(new) and len(new) == 4
    for k, raw in sorted(new.items()):
        dt = Tree(raw)
        ctrl = controllers(dt)
        assert controllers(Tree(old[k]), legacy=True) == ctrl
        ok = arm.replay(dt, ctrl[0], 'normal', 0, ['lookup','init','register'])
        assert arm.replay(dt, ctrl[1], 'normal', -19, ['lookup']) == ok
        assert arm.replay(dt, ctrl[0], 'missing', -19, ['lookup']) == ok
        assert arm.replay(dt, ctrl[0], 'defer', -517, []) != ok
        assert arm.replay(dt, ctrl[0], 'init-fail', -5, ['lookup','init']) == ok
        assert arm.replay(dt, ctrl[0], 'retry', 0, ['lookup','init','register']) == ok
        print('PASS %08x/r%02d DSI0/1=0/-19, no primary=-19, defer, init error, fresh retry' % k)


if __name__ == '__main__':
    main()
