"""INT55 /init program header I/O and E5_PHNUM through the pinned R2 CLI.

The unmodified ramdisk file stays in memory. Run the linked ELF entry
independently of format selection and stop before mapping any segment.
"""
import argparse
import hashlib
import struct
from pathlib import Path

from unicorn.arm_const import UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R3, UC_ARM_REG_SP

from check_driver_image import parts
from check_idle_abort import D, END, REGS
from check_int55_copy import CopyTrial, sample
from check_int55_reader import READER_SHA, RECOVERY, invoke
from check_pce_ramdisk import records
from check_rpm_route import pinned
from check_sgi_window import RING

INIT_SHA = 'dd9e4ae346ae188c7d88018a5de748aaade16c94121a9ba6cd9f8b805bc54f99'
LOC, TABLE = D + 0x19000, D + 0x1a000


class ProgramHeaders(CopyTrial):
    def __init__(self, init, result):
        super().__init__(None, 0)
        self.header = init[:128]
        self.offset, = struct.unpack_from('<I', init, 28)
        stride, self.count = struct.unpack_from('<HH', init, 42)
        assert (self.offset, stride, self.count) == (52, 32, 6)
        self.table = init[self.offset:self.offset + stride * self.count]
        assert len(self.table) == 192 and result <= len(self.table)
        self.result = result
        self.io = []
        self.freed = []

    def io_return(self, vm, pc, size, fn):
        if fn == 'kfree':
            self.freed.append(vm.reg_read(REGS[0]))
        else:
            assert fn == 'vfs_read' and vm.reg_read(UC_ARM_REG_LR) == 0xc0206d30
            file, dst, n = (vm.reg_read(r) for r in REGS)
            off, = struct.unpack('<Q', vm.mem_read(vm.reg_read(UC_ARM_REG_R3), 8))
            assert (file, dst, off, n) == (self.file, TABLE, self.offset, len(self.table))
            self.io.append((off, n, self.result))
            if self.result > 0:
                vm.mem_write(dst, self.table[:self.result])
            vm.reg_write(REGS[0], self.result & 0xffffffff)
        vm.reg_write(UC_ARM_REG_PC, vm.reg_read(UC_ARM_REG_LR))

    def finish(self, run):
        events = super().finish(run)
        vm, s = self.vm, self.s
        caller = vm.reg_read(UC_ARM_REG_LR)
        assert caller == 0xc0208508 and vm.mem_read(self.bprm, 128) == self.header
        self.file, = struct.unpack('<I', vm.mem_read(self.bprm + 152, 4))
        ops, = struct.unpack('<I', vm.mem_read(self.file + 20, 4))
        # Synthetic regular file with mmap support. No mapping may run.
        vm.mem_write(ops + 44, struct.pack('<I', s['generic_file_mmap']))

        def no_map(*args):
            raise AssertionError('passed the program header observation window')

        for name in ('generic_file_mmap', 'elf_map'):
            self.hook(s[name], no_map, name)
        for name in ('vfs_read', 'kfree'):
            self.hook(s[name], self.io_return, name)

        # Model ordinary successful allocations in the isolated fixture.
        # Execute the normal ARM header checks and actual kernel_read.
        saved = vm.context_save()
        sp = vm.reg_read(UC_ARM_REG_SP)
        vm.reg_write(UC_ARM_REG_LR, END)
        run(s['load_elf_binary'], s['kmem_cache_alloc_trace'])
        assert vm.reg_read(UC_ARM_REG_LR) == 0xc02433ac and vm.reg_read(REGS[2]) == 104
        vm.reg_write(REGS[0], LOC)
        run(0xc02433ac, s['__kmalloc'])
        assert vm.reg_read(UC_ARM_REG_LR) == 0xc024346c
        assert vm.reg_read(REGS[0]) == len(self.table)
        vm.reg_write(REGS[0], TABLE)
        run(0xc024346c, 0xc0243490)
        assert self.io == [(self.offset, len(self.table), self.result)]
        assert vm.reg_read(REGS[0]) == self.result & 0xffffffff
        assert vm.mem_read(TABLE, len(self.table)) == self.table[:max(self.result, 0)].ljust(
            len(self.table), b'\0')
        events.append('E5_ELF_IN rc=0')
        if self.result == len(self.table):
            run(0xc0243490, 0xc02434bc)
            assert vm.mem_read(vm.reg_read(REGS[0]), 9) == b'E5_PHNUM\0'
            assert vm.reg_read(REGS[1]) == self.count
            before = vm.mem_read(RING + 4, 4)
            run(0xc02434bc, 0xc02434c0)
            assert vm.mem_read(RING + 4, 4) != before and not self.freed
            return events + [f'E5_PHNUM rc={self.count}']

        run(0xc0243490, END)
        rc = vm.reg_read(REGS[0]) - (1 << 32)
        assert rc == (-5 if self.result >= 0 else self.result)
        assert vm.reg_read(UC_ARM_REG_SP) == sp and self.freed == [TABLE, LOC]
        events.append(f'E5_ELF_RET rc={rc}')
        # Model dispatch propagating the error, then run the original caller.
        vm.context_restore(saved)
        vm.reg_write(REGS[0], rc & 0xffffffff)
        run(caller, 0xc0208568)
        events.append(f'E5_HANDLER_RET rc={rc}')
        return events + self.failure_return(run, rc)


