#!/usr/bin/env python3
"""INT51 CPU2: can state 4 coexist with an empty idle-return slot?

Run the linked idle caller and PM notifier chain. Model an observer reading
rq->cstate and opening the RX window. No physical IPI, power or IRQ claim.
"""
import argparse
import json
from pathlib import Path

import unicorn as uc
from unicorn.arm_const import (
    UC_ARM_REG_CP_REG, UC_ARM_REG_CPSR, UC_ARM_REG_LR, UC_ARM_REG_PC,
    UC_ARM_REG_R0, UC_ARM_REG_SP,
)
from check_idle_abort import D, DEV, DRV, END, REGS, offset
from check_sgi_window import IdleWindow, arm, verify
from check_vboard import digest, read_boot


class Window(IdleWindow):
    def sample(self):
        assert self.rd(self.cstate) == 4 and self.rd(self.s['e470s_rx_cpu']) == 0
        assert self.u.reg_read(UC_ARM_REG_CPSR) & 128
        # The other core is modeled only at the observer boundary. Supply
        # the effect of T2 on the filter, never a return token or rq state.
        self.wr(self.s['e470s_rx_cpu'], 3)
        self.path.append('sample')

    def hook(self, vm, addr, size, name):
        a, b, c = (vm.reg_read(r) for r in REGS)
        if name == 'sched_set_cpu_cstate':
            assert a == 2 and b in (0, 4)
            self.path.append(b)
            return  # run the actual rq setter instead of the cluster stub
        if name == 'listener':
            assert a == BLOCK and b in (0, 2) and c == 0
            if b == 0:
                self.path.append('prepare')
                if not self.late:
                    self.sample()
            # First notifier: notifier_from_errno(-EPERM) or NOTIFY_OK.
            vm.reg_write(UC_ARM_REG_R0, 0x8002 if self.veto else 1)
            vm.reg_write(UC_ARM_REG_PC, vm.reg_read(UC_ARM_REG_LR))
            return
        if name == 'msm_cpu_pm_enter_sleep':
            self.path.append('backend')
        if name == 'lpm_stats_cpu_exit':
            self.path.append('returned')
            if self.late:
                self.sample()
        super().hook(vm, addr, size, name)

    def probe(self, outcome, late):
        u, s = self.u, self.s
        self.path, self.late, self.veto = [], late, outcome is None
        assert not (late and self.veto)
        assert self.rd(s['sched_set_cpu_cstate'] + 24) == 0xe58c1528
        self.cstate = s['runqueues'] + offset(2) + 0x528
        arm(u, s, self.wr, False)
        self.wr(s['cpu_pm_notifier_chain'], BLOCK)
        self.wr(BLOCK, CALLBACK)
        u.hook_add(uc.UC_HOOK_CODE, self.hook, 'listener', begin=CALLBACK, end=CALLBACK)
        if self.veto:
            # The regular enter() fixture requires reaching the backend.
            self.core, self.mode[2] = 2, 3
            stack = D + 0x8000
            self.wr(stack + 4, 1)
            self.wr(stack + 20, 2)
            u.reg_write(UC_ARM_REG_CPSR, 0xd3)
            u.reg_write(UC_ARM_REG_CP_REG, (15, 0, 0, 13, 0, 0, 4, offset(2)))
            u.reg_write(UC_ARM_REG_SP, stack + 8128)
            u.reg_write(UC_ARM_REG_LR, END)
            for reg, value in zip(REGS, (DEV + 512, DRV, 0)):
                u.reg_write(reg, value)
            u.emu_start(s['lpm_cpuidle_enter'], END, count=25000)
            assert u.reg_read(UC_ARM_REG_PC) == END
            assert u.reg_read(UC_ARM_REG_R0) == 0xffffffff  # original -EPERM
            assert not u.reg_read(UC_ARM_REG_CPSR) & 128
            del self.mode[2]
            self.check_votes()
            want = ['sample']
        else:
            self.enter(2, 3)
            self.leave(2, outcome)
            want = ['backend', 'returned']
            want.insert(2 if late else 0, 'sample')
        assert self.path == [4, 'prepare', *want, 0], self.path
        assert self.rd(self.cstate) == 0 and self.rd(s['e470s_rx_cpu']) == 3
        token = None if late or self.veto else ('Y2' if outcome else 'N2')
        verify(u, 11, token)
        print('PASS', outcome, self.path, 'idle-return', token)


BLOCK, CALLBACK = D + 0x1e000, D + 0x1e100


def run(boot):
    root = Path(__file__).parent
    common = (root / 'vboard_int50.json').read_bytes()
    manifest = json.loads((root / 'vboard_int51.json').read_bytes())
    assert digest(common) == manifest['common_manifest']
    pins = json.loads(common)
    pins['builds']['51'] = manifest
    image, symbols, _, _ = read_boot(boot, '51', pins)
    for outcome in (None, True, False):
        for late in ([False] if outcome is None else [False, True]):
            Window(image, symbols, 'current', 15).probe(outcome, late)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('boot', type=Path)
    args = parser.parse_args()
    if not __debug__:
        parser.error('assertions required')
    run(args.boot.read_bytes())
