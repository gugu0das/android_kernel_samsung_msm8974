#!/usr/bin/env python3
"""Run interleaved E470S cluster idle calls on ARMv7 binaries (Unicorn 2.1.4).

Stop each CPU at the CPU PM backend, then supply success or cancellation.
This exercises real vote/selection/unwind code, not firmware or IRQ delivery.
Use matching GCC 4.8 uncompressed Image and System.map files.
"""
import argparse
import hashlib
from pathlib import Path
import struct

import unicorn as uc
from unicorn.arm_const import (
    UC_ARM_REG_CPSR, UC_ARM_REG_CP_REG, UC_ARM_REG_PC, UC_ARM_REG_LR,
    UC_ARM_REG_R0, UC_ARM_REG_SP, UC_CPU_ARM_CORTEX_A15,
)
from check_idle_abort import BASE, D, END, CL, CPU, DEV, DRV, REGS, LEVELS, PAUSE, offset

OPS, SPM, MODES = D + 0x16000, D + 0x16100, D + 0x16200
AVAIL, TICK, TABLE = D + 0x17000, D + 0x18000, D + 0x19000
# DT order: retention, GDHS, L2 PC. All but retention require one online CPU.
POWER = [(100, 1000, 300000, 100), (500, 163, 577736, 1000),
         (30000, 83, 0x22b474, 0x19cd)]


