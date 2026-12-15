#!/usr/bin/env python3
"""Exercise the ARM CPU2 idle accounting boundary with Unicorn 2.1.4.

Inputs are the uncompressed ARM Image and corresponding System.map. No device
access. CPU0 and CPU2 are interleaved, not run concurrently. Times, device
registration, lock ownership, tick/QoS inputs, mode availability and PM
calls are fixtures. The test expects the jactivelteskt ARM EABI layouts.
Use --before to assert the original miscount, --samsung34 for the WFI
control, and neither flag to test the fix.
"""
import argparse
import hashlib
from pathlib import Path
import struct

import unicorn as uc
from unicorn.arm_const import (UC_ARM_REG_CPSR, UC_ARM_REG_CP_REG,
    UC_ARM_REG_PC, UC_ARM_REG_LR, UC_ARM_REG_R0, UC_ARM_REG_R1,
    UC_ARM_REG_R2, UC_ARM_REG_SP, UC_CPU_ARM_CORTEX_A15)

BASE = 0xc0008000
D = 0x40000000
END = D + 0x1000
IDLE, SENDER, TASK = D + 0x8000, D + 0xa000, D + 0xd000
DEV, DRV = D + 0x10000, D + 0x11000
CL, CPU = D + 0x13000, D + 0x14000
REGS = (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2)
# latency, steady-state power, energy and time overhead, identical on all
# four INT47 E470S selectors. Availability and predicted idle time are inputs.
LEVELS = [(1, 715, 17700, 2), (35, 542, 34920, 40),
          (300, 476, 225300, 350), (500, 163, 577736, 1000)]
PAUSE = (10, 200, 900, 5000)


def offset(core):
    return 0x600000 + core * 0x10000


