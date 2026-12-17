"""INT54/55 RPM IRQ affinity, SMD tasklet placement and cluster eligibility.

Exercise the linked ARM from the pinned boot image. The GIC distributor,
CPU maps, IRQ entry timing, channel scan/data, firmware, slab, RT mutex
and completion blocking are fixtures. No real-time or physical IRQ claim.
"""
import argparse
import json
import struct
from pathlib import Path

import unicorn as uc
from unicorn.arm_const import (UC_ARM_REG_CP_REG, UC_ARM_REG_CPSR, UC_ARM_REG_LR,
                               UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_SP)
from check_cluster_votes import Cluster, CL, D, END, REGS, offset
from check_vboard import read_boot, digest, cells

DESC = D + 0x22000
DIST = D + 0x23000
REQ = D + 0x24000
NODE = D + 0x25000
STACK = D + 0x28000


def pinned(boot, version='54'):
    src = Path(__file__).parent
    common = (src / 'vboard_int50.json').read_bytes()
    v = json.loads((src / ('vboard_int' + version + '.json')).read_bytes())
    assert v['common_manifest'] == digest(common)
    pins = json.loads(common)
    pins['builds'][version] = v
    image, syms, trees, _ = read_boot(boot.read_bytes(), version, pins)
    for tree in trees.values():
        edge = tree['/soc/qcom,smem@fa00000/qcom,smd-rpm']
        assert cells(edge['qcom,smd-edge']) == (15,)
        assert cells(edge['interrupts']) == (0, 168, 1)
        assert 'qcom,irq-no-suspend' in edge
    return image, syms