class Cluster:
    def __init__(self, image, s, profile, online):
        self.s = s
        self.profile = profile
        self.pause = False
        self.old = profile == 'samsung34'
        self.caf = profile == 'caf'
        self.online = online
        self.sync = CL + (680 if self.caf else 692)
        self.active = {}
        self.events = []
        self.mode = {}
        self.core = None
        self.qos = 100000
        self.timers = set()
        u = self.u = uc.Uc(uc.UC_ARCH_ARM, uc.UC_MODE_ARM)
        u.ctl_set_cpu_model(UC_CPU_ARM_CORTEX_A15)
        assert s['_text'] == BASE and len(image) < 0x1600000
        u.mem_map(0xc0000000, 0x2000000)
        u.mem_write(BASE, image)
        u.mem_map(D, 0x20000)
        wr = self.wr
        wr(s['nr_cpu_ids'], 4)
        wr(self.rd(s['cpu_online_mask']), online)
        for i in range(4):
            wr(s['__per_cpu_offset'] + 4 * i, offset(i))
            wr(s['__cpu_logical_map'] + 4 * i, i)
            wr(DEV + 256 * i + 4, i)
            evt = TICK + 256 * i
            wr(s['tick_cpu_device'] + offset(i), evt)
            wr(evt + 16, 101000000)
        hooks = ['ktime_get', 'msm_cpu_pm_enter_sleep', 'clockevents_notify',
                 'msm_rpm_enter_sleep', 'msm_rpm_exit_sleep',
                 'msm_mpm_enter_sleep', 'msm_mpm_exit_sleep']
        if self.old:
            # The 3.4 selector defaults CPU2 to WFI. Compare the downstream
            # system logic with individual PC choices supplied explicitly.
            sys = s['sys_state']
            wr(sys, CPU)
            wr(sys + 4, 4)
            wr(sys + 8, TABLE)
            wr(sys + 12, 2)
            wr(sys + 16, 2)
            wr(sys + 20, 0xffffffff)
            wr(s['num_powered_cores'], bin(online).count('1'))
            wr(s['default_l2_mode'], 1)
            wr(TICK + 0x500, TICK)
            for i in range(4):
                wr(CPU + i * 32 + 4, i)
            for i in range(2):
                p = TABLE + 40 * i
                wr(p + 4, (2, 4)[i])
                u.mem_write(p + 8, struct.pack('<4I', *POWER[i+1]))
                wr(p + 28, 2 + i)
                # notify_rpm, available, sync. No allow-synced-levels.
                u.mem_write(p + 36, bytes([i, int(online == 1), 1]))
            hooks += ['pm_qos_request', 'tick_get_broadcast_device',
                      'lpm_set_l2_mode.constprop.7']
        else:
            for i in range(4):
                wr(s['cpu_cluster'] + offset(i), CL)
                wr(s['cpu_level_available'] + 4 * i, AVAIL)
                wr(AVAIL + 40 * i, 1)
                wr(CPU + 28 * i + 4, i)
                u.mem_write(CPU + 28 * i + 12, struct.pack('<4I', *LEVELS[i]))
            wr(s['lpm_pdev'], D + 0x15000)
            wr(CPU + 224, 4)
            wr(CL + 664, CPU)
            wr(CL + 28, OPS)
            wr(CL + 32, 1)
            wr(OPS, SPM)
            wr(OPS + 4, s['set_l2_mode'])
            wr(CL + 644, 3)
            wr(CL + 652, 2)
            if not self.caf:
                # DEBUG_SPINLOCK owner fields in jactivelteskt_defconfig.
                wr(CL + 676, 0xdead4ead)
                wr(CL + 680, 0xffffffff)
                wr(CL + 684, 0xffffffff)
            wr(self.sync - 4, 15)
            wr(self.sync, 15 ^ online)
            for i in range(3):
                p = CL + i * 76
                wr(p + 40, MODES + 4 * i)
                wr(MODES + 4 * i, i + 2)
                # The default level's min_child_level stays zero in the parser.
                wr(p + 44, (0, 2, 3)[i])
                wr(p + 48, 15 ^ online)
                u.mem_write(p + 52, struct.pack('<4I', *POWER[i]))
                u.mem_write(p + 68, bytes([int(i == 2), 0, int(i > 0)]))
                wr(p + 72, 1)
            hooks += ['pm_qos_request_for_cpu', 'pm_qos_request_for_cpumask',
                      'tick_nohz_get_sleep_length', 'get_next_event_time',
                      'sched_set_cpu_cstate', 'lpm_stats_cpu_enter', 'lpm_stats_cpu_exit',
                      'msm_rpm_waiting_for_ack', 'msm_spm_config_low_power_mode',
                      'lpm_stats_cluster_enter', 'lpm_stats_cluster_exit',
                      'cpu_cluster_pm_enter', 'cpu_cluster_pm_exit',
                      'lpm_wa_cx_unvote_send']
            if not self.caf:
                hooks += ['debug_smp_processor_id', 'coresight_cti_ctx_save',
                          'coresight_cti_ctx_restore']
        for name in hooks:
            u.hook_add(uc.UC_HOOK_CODE, self.hook, name, begin=s[name], end=s[name])

    def wr(self, addr, value):
        self.u.mem_write(addr, struct.pack('<I', value))

    def rd(self, addr):
        return struct.unpack('<I', self.u.mem_read(addr, 4))[0]

    def hook(self, vm, addr, size, name):
        a, b, c = (vm.reg_read(reg) for reg in REGS)
        core = self.core
        ret = 0
        if name == 'msm_cpu_pm_enter_sleep':
            assert a == self.mode[core] and b == 1, (a, b, core)
            assert vm.reg_read(UC_ARM_REG_CPSR) & 128
            vm.emu_stop()
            return
        if name == 'ktime_get':
            vm.mem_write(a, struct.pack('<Q', 1000000))
        elif name == 'debug_smp_processor_id':
            ret = core
        elif name in ('pm_qos_request', 'pm_qos_request_for_cpumask'):
            if self.pause:
                # All CPUs have voted. The sync lock is dropped during
                # selection, so a peer may legitimately resume here.
                self.pause = False
                vm.emu_stop()
                return
            ret = self.qos
        elif name == 'pm_qos_request_for_cpu':
            ret = 100000
        elif name == 'tick_nohz_get_sleep_length':
            vm.mem_write(a, struct.pack('<Q', PAUSE[self.mode[core]] * 1000))
        elif name == 'get_next_event_time':
            vm.mem_write(a, bytes(8))
        elif name == 'tick_get_broadcast_device':
            ret = TICK + 0x500
        elif name == 'msm_rpm_waiting_for_ack':
            ret = 0  # No outstanding request before cluster selection.
        elif name == 'clockevents_notify':
            assert self.rd(b) == core and a in (4, 5)
            if a == 4:
                assert core not in self.timers
                self.timers.add(core)
            else:
                self.timers.remove(core)
        elif name == 'msm_spm_config_low_power_mode':
            assert a == SPM
            self.events.append((core, 'l2', b, c))
        elif name == 'lpm_set_l2_mode.constprop.7':
            self.events.append((core, 'l2-old', a))
        elif name.startswith(('msm_rpm_', 'msm_mpm_', 'cpu_cluster_', 'lpm_wa_')):
            assert vm.reg_read(UC_ARM_REG_CPSR) & 128
            self.events.append((core, name))
        vm.reg_write(UC_ARM_REG_R0, ret)
        vm.reg_write(UC_ARM_REG_PC, vm.reg_read(UC_ARM_REG_LR))

    def enter(self, core, mode, withdraw=None):
        assert self.online & (1 << core) and core not in self.active
        self.core = core
        self.mode[core] = mode
        u = self.u
        stack = D + 0x4000 + core * 8192
        self.wr(stack + 4, 1)
        self.wr(stack + 20, core)
        u.reg_write(UC_ARM_REG_CPSR, 0xd3)
        u.reg_write(UC_ARM_REG_CP_REG, (15, 0, 0, 13, 0, 0, 4, offset(core)))
        u.reg_write(UC_ARM_REG_SP, stack + 8128)
        u.reg_write(UC_ARM_REG_LR, END)
        if self.old:
            entry = 'lpm_enter_low_power.constprop.2'
            args = (mode, 1, 0)
        else:
            entry = 'lpm_cpuidle_enter'
            args = (DEV + 256 * core, DRV, 0)
        for reg, val in zip(REGS, args):
            u.reg_write(reg, val)
        self.pause = withdraw is not None
        u.emu_start(self.s[entry], END, count=25000)
        if withdraw is not None:
            assert not self.pause
            self.check_votes()
            assert u.reg_read(UC_ARM_REG_PC) == self.s['pm_qos_request_for_cpumask']
            ctx = u.context_save()
            self.leave(withdraw, True)
            self.core = core
            u.context_restore(ctx)
            u.reg_write(UC_ARM_REG_R0, self.qos)
            u.emu_start(u.reg_read(UC_ARM_REG_LR), END, count=25000)
        pc = u.reg_read(UC_ARM_REG_PC)
        assert pc == self.s['msm_cpu_pm_enter_sleep'], hex(pc)
        self.active[core] = u.context_save()
        self.check_votes()

    def leave(self, core, success):
        self.core = core
        u = self.u
        u.context_restore(self.active.pop(core))
        # The Samsung 3.4 backend has a void return. This input affects
        # 3.10 only. The actual low-level abort is tested in check_pc_balance.
        u.reg_write(UC_ARM_REG_R0, int(success))
        u.emu_start(u.reg_read(UC_ARM_REG_LR), END, count=25000)
        assert u.reg_read(UC_ARM_REG_PC) == END
        if not self.old:
            assert not u.reg_read(UC_ARM_REG_CPSR) & 128
            expected = self.mode[core]
            if not success and self.profile == 'current':
                expected = 0xfffffffc  # -EINTR
            assert u.reg_read(UC_ARM_REG_R0) == expected
        del self.mode[core]
        self.check_votes()

    def check_votes(self):
        # Include a last entrant paused inside selection in self.mode.
        assert self.timers == set(self.mode)
        lock = self.s['sys_state'] + 28 if self.old else CL + 672
        first, second = struct.unpack('<HH', self.u.mem_read(lock, 4))
        assert first == second
        full = sum(1 << c for c, m in self.mode.items() if m == 3)
        if self.old:
            assert self.rd(self.s['sys_state'] + 32) == len(self.mode)
            assert self.rd(TABLE + 32) == len(self.mode)
            assert self.rd(TABLE + 72) == bin(full).count('1')
            if not self.mode:
                assert self.rd(self.s['sys_state'] + 20) == 0xffffffff
            return
        # Offline CPUs participate in every vote on this 3.10 driver.
        offline = 15 ^ self.online
        sync = offline | sum(1 << c for c in self.mode)
        assert self.rd(self.sync) == sync
        for i, expected in enumerate((sync, sync, offline | full)):
            assert self.rd(CL + 48 + 76 * i) == expected
        if self.online != 1 or not self.mode:
            assert self.rd(CL + 660) == 0 and self.rd(OPS + 8) == 0

    def pending(self, core, on):
        addr = self.s['pending_ipi'] + offset(core)
        if self.caf:
            self.u.mem_write(addr, bytes([int(on)]))
        else:
            self.wr(addr, 4 if on else 0)

    def drain(self):
        for core in list(self.active):
            self.leave(core, True)
        assert not self.mode
        self.check_votes()


