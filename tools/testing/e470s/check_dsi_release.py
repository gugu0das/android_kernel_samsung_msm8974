#!/usr/bin/env python3
"""Compare regulator handle ownership at normal idle DSI removal.
Replay real ARM default lookup, then registration up to the PHY property read.
The register tail and physical providers are models. No live hardware.
"""
import argparse
import os
import shlex
import struct
import subprocess
import tempfile
from pathlib import Path

from check_dsi_pair import (Pair, DEV, END, PANEL, PDEV, BASE, Tree, controllers,
                            release_dtbs, UC_ARM_REG_R0, UC_ARM_REG_LR,
                            UC_ARM_REG_PC, UC_ARM_REG_SP)


def live_fields(build):
    # Get layout from the real driver flags. Write a single nonzero byte
    # per field, separately, covering bool as well as little-endian u32.
    fields = ('panel_data.panel_info.panel_power_state',
              'panel_data.panel_info.ulps_suspend_enabled', 'core_power',
              'off_clocks_released', 'bus_clk_cnt', 'link_clk_cnt')
    command = (build/'drivers/video/msm/mdss/.mdss_dsi.o.cmd').read_text().splitlines()[0]
    args = shlex.split(command.split(' := ', 1)[1])
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        src, obj, out = [root/name for name in ('offset.c', 'offset.o', 'offset.bin')]
        prefix = Path(args[-1]).read_text().split('#define XO_CLK_RATE')[0]
        src.write_text(prefix + 'const unsigned int fields[] __attribute__((section(".fields"))) = {'
                       + ','.join('offsetof(struct mdss_dsi_ctrl_pdata, '+f+')' for f in fields)
                       + '};\n')
        args = [a for a in args if not a.startswith('-Wp,-MD,')]
        args[args.index('-o')+1] = str(obj)
        args[-1] = str(src)
        subprocess.run(args, check=True, cwd=build)
        subprocess.run([os.getenv('CROSS_COMPILE','arm-eabi-')+'objcopy',
                        '-O','binary','--only-section=.fields',obj,out], check=True)
        return struct.unpack('<6I',out.read_bytes())


class Idle(Pair):
    def stubs(self):
        super().stubs()
        self.hook('dev_warn', self.warn)
        self.hook('mdss_dsi_clk_div_config', lambda *_: 0)
        self.hook('of_find_device_by_node', lambda *_: PDEV)
        self.hook('msm_dss_iounmap', lambda *_: 0)
        self.hook('regulator_get', self.acquire_handle)
        self.hook('regulator_put', self.put_handle)
        self.hook('regulator_count_voltages', lambda *_: self.selectable)
        self.hook('regulator_set_voltage', self.vote)

    def resolve(self, node, key, index, last):
        if node == PANEL:
            assert self.string(key) == 'qcom,mdss-dsi-panel-controller'
            return self.ids[self.ctrl]
        return super().resolve(node, key, index, last)

    def prop(self, node, key, *_):
        if self.arming and self.string(key) == 'qcom,platform-strength-ctrl':
            assert node == self.ids[self.ctrl]
            self.arming = False
            self.u.emu_stop()
            return None
        return super().prop(node, key)

    def register(self, *args):
        if not self.arming:
            return super().register(*args)
        return None  # execute dsi_panel_device_register on the second pass

    def acquire_handle(self, device, name, *_):
        assert device == DEV
        self.gets.append(self.string(name))
        handle = BASE+0x6000+len(self.gets)*16
        self.handles[handle] = self.gets[-1]
        return handle

    def put_handle(self, handle, *_):
        self.puts.append(self.handles.pop(handle))
        return 0

    def vote(self, handle, minimum, maximum, *_):
        assert handle in self.handles
        self.votes.append((handle, minimum, maximum))
        return 0

    def run(self, sym, *args):
        self.u.context_restore(self.start_ctx)
        self.u.reg_write(UC_ARM_REG_SP, END-4096)
        self.u.reg_write(UC_ARM_REG_LR, END)
        for i, arg in enumerate(args):
            self.u.reg_write(UC_ARM_REG_R0+i, arg)
        self.u.emu_start(self.sym[sym], END, count=50000)
        if sym == 'mdss_dsi_ctrl_remove':
            assert self.u.reg_read(UC_ARM_REG_PC) == END
            assert self.u.reg_read(UC_ARM_REG_R0) == 0

    def warn(self, dev, *_):
        assert dev == DEV
        self.warnings += 1
        return 0

    def check(self, tree, fixed, selectable, active=None):
        self.warnings = 0
        self.handles, self.votes, self.gets, self.puts = {}, [], [], []
        self.selectable, self.arming = selectable, False
        p = controllers(tree)[0]
        assert 'qcom,dsi-panel-bias-vreg' not in tree.nodes[p]
        self.replay(tree, p, 'normal', 0, ['lookup','init','register'])
        self.arming = True
        self.run('dsi_panel_device_register', PANEL, self.data_ptr)
        assert not self.arming
        names = self.gets[:]
        assert len(names) == len(self.handles) == 5 and not self.puts, names
        before = self.votes[:]
        assert len(before) == (5 if selectable else 0)
        if active is not None:
            self.u.mem_write(self.data_ptr+active,b'\x01')
        self.run('mdss_dsi_ctrl_remove', PDEV)
        assert self.owned == {self.data_ptr}
        assert self.warnings == int(active is not None)
        if active is not None:
            assert self.gets == names and not self.puts and self.votes == before
            assert len(self.handles) == 5
        elif fixed:
            assert self.gets == names and self.puts == names[::-1] and not self.handles
            assert self.votes[len(before):] == [(h,0,hi) for h,lo,hi in reversed(before)]
        else:
            assert len(self.gets) == len(self.handles) == 10 and not self.puts
        return names


def main():
    if not __debug__:
        raise RuntimeError('run with assertions enabled')
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('c8_build',type=Path)
    ap.add_argument('c8',type=Path)
    ap.add_argument('--comparison',type=Path)
    args = ap.parse_args()
    base = Idle(args.c8_build)
    other = Idle(args.comparison) if args.comparison else None
    offsets = live_fields(args.comparison) if other else ()
    for k, blob in sorted(release_dtbs(args.c8.read_bytes()).items()):
        for selectable in (0, 1):
            dt = Tree(blob)
            names = base.check(dt,False,selectable)
            if other:
                dt = Tree((args.comparison/('arch/arm/boot/dts/qcom/'
                          'msm8974-sec-jactive-r%02d.dtb' % k[1])).read_bytes())
                assert other.check(dt,True,selectable) == names
                for offset in offsets:
                    assert other.check(dt,True,selectable,offset) == names
        print('%08x r%02d'%k, names, 'C8 remove +5/-0', 'idle +0/-5, six live guards +0/-0' if other else '')


if __name__ == '__main__':
    main()
