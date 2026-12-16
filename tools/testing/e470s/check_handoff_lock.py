#!/usr/bin/env python3
"""INT53/54 linked idle PC, DEBUG_SPINLOCK, remote dispatcher and SFPB loop.

One emulated CPU at a time. CPU1 takes/releases the same cluster lock via
the real kernel entry points. The SFPB owner, secure release, clock, MMIO
arbitration and IRQ timing are models. No physical registers or firmware.
"""
import argparse
import json
from pathlib import Path

from unicorn.arm_const import (UC_ARM_REG_CP_REG, UC_ARM_REG_CPSR, UC_ARM_REG_LR,
                               UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_SP)
from check_driver_image import dt_nodes, release_dtbs, cells
from check_idle_abort import CL, D, END, IDLE, TASK, offset
from check_idle_frame import Observer
from check_pc_balance import exercise
from check_suspend_frame import expected
from check_vboard import digest, read_boot

LOCK = CL + 672
PEER, PEER_TASK = D + 0x4000, D + 0x6800
BUS = D + 0x40000
TID = 128 + 2


def layout(data, samsung=False):
    positions = set()
    dtbs = release_dtbs(data)
    assert set(dtbs) == {(ch, rev) for ch in (0x7e015201, 0xb8015201) for rev in (0, 3)}
    for blob in dtbs.values():
        tree = dt_nodes(blob)
        node = tree['/soc/qcom,ipc-spinlock@fd484000']
        assert node['compatible'].split(b'\0')[0] == b'qcom,ipc-spinlock-sfpb'
        assert node.get('status', b'ok').strip(b'\0') in (b'ok', b'okay')
        _, size = cells(node['reg'])
        count, = cells(node['qcom,num-locks'])
        assert (size, count) == (1024, 8)
        positions.add(7 * (size // count))
        if samsung:
            pm = tree['/soc/qcom,pm-8x60@fe805664']
            lpm = tree['/soc/qcom,lpm-levels']
            assert pm['qcom,lpm-levels'] == lpm['phandle']
            assert 'qcom,allow-synced-levels' not in lpm
    assert len(positions) == 1
    return positions.pop()


class Window(Observer):
    def __init__(self, version, case, site, phase, reg):
        if version == '53' and phase in 'Qqtu':
            phase = 'M'
        super().__init__(case, site, expected(case, phase))
        self.reg = reg
        self.owner = 0
        self.calls = []
        self.peer = site == 'cluster-busy'
        self.contended = site == 'remote-busy'

    def install(self, u, s, rd, wr):
        self.u, self.s, self.rd, self.wr = u, s, rd, wr
        # Same virtual mapping shape as lock 7 in the four packed DTs.
        # Only initialize the dispatcher and lock pointer, never the ARM
        # result, cluster ownership, phase or return value.
        wr(s['current_ops'] + 20, s['__raw_remote_sfpb_spin_lock_rlock_id'])
        wr(s['scm_handoff_lock'] + 16, BUS + self.reg)
        u.mmio_map(BUS, 4096, self.read, None, self.write, None)
        wr(PEER + 4, 1)
        wr(PEER + 12, PEER_TASK)
        wr(PEER + 20, 1)
        wr(PEER_TASK + 4, PEER)
        assert rd(s['loops_per_jiffy']) > 0

    def held(self, cpu):
        lock = self.rd(LOCK)
        assert ((lock >> 16) - lock) & 0xffff == 1
        assert self.rd(LOCK + 8) == cpu
        assert self.rd(LOCK + 12) == (PEER_TASK if cpu == 1 else TASK)

    def enter(self, ptr, tid):
        self.held(2)
        assert ptr == self.s['scm_handoff_lock'] + 16 and tid == TID
        self.calls.append([])

    def write(self, u, reg, size, value, data):
        assert (reg, size, value) == (self.reg, 4, TID)
        self.held(2)
        if not self.owner:
            self.owner = value
        self.calls[-1].append('write')

    def read(self, u, reg, size, data):
        assert (reg, size) == (self.reg, 4)
        assert self.calls[-1][-1] == 'write'
        self.held(2)
        self.calls[-1].append(self.owner)
        return self.owner

    def monitor(self):
        # This boundary is reached only after remote acquisition and
        # cluster unlock. The secure monitor's release is a fixture.
        word = self.rd(LOCK)
        assert word >> 16 == word & 0xffff
        assert self.owner == TID and self.calls[-1][-1] == TID
        self.owner = 0

    def cpu1(self, name):
        u = self.u
        ctx = u.context_save()
        u.reg_write(UC_ARM_REG_CP_REG, (15, 0, 0, 13, 0, 0, 4, offset(1)))
        u.reg_write(UC_ARM_REG_SP, PEER + 8128)
        u.reg_write(UC_ARM_REG_LR, END)
        u.reg_write(UC_ARM_REG_R0, LOCK)
        u.emu_start(self.s[name], END, count=1000)
        assert u.reg_read(UC_ARM_REG_PC) == END
        u.context_restore(ctx)

    def reach(self, u, s, start):
        def until(pc):
            u.ctl_flush_tb()
            u.emu_start(u.reg_read(UC_ARM_REG_PC), pc, count=4000)
            assert u.reg_read(UC_ARM_REG_PC) == pc, (self.site, hex(u.reg_read(UC_ARM_REG_PC)))
            return pc

        cb = s['lpm_cpu_pre_pc_cb']
        u.emu_start(start, cb, count=20000)
        assert u.reg_read(UC_ARM_REG_PC) == cb
        if self.site == 'entry':
            return cb
        if self.peer:
            self.cpu1('_raw_spin_lock')
            self.held(1)
            # Target reached debug spin retry after a failed trylock.
            delay = self.rd(s['arm_delay_ops'])
            assert delay == s['__loop_delay']
            until(delay)
            self.held(1)
            assert u.reg_read(UC_ARM_REG_R0) == 1
            return delay
        if self.contended:
            self.owner = 129  # synthetic other owner until after sampling
            until(s['_remote_spin_lock_rlock_id'])
            ip = s['uncached_logk']
            # Stop at the existing trace hook before the fourth store.
            # No timeout in the kernel. Three failed reads are a test bound.
            for i in range(7):
                if i:
                    u.emu_start(ip, u.reg_read(UC_ARM_REG_LR), count=100)
                until(ip)
            assert self.calls[-1] == ['write', 129] * 3, self.calls
            return ip
        return until(s[self.site])

    def after_sample(self, u, s):
        if self.peer:
            self.held(1)
            self.cpu1('_raw_spin_unlock')
            assert self.rd(PEER + 4) == 1
        if self.contended:
            assert self.owner == 129
            self.owner = 0  # release of the synthetic peer, not the CPU2 token


    def cluster_controls(self, version):
        # Isolated callback ABI controls, not predicted E470S power policy.
        # Feed masks directly before the callback, outside the idle suite.
        u, s = self.u, self.s
        reg = s['cpu_cluster'] + offset(2)
        provider = self.rd(CL + 28)
        assert self.rd(reg) == CL and provider
        u.reg_write(UC_ARM_REG_CPSR, 0xd3)
        u.reg_write(UC_ARM_REG_CP_REG, (15, 0, 0, 13, 0, 0, 4, offset(2)))

        def call(key, value):
            u.reg_write(UC_ARM_REG_LR, END)
            u.reg_write(UC_ARM_REG_SP, IDLE + 8128)
            u.reg_write(UC_ARM_REG_R0, value)
            u.emu_start(s[key], END, count=3000)
            assert u.reg_read(UC_ARM_REG_PC) == END
            return u.reg_read(UC_ARM_REG_R0)

        # L2 flag 3 is only a discriminator in this isolated test.
        # No cluster, no provider, partial mask and equal mask.
        for cluster, device, mask, flag in [(0, 0, 0, 1), (CL, 0, 4, 1),
                                             (CL, provider, 4, 0),
                                             (CL, provider, 15, 3)]:
            self.wr(reg, cluster)
            self.wr(CL + 28, device)
            self.wr(provider + 8, 3)
            self.wr(CL + 692, mask)
            assert self.rd(CL + 688) == 15
            for previous in ('M', 'P'):
                call('e470s_idle_step', ord('P'))
                if previous == 'M':
                    call('e470s_idle_step', ord(previous))
                phase = s['e470s_cpu2_phase']
                before = self.rd(phase)
                calls = len(self.calls)
                assert call('lpm_cpu_pre_pc_cb', 2) == flag
                assert len(self.calls) == calls + bool(cluster)
                assert self.rd(CL + 692) == mask
                want = previous
                if version == '54' and previous == 'M':
                    want = 'u' if cluster else 'm'
                assert self.rd(phase) == (before & ~255) | ord(want)
                if cluster:
                    assert self.calls[-1] == ['write', TID]
                    self.monitor()  # model a peer release between independent calls
                else:
                    assert not self.owner
        print('PASS INT' + version, '8 direct callback flags/phase guards')


def run(data, version):
    root = Path(__file__).parent
    common = (root / 'vboard_int50.json').read_bytes()
    manifest = json.loads((root / ('vboard_int' + version + '.json')).read_bytes())
    assert digest(common) == manifest['common_manifest']
    pins = json.loads(common)
    pins['builds'][version] = manifest
    image, syms, _, _ = read_boot(data, version, pins)
    reg = layout(data)
    results = {}
    sites = [('entry', 'M'), ('_raw_spin_lock', 'Q'), ('cluster-busy', 'Q'),
             ('update_debug_pc_event', 'q'), ('_remote_spin_lock_rlock_id', 't'),
             ('remote-busy', 't'), ('_raw_spin_unlock', 'u'), ('scm_call_atomic1', 'H')]
    for site, phase in sites:
        for case in ('abort', 'resume'):
            probe = Window(version, case, site, phase, reg)
            assert exercise(image, syms, 'fixed', 3, 2, observer=probe, handoff=probe) == 4
            # Reuse VM through abort, retry, idmap rejection, early resume.
            want = [['write', TID] for _ in range(3)]
            if site == 'remote-busy':
                want[int(case == 'resume')][:0] = ['write', 129] * 3
            assert probe.owner == 0 and probe.calls == want, probe.calls
            assert probe.saved is not None
            results[site, case] = probe.snapshot
    probe.cluster_controls(version)
    assert len(set(results.values())) == (2 if version == '53' else 6)
    for site, _ in sites:
        assert results[site, 'abort'] == results[site, 'resume']
    print('PASS INT' + version, len(results), 'samples,',
          len(set(results.values())), 'groups. Clock, peer timing, SFPB and SCM are models.')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('int53', type=Path)
    parser.add_argument('int54', type=Path)
    parser.add_argument('rollback', type=Path)
    args = parser.parse_args()
    if not __debug__:
        parser.error('assertions required')
    layout(args.rollback.read_bytes(), samsung=True)
    run(args.int53.read_bytes(), '53')
    run(args.int54.read_bytes(), '54')