def multi(image, symbols, profile, peers, mode, scenario):
    # All peers vote first. CPU2 enters last, cancels or resumes, and
    # retries before the remaining peers finish. No concurrency is implied.
    online = 4 | sum(1 << i for i in peers)
    c = Cluster(image, symbols, profile, online)
    for core in peers:
        # Also cover unanimous full-PC votes with all four CPUs online.
        mixed = core == 1 and scenario not in ('cancel', 'pending')
        c.enter(core, 2 if mixed else 3)
    if scenario == 'pending':
        c.pending(2, True)
    if scenario == 'latency':
        c.qos = 50
    c.enter(2, mode, peers[0] if scenario == 'withdraw' else None)
    if scenario == 'peer-first':
        c.leave(peers[-1], True)
    c.leave(2, c.old or scenario == 'resume')
    if c.old:
        want = [(i, 'l2-old', 1) for i in (*peers, 2)]
    elif scenario in ('pending', 'latency', 'withdraw'):
        want = []
    else:
        want = [(2, 'l2', 2, 0)]
    assert c.events == want, (scenario, c.events, want)
    if scenario == 'pending':
        addr = symbols['pending_ipi'] + offset(2)
        assert c.u.mem_read(addr, 1)[0] == (1 if c.caf else 4)
        c.pending(2, False)
    c.qos = 100000
    for i in peers:
        if i not in c.active:
            if c.old:
                want.append((i, 'l2-old', 1))
            c.enter(i, 3)
    c.enter(2, mode)
    c.leave(2, True)
    c.drain()
    want.append((2, 'l2-old', 1) if c.old else (2, 'l2', 2, 0))
    assert c.events == want, (scenario, c.events, want)


