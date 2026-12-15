#!/usr/bin/env python3
"""E470S ARMv7 post-check reschedule and IRQ return (Unicorn 2.1.4).

Use a matching uncompressed kernel and System.map. Interleaved CPUs, synthetic
GIC registers, device registration, clock/SPM callbacks and wake stimulus.
Execute __irq_svc through exception return. Stop at schedule() entry.
WFI itself is not executed. Profiles use the recorded E470S GCC 4.8 layouts
or msm8974-perf for the CAF control. No task switch or device writes.
"""
import argparse
import hashlib
from pathlib import Path
import struct

import unicorn as uc
from unicorn.arm_const import (
    UC_ARM_REG_CPSR, UC_ARM_REG_CP_REG, UC_ARM_REG_PC, UC_ARM_REG_LR,
    UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_SP,
    UC_CPU_ARM_CORTEX_A15,
)
from check_idle_abort import (
    BASE, D, END, IDLE, SENDER, TASK, DEV, DRV, CL, CPU, LEVELS, PAUSE, offset,
)

GIC = D + 0x2000
GOV = D + 0x3000
FRAME = D + 0x4000
RING = D + 0x5000
SLOT = RING + 8 + 128
MASK = 1 << 7
RESCHED = 1 << 1


def exercise(image, s, profile, mode, case, check=None):
    old = profile == 'samsung34'
    diag = profile in ('int46ab', 'current')
    pending = 1 << 2 if profile == 'current' else 1
    u = uc.Uc(uc.UC_ARCH_ARM, uc.UC_MODE_ARM)
    u.ctl_set_cpu_model(UC_CPU_ARM_CORTEX_A15)
    assert s['_text'] == BASE and len(image) < 0x1600000
    u.mem_map(0xc0000000, 0x2000000)
    u.mem_write(BASE, image)
    u.mem_map(D, 0x20000)
    events = []
    samples = []
    irq = 3 if old else 2
    request = s['resched_task']
    schedule = s['schedule_preempt_disabled']
    lpm = s['lpm_cpuidle_enter']
    lpm_end = min(v for v in s.values() if v > lpm)
    gate = s['cpuidle_idle_call'] if old else lpm
    gate_end = min(v for v in s.values() if v > gate)
    clock = 0

    def rd(p):
        return struct.unpack('<I', u.mem_read(p, 4))[0]

    def wr(p, value):
        u.mem_write(p, struct.pack('<I', value))

    def pc():
        return u.reg_read(UC_ARM_REG_PC)

    def masked():
        return bool(u.reg_read(UC_ARM_REG_CPSR) & MASK)

    def context(cpu, stack):
        u.reg_write(UC_ARM_REG_CPSR, 0xd3 if cpu == 0 else 0x53)
        u.reg_write(UC_ARM_REG_CP_REG, (15, 0, 0, 13, 0, 0, 4, offset(cpu)))
        wr(stack + 20, cpu)
        wr(stack + 4, 1)
        u.reg_write(UC_ARM_REG_SP, stack + 8128)
        u.reg_write(UC_ARM_REG_LR, END)

    def stub(vm, addr, size, name):
        nonlocal clock
        a = vm.reg_read(UC_ARM_REG_R0)
        value = 0
        if name in ('cpuidle_get_cpu_driver', 'cpuidle_get_driver'):
            value = DRV
        elif name == 'debug_smp_processor_id':
            value = rd((vm.reg_read(UC_ARM_REG_SP) & ~8191) + 20)
        elif name == 'ktime_get':
            clock += 10000
            vm.mem_write(a, struct.pack('<Q', clock))
        elif name == 'tick_nohz_get_sleep_length':
            vm.mem_write(a, struct.pack('<Q', PAUSE[mode] * 1000))
        elif name == 'get_next_event_time':
            vm.mem_write(a, bytes(8))
        elif name == 'pm_qos_request_for_cpu':
            value = 2000
        elif name == 'tick_get_broadcast_device':
            value = D + 0x18000
        elif name == 'sched_clock':
            vm.reg_write(UC_ARM_REG_R1, 0)
        elif name in ('clk_disable', 'clk_enable', 'msm_spm_set_low_power_mode'):
            assert masked()
            if name.startswith('clk_'):
                assert a == D + 0x17000
            events.append('spm%d' % a if name.startswith('msm') else name)
        elif name in ('rcu_idle_exit', 'tick_nohz_idle_exit'):
            assert not masked()
            events.append(name)
        vm.reg_write(UC_ARM_REG_R0, value)
        vm.reg_write(UC_ARM_REG_PC, vm.reg_read(UC_ARM_REG_LR))

    def pending_value():
        addr = s['pending_ipi'] + offset(2)
        return rd(addr) if profile == 'current' else u.mem_read(addr, 1)[0]

    def watch(vm, addr, size, name):
        assert masked(), (name, events)
        if name == 'msm_cpu_pm_enter_sleep':
            assert vm.reg_read(UC_ARM_REG_R0) == mode and vm.reg_read(UC_ARM_REG_R1) == 1
        if name in ('gic_handle_irq', 'handle_IPI', 'scheduler_ipi'):
            assert rd(IDLE) & RESCHED and rd(IDLE + 4) == 1
            if not old:
                assert pending_value() == pending
        if name == 'scheduler_ipi' and diag:
            stamp = vm.mem_read(SLOT + 24, 2)
            assert stamp == (b'..' if case == 'closed' else b'H2'), stamp
            if stamp == b'H2':
                events.append('H2')
        if name == 'handle_IPI':
            assert vm.reg_read(UC_ARM_REG_R0) == irq
        events.append(name)

    def flags(vm, kind, addr, size, value, data):
        if gate <= pc() < gate_end:
            samples.append(pc())

    def mmio(vm, kind, addr, size, value, data):
        assert masked() and size == 4
        if addr == D + 0xf00:
            assert value == (0x40000 | irq)
            assert rd(IDLE) & RESCHED
            if not old:
                assert pending_value() == pending
            if diag:
                assert u.mem_read(SLOT + 16, 2) == b'T2'
                events.append('T2')
            events.append('SGIR')
        elif addr == GIC + 16:
            assert value == irq
            events.append('EOI')
            wr(GIC + 12, 1023)

    # Model ordinary idle, no polling, empty TTWU list, no boost or nohz kick.
    wr(s['nr_cpu_ids'], 4)
    wr(rd(s['cpu_online_mask']), 15)
    wr(s['smp_cross_call'], s['gic_raise_softirq'])
    wr(s['handle_arch_irq'], s['gic_handle_irq'])
    wr(s['gic_data'] + 4, D)
    wr(s['gic_data'] + 8, GIC)
    for i in range(4):
        wr(s['__per_cpu_offset'] + 4 * i, offset(i))
        wr(s['__cpu_logical_map'] + 4 * i, i)
    wr(TASK + 4, IDLE)
    wr(DEV, 2)
    wr(DEV + 4, 2)
    wr(s['cpuidle_devices'] + offset(2), DEV)
    wr(s['cpuidle_curr_governor'], GOV)
    wr(GOV + 36, D + 0x3800)
    wr(DRV + (80 if old else 84), lpm)
    # A non-NULL mock CPU clock is passed only to our hook functions.
    wr(s['cpu_clks'] + offset(2), D + 0x17000)
    # The generic governor supplies slot 0. Both LPM drivers reselect.
    off_load = s['cpuidle_idle_call'] + 0x28
    assert rd(off_load) >> 12 == 0xe59f3
    off = rd(off_load + 8 + (rd(off_load) & 4095))
    wr(off, 0)
    wr(off + 4, 1)

    hooks = ['tick_nohz_idle_enter', 'rcu_idle_enter', 'rcu_idle_exit',
             'tick_nohz_idle_exit', 'ktime_get', 'uncached_logk',
             'clk_disable', 'clk_enable', 'msm_spm_set_low_power_mode']
    if old:
        start = s['cpu_idle']
        u.mem_write(s['gic_data'] + 12, bytes(1))
        wr(s['cpuidle_enter_ops'], s['cpuidle_enter'])
        # Samsung: use one CPU table entry, below the shared L2 threshold.
        # Retention is an explicit control, not a claim of board selection.
        load = s['lpm_enter_low_power.constprop.2'] + 8
        assert rd(load) >> 12 == 0xe59f6
        system = rd(load + 8 + (rd(load) & 4095))
        wr(system + 24, CPU)
        wr(CPU + 4, mode)
        wr(system + 40, 2)
        hooks += ['idle_notifier_call_chain', 'cpuidle_get_driver',
                  'lpm_cpu_power_select', 'tick_get_broadcast_device',
                  'lpm_set_l2_mode.constprop.7', 'sched_clock', 'msm_pm_add_stat']
    else:
        start = s['cpu_startup_entry']
        u.mem_write(s['gic_cpu_map'], bytes([1, 2, 4, 8]))
        if diag:
            wr(s['exec_resched_target'], TASK)
            # Real diagnostic writer, entirely in scratch memory.
            wr(s['ring'], RING)
            wr(RING, 0x4d474f4c)
            wr(s['slot_crc'], 0x31415926)
            wr(s['slot_at'], 128)
            wr(s['slot_claims'], 0)
            wr(s['slot_live'], 1)
            wr(s['e470s_rx_cpu'], 0)
            u.mem_write(SLOT, b'.' * 64)
        wr(s['cpu_cluster'] + offset(2), CL)
        wr(CL + 664, CPU)
        wr(CL + 652, 2)
        wr(CPU + 224, len(LEVELS))
        wr(s['lpm_pdev'], D + 0x15000)
        avail = D + 0x16000
        wr(s['cpu_level_available'] + 8, avail)
        for i, table in enumerate(LEVELS):
            wr(avail + 40 * i, 1)
            wr(CPU + 28 * i + 4, i)
            u.mem_write(CPU + 28 * i + 12, struct.pack('<4I', *table))
        hooks += ['arch_cpu_idle_prepare', 'arch_cpu_idle_enter', 'arch_cpu_idle_exit',
                  'tick_check_broadcast_expired', 'debug_smp_processor_id',
                  'cpuidle_get_cpu_driver', 'tick_nohz_get_sleep_length',
                  'get_next_event_time', 'pm_qos_request_for_cpu',
                  'sched_set_cpu_cstate', 'cluster_prepare', 'cluster_unprepare',
                  'lpm_stats_cpu_enter', 'lpm_stats_cpu_exit']
    for name in hooks:
        if name in ('uncached_logk', 'debug_smp_processor_id') and name not in s:
            continue
        u.hook_add(uc.UC_HOOK_CODE, stub, name, begin=s[name], end=s[name])
    u.hook_add(uc.UC_HOOK_CODE, stub, 'select', begin=D + 0x3800, end=D + 0x3800)
    for name in ('msm_cpu_pm_enter_sleep', 'gic_handle_irq', 'handle_IPI', 'scheduler_ipi'):
        u.hook_add(uc.UC_HOOK_CODE, watch, name, begin=s[name], end=s[name])
    u.hook_add(uc.UC_HOOK_MEM_READ, flags, begin=IDLE, end=IDLE + 3)
    u.hook_add(uc.UC_HOOK_MEM_WRITE, mmio, begin=D, end=GIC + 16)

    def execute(begin, end):
        try:
            u.emu_start(begin, end, count=30000)
        except uc.UcError as exc:
            raise RuntimeError((hex(pc()), events, old, mode, case)) from exc
        assert pc() == end, (hex(pc()), hex(end), events)

    def send():
        assert masked() and not rd(IDLE) & RESCHED
        saved = u.context_save()
        context(0, SENDER)
        wr(s['runqueues'] + offset(2), 1)
        u.reg_write(UC_ARM_REG_R0, TASK)
        execute(request, END)
        wr(s['runqueues'] + offset(2), 0)
        u.context_restore(saved)
        assert rd(IDLE) & RESCHED and events.count('SGIR') == 1
        if not old:
            assert pending_value() == pending
        if diag:
            assert rd(s['e470s_rx_cpu']) == 3

    def service():
        assert not masked() and rd(IDLE + 4) == 1
        resume = pc()
        regs = list(range(UC_ARM_REG_R0, UC_ARM_REG_R0 + 13)) + [
            UC_ARM_REG_SP, UC_ARM_REG_LR, UC_ARM_REG_CPSR]
        saved = [u.reg_read(reg) for reg in regs]
        # Model the vector stub's (r0, return pc, CPSR) input to __irq_svc.
        u.mem_write(FRAME, struct.pack('<III', saved[0], resume, saved[-1]))
        u.reg_write(UC_ARM_REG_CPSR, saved[-1] | MASK)
        u.reg_write(UC_ARM_REG_R0, FRAME)
        wr(GIC + 12, irq)
        execute(s['__irq_svc'], resume)
        assert saved == [u.reg_read(reg) for reg in regs]
        assert rd(IDLE) & RESCHED and rd(IDLE + 4) == 1
        if not old:
            assert pending_value() == 0
        events.append('irq_return')

    pm = s['msm_pm_retention' if mode else 'msm_pm_swfi']
    wait, = [a for a in range(pm, min(v for v in s.values() if v > pm), 4)
             if rd(a) == 0xe320f003]
    # Normal LPM return, distinct from the no-level exit.
    enable = max(a for a in range(lpm, lpm_end, 4) if rd(a) == 0xf1080080)
    assert rd(wait - 4) == 0xf57ff04f
    context(2, IDLE)
    execute(start, gate)
    assert masked()
    if case == 'postload':
        # The LDR has executed but the flag test still sees the old word.
        execute(gate, check + 4)
        send()
    execute(pc(), wait)
    assert masked()
    load, = samples
    if check is not None:
        assert check == load
    if case == 'postload':
        assert events.index('SGIR') < events.index('msm_cpu_pm_enter_sleep')
    # Validate the last flags read in the executing function. Samsung
    # extracts bit 1 with UBFX. MSM 3.10 tests it with TST.
    assert rd(load) & 0xfff00fff == 0xe5900000, hex(rd(load))
    if old:
        assert rd(load + 8) & 0xffff0ff0 == 0xe7e000d0
    else:
        assert rd(load + 4) & 0xfff0ffff == 0xe3100002
    if mode:
        assert rd(s['retention_cpus']) & 4
    events.append('wait')
    if case not in ('postload', 'restoring', 'no_request'):
        send()
    if case == 'hold':
        # No modelled wake. Nothing can be inferred about hardware.
        return events, load
    events.append('resume')
    if case == 'restoring':
        # Independent wake already supplied, IRQs still disabled.
        u.reg_write(UC_ARM_REG_PC, wait + 4)
        send()
    execute(wait + 4, enable + 4)
    assert not masked()
    if mode:
        assert not rd(s['retention_cpus']) & 4
    events.append('enable')
    if case == 'no_request':
        # Second iteration can re-use an already translated block.
        again = s['cpuidle_idle_call']
        u.hook_add(uc.UC_HOOK_CODE, lambda vm, *_: vm.emu_stop(),
                   begin=again, end=again)
        execute(pc(), again)
        assert not rd(IDLE) & RESCHED and masked()
        events.append('idle_again')
        return events, load
    if case == 'delayed':
        execute(pc(), s['tick_nohz_idle_exit'])
    if case == 'closed':
        # Observation control: a synthetic end of the recording window
        # on CPU0. The real close routine also resets the RX selector.
        saved = u.context_save()
        context(0, SENDER)
        execute(s['e470s_slot_end'], END)
        u.context_restore(saved)
        assert rd(s['slot_live']) == rd(s['e470s_rx_cpu']) == 0
    if case != 'deferred':
        service()
    execute(pc(), schedule)
    assert rd(IDLE) & RESCHED and rd(IDLE + 4) == 1 and not masked()
    events.append('schedule_preempt_disabled')
    execute(schedule, s['schedule'])
    assert rd(IDLE) & RESCHED and rd(IDLE + 4) == 0 and not masked()
    if not old:
        assert pending_value() == (pending if case == 'deferred' else 0)
    if diag:
        assert rd(s['slot_writers']) == 0
        assert (u.mem_read(SLOT + 24, 2) == b'H2') == (case not in ('closed', 'deferred'))
    events.append('schedule')
    return events, load


