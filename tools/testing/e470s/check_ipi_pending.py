#!/usr/bin/env python3
"""ARMv7 IPI bookkeeping test for jactivelteskt_defconfig and Unicorn 2.1.4.

Run with Python 3, a matching uncompressed ARM Image and System.map.
Use --baseline only with the unmodified INT46AB build. CPU index, per-CPU
areas, online mask, GIC banks and delivery order are synthetic. Dispatch
ends at the ISR callbacks. No hardware timing or physical delivery is tested.
"""
import argparse
import hashlib
from itertools import permutations
from pathlib import Path
import struct

import unicorn as uc
from unicorn.arm_const import (
    UC_CPU_ARM_CORTEX_A15, UC_ARM_REG_CP_REG, UC_ARM_REG_CPSR,
    UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_SP,
)


def check(image, symbols, baseline):
    assert __debug__, "assertions required"
    cpu = uc.Uc(uc.UC_ARCH_ARM, uc.UC_MODE_ARM)
    cpu.ctl_set_cpu_model(UC_CPU_ARM_CORTEX_A15)
    assert symbols['_text'] == 0xc0008000 and len(image) < 0x1600000
    cpu.mem_map(0xc0000000, 0x2000000)
    cpu.mem_write(symbols['_text'], image)
    dist = 0x40000000
    iface, stack, stop = dist + 0x2000, dist + 0x8000, dist + 0xf000
    cpu.mem_map(dist, 0x10000)
    tx, rx, eoi = [], [], []

    def write(addr, value):
        cpu.mem_write(addr, struct.pack('<I', value))

    def read(addr):
        return struct.unpack('<I', cpu.mem_read(addr, 4))[0]

    def delta(core):
        return 0x600000 + core * 0x10000

    def enter(name, core, arg):
        cpu.reg_write(UC_ARM_REG_CPSR, 0xd3)
        cpu.reg_write(UC_ARM_REG_CP_REG, (15, 0, 0, 13, 0, 0, 4, delta(core)))
        write(stack + 20, core)  # thread_info.cpu
        write(stack + 4, 1)
        cpu.reg_write(UC_ARM_REG_SP, stack + 8128)
        cpu.reg_write(UC_ARM_REG_LR, stop)
        cpu.reg_write(UC_ARM_REG_R0, arg)
        cpu.emu_start(symbols[name], stop, count=5000)
        if not pause:
            assert cpu.reg_read(UC_ARM_REG_PC) == stop, name

    callbacks = {'scheduler_ipi': 2, 'generic_smp_call_function_single_interrupt': 4}

    pause = False

    def dispatch(u, addr, size, name):
        if name in callbacks:
            if pause:
                u.emu_stop()
                return
            rx.append(callbacks[name])
        u.reg_write(UC_ARM_REG_R0, 0)
        u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))

    for name in ['uncached_logk', 'irq_enter', 'irq_exit', *callbacks]:
        cpu.hook_add(uc.UC_HOOK_CODE, dispatch, name,
                     begin=symbols[name], end=symbols[name])

    def watch(u, event, addr, size, value, data):
        if addr == dist + 0xf00:
            tx.append(value)
        if addr == iface + 16:
            eoi.append(value)
            write(iface + 12, 1023)  # no more IRQs queued for this call

    cpu.hook_add(uc.UC_HOOK_MEM_WRITE, watch, begin=dist, end=iface + 32)
    write(symbols['nr_cpu_ids'], 4)
    write(read(symbols['cpu_online_mask']), 15)
    write(symbols['smp_cross_call'], symbols['gic_raise_softirq'])
    write(symbols['gic_data'] + 4, dist)
    write(symbols['gic_data'] + 8, iface)
    cpu.mem_write(symbols['gic_cpu_map'], bytes([1, 2, 4, 8]))
    for core in range(4):
        write(symbols['__per_cpu_offset'] + 4 * core, delta(core))

    def pending(core):
        val = read(symbols['pending_ipi'] + delta(core))
        return val & 255 if baseline else val

    def send(core, kind):
        name = 'smp_send_reschedule' if kind == 2 else 'arch_send_call_function_single_ipi'
        count = len(tx)
        enter(name, 0, core)
        assert len(tx) == count + 1 and tx[-1] == (1 << (16 + core)) | kind
        assert pending(core)

    def receive(core, kind):
        count = len(rx)
        write(iface + 12, kind)
        enter('gic_handle_irq', core, dist + 0xd000)
        assert len(rx) == len(eoi) == count + 1 and rx[-1] == eoi[-1] == kind

    missed = total = 0
    for core in (1, 2, 3):
        for order in permutations((2, 4)):
            for first, last in permutations((2, 4)):
                for _ in range(4):
                    assert not pending(core)
                    for kind in order:
                        send(core, kind)
                    receive(core, first)
                    total += 1
                    missed += not pending(core)
                    assert pending(core) == (0 if baseline else 1 << last)
                    receive(core, last)
                    assert not pending(core)
    print('different IPI classes', total, 'missed pending indication', missed)
    assert missed == (total if baseline else 0)
    for core in (1, 2, 3):
        for kind in (2, 4):
            for repeat in (1, 2):
                for _ in range(repeat):
                    send(core, kind)
                for _ in range(repeat):
                    receive(core, kind)
                assert not pending(core)
    send(1, 2)
    send(2, 4)
    receive(1, 2)
    assert not pending(1) and pending(2)
    receive(2, 4)
    assert not pending(2)
    assert len(tx) == len(rx) == len(eoi) == 116
    print('SGIR/EOI/handler', len(tx), len(eoi), len(rx))
    # Same-class requests may be coalesced by the controller.
    for kind in (2, 4):
        send(2, kind)
        send(2, kind)
        receive(2, kind)
        assert not pending(2)
    print('same-class coalescing and independent targets OK')

    # Interrupt the model before the first callback returns. Run a real
    # send from logical CPU0 on a different stack, then resume CPU2.
    interrupted_misses = 0
    for first, last in permutations((2, 4)):
        send(2, first)
        write(iface + 12, first)
        pause = True
        enter('gic_handle_irq', 2, dist + 0xd000)
        pause = False
        callback = next(k for k in callbacks if callbacks[k] == first)
        assert cpu.reg_read(UC_ARM_REG_PC) == symbols[callback]
        saved = cpu.context_save()
        stack += 0x2000
        send(2, last)
        stack -= 0x2000
        cpu.context_restore(saved)
        cpu.emu_start(symbols[callback], stop, count=5000)
        assert cpu.reg_read(UC_ARM_REG_PC) == stop and rx[-1] == first
        interrupted_misses += not pending(2)
        assert pending(2) == (0 if baseline else 1 << last)
        receive(2, last)
        assert not pending(2)
    print('second send during handler: 2 cases, missed', interrupted_misses)


if __name__ == '__main__':
    if not __debug__:
        raise SystemExit('Run without -O')
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument('image', type=Path)
    args.add_argument('system_map', type=Path)
    args.add_argument('--baseline', action='store_true')
    opts = args.parse_args()
    data = opts.image.read_bytes()
    names = {fields[2]: int(fields[0], 16) for fields in
             (line.split() for line in opts.system_map.read_text().splitlines())
             if len(fields) == 3}
    print('Image SHA256', hashlib.sha256(data).hexdigest())
    check(data, names, opts.baseline)