def single(image, symbols, profile):
    # With three CPUs offline only CPU0 remains. This is a positive
    # control for the RPM path, not a possible CPU2-only configuration.
    c = Cluster(image, symbols, profile, 1)
    for success in (False, True):  # 3.4 returns void on both passes.
        c.events.clear()
        c.enter(0, 3)
        if c.old:
            assert c.rd(symbols['sys_state'] + 20) == 1
            sequence = [('l2-old', 4), ('msm_rpm_enter_sleep',),
                        ('msm_mpm_enter_sleep',), ('l2-old', 1),
                        ('msm_rpm_exit_sleep',), ('msm_mpm_exit_sleep',)]
        else:
            assert c.rd(CL + 660) == 2 and c.rd(OPS + 8) == 1
            sequence = [('l2', 4, 1), ('cpu_cluster_pm_enter',),
                        ('msm_rpm_enter_sleep',), ('msm_mpm_enter_sleep',),
                        ('msm_rpm_exit_sleep',), ('lpm_wa_cx_unvote_send',),
                        ('msm_mpm_exit_sleep',), ('l2', 2, 0), ('cpu_cluster_pm_exit',)]
        c.leave(0, c.old or success)
        assert c.events == [(0, *ev) for ev in sequence], c.events


def suite(image, symbols, profile):
    if not __debug__:
        raise RuntimeError('Run without -O')
    print(profile, hashlib.sha256(image).hexdigest())
    scenarios = ['resume', 'cancel', 'peer-first']
    if profile != 'samsung34':
        scenarios += ['pending', 'latency', 'withdraw']
    count = 0
    for peers in ((0, 1, 3), (0,)):
        for mode in (2, 3):
            for scenario in scenarios:
                multi(image, symbols, profile, peers, mode, scenario)
                count += 1
    single(image, symbols, profile)
    print('PASS', count, 'CPU2 sequences with retry and drain, one CPU0 control pair')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('image', type=Path)
    parser.add_argument('system_map', type=Path)
    parser.add_argument('--profile', choices=('current', 'int47', 'caf', 'samsung34'),
                        default='current')
    args = parser.parse_args()
    symbols = {p[2]: int(p[0], 16) for p in
               (line.split() for line in args.system_map.read_text().splitlines())
               if len(p) == 3}
    suite(args.image.read_bytes(), symbols, args.profile)
