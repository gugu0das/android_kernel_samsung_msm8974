#!/usr/bin/env python3
"""CPU1/CPU2 idle collapse cleanup, E470S ARMv7 kernels under Unicorn 2.1.4.

Pass an uncompressed Image and matching System.map from the specified build.
Fixtures use GCC 4.8 layouts, registered idle levels, a four-CPU online mask,
an empty CPU PM notifier chain, synthetic times and successful hardware APIs.
SCM fallthrough runs the real abort assembly. Successful wakeup is simulated
at cpu_resume_after_mmu. There is no hardware, GIC delivery or firmware here.
"""
import argparse
import hashlib
from pathlib import Path
import struct

import unicorn as uc
from unicorn.arm_const import (
    UC_ARM_REG_CPSR, UC_ARM_REG_CP_REG, UC_ARM_REG_PC, UC_ARM_REG_LR,
    UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_SP, UC_CPU_ARM_CORTEX_A15,
)
from check_idle_abort import (
    BASE, D, END, IDLE, TASK, DEV, DRV, CL, CPU, LEVELS, PAUSE, offset, REGS,
)

CORE_CLK, L2_CLK = D + 0x17000, D + 0x17100
MM = D + 0x18000
LOCAL_EVT, BC_EVT, SET_MODE = D + 0x1c000, D + 0x1d000, D + 0x3900


