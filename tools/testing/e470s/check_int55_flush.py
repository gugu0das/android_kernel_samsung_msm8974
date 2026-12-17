"""Follow the pinned INT55 ELF loader across flush_old_exec and its caller.

This is an isolated ARM model. It does not load segments or execute /init.
"""
import argparse
import hashlib
from pathlib import Path
import struct

from unicorn.arm_const import UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R4

from check_driver_image import parts
from check_idle_abort import D, END, REGS, SENDER, TASK
from check_int55_copy import sample
from check_int55_phnum import INIT_SHA, LOC, TABLE, ProgramHeaders
from check_int55_reader import READER_SHA, RECOVERY, invoke
from check_pce_ramdisk import records
from check_rpm_route import pinned
from check_sgi_window import RING

# Private test objects, separate from the base fixture and diagnostic ring.
SIGNAL, OLD, NEW, ACTIVE = (D + off for off in (0x20000, 0x21000, 0x22000, 0x23000))


class FlushTrial(ProgramHeaders):
    def __init__(self, init, mode):
        super().__init__(init, 192)
        assert mode in ('private', 'shared', 'no-memory')
        self.mode = mode
        self.flush_calls = []
        self.locks = []
        self.lock_calls = []

    def word(self, addr):
        return struct.unpack('<I', self.vm.mem_read(addr, 4))[0]

    def model_call(self, vm, pc, size, fn):
        lr = vm.reg_read(UC_ARM_REG_LR)
        if not self.s['flush_old_exec'] < lr < 0xc0207cd8:
            return  # Do not model any of the recorder's own calls.
        a, b = (vm.reg_read(r) for r in REGS[:2])
        result = 0
        if fn in ('_raw_write_lock_irq', '_raw_spin_lock'):
            self.locks.append((fn, a))
            self.lock_calls.append(lr)
        elif fn in ('_raw_write_unlock_irq', '_raw_spin_unlock'):
            self.lock_calls.append(lr)
            assert self.locks.pop() == (fn.replace('unlock', 'lock'), a)
        elif fn == 'debug_smp_processor_id':
            result = self.word(SENDER + 20)
        else:
            self.flush_calls.append(fn)
            if fn == 'exit_itimers':
                assert a == SIGNAL
            elif fn == 'kmem_cache_alloc':
                assert lr == 0xc0207870
                result = 0 if self.mode == 'no-memory' else NEW
            elif fn == 'set_mm_exe_file':
                assert (a, b) == (self.mm, self.file)
            elif fn == 'mm_release':
                assert (a, b) == (TASK, 0)
            elif fn in ('check_and_switch_context', 'arch_pick_mmap_layout'):
                assert a == self.mm
                assert self.word(TASK + 532) == self.word(TASK + 536) == self.mm
        vm.reg_write(REGS[0], result)
        vm.reg_write(UC_ARM_REG_PC, lr)

    def setup_pid1(self):
        # One thread, no previous user mm and one borrowed active_mm.
        # The shared case models CLONE_SIGHAND without CLONE_THREAD.
        vm = self.vm
        vm.mem_map(SIGNAL, 0x4000)
        self.mm = self.word(self.bprm + 136)
        assert self.mm and self.word(TASK + 532) == 0
        refs = 1 if self.mode == 'private' else 2
        for address, value in ((TASK + 536, ACTIVE), (ACTIVE + 40, 2),
                               (TASK + 668, TASK + 668), (TASK + 672, TASK + 668),
                               (TASK + 988, SIGNAL), (TASK + 992, OLD), (OLD, refs)):
            vm.mem_write(address, struct.pack('<I', value))
        for name in ('exit_itimers', 'flush_itimer_signals', 'kmem_cache_alloc',
                     '_raw_write_lock_irq', '_raw_write_unlock_irq',
                     '_raw_spin_lock', '_raw_spin_unlock', 'debug_smp_processor_id',
                     'set_mm_exe_file', 'mm_release', 'check_and_switch_context',
                     'arch_pick_mmap_layout', 'flush_thread'):
            self.hook(self.s[name], self.model_call, name)

    def finish(self, run):
        events = super().finish(run)
        vm, s = self.vm, self.s
        assert vm.reg_read(UC_ARM_REG_PC) == 0xc02434c0
        self.setup_pid1()
        assert all(struct.unpack_from('<I', self.table, i * 32)[0] != 3
                   for i in range(self.count))  # no PT_INTERP
        run(0xc02434c0, 0xc0243660)
        assert vm.mem_read(vm.reg_read(REGS[0]), 12) == b'E5_FLUSH_IN\0'
        assert vm.reg_read(REGS[1]) == 0
        start = self.word(RING + 4)
        run(0xc0243660, 0xc0243664)
        entry = self.word(RING + 4)
        assert entry > start
        prefix = vm.mem_read(RING + 8, entry)
        events.append('E5_FLUSH_IN rc=0')
        run(0xc0243664, s['flush_old_exec'])
        assert vm.reg_read(UC_ARM_REG_LR) == 0xc02436a0
        assert vm.reg_read(REGS[0]) == self.bprm and self.word(RING + 4) == entry
        assert vm.mem_read(RING + 8, entry) == prefix
        run(s['flush_old_exec'], 0xc02436a0)
        rc = -12 if self.mode == 'no-memory' else 0
        assert vm.reg_read(REGS[0]) == rc & 0xffffffff
        # Synthetic locks must pair at the exact shared-table and task
        # lock sites. No real contention or memory ordering is modelled.
        sequence = []
        if self.mode == 'shared':
            sequence.extend([0xc02078a0, 0xc02078a8, 0xc02078b8, 0xc02078c0])
        if rc == 0:
            sequence.extend([0xc0207b8c, 0xc0207bf8])
        assert self.lock_calls == sequence and not self.locks, [hex(x) for x in self.lock_calls]
        assert self.word(RING + 4) == entry
        assert vm.mem_read(RING + 8, entry) == prefix
        run(0xc02436a0, 0xc02436b8)
        assert vm.mem_read(vm.reg_read(REGS[0]), 13) == b'E5_FLUSH_RET\0'
        assert vm.reg_read(REGS[1]) == rc & 0xffffffff
        run(0xc02436b8, 0xc02436bc)
        assert self.word(RING + 4) > entry and vm.reg_read(UC_ARM_REG_R4) == rc & 0xffffffff
        events.append(f'E5_FLUSH_RET rc={rc}')
        expected = ['exit_itimers', 'flush_itimer_signals']
        if self.mode != 'private':
            expected.append('kmem_cache_alloc')
        if rc == 0:
            run(0xc02436bc, 0xc02436c4)  # first instruction on the success path
            assert self.flush_calls == expected + ['set_mm_exe_file', 'mm_release',
                                             'check_and_switch_context',
                                             'arch_pick_mmap_layout', 'flush_thread']
            assert self.word(TASK + 992) == (NEW if self.mode == 'shared' else OLD)
            assert self.word(OLD) == self.word(self.word(TASK + 992)) == 1
            assert self.word(TASK + 532) == self.word(TASK + 536) == self.mm
            assert self.word(self.bprm + 136) == 0 and self.word(ACTIVE + 40) == 1
            assert self.releases == ['acct_arg_size'] and not self.freed
            return events

        run(0xc02436bc, 0xc024454c)  # out_free_dentry
        assert self.flush_calls == expected
        assert self.word(TASK + 992) == OLD and self.word(OLD) == 2
        assert self.word(TASK + 532) == 0 and self.word(TASK + 536) == ACTIVE
        assert self.word(self.bprm + 136) == self.mm and self.word(ACTIVE + 40) == 2
        run(0xc024454c, END)
        assert self.freed == [0, TABLE, LOC] and vm.reg_read(REGS[0]) == rc & 0xffffffff
        events.append(f'E5_ELF_RET rc={rc}')
        # As in the header test, model propagation through format dispatch.
        run(0xc0208508, 0xc0208568)
        events.append(f'E5_HANDLER_RET rc={rc}')
        return events + self.failure_return(run, rc)


