#!/usr/bin/env python3
"""C5/C6/C7/C8 ARM checkpoint replay, starting with a successful file open.

Run the linked exec, sched_exec, stop_one_cpu, queue and stopper callback
paths. CPU choice, __migrate_task, locks, completion, cache maintenance, allocators
and VMA insertion are controlled in-memory substitutes. No host scheduling,
real requests, clock access or hardware activity.
"""
import argparse
import re
from pathlib import Path
from subprocess import check_output

from unicorn.arm_const import UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_SP
from check_pid1 import Probe, TASK, TI, SP, BPRM, FILE, MM, BASE, END, RING
from check_framebuffer import release_dtbs
from check_driver_image import parts
from read_int20c1 import decode

WORK_TI = TI-0x4000
WORK_TASK = BASE+0x86000
VMA = BASE+0x69000
PGD = BASE+0x90000
ALLOC_FAIL = ('no_mm', 'no_pgd')
MOVES = ('move', 'stayed', 'offline', 'queued', 'worker', 'other', 'second')
CASES = ('same', 'inactive')+MOVES+ALLOC_FAIL+('no_vma', 'no_insert', 'gap', 'end_gap', 'busy')


class Window(Probe):
    def stubs(self):
        # Only exercise this narrow window. Do not intercept do_execve itself.
        for key in ('_raw_spin_lock_irqsave', '_raw_spin_unlock_irqrestore',
                    '_raw_spin_lock_irq', '_raw_spin_unlock_irq', '_raw_spin_trylock',
                    'debug_smp_processor_id', 'select_task_rq_fair', '__migrate_task',
                    'wake_up_process', 'wait_for_completion', 'complete', 'mm_alloc',
                    '__get_free_pages', 'cpu_v7_dcache_clean_area',
                    'kmem_cache_alloc', 'kmem_cache_free', 'down_write', 'up_write',
                    'insert_vm_struct', '__mmdrop'):
            self.hook(key, lambda *a, k=key: self.mock(k, a))
        self.hook('__stack_chk_fail', self.fault)
        self.hook('warn_slowpath_fmt', self.fault)

    def fault(self, *unused):
        raise AssertionError(('unexpected warning', self.mode, self.trace))

    def locate(self, build, c5):
        self.c5 = c5
        # GCC 4.8 jactivelteskt_defconfig. Guard against using stale register layouts.
        pc = self.sym['do_execve']
        asm = check_output(['arm-eabi-objdump', '-d', '--start-address='+hex(pc),
                            '--stop-address='+hex(pc+0x520), str(build/'vmlinux')], text=True)
        calls = [(int(addr, 16), name) for addr, name in
                 re.findall(r'(?m)^([0-9a-f]+):\s+\w+\s+bl\s+\w+ <([^>]+)>', asm)]
        self.begin = next(a+4 for a, k in calls if k == 'open_exec')
        insert = next(a for a, k in calls if k == 'insert_vm_struct')
        end_name = 'e470s_diag_step' if c5 else 'e470s_exec_mm_done'
        self.end = next(a+4 for a, k in calls if a > insert and k == end_name)
        assert self.word(self.begin) == (0xe3560000 if c5 else 0xe3550000)
        assert self.word(self.begin+4) == (0xe1a0b000 if c5 else 0xe1a09000)
        assert self.begin < next(a for a, k in calls if k == 'sched_exec') < insert < self.end
        print('ARM', hex(self.begin), hex(self.end))

    def mock(self, k, a):
        if k == '_raw_spin_trylock':
            assert not self.locks and not self.mm_locked
            marks = self.marks()
            last = marks[-1][0] if marks else None
            if self.mode == 'busy' and last == 'E5_OPEN_RET':
                return 0
            if self.drop and (self.mode == 'gap' or
                              (self.mode == 'end_gap' and (self.c5 or last == 'S6_STACK_RET'))):
                self.drop = False
                return 0
            return 1
        if k.startswith('_raw_spin_lock'):
            self.locks.add(a[0])
            return 0
        if k.startswith('_raw_spin_unlock'):
            self.locks.discard(a[0])
            return 0
        self.trace.append(k)
        if k == 'select_task_rq_fair':
            assert a[:3] == (TASK, 4, 0) and self.locks
            return int(self.mode in MOVES or self.mode == 'inactive')
        if k == 'debug_smp_processor_id':
            return 0
        if k == 'wake_up_process':
            assert a[0] == WORK_TASK
            return 1
        if k == 'wait_for_completion':
            assert not self.locks
            if not self.signalled:
                self.wait = a[0]
                self.u.emu_stop()
                return None
            assert a[0] == self.signalled
            return 0
        if k == '__migrate_task':
            assert not self.locks and a[:3] == (TASK, 0, 1)
            if self.mode != 'stayed':
                self.put(TI+20, 1)
            return int(self.mode != 'stayed')
        if k == 'complete':
            assert not self.signalled
            self.signalled = a[0]
            assert self.word(a[0]-12) == 0
            # C8 uses one padding byte after the executed flag.
            traced = self.version >= 8 and self.mode not in ('other', 'second')
            assert self.word(a[0]-8) == int(self.mode != 'offline')+(int(traced) << 8)
            return 0
        if k == 'mm_alloc':
            assert not self.locks
            return None  # run the linked mm_alloc, mm_init and pgd_alloc
        if k == 'kmem_cache_alloc':
            if a[0] == BASE+0x2000:
                return 0 if self.mode == 'no_mm' else MM
            assert a[0] == BASE+0x3000
            return 0 if self.mode == 'no_vma' else VMA
        if k == '__get_free_pages':
            assert a[1] == 2
            return 0 if self.mode == 'no_pgd' else PGD
        if k == 'cpu_v7_dcache_clean_area':
            assert a[:2] == (PGD, 16384)
            assert bytes(self.u.mem_read(PGD, 12224)) == bytes(12224)
            assert bytes(self.u.mem_read(PGD+12224, 4160)) == bytes([0x52])*4160
            self.drop = True
        if k == 'kmem_cache_free':
            assert a[1] == (MM if self.mode == 'no_pgd' else VMA)
        if k in ('down_write', 'up_write'):
            assert a[0] == MM+64 and self.mm_locked == (k == 'up_write')
            self.mm_locked = not self.mm_locked
        if k == 'insert_vm_struct':
            assert self.mm_locked and a[:2] == (MM, VMA)
            assert (self.word(VMA), self.word(VMA+4)) == (0xbefff000, 0xbf000000)
            return -12 if self.mode == 'no_insert' else 0
        return 0

    def prepare(self, mode):
        self.reset_pid(mode, 2 if mode == 'other' else 1)
        self.drop = self.mm_locked = False
        self.locks = set()
        self.wait = self.signalled = 0
        for a in (MM, VMA, WORK_TASK, BPRM):
            self.u.mem_write(a, bytes(4096))
        self.u.mem_write(WORK_TI, bytes(8192))
        self.put(WORK_TI+12, WORK_TASK)
        self.put(WORK_TASK+4, WORK_TI)
        self.put(WORK_TASK+576, 20)
        self.put(TI+8, 0xffffffff)
        self.put(TASK+532, 0)
        self.put(TASK+48, self.sym['fair_sched_class'])
        self.put(self.sym['mm_cachep'], BASE+0x2000)
        self.put(self.sym['vm_area_cachep'], BASE+0x3000)
        # C5/C6 non-LPAE high vectors, dummy linear page directories.
        self.put(self.sym['cr_alignment'], 1 << 13)
        self.put(self.sym['init_mm']+32, BASE+0x94000)
        self.u.mem_write(PGD, bytes([0xff])*16384)
        self.u.mem_write(BASE+0x94000, bytes([0x52])*16384)
        self.put(self.word(self.sym['cpu_active_mask']), 1 if mode == 'inactive' else 3)
        self.put(self.sym['__per_cpu_offset'], 0)
        self.put(self.sym['cpu_stopper_task'], WORK_TASK)
        queue = self.sym['cpu_stopper']+20
        self.put(queue-4, int(mode != 'offline'), queue, queue)
        self.put(self.sym['seen'], 1 | (1 << 7) | ((mode == 'second') << 8), 0)
        if not self.c5:
            self.put(self.sym['exec_lost'], 0)
        active = int(mode not in ('other', 'second'))
        assert self.call('e470s_pid1_loading') == active
        self.u.reg_write(UC_ARM_REG_SP, SP)
        regs = {0: FILE, 4: BPRM}
        regs.update({5: TI, 6: active, 8: BASE} if self.c5 else {5: active, 6: BASE, 7: TI})
        for reg, value in regs.items():
            self.u.reg_write(UC_ARM_REG_R0+reg, value)

    def worker(self):
        # Save the blocked PID 1 CPU state, then dispatch the queued ARM work
        # on an independent emulated stopper stack. Never fabricate a wake.
        assert self.u.reg_read(UC_ARM_REG_PC) == self.sym['wait_for_completion']
        context = self.u.context_save()
        self.u.reg_write(UC_ARM_REG_SP, WORK_TI+0x1d00)
        self.u.reg_write(UC_ARM_REG_R0, 0)
        self.u.reg_write(UC_ARM_REG_LR, END)
        self.u.emu_start(self.sym['cpu_stopper_thread'], END, count=300000)
        assert self.u.reg_read(UC_ARM_REG_PC) == END
        assert self.wait == self.signalled and not self.locks
        q = self.sym['cpu_stopper']+20
        assert self.word(q) == self.word(q+4) == q
        self.u.context_restore(context)
        if self.mode != 'worker':
            self.u.emu_start(self.sym['wait_for_completion'], self.end, count=300000)

    def run_window(self, mode):
        self.prepare(mode)
        self.u.emu_start(self.begin, self.end, count=300000)
        if self.wait and mode != 'queued':
            self.worker()
        if mode not in ('queued', 'worker'):
            assert self.u.reg_read(UC_ARM_REG_PC) == self.end
        assert not self.mm_locked and not self.locks
        assert ('__migrate_task' in self.trace) == (mode in MOVES and mode not in ('queued', 'offline'))
        assert ('__mmdrop' in self.trace) == (mode in ('no_vma', 'no_insert'))
        assert ('kmem_cache_free' in self.trace) == (mode in ('no_pgd', 'no_insert'))
        assert ('mm_alloc' in self.trace) == (mode not in ('queued', 'worker'))
        rc = -12 if mode in ALLOC_FAIL+('no_vma', 'no_insert') else 0
        expected = [('E5_OPEN_RET', 0)]
        if not self.c5:
            expected.append(('S6_SCHED_IN', 0))
            if mode in MOVES:
                expected.append(('S6_STOP_IN', 1))
                if self.version >= 8:
                    expected.append(('S8_WAIT_IN', 0))
                if mode not in ('queued', 'offline'):
                    expected.append(('S6_WORK_OUT', int(mode != 'stayed')))
                    if self.version >= 8:
                        # The original fixture stubs complete. The separate
                        # stop/resume suite exercises the linked wakeup path.
                        expected.extend([('S8_CB_RET', 0), ('S8_SIG_IN', 0),
                                         ('S8_COMPLETE', 0), ('S8_SIG_OUT', 0)])
                if mode not in ('queued', 'worker'):
                    if self.version >= 8:
                        expected.append(('S8_WAIT_OUT', int(mode == 'move')))
                    expected.append(('S6_STOP_RET', -2 if mode == 'offline' else 0))
            else:
                expected.append(('S6_INACTIVE', 1) if mode == 'inactive' else ('S6_SAME', 0))
            if mode not in ('queued', 'worker'):
                expected.extend([('S6_SCHED_OUT', int(mode == 'move')), ('S6_MM_IN', 0)])
                if mode != 'gap':
                    expected.append(('S6_ALLOC_RET', -12 if mode in ALLOC_FAIL else 0))
                if mode not in ALLOC_FAIL:
                    expected.extend([('S6_STACK_IN', 0), ('S6_STACK_RET', rc)])
        if mode not in ('queued', 'worker', 'busy', 'other', 'second'):
            if mode != 'end_gap' and not (self.c5 and mode == 'gap'):
                expected.append(('E5_MM_RET', rc))
            if not self.c5 and mode in ('gap', 'end_gap'):
                expected.append(('S6_LOG_LOST', 1))
        if mode == 'busy':
            expected = expected[:1]
        if mode in ('other', 'second'):
            expected = []
        assert self.marks() == expected, (mode, self.marks(), expected)
        if not self.c5 and expected:
            self.reader(expected)
        return expected

    def reader(self, expected):
        payload = bytes(self.u.mem_read(RING+8, self.word(RING+4)))
        tag = b'E470D1 3.10.84-e470s-dsi-boot6 id=00000005 I20C6_BUILD rc=0\n'
        tag = tag.replace(b'C6_BUILD', b'C%d_BUILD' % self.version)
        opts = {f'c{self.version}': True}
        data = tag+payload+b'\nsbl1_ddr_init\n'+tag+payload
        lines = list(decode(data, first=True, **opts))
        assert len(lines) == len(expected)+2 and lines[-1].startswith('Last recorded')
        for line, (key, value) in zip(lines[1:-1], expected):
            field = 'rc'
            if key in ('S6_SCHED_IN', 'S6_WORK_OUT', 'S6_SCHED_OUT', 'S8_WAIT_IN', 'S8_WAIT_OUT'):
                field = 'observed_cpu'
            if key in ('S6_SAME', 'S6_INACTIVE', 'S6_STOP_IN'):
                field = 'selected_cpu'
            if key == 'S6_LOG_LOST':
                field = 'lost_samples'
            assert line.endswith(' %s %s=%d' % (key, field, value)), line
        neg = list(decode(data.replace(b'C%d_BUILD' % self.version, b'C5_BUILD', 1), first=True, **opts))
        assert len(neg) == 1 and neg[0].startswith('No I20C%d_BUILD' % self.version)


def main():
    if not __debug__:
        raise RuntimeError('assertions required')
    p = argparse.ArgumentParser()
    p.add_argument('build', type=Path)
    p.add_argument('image', type=Path)
    p.add_argument('--c5', action='store_true')
    args = p.parse_args()
    image = args.image.read_bytes()
    assert parts(image)[0] == (args.build/'arch/arm/boot/zImage').read_bytes()
    kernel = (args.build/'arch/arm/boot/Image').read_bytes()
    assert (b'I20C5_BUILD' in kernel) == args.c5
    a = Window(args.build)
    a.version, = [n for n in (5, 6, 7, 8) if b'I20C%d_BUILD' % n in kernel]
    a.locate(args.build, args.c5)
    for n, (chip, rev) in enumerate(sorted(release_dtbs(image))):
        for mode in CASES:
            try:
                result = a.run_window(mode)
            except Exception:
                print('at', mode, hex(a.u.reg_read(UC_ARM_REG_PC)), a.trace, a.marks())
                raise
            if not n:
                print(mode, result)
        print('PASS %08x r%02d shared code, %d cases' % (chip, rev, len(CASES)))


if __name__ == '__main__':
    main()