def run(image, s, profile, when, mode, checkpoint=None):
    old = profile == 'samsung34'
    u = uc.Uc(uc.UC_ARCH_ARM, uc.UC_MODE_ARM)
    u.ctl_set_cpu_model(UC_CPU_ARM_CORTEX_A15)
    assert s['_text'] == BASE and len(image) < 0x1600000
    u.mem_map(0xc0000000, 0x2000000)
    u.mem_write(BASE, image)
    u.mem_map(D, 0x20000)
    events, sgis, reads, refs = [], [], [], []

    def pc():
        return u.reg_read(UC_ARM_REG_PC)

    def rd(addr):
        return struct.unpack('<I', u.mem_read(addr, 4))[0]

    def wr(addr, value):
        u.mem_write(addr, struct.pack('<I', value))

    def ctx(core, stack):
        u.reg_write(UC_ARM_REG_CPSR, 0xd3)
        u.reg_write(UC_ARM_REG_CP_REG, (15, 0, 0, 13, 0, 0, 4, offset(core)))
        wr(stack + 20, core)
        wr(stack + 4, 1)
        u.reg_write(UC_ARM_REG_SP, stack + 8128)
        u.reg_write(UC_ARM_REG_LR, END)

    def hook(vm, addr, size, name):
        a, b, c = (vm.reg_read(reg) for reg in REGS)
        if name == 'menu_reflect':
            refs.append(uc_signed(b))
            return  # execute the actual governor callback
        val = 0
        if name == 'ktime_get':
            # Simulated elapsed interval, independent of the event sequence.
            vm.mem_write(a, struct.pack('<Q', clock[0]))
            clock[0] += 10000
        elif name == 'tick_nohz_get_sleep_length':
            vm.mem_write(a, struct.pack('<Q', PAUSE[mode] * 1000))
        elif name == 'get_next_event_time':
            vm.mem_write(a, bytes(8))
        elif name in ('pm_qos_request_for_cpu', 'pm_qos_request'):
            val = 2000
        elif name == 'lpm_cpu_power_select':
            val = 0  # Samsung CPU2 WFI control only
        elif name == 'debug_smp_processor_id':
            val = rd((vm.reg_read(UC_ARM_REG_SP) & ~8191) + 20)
        elif name == 'cpuidle_get_cpu_driver':
            val = DRV
        elif name == 'e470s_slot_stamp':
            events.append(chr(b) + str(c))
        elif name in ('msm_cpu_pm_enter_sleep', 'lpm_enter_low_power.constprop.2'):
            assert vm.reg_read(UC_ARM_REG_CPSR) & 128
            assert a == mode and b == 1, (a, b, mode)
            events.append('pm')
            val = 1
        elif name in ('sched_set_cpu_cstate', 'clockevents_notify'):
            events.append((name, b if name == 'sched_set_cpu_cstate' else a))
        elif name in ('cpu_pm_enter', 'cpu_pm_exit', 'cluster_prepare',
                      'cluster_unprepare', 'lpm_stats_cpu_enter', 'lpm_stats_cpu_exit'):
            events.append(name)
        vm.reg_write(UC_ARM_REG_R0, val)
        vm.reg_write(UC_ARM_REG_PC, vm.reg_read(UC_ARM_REG_LR))

    def sample(vm, kind, addr, size, value, data):
        if s['lpm_cpuidle_enter'] <= pc() < lpm_end:
            reads.append(pc())

    def sgir(vm, kind, addr, size, value, data):
        sgis.append(value)

    clock = [0]
    lpm_end = min(a for a in s.values() if a > s['lpm_cpuidle_enter'])
    u.hook_add(uc.UC_HOOK_MEM_READ, sample, begin=IDLE, end=IDLE + 3)
    u.hook_add(uc.UC_HOOK_MEM_WRITE, sgir, begin=D + 0xf00, end=D + 0xf03)
    stubs = ['ktime_get', 'uncached_logk']
    if old:
        stubs += ['lpm_cpu_power_select', 'lpm_enter_low_power.constprop.2']
    else:
        stubs += ['debug_smp_processor_id', 'nr_iowait_cpu', 'pm_qos_request',
                  'cpuidle_get_cpu_driver', 'pm_qos_request_for_cpu',
                  'tick_nohz_get_sleep_length', 'get_next_event_time',
                  'e470s_slot_stamp', 'menu_reflect',
                  'clockevents_notify', 'sched_set_cpu_cstate', 'cpu_pm_enter',
                  'cpu_pm_exit', 'cluster_prepare', 'cluster_unprepare',
                  'lpm_stats_cpu_enter', 'lpm_stats_cpu_exit', 'msm_cpu_pm_enter_sleep']
    for name in stubs:
        addr = s[name]
        u.hook_add(uc.UC_HOOK_CODE, hook, name, begin=addr, end=addr)

    wr(s['nr_cpu_ids'], 4)
    wr(rd(s['cpu_online_mask']), 15)
    wr(s['smp_cross_call'], s['gic_raise_softirq'])
    wr(s['gic_data'] + 4, D)
    wr(s['gic_data'] + 8, D + 0x2000)
    if old:
        u.mem_write(s['gic_data'] + 12, b'\0')
    else:
        u.mem_write(s['gic_cpu_map'], bytes([1, 2, 4, 8]))
    for core in range(4):
        wr(s['__per_cpu_offset'] + 4 * core, offset(core))
        wr(s['__cpu_logical_map'] + 4 * core, core)
    # CPU0 owns the target runqueue lock in the model. The idle task
    # has cleared its polling flag, IRQs are masked, no prior request.
    wr(TASK + 4, IDLE)
    wr(s['runqueues'] + offset(2), 1)
    # enabled, cpu, last_residency. Usage/time are 64-bit fields.
    wr(DEV, 2)
    wr(DEV + 4, 2)
    wr(DEV + 8, 41)
    for idx in range(4):
        wr(DEV + 24 + idx * 24, 7)
        wr(DEV + 32 + idx * 24, 100)
        wr(DRV + (80 if old else 84) + idx * 76, s['lpm_cpuidle_enter'])
    select = None
    if old:
        wr(s['cpuidle_enter_ops'], s['cpuidle_enter'])
        entry = s['cpuidle_enter_state']
        for reg, val in zip(REGS, (DEV, DRV, 0)):
            u.reg_write(reg, val)
    else:
        entry = s['cpuidle_idle_call']
        # Resolve the cpuidle.c off/initialized pair by its literal load.
        insn = rd(entry + 0x28)
        assert insn >> 12 == 0xe59f3
        off = rd(entry + 0x30 + (insn & 4095))
        wr(off, 0)
        wr(off + 4, 1)
        wr(s['cpuidle_devices'] + offset(2), DEV)
        # Bind real menu callbacks. The kernel also has a data symbol
        # named menu_select, so use the actual governor table.
        governor = s['menu_governor']
        select = rd(governor + 36)
        assert rd(governor + 40) == s['menu_reflect']
        wr(s['cpuidle_curr_governor'], governor)
        wr(DRV + 776, len(LEVELS))
        for i, (latency, power, _, _) in enumerate(LEVELS):
            wr(DRV + 76 * i + 68, latency)
            wr(DRV + 76 * i + 72, power)
        wr(s['cpu_cluster'] + offset(2), CL)
        # Real lpm_cpu_mode_allow with a registered device, or no
        # availability array for the negative control.
        wr(s['lpm_pdev'], D + 0x15000)
        avail = D + 0x16000
        wr(s['cpu_level_available'] + 2 * 4, 0 if when == 'unavailable' else avail)
        for i in range(4):
            wr(avail + 40 * i, 1)
        # lpm_cluster.cpu, min_child_level, lpm_cpu.nlevels.
        wr(CL + 664, CPU)
        wr(CL + 652, 2)
        wr(CPU + 224, 4)
        for i, table in enumerate(LEVELS):
            wr(CPU + 28 * i + 4, i)
            u.mem_write(CPU + 28 * i + 12, struct.pack('<4I', *table))
        wr(s['exec_resched_target'], TASK)

    def execute(begin, end):
        try:
            u.emu_start(begin, end, count=30000)
        except uc.UcError as exc:
            raise RuntimeError((when, mode, hex(pc()), events)) from exc
        assert pc() == end, (when, mode, hex(pc()), events)

    ctx(2, IDLE)
    if when not in ('normal', 'unavailable'):
        # Pause CPU2 at an instruction boundary, run the remote request
        # through the real SGIR write, then restore CPU2 registers only.
        cut = {'before': checkpoint, 'after': (checkpoint or 0) + 4,
               'in_prepare': s.get('cluster_prepare'), 'early': entry,
               'governor': select, 'at_selector': s['lpm_cpuidle_enter']}[when]
        if cut != entry:
            execute(entry, cut)
        assert u.reg_read(UC_ARM_REG_CPSR) & 128
        saved = u.context_save()
        ctx(0, SENDER)
        u.reg_write(UC_ARM_REG_R0, TASK)
        execute(s['resched_task'], END)
        u.context_restore(saved)
        assert rd(IDLE) & 2
        assert sgis == [0x40003 if old else 0x40002], sgis
        assert old or events.count('T2') == 1, events
        entry = cut
    execute(entry, END)
    assert not u.reg_read(UC_ARM_REG_CPSR) & 128
    assert u.reg_read(UC_ARM_REG_R0) == 0
    assert bool(rd(IDLE) & 2) == bool(sgis)
    usage = [struct.unpack('<QQ', u.mem_read(DEV + 24 + i * 24, 16)) for i in range(4)]
    residency = rd(DEV + 8)
    for i, pair in enumerate(usage):
        if i != mode:
            assert pair == (7, 100)
    update = 0
    if not old:
        # Delivery is intentionally outside the fixture. A pending
        # reschedule must survive return to the caller with IRQs enabled.
        assert rd(s['pending_ipi'] + offset(2)) == (4 if sgis else 0)
        menu = s['menu_devices'] + offset(2)
        update = rd(menu + 4)
        if refs:
            assert uc_signed(rd(menu)) == refs[-1]
            # A separate menu selection, after *modelled* IRQ servicing
            # and scheduling. No delivery or execution of PID 1 is inferred.
            assert rd(menu + 160) == 0
            wr(IDLE, 0)
            wr(s['pending_ipi'] + offset(2), 0)
            ctx(2, IDLE)
            u.reg_write(UC_ARM_REG_R0, DRV)
            u.reg_write(UC_ARM_REG_R1, DEV)
            execute(select, END)
            assert u.reg_read(UC_ARM_REG_R0) < len(LEVELS)
            assert rd(menu + 4) == 0
            # interval_ptr and intervals[0]. msm_idle has flags == 0:
            # menu_update would use the prediction, not last_residency.
            assert rd(menu + 160) == update
            assert rd(menu + 128) == (PAUSE[mode] if update else 0)
    return reads, events, refs, residency, usage[mode], update