def compare(boot, reader):
    assert hashlib.sha256(reader.read_bytes()).hexdigest() == READER_SHA
    image, symbols = pinned(boot, '55')
    init = records(parts(boot.read_bytes())[1])['init'][1]
    assert hashlib.sha256(init).hexdigest() == INIT_SHA

    def record(mode, base=0):
        return sample(image, symbols, 128, base=base, trial=FlushTrial(init, mode))

    def before(data, event):
        return data[:data.rindex(b'\nE470D1 ', 0, data.index(b' ' + event + b' rc='))]

    def verify(label, data, last, *, in_seen=True, rc=None, later=b''):
        full_error = last == 'INIT_EXEC'
        errors = ['E5_FLUSH_RET=-12'] if rc == -12 else []
        if full_error:
            errors += ['E5_ELF_RET=-12', 'E5_HANDLER_RET=-12', 'INIT_EXEC=-12']
        out = invoke(reader, data + later + RECOVERY, selection='selected_only',
                     errors=errors, init_rc=-12 if full_error else None)
        sync = out['sync']
        assert out['last_pid1_path'] == last and sync['E5_PHNUM'] == 6
        assert sync.get('E5_FLUSH_IN') == (0 if in_seen else None)
        assert sync.get('E5_FLUSH_RET') == rc
        assert sync.get('E5_ELF_RET') == sync.get('E5_HANDLER_RET') == (
            -12 if full_error else None)
        assert not out['elf_maps'] and not any(name in sync for name in (
            'E5_STACK_RET', 'E5_LOADS_OUT', 'E5_TABLES_RET', 'E5_REGS', 'E5_INIT_OUT'))
        assert out['later_launches_ignored'] == int(bool(later))
        print('PASS flush', label, last, rc, errors, 'later', bool(later))

    shared, private, failed = (record(mode) for mode in ('shared', 'private', 'no-memory'))
    assert shared == private
    verify('shared', shared, 'E5_FLUSH_RET', rc=0)
    verify('private', private, 'E5_FLUSH_RET', rc=0)
    verify('allocation', failed, 'INIT_EXEC', rc=-12)

    # CLI-only truncation and line omissions. IN predates the call and
    # the same prefix also survives a return followed by tail loss.
    common = before(shared, b'E5_FLUSH_RET')
    assert common == before(failed, b'E5_FLUSH_RET')
    phnum = before(common, b'E5_FLUSH_IN')
    returned = before(failed, b'E5_ELF_RET')
    verify('before-marker', phnum, 'E5_PHNUM', in_seen=False)
    verify('shared-prefix', common, 'E5_FLUSH_IN')
    verify('failure-before-cleanup-report', returned, 'E5_FLUSH_RET', rc=-12)
    verify('missing-in', phnum + shared[len(common):], 'E5_FLUSH_RET', in_seen=False, rc=0)
    verify('missing-return', common + failed[len(returned):], 'INIT_EXEC')

    verify('later-success', common, 'E5_FLUSH_IN', later=record('shared', len(common)))
    verify('later-failure', shared, 'E5_FLUSH_RET', rc=0, later=record('no-memory', len(shared)))
    verify('failure-first', failed, 'INIT_EXEC', rc=-12, later=record('shared', len(failed)))
    bad = phnum + shared[len(common):] + common[len(phnum):]
    invoke(reader, bad + RECOVERY, reject='PID1 synchronous order')
    print('PASS flush UNKNOWN return before entry marker')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('boot', type=Path)
    parser.add_argument('reader', type=Path)
    if not __debug__:
        parser.error('assertions required')
    args = parser.parse_args()
    compare(args.boot, args.reader)