class Route(Cluster):
    def __init__(self, image, s, online, affinity=0):
        super().__init__(image, s, 'current', online)
        u = self.u
        u.mem_map(D + 0x20000, 0x10000)
        self.observed = []
        self.rx = []
        self.credit = 0
        self.held = set()
        self.allocated = False
        self.checks = 0
        self.scan_enabled = True
        self.scan_count = 0
        self.scan, = [name for name in s if name.split('.')[0] == 'handle_smd_irq']
        for name in ('spin_bug', 'printk', 'irq_to_desc', 'rt_mutex_lock', 'rt_mutex_unlock',
                     'kmem_cache_alloc_trace', '__kmalloc', 'kfree',
                     'smd_write_avail', 'smd_write', 'smd_is_pkt_avail',
                     'smd_cur_packet_size', 'smd_read_avail', 'smd_read',
                     'e470s_diag_step', 'complete', 'wait_for_completion',
                     self.scan, 'handle_smd_irq_closing_list'):
            u.hook_add(uc.UC_HOOK_CODE, self.fake, name, begin=s[name], end=s[name])

        # Synthetic descriptor with normal GIC chip and four distinct targets.
        for cpu in range(4):
            p = s['tasklet_vec'] + offset(cpu)
            self.wr(p, 0)
            self.wr(p + 4, p)
        self.wr(s['irq_default_affinity'], 15)
        u.mem_write(s['gic_cpu_map'], bytes((1, 2, 4, 8)))
        self.wr(s['gic_data'] + 4, DIST)
        self.wr(DESC, 211)  # arbitrary Linux IRQ, distinct from HWIRQ
        self.wr(DESC + 4, 168 + 32)
        self.wr(DESC + 8, 0xffffffff)
        self.wr(DESC + 12, 4096 if affinity else 0)
        self.wr(DESC + 16, s['gic_chip'])
        self.wr(DESC + 28, s['gic_data'])
        self.wr(DESC + 36, affinity)
        reg = DIST + 0x800 + 200
        self.wr(reg, 0x08040200)
        assert self.call(0, 'setup_affinity', 211, DESC, DESC + 512) == 0
        mask = affinity if affinity & online else online
        self.target = self.rd(reg) & 255
        assert self.rd(DESC + 36) == mask
        assert self.rd(reg) == 0x08040200 | (mask & -mask)
        self.wr(s['msm_rpm_data'] + 8, REQ + 512)
        self.wr(s['probe_status'], 0)
        self.wr(s['msm_rpm_msg_id'], 147)
        edge = s['edge_to_pids'] + 15 * 32
        assert self.rd(edge + 4) == 6
        u.mem_write(edge + 28, b'\x01')
        # Probe-time initialization of the two SMD locks in this ARM build.
        for off in (28, 44):
            self.call(0, '__raw_spin_lock_init', s['msm_rpm_data'] + off, 0, 0)
        self.call(0, 'tasklet_init', s['data_tasklet'], s['data_fn_tasklet'], 0)
        self.head = s['msm_rpm_wait_list']
        assert self.rd(self.head) == self.head

    def hook(self, vm, addr, size, name):
        if name == 'msm_rpm_waiting_for_ack':
            self.checks += 1
            return  # run the real list check, not the parent stub
        super().hook(vm, addr, size, name)

    def fake(self, u, addr, size, name):
        a, b, c = (u.reg_read(r) for r in REGS)
        ret = 0
        if name == 'printk':
            assert b'SMD Int' in bytes(u.mem_read(a, 80)), bytes(u.mem_read(a, 80))
        elif name == 'spin_bug':
            raise AssertionError((name, hex(a), hex(u.reg_read(UC_ARM_REG_LR))))
        elif name == 'irq_to_desc':
            assert a == 211
            ret = DESC
        elif name == 'rt_mutex_lock':
            assert a not in self.held
            self.held.add(a)
        elif name == 'rt_mutex_unlock':
            self.held.remove(a)
        elif name in ('kmem_cache_alloc_trace', '__kmalloc'):
            assert not self.allocated
            self.allocated = True
            ret = NODE
        elif name == 'kfree':
            assert self.allocated and a == NODE
            self.allocated = False
        elif name == 'smd_write_avail':
            ret = 512
        elif name == 'smd_write':
            packet = bytes(u.mem_read(b, c))
            assert c == 40 and self.rd(b + 8) == 148
            assert packet[16:] == struct.pack('<4sII4sII', b'smpb', 1, 12, b'swen', 4, 0)
            ret = c
        elif name == 'e470s_diag_step':
            key = bytes(u.mem_read(a, 48)).split(b'\0')[0].decode()
            if key.startswith('P9_'):
                self.observed.append((key[3:], b))
        elif name == self.scan:
            self.scan_count += 1
            if not self.scan_enabled:
                u.reg_write(UC_ARM_REG_R0, 0)
                u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))
                return
            # Replace only the SMD channel scan with one DATA notification.
            u.reg_write(UC_ARM_REG_R0, self.s['msm_rpm_data'])
            u.reg_write(UC_ARM_REG_R0 + 1, 1)
            u.reg_write(UC_ARM_REG_PC, self.s['msm_rpm_notify'])
            return
        elif name == 'smd_is_pkt_avail':
            ret = int(bool(self.rx))
        elif name in ('smd_cur_packet_size', 'smd_read_avail'):
            ret = len(self.rx[0])
        elif name == 'smd_read':
            assert c == len(self.rx[0])
            u.mem_write(b, self.rx.pop(0))
            ret = c
        elif name == 'complete':
            assert a == NODE + 20 and self.allocated and not self.credit
            self.credit += 1
        elif name == 'wait_for_completion':
            assert a == NODE + 20 and self.allocated and len(self.held) == 1
            if not self.credit:
                u.emu_stop()
                return
            self.credit -= 1
        else:
            assert name == 'handle_smd_irq_closing_list'
        u.reg_write(UC_ARM_REG_R0, ret)
        u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))

    def run_call(self, start):
        self.u.emu_start(start, END, count=20000)

    def call(self, cpu, name, *args, irq=0, park=False):
        assert cpu not in self.active
        u = self.u
        self.core = cpu
        if name:
            stack = STACK + (8192 if irq else 0)
            self.wr(stack + 4, irq or 1)
            self.wr(stack + 12, REQ + 1024 + 512 * cpu)
            self.wr(stack + 20, cpu)
            u.reg_write(UC_ARM_REG_CP_REG, (15, 0, 0, 13, 0, 0, 4, offset(cpu)))
            u.reg_write(UC_ARM_REG_CPSR, 0xd3)
            u.reg_write(UC_ARM_REG_SP, stack + 8128)
            u.reg_write(UC_ARM_REG_LR, END)
            for reg, x in zip(REGS, args):
                u.reg_write(reg, x)
        else:
            u.context_restore(self.parked)
        try:
            self.run_call(self.s[name] if name else u.reg_read(UC_ARM_REG_PC))
        except uc.UcError:
            print(name, 'PC/LR', *(hex(u.reg_read(r)) for r in (UC_ARM_REG_PC, UC_ARM_REG_LR)))
            raise
        pc = u.reg_read(UC_ARM_REG_PC)
        assert pc == (self.s['wait_for_completion'] if park else END), (name, hex(pc))
        if park:
            self.parked = u.context_save()
        return u.reg_read(UC_ARM_REG_R0)

    def setup_request(self):
        self.u.mem_write(REQ, struct.pack('<12I', 0, 0, 0, 0, 0x62706d73, 1, 12,
                                          REQ + 128, 1, 1, REQ + 256, 256))
        self.u.mem_write(REQ + 128, struct.pack('<4I', 0x6e657773, 4, REQ + 160, 1))

    def send(self):
        self.setup_request()
        self.call(0, 'e470s_rpm_watch', REQ)
        assert self.call(0, 'msm_rpm_send_request', REQ) == 148
        assert self.rd(self.head) == NODE and not self.held
        assert self.observed == [('QUEUE', 148)]

    def irq(self, ident):
        cpu = self.target.bit_length() - 1
        assert cpu not in self.active
        self.scan_enabled = ident is not None
        if self.scan_enabled:
            self.rx.append(struct.pack('<5I', 0, 12, 0, 4, ident))
        scans = self.scan_count
        assert self.call(cpu, 'smd_rpm_irq_handler', 211, 0, irq=65536) == 1
        assert self.scan_count == scans + 1
        vec = self.s['tasklet_vec']
        if not self.scan_enabled:
            assert all(not self.rd(vec + offset(i)) for i in range(4))
            return
        for i in range(4):
            assert self.rd(vec + offset(i)) == (self.s['data_tasklet'] if i == cpu else 0)
        self.call(cpu, 'tasklet_action', 0, irq=256)
        assert not self.rx and self.rd(vec + offset(cpu)) == 0