def uc_signed(v):
    return v if v < 0x80000000 else v - 0x100000000


def pm_sequence(mode):
    events = [('sched_set_cpu_cstate', mode + 1)]
    if mode >= 2:
        events += [('clockevents_notify', 4), 'cpu_pm_enter']
    events += ['cluster_prepare', 'lpm_stats_cpu_enter', 'pm',
               'lpm_stats_cpu_exit', 'cluster_unprepare']
    if mode >= 2:
        events += [('clockevents_notify', 5), 'cpu_pm_exit']
    return events + [('sched_set_cpu_cstate', 0)]


def suite(image, symbols, profile):
    if not __debug__:
        raise RuntimeError('Run without -O')
    print(profile, 'ARM raw SHA256', hashlib.sha256(image).hexdigest())
    if profile == 'samsung34':
        for when in ('normal', 'at_selector'):
            result = run(image, symbols, profile, when, 0)
            assert result == ([], ['pm'], [], 10, (8, 110), 0), result
        print('PASS 2 Samsung 3.4 controls, both reached the PM call')
        return
    assert profile in ('before', 'fixed')
    miscounts = 0
    for mode in range(4):
        check = None
        for when in ('normal', 'early', 'governor', 'unavailable',
                     'at_selector', 'before', 'after', 'in_prepare'):
            actual = run(image, symbols, profile, when, mode, check)
            if when == 'normal':
                # Locate the thread_info.flags load in the executed path.
                check, = actual[0]
                test, = struct.unpack_from('<I', image, check + 4 - BASE)
                assert test & 0xfff0ffff == 0xe3100002  # ARM tst Rn, #2
            reads = [] if when in ('early', 'governor', 'unavailable') else [check]
            if when == 'early':
                expected = (['T2'], [], 41, (7, 100), 0)
            elif when == 'governor':
                # Cold menu history selects index 0. The generic core
                # returns before the LPM selector can choose a new state.
                expected = (['T2'], [0], 0, (7, 100), 1)
            elif when == 'unavailable':
                expected = ([], [-1], 0, (7, 100), 0)
            elif when in ('at_selector', 'before'):
                if profile == 'before':
                    expected = (['T2'], [mode], 20, (8, 120), 1)
                else:
                    expected = (['T2'], [-4], 0, (7, 100), 0)
                miscounts += actual[4][0] - 7
            else:
                path = pm_sequence(mode)
                if when == 'after':
                    path.insert(0, 'T2')
                elif when == 'in_prepare':
                    path.insert(path.index('cluster_prepare'), 'T2')
                expected = (path, [mode], 30, (8, 130), 1)
            assert actual == (reads,) + expected, (when, mode, actual, expected)
    print('PASS 32 cases, aborted entries counted as idle: %d/8' % miscounts)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('image', type=Path)
    parser.add_argument('system_map', type=Path)
    group = parser.add_mutually_exclusive_group()
    group.add_argument('--before', action='store_true')
    group.add_argument('--samsung34', action='store_true')
    args = parser.parse_args()
    names = {parts[2]: int(parts[0], 16) for parts in
             (line.split() for line in args.system_map.read_text().splitlines())
             if len(parts) == 3}
    suite(args.image.read_bytes(), names,
          'samsung34' if args.samsung34 else 'before' if args.before else 'fixed')