def compare(boot, reader):
    assert hashlib.sha256(reader.read_bytes()).hexdigest() == READER_SHA
    image, symbols = pinned(boot, '55')
    init = records(parts(boot.read_bytes())[1])['init'][1]
    assert hashlib.sha256(init).hexdigest() == INIT_SHA

    def record(result, base=0):
        return sample(image, symbols, 128, base=base, trial=ProgramHeaders(init, result))

    def verify(label, data, last, error=None, later=b'', has_entry=True):
        errors = []
        init_rc = None
        if error is not None:
            errors.append(f'E5_ELF_RET={error}')
            if last == 'INIT_EXEC':
                errors += [f'E5_HANDLER_RET={error}', f'INIT_EXEC={error}']
                init_rc = error
        out = invoke(reader, data + later + RECOVERY, errors=errors,
                     selection='selected_only', init_rc=init_rc)
        sync = out['sync']
        assert out['later_launches_ignored'] == int(bool(later))
        assert out['last_pid1_path'] == last
        assert sync['E5_READ_RET'] == 128 and sync['E5_HANDLER_IN'] == 0
        assert sync.get('E5_ELF_IN') == (0 if has_entry else None)
        assert sync.get('E5_PHNUM') == (6 if last == 'E5_PHNUM' else None)
        assert sync.get('E5_ELF_RET') == error and sync.get('E5_HANDLER_RET') == init_rc
        assert not out['elf_maps'] and not any(tag in sync for tag in (
            'E5_FLUSH_IN', 'E5_STACK_RET', 'E5_LOADS_OUT', 'E5_TABLES_RET',
            'E5_REGS', 'E5_INIT_OUT'))
        print('PASS phnum', label, last, sync.get('E5_PHNUM'), errors, 'retry', bool(later))

    full = record(192)
    verify('complete', full, 'E5_PHNUM')
    failed = {}
    for n in (191, 32, 0, -5, -4):
        failed[n] = record(n)
        verify(n, failed[n], 'INIT_EXEC', -5 if n >= 0 else n)
    # The reader cannot recover the original short count from -EIO.
    assert failed[191] == failed[32] == failed[0] == failed[-5] != failed[-4]

    def before(data, name):
        return data[:data.rindex(b'\nE470D1 ', 0, data.index(b' ' + name + b' rc='))]

    # CLI-only tail loss, missing entry, later launches and reversed order.
    common = before(full, b'E5_PHNUM')
    assert all(before(data, b'E5_ELF_RET') == common for data in failed.values())
    verify('shared-prefix', common, 'E5_ELF_IN')
    verify('error-tail', before(failed[191], b'E5_HANDLER_RET'), 'E5_ELF_RET', -5)
    prefix = before(full, b'E5_ELF_IN')
    marker = full[len(common):]
    verify('missing-entry', prefix + marker, 'E5_PHNUM', has_entry=False)
    verify('later-complete', common, 'E5_ELF_IN', later=record(192, len(common)))
    verify('failure-first', failed[191], 'INIT_EXEC', -5, record(192, len(failed[191])))
    verify('complete-first', full, 'E5_PHNUM', later=record(-4, len(full)))
    bad = prefix + marker + common[len(prefix):]
    invoke(reader, bad + RECOVERY, reject='PID1 synchronous order')
    print('PASS phnum UNKNOWN count before ELF entry')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('boot', type=Path)
    parser.add_argument('reader', type=Path)
    if not __debug__:
        parser.error('assertions required')
    args = parser.parse_args()
    compare(args.boot, args.reader)