def release(c, early):
    assert c.credit == 1
    assert (c.call(0, 'msm_rpm_wait_for_ack', 148) if early else c.call(0, None)) == 0
    assert c.rd(c.head) == c.head and not c.credit and not c.allocated and not c.held
    look = ['LOOKUP', 'LOCK_IN', 'LOCKED']
    rx = ['DATA', 'TASK', 'RX', 'MATCH']
    order = ['QUEUE'] + (rx + look if early else look + rx) + ['WOKE']
    assert c.observed == [(k, 148) for k in order], c.observed


def routes(img, syms):
    for affinity, target in [(0, 1), (4, 4)]:
        for early in (True, False):
            c = Route(img, syms, 15, affinity)
            assert c.target == target
            c.send()
            if not early:
                c.call(0, 'msm_rpm_wait_for_ack', 148, park=True)
                assert c.observed[-1] == ('LOCKED', 148) and not c.credit
            c.enter(2, 3)
            assert not c.checks
            if target == 4:
                # Synthetic delivery deferred until CPU2 is runnable.
                c.leave(2, False)
            if not early:
                # The same P9 prefix also appears after an IRQ without DATA.
                prefix = list(c.observed)
                c.irq(None)
                assert c.observed == prefix and not c.credit
                c.irq(149)
                assert c.credit == 0 and c.rd(c.head) == NODE
                c.call(0, None, park=True)
            c.irq(148)
            release(c, early)
            if target == 1:
                assert 2 in c.active
                c.leave(2, True)
            print('PASS target CPU', target.bit_length() - 1, 'early', early, c.observed)


def gate(img, syms):
    for online in (1, 5, 15):
        for pending in (True, False):
            c = Route(img, syms, online)
            if pending:
                c.send()
                c.call(0, 'msm_rpm_wait_for_ack', 148, park=True)
            for cpu in (0, 1, 3, 2):
                if online & (1 << cpu):
                    c.enter(cpu, 3)
            assert c.checks == int(online == 1)
            expected = int(online == 1 and not pending)
            assert sum(e[1] == 'msm_rpm_enter_sleep' for e in c.events) == expected
            assert c.rd(CL + 660) == (0 if online != 1 else 1 if pending else 2)
            assert c.mode[0] == 3  # selected per-core PC even with a pending ACK
            c.drain()
            assert sum(e[1] == 'msm_rpm_exit_sleep' for e in c.events) == expected
            if pending:
                c.irq(148)
                release(c, False)
            print('PASS online', online, 'pending', pending, 'RPM sleep', expected)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('boot', type=Path)
    parser.add_argument('--version', choices=('54', '55'), default='54')
    args = parser.parse_args()
    if not __debug__:
        parser.error('assertions required')
    kernel, symbols = pinned(args.boot, args.version)
    routes(kernel, symbols)
    gate(kernel, symbols)