def exercise(image, s, profile, mode, other, veto_probe=False, *,
             count_fixed=False, reject_entry=False, timer_policy='cluster',
             veto_errno=1, deadlines=None, idle_veto=None, observer=None,
             saw_retry=False, handoff=None, post_resume=None, core=2):
    if core != 2:
        assert core == 1 and profile == 'fixed' and mode == 3
        assert not (handoff or post_resume or veto_probe or deadlines or saw_retry)
        assert other in (0, 4)
    bit = 1 << core
    if post_resume is not None:
        assert handoff is not None and observer is None and not saw_retry
    if handoff is not None:
        assert profile == 'fixed' and mode == 3 and not veto_probe
    if saw_retry:
        assert profile == 'fixed' and mode == 3 and not veto_probe
    if idle_veto is not None:
        assert deadlines is not None and idle_veto in (0, 1, 2)
    if deadlines is not None:
        assert veto_probe and count_fixed and reject_entry and timer_policy == 'cluster'
    assert veto_probe or (not count_fixed and not reject_entry and
                          timer_policy == 'cluster' and veto_errno == 1)
    assert timer_policy == 'cluster' or (mode == 2 and timer_policy in ('explicit', 'none'))
    assert 1 <= veto_errno <= 4095
    broadcast = timer_policy != 'none'
    # msm8974-perf has a smaller sync_lock without DEBUG_SPINLOCK.
    sync = CL + (680 if profile == 'caf' else 692)
    old = profile == 'samsung34'
    u = uc.Uc(uc.UC_ARCH_ARM, uc.UC_MODE_ARM)
    u.ctl_set_cpu_model(UC_CPU_ARM_CORTEX_A15)
    assert s['_text'] == BASE and len(image) < 0x1600000
    u.mem_map(0xc0000000, 0x2000000)
    u.mem_write(BASE, image)
    u.mem_map(D, 0x20000)
    events = []
    # With both fixes off the INT50 control still requires unwanted entry.
    # Candidate expectations come from a separate runner, never the trace.
    block, callback = D + 0x1e000, D + 0x1e100
    notifications, results, return_sites = [], [], set()
    clock = 0
    sched = 0
    saved_sp = 0

    def rd(p):
        return struct.unpack('<I', u.mem_read(p, 4))[0]

    def wr(p, val):
        u.mem_write(p, struct.pack('<I', val))

    def masked():
        return bool(u.reg_read(UC_ARM_REG_CPSR) & 128)

    def enter_result(vm, addr, size, unused):
        assert masked()
        results.append(vm.reg_read(UC_ARM_REG_R0))

    def hook(vm, addr, size, name):
        nonlocal clock, sched, saved_sp
        # Interleaved CPU1 can have its own clock/monitor fixtures.
        if getattr(handoff, "cpu1_active", False):
            return
        a, b, c = (vm.reg_read(reg) for reg in REGS)
        val = 0
        if name == 'menu_reflect':
            assert not masked() and a == DEV
            events.append(('menu', b))
            return
        if name in watches:
            assert masked()
            if veto_probe and name == 'cpu_pm_enter':
                site = vm.reg_read(UC_ARM_REG_LR)
                if site not in return_sites:
                    return_sites.add(site)
                    vm.hook_add(uc.UC_HOOK_CODE, enter_result, begin=site, end=site)
            if name == 'clockevents_notify':
                assert rd(b) == core
                events.append(('timer', a))
            elif name == 'lpm_stats_cpu_exit':
                events.append(('stats', a, b))
            else:
                events.append(name)
            if name == 'msm_pm_collapse':
                assert vm.reg_read(UC_ARM_REG_LR) == s['cpu_suspend_abort']
            if name == 'msm_cpu_pm_enter_sleep':
                if not old:
                    assert rd(LOCAL_EVT + 48) == (1 if broadcast else 3)
                    assert rd(s['tick_broadcast_oneshot_mask']) == (other | (bit if broadcast else 0))
                    wanted = other | (bit if timer_policy == 'cluster' else 0)
                    assert votes() == (wanted, wanted, wanted,
                                       wanted if mode == 3 else other), votes()
                assert (a, b) == (mode, 1), (a, b, mode)
            return
        if name == 'listener':
            assert masked() and a in (block, block + 16, block + 32)
            assert b in (0, 1, 2) and c == 0
            index = (a - block) // 16
            notifications.append((b, index))
            # notifier_from_errno(-errno) or NOTIFY_OK
            val = (0x8000 | (1 + veto_errno)) if b == 0 and index == veto else 1
        elif name == 'cpuidle_get_cpu_driver':
            val = DRV
        elif name == 'ktime_get':
            if deadlines is not None and refused:
                clock = deadlines.now
            else:
                clock += delta
            vm.mem_write(a, struct.pack('<Q', clock))
        elif name == 'tick_nohz_get_sleep_length':
            vm.mem_write(a, struct.pack('<Q', PAUSE[mode] * 1000))
        elif name == 'get_next_event_time':
            vm.mem_write(a, bytes(8))
        elif name == 'pm_qos_request_for_cpu':
            val = 2000
        elif name == 'debug_smp_processor_id':
            val = rd((vm.reg_read(UC_ARM_REG_SP) & ~8191) + 20)
        elif name == 'tick_get_broadcast_device':
            val = D + 0x19000
        elif name == 'sched_clock':
            # Serialized CPU0 work at the MMU boundary shares one timestamp.
            # Only the CPU2 idle caller advances its synthetic PM clock.
            if post_resume is None or (vm.reg_read(UC_ARM_REG_SP) & ~8191) == IDLE:
                sched += delta
            val = sched
            vm.reg_write(UC_ARM_REG_R1, 0)
        elif name == '__cpu_suspend_save':
            # The abort assembly and the resume stub both use the saved SP.
            saved_sp = c
            wr(a + 4, c)
        elif name in ('_remote_spin_lock_rlock_id', 'msm_sfpb_idle_lock'):
            val = int(name == 'msm_sfpb_idle_lock')
            assert masked() and b == 128 + core, (a, b)
            events.append('handoff')
            if handoff is not None:
                handoff.enter(a, b)
                return  # Run the linked dispatcher and polling loop.
        elif name == 'scm_call_atomic1':
            assert masked() and (a, b, c) == (1, 2, 0), (a, b, c)
            events.append('scm')
            if handoff is not None:
                result = handoff.monitor()
                if result is not None:
                    # Only direct SCM fallthrough supplies an ARM return value.
                    assert case == 'abort' and -(1 << 31) <= result < (1 << 31)
                    val = result & 0xffffffff
            if old:
                assert rd(s['cpu_count']) == 1
            if not old and case == 'early':
                # Model a tick already pending on exit.
                wr(s['tick_broadcast_pending_mask'], bit)
            if case in ('resume', 'early'):
                # The backend input must not depend on whether we expect
                # this kernel to stop before issuing the call.
                # Synthetic return after MMU restore. No firmware execution.
                assert IDLE < saved_sp < IDLE + 8128
                vm.reg_write(UC_ARM_REG_SP, saved_sp)
                vm.reg_write(UC_ARM_REG_PC, s['cpu_resume_after_mmu'])
                return
            # A normal return to msm_pm_collapse reaches cpu_suspend_abort.
        elif name == 'set_mode':
            assert masked() and b == LOCAL_EVT
            events.append(('local_timer', a))
        elif name in ('clk_disable', 'clk_enable'):
            assert masked()
            events.append((name, a))
        elif name in ('msm_spm_set_low_power_mode', 'sched_set_cpu_cstate'):
            assert masked()
            events.append((name, a, b))
            if post_resume is not None and name == 'sched_set_cpu_cstate':
                return  # execute the linked rq setter through idle exit
            if saw_retry and case == 'unready' and name == 'msm_spm_set_low_power_mode':
                assert (a, b) == (4, 1)
                val = 0xfffffffa  # -ENXIO, exercised separately with the linked SPM
        elif name == 'warn_slowpath_null':
            assert masked() and saw_retry and case == 'unready'
            events.append('warn')
        elif name.startswith(('msm_pm_boot_', 'msm_jtag_')) or name == 'cpu_init':
            assert masked()
            events.append(name)
        vm.reg_write(UC_ARM_REG_R0, val)
        vm.reg_write(UC_ARM_REG_PC, vm.reg_read(UC_ARM_REG_LR))
        if deadlines is not None and name == 'listener' and val != 1:
            deadlines.on_refusal()

    wr(s['nr_cpu_ids'], 4)
    wr(rd(s['cpu_online_mask']), 15)
    for i in range(4):
        wr(s['__per_cpu_offset'] + 4 * i, offset(i))
        wr(s['__cpu_logical_map'] + 4 * i, i)
    wr(TASK + 4, IDLE)
    wr(IDLE + 12, TASK)
    wr(IDLE + 20, core)
    wr(IDLE + 4, 1)
    wr(TASK + (504 if old else 536), MM)
    wr(MM + (40 if old else 32), BASE)
    wr(DEV, 2)
    wr(DEV + 4, core)
    wr(DRV + (80 if old else 84), s['lpm_cpuidle_enter'])
    wr(s['cpu_clks'] + offset(core), CORE_CLK)
    # Several symbols are named l2_clk. Use the local msm-pm.c BSS
    # layout and verify the actual pointer arguments on both transitions.
    wr(s['retention_cpus'] + (20 if old else 8), L2_CLK)
    hooks = ['ktime_get', 'clk_disable', 'clk_enable',
             'msm_spm_set_low_power_mode', 'msm_pm_boot_config_before_pc',
             'msm_pm_boot_config_after_pc', 'cpu_init',
             '__cpu_suspend_save', 'scm_call_atomic1', 'cpu_v7_switch_mm',
             '_remote_spin_lock_rlock_id']
    watches = ['clockevents_notify', 'cpu_pm_enter', 'cpu_pm_exit', 'msm_cpu_pm_enter_sleep',
               'cpu_suspend', 'msm_pm_collapse', 'cpu_suspend_abort', 'cpu_resume_after_mmu']
    if old:
        # Samsung CPU2 defaults to WFI. Feed a single synthetic choice
        # to compare its suspend/cleanup logic, not the selection policy.
        wr(s['cpuidle_enter_ops'], s['cpuidle_enter'])
        load = s['lpm_enter_low_power.constprop.2'] + 8
        assert rd(load) >> 12 == 0xe59f6
        system = rd(load + 8 + (rd(load) & 4095))
        wr(system + 24, CPU)
        wr(CPU + 4, mode)
        wr(system + 40, 2)
        hooks += ['uncached_logk', 'lpm_cpu_power_select', 'tick_get_broadcast_device',
                  'lpm_set_l2_mode.constprop.7', 'sched_clock', 'msm_pm_add_stat',
                  'snprintf', 'sec_debug_task_sched_log_short_msg', 'sec_debug_is_enabled']
    else:
        wr(s['cpu_cluster'] + offset(core), CL)
        wr(CL + 664, CPU)
        wr(CL + 652, 2 if timer_policy == 'cluster' else 3)
        wr(CL + 644, 3)
        # A non-final CPU and an existing L2 provider. Another CPU may
        # hold a PC vote that must survive the tested round trip.
        wr(CL + 28, D + 0x1b000)
        wr(sync - 4, 15)
        if profile != 'caf':
            wr(CL + 676, 0xdead4ead)
            wr(CL + 680, 0xffffffff)
            wr(CL + 684, 0xffffffff)
        for i, threshold in enumerate((2, 2, 3)):
            wr(CL + 44 + i * 76, threshold if timer_policy == 'cluster' else 3)
        wr(CPU + 224, len(LEVELS))
        wr(s['lpm_pdev'], D + 0x15000)
        avail = D + 0x16000
        wr(s['cpu_level_available'] + 4 * core, avail)
        for i, table in enumerate(LEVELS):
            wr(avail + 40 * i, 1)
            wr(CPU + 28 * i + 4, i)
            if timer_policy == 'explicit' and i == mode:
                wr(CPU + 28 * i + 8, 1)
            u.mem_write(CPU + 28 * i + 12, struct.pack('<4I', *table))
        wr(sync, other)
        for i in range(3):
            wr(CL + 48 + i * 76, other)
        # The generic governor supplies slot 0. Let the real LPM
        # selector choose the level and the real menu callback consume it.
        wr(s['cpuidle_devices'] + offset(core), DEV)
        wr(s['cpuidle_curr_governor'], D + 0x3000)
        wr(D + 0x3000 + 36, D + 0x3800)
        wr(D + 0x3000 + 40, s['menu_reflect'])
        pos = s['cpuidle_idle_call'] + 0x28
        assert rd(pos) >> 12 == 0xe59f3
        off = rd(pos + 8 + (rd(pos) & 4095))
        wr(off, 0)
        wr(off + 4, 1)
        # Ten buckets in struct level_stats, 62500 ns first bucket.
        stats = s['cpu_stats'] + offset(core)
        wr(stats + 256, D + 0x1a000)
        level = D + 0x1a000 + mode * 240
        wr(level + 8, 62500)
        hooks += ['is_scm_armv8', 'v7_flush_kern_cache_louis']
        # One-shot MMIO broadcast and a CPU-local C3STOP clockevent.
        # No earlier local deadline. Only the device callback is a stub.
        wr(s['tick_cpu_device'] + offset(core), LOCAL_EVT)
        wr(s['tick_cpu_device'] + offset(core) + 4, 1)
        wr(s['tick_broadcast_device'], BC_EVT)
        wr(s['tick_broadcast_device'] + 4, 1)
        wr(s['tick_broadcast_oneshot_mask'], other)
        for dev in (LOCAL_EVT, BC_EVT):
            u.mem_write(dev + 16, struct.pack('<Q', (1 << 63) - 1))
            wr(dev + 40, 1)
            wr(dev + 48, 3)
            wr(dev + 52, 10 if dev == LOCAL_EVT else 2)
            wr(dev + 64, SET_MODE)
        hooks += ['cpuidle_get_cpu_driver', 'sched_clock']
        watches += ['lpm_stats_cpu_exit', 'menu_reflect']
        hooks += ['tick_nohz_get_sleep_length', 'get_next_event_time',
                  'pm_qos_request_for_cpu', 'sched_set_cpu_cstate']
        if profile != 'caf':
            hooks += ['debug_smp_processor_id', 'msm_jtag_save_state',
                      'msm_jtag_restore_state']

    def votes():
        return (rd(sync),) + tuple(rd(CL + 48 + 76 * i) for i in range(3))

    def unexpected(vm, addr, size, name):
        raise AssertionError((name, hex(vm.reg_read(UC_ARM_REG_LR))))

    for flag in ('printk', 'warn_slowpath_null', 'warn_slowpath_fmt', 'dump_stack'):
        if saw_retry and flag == 'warn_slowpath_null':
            continue
        if flag in s:
            u.hook_add(uc.UC_HOOK_CODE, unexpected, flag, begin=s[flag], end=s[flag])
    if saw_retry:
        # The independent provider test executes idle_initialize() on
        # matching and non-matching DT identities. Here model its result.
        wr(s['jactive_idle'], 1)
        hooks.append('warn_slowpath_null')
    if handoff is not None:
        handoff.install(u, s, rd, wr)
        hooks.append('uncached_logk')
    if 'msm_sfpb_idle_lock' in s:
        hooks.append('msm_sfpb_idle_lock')
    for name in hooks + watches:
        addr = s[name]
        u.hook_add(uc.UC_HOOK_CODE, hook, name, begin=addr, end=addr)
    if not old:
        u.hook_add(uc.UC_HOOK_CODE, hook, 'set_mode', begin=SET_MODE, end=SET_MODE)
        u.hook_add(uc.UC_HOOK_CODE, hook, 'slot', begin=D + 0x3800, end=D + 0x3800)

    # Reuse the same VM across retries. Preserve cumulative counters.
    cases = ['abort', 'resume'] + ([] if old else ['nomap']) + ['early']
    if veto_probe:
        assert profile == 'fixed'  # INT50 includes the earlier accounting fix
        if reject_entry:
            def check_entry(vm, addr, size, name):
                assert not refused, name

            for name in ('cluster_prepare', 'lpm_stats_cpu_enter'):
                addr = s[name]
                u.hook_add(uc.UC_HOOK_CODE, check_entry, name, begin=addr, end=addr)
        wr(s['cpu_pm_notifier_chain'], block)
        for i in range(3):
            wr(block + i * 16, callback)
            wr(block + i * 16 + 4, block + (i + 1) * 16 if i < 2 else 0)
        u.hook_add(uc.UC_HOOK_CODE, hook, 'listener', begin=callback, end=callback)
        cases = [('resume', None)]
        for i in range(3):
            # Model a successful backend if the caller ignores the error.
            cases += [('resume', i), ('resume', i), ('resume', None)]
    else:
        cases = [(case, None) for case in cases]
    if saw_retry:
        cases = [('unready', None), ('unready', None), ('resume', None)]
    if post_resume is not None:
        # Follow the real idle caller through one resume or busy withdrawal.
        post_resume.install(u, s, rd, wr, other)
        cases = [('abort' if getattr(post_resume, 'withdraw', False) else 'resume', None)]
    hits = elapsed = successes = failures = pm_time = 0
    observations = []
    if deadlines is not None:
        deadlines.install(u, s, rd, wr, other)
    if idle_veto is not None:
        # A fresh VM ends at the live idle caller's next destination.
        # Do not reset its thread flags or reuse it as a retry fixture.
        cases = [('resume', idle_veto)]
    for case, veto in cases:
        results.clear()
        notifications.clear()
        events.clear()
        saved_sp = 0
        refused = reject_entry and veto is not None
        resumed = case in ('resume', 'early') and not refused
        delta = {'resume': 200000, 'early': 1000}.get(case, 10000)
        wr(s['idmap_pgd'], 0 if case == 'nomap' else BASE)
        # Model a fresh governor selection consuming any prior update.
        if not old:
            menu = s['menu_devices'] + offset(core)
            wr(menu + 4, 0)
        u.reg_write(UC_ARM_REG_CPSR, 0xd3)
        u.reg_write(UC_ARM_REG_CP_REG, (15, 0, 0, 13, 0, 0, 4, offset(core)))
        u.reg_write(UC_ARM_REG_SP, IDLE + 8128)
        u.reg_write(UC_ARM_REG_LR, END)
        for reg, val in zip(REGS, (DEV, DRV, 0)):
            u.reg_write(reg, val)
        start = s['cpuidle_enter_state' if old else 'cpuidle_idle_call']
        if post_resume is not None:
            post_resume.follow(start)
        elif deadlines is not None and refused:
            clock = deadlines.run(start, clock, PAUSE[mode] * 1000)
        elif observer is not None:
            observer.run(u, s, start, case, veto)
        else:
            u.emu_start(start, END, count=20000)
        if post_resume is not None:
            assert IDLE < u.reg_read(UC_ARM_REG_SP) <= IDLE + 8128
            post_resume.check_destination()
        elif idle_veto is None:
            assert u.reg_read(UC_ARM_REG_PC) == END and u.reg_read(UC_ARM_REG_R0) == 0
            assert u.reg_read(UC_ARM_REG_SP) == IDLE + 8128
            assert not masked() and rd(IDLE + 4) == 1
        else:
            assert IDLE < u.reg_read(UC_ARM_REG_SP) <= IDLE + 8128
            deadlines.check_destination()
        # Start with FIQ masked to detect the successful wakeup branch.
        assert bool(u.reg_read(UC_ARM_REG_CPSR) & 64) != resumed
        charged = resumed or profile != 'fixed'
        index = 0 if old else mode
        report = index if charged else 0xfffffffc  # ARM -EINTR
        if refused:
            report = (1 << 32) - veto_errno
            want = [('sched_set_cpu_cstate', core, mode + 1),
                    ('timer', 4), ('local_timer', 1), 'cpu_pm_enter',
                    ('timer', 5), ('local_timer', 3),
                    ('sched_set_cpu_cstate', core, 0), ('menu', report)]
        else:
            want = expected(profile, mode, case, resumed, report, core)
            if case == 'unready':
                # Stop after the SAW failure. Preserve both clock enables,
                # timer restore, PM exit and idle accounting.
                begin = want.index('msm_pm_boot_config_before_pc')
                end = want.index(('clk_enable', L2_CLK))
                want[begin:end] = ['warn']
        if not broadcast:
            want = [e for e in want if not isinstance(e, tuple)
                    or e[0] not in ('timer', 'local_timer')]
        if case == 'abort' and getattr(post_resume or observer, 'withdraw', False):
            # Only the firmware call is absent. All unwind events must remain.
            assert want.count('scm') == 1
            want.remove('scm')
        assert events == want, (profile, mode, other, case, events, want)
        if veto_probe:
            assert results == [0 if veto is None else (1 << 32) - veto_errno], results
            rollback = [i for event, i in notifications if event == 1]
            if count_fixed and veto is not None:
                assert rollback == list(range(veto)), (veto, rollback)
            called = 3 if veto is None else veto + 1
            assert notifications == ([(0, i) for i in range(called)] +
                                     [(1, i) for i in rollback] +
                                     ([] if refused else [(2, i) for i in range(3)])), notifications
            if veto is None:
                assert not rollback
            else:
                assert ('msm_cpu_pm_enter_sleep' in events) == (not refused)
                assert ('scm' in events) == (not refused)
                observations.append((veto, rollback))
        residency = (1 if old else 3) * delta // 1000 if charged else 0
        hits += int(charged)
        elapsed += residency
        assert rd(DEV + 8) == residency, (rd(DEV + 8), residency)
        for i in range(4):
            counters = struct.unpack('<QQ', u.mem_read(DEV + 24 + i * 24, 16))
            assert counters == ((hits, elapsed) if i == index else (0, 0)), counters
        if old:
            assert rd(s['cpu_count']) == 0
        else:
            assert votes() == (other,) * 4, votes()
            assert rd(LOCAL_EVT + 48) == 3
            assert rd(s['tick_broadcast_oneshot_mask']) == other
            assert rd(s['tick_broadcast_pending_mask']) == 0
            assert rd(s['tick_broadcast_force_mask']) == 0
            if deadlines is not None:
                deadlines.check_restored()
            owner, following = struct.unpack("<HH", u.mem_read(CL + 672, 4))
            assert owner == following
            assert rd(menu) == report and rd(menu + 4) == int(charged)
            successes += int(resumed)
            failures += int(not resumed and not refused)
            pm_time += delta if resumed else 0
            actual = struct.unpack('<IIQQ', u.mem_read(level + 216, 24))
            assert actual == (successes, failures, pm_time, 0), actual
    if veto_probe:
        return observations
    print('mode', mode, 'peer mask', other, 'generic count/us', hits, elapsed,
          'PM success/failure', (successes, failures) if not old else 'not compared')
    return len(cases)


