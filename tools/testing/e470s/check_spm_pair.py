#!/usr/bin/env python3
"""JACTIVE ARM regression for CPU SAW sequence selection (Unicorn 2.1.4).

Run the linked probe, sequence writer and register selection code. DT services
return packed properties. SAW ID/version, CPU masks, memory, platform services
and MMIO storage are fixtures. No firmware, power transition or wake model.
"""
import argparse
from pathlib import Path
import struct

import unicorn as uc
from unicorn.arm_const import (
    UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_SP,
    UC_CPU_ARM_CORTEX_A15,
)
from check_driver_image import cells, dt_nodes, release_dtbs

PDEV, NODE, RESOURCE = 0x40000000, 0x40001000, 0x40002000
SAW, POOL, END = 0x40003000, 0x40004000, 0x4001fff0
KEY = 'qcom,saw2-spm-cmd-'
BOARD = b'samsung,jactivelteskt'
V21, V30 = 0x20010000, 0x30000000


def run(image, sym, props, board, version, requests, vectors=False, unready=None):
    vm = uc.Uc(uc.UC_ARCH_ARM, uc.UC_MODE_ARM)
    vm.ctl_set_cpu_model(UC_CPU_ARM_CORTEX_A15)
    vm.mem_map(0xc0000000, 0x1800000)
    vm.mem_write(sym['_text'], image)
    vm.mem_map(PDEV, 0x20000)
    cpu, = cells(props['qcom,core-id'])
    base, size = cells(props['reg'])
    assert size == 4096
    pool = POOL
    calls, events = [], []
    dev = None

    def wr(addr, value):
        vm.mem_write(addr, struct.pack('<I', value))

    def rd(addr):
        return int.from_bytes(vm.mem_read(addr, 4), 'little')

    def alloc(n):
        nonlocal pool
        addr = pool
        pool += (n + 7) & ~7
        assert pool < POOL + 0x8000
        return addr

    def cstr(addr):
        return bytes(vm.mem_read(addr, 96)).split(b'\0')[0]

    def service(name, a, b, c, n):
        nonlocal dev
        if name in ('__kmalloc', 'devm_kmalloc'):
            return alloc(a if name == '__kmalloc' else b)
        if name == 'v7_dma_clean_range':
            assert (a, b) == (slot, slot + 4) and rd(slot) == resume
            events.append('clean')
        if name == 'msm_jtag_save_state':
            events.append('save')
        if name == 'cpu_suspend':
            # From INT59 the callback argument is true only for full
            # E470S idle after the real idle_initialize() board match.
            cancel = int('lpm_cpu_pre_pc_idle' in sym and unready is not None
                         and BOARD in board and idle and notify)
            assert (a, b) == (cancel, sym['msm_pm_collapse'])
            assert rd(SAW + 0x30) == (index[expected_pc] << 4) | 1
            events.append('suspend')
            return abort
        if name == 'msm_jtag_restore_state':
            events.append('restore')
        if name == 'debug_smp_processor_id':
            return cpu
        if name == 'platform_get_resource':
            return RESOURCE if not c else 0
        if name == 'devm_ioremap':
            assert (b, c) == (base, size)
            return SAW
        if name == 'dev_set_drvdata':
            dev = b
        if name == 'of_machine_is_compatible':
            return int(cstr(a) in board)
        if name.startswith('of_'):
            assert a == NODE
            key = cstr(b).decode()
            value = props.get(key)
            if name == 'of_parse_phandle':
                assert value is None
                return 0
            if value is None:
                return -22 if name.startswith('of_property_read') else 0
            if name == 'of_property_read_u32_array':
                assert n == 1
                wr(c, cells(value)[0])
                return 0
            if name == 'of_find_property':
                return NODE
            assert name in ('of_property_read_string', 'of_get_property')
            addr = alloc(len(value))
            vm.mem_write(addr, value)
            if name == 'of_property_read_string':
                wr(c, addr)
                return 0
            if c:
                wr(c, len(value))
            return addr
        return 0

    def shim(u, pc, size, name):
        args = [u.reg_read(UC_ARM_REG_R0 + i) for i in range(4)]
        val = service(name, *args)
        u.reg_write(UC_ARM_REG_R0, val & 0xffffffff)
        u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))

    for name in ('__kmalloc', 'devm_kmalloc', 'debug_smp_processor_id',
                 'platform_get_resource', 'devm_ioremap', 'dev_set_drvdata',
                 'of_machine_is_compatible', 'of_parse_phandle', 'of_get_property',
                 'of_property_read_u32_array', 'of_property_read_string',
                 'of_find_property', '__list_add', 'get_online_cpus',
                 'put_online_cpus', 'uncached_logk', '__dynamic_pr_debug'):
        pc = sym[name]
        vm.hook_add(uc.UC_HOOK_CODE, shim, name, pc, pc)

    def invoke(name, *args):
        for i, val in enumerate(args):
            vm.reg_write(UC_ARM_REG_R0 + i, val)
        vm.reg_write(UC_ARM_REG_SP, END - 0x1000)
        vm.reg_write(UC_ARM_REG_LR, END)
        try:
            vm.emu_start(sym[name], END, count=50000)
        except uc.UcError as e:
            raise AssertionError((name, hex(vm.reg_read(UC_ARM_REG_PC)))) from e
        assert vm.reg_read(UC_ARM_REG_PC) == END
        return vm.reg_read(UC_ARM_REG_R0)

    wr(PDEV + 0x188, NODE)  # ARM jactivelteskt_defconfig: pdev->dev.of_node
    wr(RESOURCE, base)
    wr(RESOURCE + 4, base + size - 1)
    wr(SAW + cells(props['qcom,saw2-ver-reg'])[0], version)
    wr(SAW + 4, 32 << 24)
    wr(sym['cpu_possible_bits'], 15)
    wr(sym['cpu_online_bits'], 15)
    for i in range(4):
        wr(sym['__per_cpu_offset'] + 4 * i,
           PDEV + 0x10000 + 0x1000 * i - sym['msm_cpu_spm_device'] & 0xffffffff)
    if cpu < 4:
        assert invoke('msm_spm_set_low_power_mode', 4, 1) == 0xfffffffa
    if vectors and unready is not None:
        # Normal pre-probe -ENXIO. Let the actual SPM API and caller run.
        # Observe but do not enter suspend, JTAG or the vector services.
        def record(u, pc, size, name):
            if name == 'cpu_suspend':
                # Unready fallback is never eligible for cancellation.
                assert u.reg_read(UC_ARM_REG_R0) == 0
            events.append(name)
            u.reg_write(UC_ARM_REG_R0, int(name == 'cpu_suspend'))
            u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))

        hooks = []
        for key in ('warn_slowpath_null', 'msm_pm_boot_config_before_pc',
                    'msm_jtag_save_state', 'cpu_suspend', 'msm_jtag_restore_state',
                    'msm_pm_boot_config_after_pc'):
            addr = sym[key]
            hooks.append(vm.hook_add(uc.UC_HOOK_CODE, record, key, addr, addr))
        assert invoke('idle_initialize') == 0
        for idle, notify in ((1, 1), (1, 0), (0, 1)):
            events.clear()
            assert invoke('msm_pm_spm_power_collapse', cpu, idle, notify) == 0
            expected = ['warn_slowpath_null']
            if not (idle and notify and unready == 'fixed' and BOARD in board):
                expected += ['msm_pm_boot_config_before_pc', 'msm_jtag_save_state',
                             'cpu_suspend', 'msm_jtag_restore_state',
                             'msm_pm_boot_config_after_pc', 'warn_slowpath_null']
            assert events == expected and rd(SAW + 0x30) == 0, (cpu, events)
        for hook in hooks:
            vm.hook_del(hook)
        vm.ctl_flush_tb()
    assert invoke('msm_spm_dev_probe', PDEV) == 0 and dev
    if cpu < 4:
        assert dev == PDEV + 0x10000 + cpu * 0x1000
    buf = SAW + (0x80 if version == V21 else 0x400)
    table = b''
    index = {}
    for key in ('wfi', 'ret', 'gdhs', 'spc', 'pc'):
        if KEY + key in props:
            index[key] = len(table)
            table += props[KEY + key]
    assert vm.mem_read(buf, len(table)) == table
    for mode, notify, which in requests:
        if cpu < 4:
            rc = invoke('msm_spm_set_low_power_mode', mode, notify)
        else:
            rc = invoke('msm_spm_config_low_power_mode', dev, mode, notify)
        ctl = rd(SAW + 0x30)
        expected = (index[which] << 4) | 1
        if version == V30:
            expected |= (mode in (3, 4)) << 16
            expected |= (notify and 'qcom,supports-rpm-hs' in props) << 17
        assert rc == 0 and ctl == expected, (cpu, mode, notify, hex(ctl), hex(expected))
        calls.append(index[which])
    if vectors:
        # The board DT has one cluster and logical IDs equal to MPIDR[7:0].
        # Run the real PC helper through the boot callback, substituting
        # cpu_suspend's abort/success result. No SCM/cache/MMU emulation.
        virt = 0xc0000000
        vector = sym['msm_pm_boot_vector']
        slot = vector + cpu * 4
        resume = sym['cpu_resume'] - virt
        boot = sym['msm_pm_boot_entry'] - virt
        assert cpu < 4 and version == V21 and rd(boot + virt) == 0xee100fb0
        wr(sym['msm_pm_boot_before_pc'], sym['msm_pm_config_tz_before_pc'])
        wr(sym['__cpu_logical_map'] + cpu * 4, cpu)
        vm.mem_map(0, 0x1800000)
        vm.mem_write(boot, bytes(vm.mem_read(boot + virt, 128)))
        for name in ('v7_dma_clean_range', 'msm_jtag_save_state',
                     'msm_jtag_restore_state', 'cpu_suspend'):
            pc = sym[name]
            vm.hook_add(uc.UC_HOOK_CODE, shim, name, pc, pc)
        for idle, notify, abort in ((1, 1, 1), (1, 1, 0), (1, 0, 0), (0, 1, 1)):
            expected_pc = next(key for mode, n, key in requests
                               if mode == 4 and n == notify)
            vm.mem_write(vector, b'\0' * 64)
            events.clear()
            assert invoke('msm_pm_spm_power_collapse', cpu, idle, notify) == 1 - abort
            assert events == ['clean', 'save', 'suspend', 'restore']
            assert rd(SAW + 0x30) == 1
            assert vm.mem_read(vector, 64) == struct.pack(
                '<16I', *(resume if j == cpu else 0 for j in range(16)))
            if not abort:
                # Mirror the cleaned vector into the MMU-off view. Supply
                # only the result of the leading MRC (MPIDR) and stop at
                # the physical branch target, before executing cpu_resume.
                vm.mem_write(vector - virt, bytes(vm.mem_read(vector, 64)))
                vm.reg_write(UC_ARM_REG_R0, 0x80000000 | cpu)
                vm.emu_start(boot + 4, resume, count=32)
                assert vm.reg_read(UC_ARM_REG_PC) == resume
    return calls


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('image', type=Path, help='uncompressed ARM kernel')
    p.add_argument('system_map', type=Path)
    p.add_argument('boot', type=Path, help='reference JACTIVE INT49 boot.img')
    p.add_argument('samsung', type=Path, help='booted JACTIVE 3.4 boot.img')
    p.add_argument('--before', action='store_true', help='expect the old mismatch')
    p.add_argument('--unready', choices=['original', 'fixed'],
                   help='also exercise the pre-probe caller and post-probe retry')
    a = p.parse_args()
    if not __debug__:
        p.error("assertions required, run without -O")
    image = a.image.read_bytes()
    symbols = {k: int(addr, 16) for addr, _, k in
               map(str.split, a.system_map.read_text().splitlines())}
    if a.before and a.unready:
        p.error('--unready needs an INT52 or INT53 kernel')
    cases = 0
    requests = 0

    def check(*args):
        nonlocal cases, requests
        result = run(image, symbols, *args)
        cases += 1
        requests += len(result)
        return result

    trees = release_dtbs(a.boot.read_bytes())
    golden = release_dtbs(a.samsung.read_bytes())
    assert set(trees) == set(golden) == {
        (ch, rev) for ch in (0x7e015201, 0xb8015201) for rev in (0, 3)}
    cycle = [(1, 0, 'wfi'), (2, 0, 'ret'), (4, 0, 'spc'),
             (4, 1, 'spc' if a.before else 'pc'), (1, 0, 'wfi'),
             (4, 1, 'spc' if a.before else 'pc'), (4, 0, 'spc')]
    for pair, raw in sorted(trees.items()):
        tree = dt_nodes(raw)
        old = dt_nodes(golden[pair])
        board = tree['/']['compatible'].split(b'\0')
        assert BOARD in board
        for cpu in range(4):
            path = '/soc/qcom,spm@f90%x9000' % (8 + cpu)
            node = tree[path]
            assert cells(node['qcom,core-id']) == (cpu,)
            assert 'qcom,supports-rpm-hs' not in node
            for key in (KEY + 'spc', KEY + 'pc'):
                assert node[key] == old[path][key]
            assert node[KEY + 'spc'] != node[KEY + 'pc']
            for data in (tree, old):
                assert cells(data['/cpus/cpu@%d' % cpu]['reg']) == (cpu,)
            result = check(node, board, V21, cycle, True, a.unready)
            assert result == [0, 3, 17, 17 if a.before else 35, 0,
                              17 if a.before else 35, 17]
        l2 = tree['/soc/qcom,spm@f9012000']
        check(l2, board, V21, [(2, 0, 'ret'), (3, 1, 'gdhs'),
                               (4, 1, 'pc'), (4, 0, 'pc')])
        print('%08x r%02d' % pair, 'CPU0..3 offsets', result, 'L2 OK')

    if a.unready:
        other = [(4, 1, 'spc'), (4, 0, 'spc')]
        check(node, [b'qcom,msm8974'], V21, other, True, a.unready)
        print('PASS pre-probe', a.unready, '16 board/CPU cases + non-board control,'
              ' each with standalone, non-idle and post-probe retry')
    # Controls use copies of one node. They are not other boards' hardware.
    req = [(4, 0, 'spc'), (4, 1, 'spc')]
    check(node, [b'qcom,msm8974'], V21, req)
    check(node, board, V30, req)
    hs = dict(node, **{'qcom,supports-rpm-hs': b''})
    for ver in (V21, V30):
        check(hs, board, ver, req)
    for missing, keep in [('spc', 'pc'), ('pc', 'spc')]:
        single = dict(node)
        del single[KEY + missing]
        check(single, board, V21, [(4, 0, keep), (4, 1, keep)])
    single = dict(hs)
    del single[KEY + 'pc']
    check(single, board, V30, req)
    # Paired synthetic L2 must not inherit a CPU-specific mode switch.
    check(dict(l2, **{KEY + 'spc': node[KEY + 'spc']}), board, V21, req)
    n = 17 if a.unready else 16
    print(4*n, 'post-probe PC calls,', 2*n, 'abort,', 2*n, 'warm branches to cpu_resume')
    print('before' if a.before else 'after', cases, 'probes,', requests,
          'mode requests. HW ID and MMIO are simulated.')


if __name__ == '__main__':
    main()
