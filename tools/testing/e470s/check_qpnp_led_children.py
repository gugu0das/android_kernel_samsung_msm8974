#!/usr/bin/env python3
"""Review the C8 LED child gate, with Samsung 3.4 DTs as input controls.
This is not a PMIC model. Never cross the first allocation or touch supplies.
"""
import argparse
from ctypes import c_int32
from errno import ECHILD
from pathlib import Path

from check_driver_image import Tree, release_dtbs
from check_c8_inventory import enabled
from check_ssr_probe import Driver, BASE, END
from unicorn.arm_const import UC_ARM_REG_LR, UC_ARM_REG_R0, UC_ARM_REG_SP, UC_ARM_REG_PC


class Gate(Driver):
    def stubs(self):
        self.hook('of_get_next_child', self.child)
        self.hook('devm_kmalloc', self.stop)

    def child(self, node, previous, *_):
        assert node == BASE+4096
        self.visited += 1
        return self.children.get(previous, 0)

    def stop(self, dev, size, *_):
        assert dev == BASE and size > 0
        self.allocation = size
        self.u.emu_stop()

    def check(self, dt):
        counts = {}
        for p, props in dt.nodes.items():
            if not enabled(dt,p) or props.get('compatible') != b'qcom,leds-qpnp\0':
                continue
            children = [q for q in dt.nodes if q.rpartition('/')[0] == p]
            n = len(children)
            counts[p.split('@')[-1]] = n
            ptrs = [BASE+8192+i*256 for i in range(n)]
            self.children = dict(zip([0]+ptrs, ptrs))
            self.visited = self.allocation = 0
            self.u.context_restore(self.start_ctx)
            self.put(BASE+376, BASE+4096)  # C8 spmi_device.dev.of_node
            self.u.reg_write(UC_ARM_REG_R0, BASE)
            self.u.reg_write(UC_ARM_REG_LR, END)
            self.u.reg_write(UC_ARM_REG_SP, END-4096)
            self.u.emu_start(self.sym['qpnp_leds_probe'], END, count=3000)
            assert self.visited == n+1
            if n:
                assert self.allocation == 364*n
            else:
                assert not self.allocation and self.u.reg_read(UC_ARM_REG_PC) == END
                assert c_int32(self.u.reg_read(UC_ARM_REG_R0)).value == -ECHILD
        return counts


def main():
    if not __debug__:
        raise RuntimeError('run with assertions enabled')
    ap = argparse.ArgumentParser(description=__doc__)
    for arg in ('build','c8','rollback'):
        ap.add_argument(arg,type=Path)
    args = ap.parse_args()
    gate = Gate(args.build)
    old = release_dtbs(args.rollback.read_bytes())
    new = release_dtbs(args.c8.read_bytes())
    assert set(old) == set(new) and len(new) == 4
    for k in sorted(new):
        dt, before = Tree(new[k]), Tree(old[k])
        a, b = gate.check(dt), gate.check(before)
        assert b == {'d000':3,'d300':3,'d800':1}
        assert a['d300'] == 0 and not any(a.values())
        for tree, expected in ((dt,0),(before,1)):
            assert sum(v.get('compatible') == b'qcom,camera-led-flash\0' and enabled(tree,p)
                       for p,v in tree.nodes.items()) == expected
        ctrl = dt.unique('qcom,mdss_dsi@fd922800')
        panel = dt.ref(ctrl['qcom,dsi-pref-prim-pan'])
        assert panel['qcom,mdss-dsi-bl-pmic-control-type'] == b'bl_ctrl_dcs\0'
        print('%08x r%02d'%k, len(a), 'childless QPNP nodes -> -ECHILD, 3 controls reach allocation, panel DCS')


if __name__ == '__main__':
    main()