def expected(profile, mode, case):
    old = profile == 'samsung34'
    diag = profile in ('current', 'int46ab')
    tx = ['T2', 'SGIR'] if diag else ['SGIR']
    order = ['msm_cpu_pm_enter_sleep']
    if case == 'postload':
        order = tx + order
    if mode:
        order += ['clk_disable', 'spm2']
    order.append('wait')
    if case not in ('postload', 'restoring', 'no_request'):
        order += tx
    if case == 'hold':
        return order
    order.append('resume')
    if case == 'restoring':
        order += tx
    if mode:
        order += ['clk_enable', 'spm1'] if old else ['spm1', 'clk_enable']
    order.append('enable')
    if case == 'no_request':
        return order + (['idle_again'] if old else ['rcu_idle_exit', 'idle_again'])
    rx = ['gic_handle_irq', 'EOI', 'handle_IPI']
    if diag and case != 'closed':
        rx.append('H2')
    rx += ['scheduler_ipi', 'irq_return']
    if case not in ('delayed', 'deferred'):
        order += rx
    order.append('rcu_idle_exit')
    if case == 'delayed':
        order += rx
    return order + ['tick_nohz_idle_exit', 'schedule_preempt_disabled', 'schedule']


def suite(image, symbols, profile):
    if not __debug__:
        raise RuntimeError('Run without -O')
    print(profile, 'raw SHA256', hashlib.sha256(image).hexdigest())
    cases = ['wait', 'postload', 'restoring', 'delayed', 'deferred',
             'no_request', 'hold']
    if profile in ('current', 'int46ab'):
        cases.append('closed')
    paths = []
    for mode in (0, 1):
        check = None
        for case in cases:
            events, check = exercise(image, symbols, profile, mode, case, check)
            want = expected(profile, mode, case)
            assert events == want, (profile, mode, case, events, want)
            paths.append(events)
            if case == 'postload':
                print('mode', mode, 'flags at', hex(check), '->', ' '.join(events))
    print('PASS', len(paths), 'cases, IRQ returns',
          sum('irq_return' in p for p in paths), 'schedule entries',
          sum('schedule' in p for p in paths))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('image', type=Path)
    parser.add_argument('system_map', type=Path)
    parser.add_argument('--profile', choices=('current', 'int46ab', 'samsung34', 'caf'),
                        default='current')
    args = parser.parse_args()
    symbols = {parts[2]: int(parts[0], 16) for parts in
               (line.split() for line in args.system_map.read_text().splitlines())
               if len(parts) == 3}
    suite(args.image.read_bytes(), symbols, args.profile)