def expected(profile, mode, case, resumed, report, core=2):
    old = profile == 'samsung34'
    jtag = profile in ('before', 'fixed')
    out = [] if old else [('sched_set_cpu_cstate', core, mode + 1)]
    out.append(('timer', 4))
    if not old:
        out += [('local_timer', 1), 'cpu_pm_enter']
    out.append('msm_cpu_pm_enter_sleep')
    if mode == 3:
        out += [('clk_disable', CORE_CLK), ('clk_disable', L2_CLK)]
    if old:
        out.append('cpu_pm_enter')
    out += [('msm_spm_set_low_power_mode', 3 if old else 4, int(mode == 3)),
            'msm_pm_boot_config_before_pc']
    if jtag:
        out.append('msm_jtag_save_state')
    out.append('cpu_suspend')
    if case != 'nomap':
        out.append('msm_pm_collapse')
        if not old:
            out.append('handoff')
        out.append('scm')
        if resumed:
            out += ['cpu_resume_after_mmu', 'cpu_init']
            if old:
                out.append('cpu_init')
        else:
            out.append('cpu_suspend_abort')
    if jtag:
        out.append('msm_jtag_restore_state')
    out.append('msm_pm_boot_config_after_pc')
    if old:
        out.append('cpu_pm_exit')
    out.append(('msm_spm_set_low_power_mode', 1, 0))
    if mode == 3:
        out += [('clk_enable', L2_CLK), ('clk_enable', CORE_CLK)]
    if not old:
        out.append(('stats', mode, int(resumed)))
    out.append(('timer', 5))
    if not old:
        out += [('local_timer', 3), 'cpu_pm_exit', ('sched_set_cpu_cstate', core, 0),
                ('menu', report)]
    return out


def suite(image, symbols, profile):
    if not __debug__:
        raise RuntimeError('Run without -O')
    print(profile, 'raw SHA256', hashlib.sha256(image).hexdigest())
    peers = (0,) if profile == 'samsung34' else (0, 2)
    total = sum(exercise(image, symbols, profile, mode, other)
                for mode in (2, 3) for other in peers)
    print('PASS', total, 'transitions')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('image', type=Path)
    parser.add_argument('system_map', type=Path)
    parser.add_argument('--profile', choices=('before', 'fixed', 'samsung34', 'caf'),
                        default='fixed')
    args = parser.parse_args()
    symbols = {p[2]: int(p[0], 16) for p in
               (line.split() for line in args.system_map.read_text().splitlines())
               if len(p) == 3}
    suite(args.image.read_bytes(), symbols, args.profile)
