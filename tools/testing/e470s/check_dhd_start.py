#!/usr/bin/env python3
"""Run the ARM SIOCDEVPRIVATE+1 path. No module load or physical card reset.

The lab module boots logically ON. Force the Android flag OFF only in the
emulator, never through STOP. Inject failures where the helper calls the
platform, bus or firmware. check_dhd_module.py covers the real board callback.
"""
import argparse
import struct
import tempfile
from pathlib import Path

from unicorn import Uc, UC_ARCH_ARM, UC_MODE_ARM, UC_HOOK_CODE
from unicorn.arm_const import (UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0,
                               UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_SP)
from check_dhd_module import layout, link

STEPS = ['power', 'resume0', 'release', 'resume1', 'revinfo', 'init']
BOUNDARIES = {
    'dhd_net_wifi_platform_set_power': ('off', 'power'),
    'dhd_bus_resume': ('resume0', 'resume1'),
    'dhd_net_bus_devreset': ('release', 'reset'),
    'dhd_bus_suspend': ('suspend',),
    'dhd_wl_ioctl_cmd': ('revinfo',),
    'dhd_preinit_ioctls': ('init',),
}


def run(pair, offset, before, unwind_fault=None):
    base, blob, sym, ext = pair
    cpu = Uc(UC_ARCH_ARM, UC_MODE_ARM)
    cpu.mem_map(0x1000, 0x800000)
    cpu.mem_write(base, blob)
    regs = UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2
    dev, dhd, ifr, priv = 0x300000, 0x310000, 0x320000, 0x330000
    buf, heap, stack, end = 0x340000, 0x350000, 0x7efff0, 0x7ff000

    def put(addr, val):
        cpu.mem_write(addr, struct.pack('<I', val))

    def get(addr):
        return struct.unpack('<I', cpu.mem_read(addr, 4))[0]

    def string(addr, limit=32):
        return bytes(cpu.mem_read(addr, limit)).split(b'\0')[0]

    put(dev + offset, dhd)
    put((stack & ~0x1fff) + 8, 0xbfffffff)  # thread_info.addr_limit
    cpu.mem_write(ifr, b'wlan0\0')
    put(ifr + 16, priv)
    put(priv, buf)
    put(priv + 8, 32)
    stubs = {addr: name for name, addr in ext.items()}
    for name in (*BOUNDARIES, 'dhd_net2idx', 'dhd_os_wake_lock', 'dhd_os_wake_unlock',
                 'dhd_process_cid_mac'):
        stubs[sym[name]] = name
    events, faults, locks = [], {}, set()
    wake = alloc = copies = 0

    def hook(uc, pc, size, data):
        nonlocal wake, alloc, copies
        fn = stubs.get(pc)
        if not fn:
            return
        x, y, z = (cpu.reg_read(r) for r in regs)
        result = 0
        if fn in BOUNDARIES:
            assert x == (dev if fn.startswith('dhd_net_') else dhd)
            assert len(locks) == 1 and wake == 2
            if fn == 'dhd_wl_ioctl_cmd':
                assert y == 98  # WLC_GET_REVINFO via dhd_sync_with_dongle
            options = BOUNDARIES[fn]
            event = options[y if len(options) > 1 else 0]
            events.append(event)
            result = faults.get(event, 0)
        elif fn == 'mutex_lock':
            assert x not in locks
            locks.add(x)
        elif fn == 'mutex_unlock':
            locks.remove(x)
        elif fn == 'dhd_os_wake_lock':
            wake += 1
        elif fn == 'dhd_os_wake_unlock':
            assert wake > 0
            wake -= 1
        elif fn == '__kmalloc':
            assert x == 33 and not alloc
            alloc = result = heap
        elif fn == 'kfree':
            assert x == alloc == heap
            alloc = 0
        elif fn in ('__copy_from_user', '__copy_to_user', 'memcpy'):
            assert z in (12, 32, 3, 1)
            cpu.mem_write(x, bytes(cpu.mem_read(y, z)))
            if fn == '__copy_to_user':
                copies += 1
            if fn == 'memcpy':
                result = x
        elif fn in ('strnicmp', 'strncasecmp'):
            result = int(string(x, z).lower() != string(y, z).lower())
        elif fn == 'snprintf':
            assert string(z) == b'OK'
            cpu.mem_write(x, b'OK\0')
            result = 2
        elif fn in ('__memzero', 'memset'):
            cpu.mem_write(x, bytes(y if fn == '__memzero' else z))
            result = x
        elif fn == 'strcpy':
            cpu.mem_write(x, string(y) + bytes(1))
            result = x
        elif fn == 'strncpy':
            cpu.mem_write(x, string(y, z).ljust(z, b'\0'))
            result = x
        elif fn in ('netlink_kernel_create', '__netlink_kernel_create'):
            result = 0x360000
        elif fn not in ('dhd_net2idx', 'dhd_process_cid_mac', 'printk'):
            raise AssertionError((fn, hex(pc), events))
        cpu.reg_write(regs[0], result & 0xffffffff)
        cpu.reg_write(UC_ARM_REG_PC, cpu.reg_read(UC_ARM_REG_LR))

    cpu.hook_add(UC_HOOK_CODE, hook)

    def call(name, *args):
        for reg, value in zip(regs, args):
            cpu.reg_write(reg, value)
        cpu.reg_write(UC_ARM_REG_SP, stack)
        cpu.reg_write(UC_ARM_REG_LR, end)
        cpu.emu_start(sym[name], end, count=60000)
        assert cpu.reg_read(UC_ARM_REG_PC) == end
        assert not (locks or wake or alloc), (name, locks, wake, alloc)
        return struct.unpack('<i', struct.pack('<I', cpu.reg_read(regs[0])))[0]

    on = sym['g_wifi_on']

    def command(cmd, expected, state, steps, reply=False):
        nonlocal copies
        events.clear()
        copies = 0
        cpu.mem_write(buf, cmd.ljust(32, b'\0'))
        rc = call('dhd_ioctl_entry', dev, ifr, 0x89f1)
        actual = rc, get(on), events, copies, string(buf)
        assert actual == (expected, state, steps, int(reply), b'OK' if reply else cmd), (faults, actual)

    assert call('wl_android_init') == 0
    call('wl_android_post_init')
    assert get(sym['dhd_download_fw_on_driverload']) == get(on) == 1
    command(b'STOP', -95, 1, [])
    command(b'START', 0, 1, [], True)
    command(b'start', 0, 1, [], True)

    if unwind_fault:
        put(on, 0)
        faults.update({'init': -110, unwind_fault: -16})
        undo = ['reset'] if unwind_fault == 'reset' else ['reset', 'suspend']
        command(b'START', -110, 0, STEPS + undo)
        faults.clear()
        command(b'START', -5, 0, [])
        print('PASS ARM failed cleanup blocks unsafe retry', unwind_fault)
        return

    for stage, code in zip(STEPS, [-16, -110, -5, -19, -5, -12]):
        put(on, 0)
        faults[stage] = code
        if before:
            if stage == 'resume0':
                command(b'START', 0, 0, ['power', 'resume0', 'off'] * 4)
            else:
                old_path = {'release': STEPS[:4], 'revinfo': STEPS[:5]}.get(stage, STEPS)
                command(b'START', 0, 1, old_path, True)
            print('REPRO ARM ignored error', stage, code, 'on', get(on), 'reply', string(buf))
        else:
            path = STEPS[:STEPS.index(stage) + 1]
            if stage == 'release':
                path += ['suspend']
            elif stage in ('resume1', 'revinfo', 'init'):
                path += ['reset', 'suspend']
            command(b'START', code, 0, path)
            faults.clear()
            command(b'START', 0, 1, STEPS, True)
            command(b'START', 0, 1, [], True)
            print('PASS ARM errno, unwind, retry and repeated START', stage, code)
        faults.clear()
    if not before:
        for stage, error, path in [('release', -35, STEPS[:3] + ['suspend']),
                                   ('init', -35, STEPS + ['reset', 'suspend']),
                                   ('power', 1, ['power'])]:
            put(on, 0)
            faults[stage] = error
            command(b'START', -5, 0, path)
            faults.clear()
        command(b'START', 0, 1, STEPS, True)
        command(b'STOP', -95, 1, [])
        command(b'START', 0, 1, [], True)
        print('PASS ARM SDIO error, unexpected status, STOP guard and idempotence')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('build', type=Path)
    parser.add_argument('--before', action='store_true', help='replay the ab234f463a7 failure')
    args = parser.parse_args()
    out = args.build.resolve()
    with tempfile.TemporaryDirectory() as work:
        tmp = Path(work)
        offset = layout(out, tmp)['ALIGN(sizeof(struct net_device), NETDEV_ALIGN)']
        pair = link(out, tmp, out/'drivers/net/wireless/bcmdhd/bcmdhd.ko')
        run(pair, offset, args.before)
        if not args.before:
            for fault in ('reset', 'suspend'):
                run(pair, offset, False, fault)


if __name__ == '__main__':
    main()
