#!/usr/bin/env python3
"""ARMv7 IPI bookkeeping test for jactivelteskt_defconfig and Unicorn 2.1.4.

Run with Python 3, a matching uncompressed ARM Image and System.map.
Use --baseline only with the unmodified INT46AB build. CPU index, per-CPU
areas, online mask, GIC banks and delivery order are synthetic. Dispatch
ends at the ISR callbacks. No hardware timing or physical delivery is tested.
Optional --cluster-guard replays the inlined idle guard only for the two
recorded binaries. The default test works independently of these offsets.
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
    UC_ARM_REG_R4, UC_ARM_REG_R7, UC_ARM_REG_R9,
)


def check(image, symbols, baseline, cluster_guard=False):
    assert __debug__, "assertions required"
    if cluster_guard:
        digest = ('f34e006dd81f1be1ed6632d799c8a908e32fa159392805c85644cf1fd9f8f5c7'
                  if baseline else
                  '663cffa424a9238499c9f1babda64d7b9f4f57f5941cb0ee63704d85a6ece03c')
        if hashlib.sha256(image).hexdigest() != digest:
            raise ValueError('cluster guard offsets require the matching recorded ARM image')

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

    if not cluster_guard:
        return

    # Post-lock block from the two pinned ARM builds. Stop before any PM change.
    # Start with a synthetic lock-held register frame. A pass reaches the
    # default-level test. A refusal reaches the unlock and early return.
    # Neither stop point executes a power-domain operation.
    block = symbols['cluster_prepare']
    assert block == 0xc07467fc
    start, allow, decline = block + 0x2a8, block + 0x30c, block + 0x3b0
    assert read(start) == 0xe59422b0 and read(allow) == 0xe5943290
    assert read(start + 0x54) == (0xe7d03003 if baseline else 0xe7903003)
    assert read(0xc0746d4c) == symbols['nr_cpu_ids']
    assert read(0xc0746d50) == symbols['__per_cpu_offset']
    displacement = (symbols['_raw_spin_lock'] - (start + 4)) // 4
    assert read(start - 4) & 0xffffff == displacement & 0xffffff
    stopped = []

    def halt(u, addr, size, _):
        stopped.append(addr)
        u.emu_stop()

    for pc in (allow, decline):
        cpu.hook_add(uc.UC_HOOK_CODE, halt, begin=pc, end=pc)

    def allowed(sync):
        stopped.clear()
        state = cpu.context_save()
        cluster = dist + 0x5000
        cpu.reg_write(UC_ARM_REG_R4, cluster)
        cpu.reg_write(UC_ARM_REG_R7, 76)
        cpu.reg_write(UC_ARM_REG_R9, 1)
        cpu.reg_write(UC_ARM_REG_SP, stack + 2048)
        write(stack + 2048 + 24, symbols['pending_ipi'])
        write(cluster + 688, 15)
        write(cluster + 692, sync)
        cpu.emu_start(start, stop, count=1200)
        cpu.context_restore(state)
        assert len(stopped) == 1, stopped
        return stopped[0] == allow

    counts = [0] * 4
    for target in (1, 2, 3):
        for sent in permutations((2, 4)):
            for first, last in permutations((2, 4)):
                assert allowed(15) and not allowed(14)
                for kind in sent:
                    send(target, kind)
                assert not allowed(15)
                receive(target, first)
                counts[0] += allowed(15)
                counts[1] += allowed(14)
                receive(target, last)
                counts[2] += allowed(15)
                counts[3] += allowed(14)
    assert counts == [12 if baseline else 0, 0, 12, 0], counts
    print('ARM cluster guard passes of 12 (pending sync/unsynced, drained sync/unsynced)', counts)


if __name__ == '__main__':
    if not __debug__:
        raise SystemExit('Run without -O')
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument('image', type=Path)
    args.add_argument('system_map', type=Path)
    args.add_argument('--baseline', action='store_true')
    args.add_argument('--cluster-guard', action='store_true',
                      help='also check the inlined idle guard on the two recorded builds')
    opts = args.parse_args()
    data = opts.image.read_bytes()
    names = {fields[2]: int(fields[0], 16) for fields in
             (line.split() for line in opts.system_map.read_text().splitlines())
             if len(fields) == 3}
    print('Image SHA256', hashlib.sha256(data).hexdigest())
    check(data, names, opts.baseline, opts.cluster_guard)
