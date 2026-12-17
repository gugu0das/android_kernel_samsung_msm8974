"""Check INT55 BSS preparation after the last ELF program header.

Only the final private RW page is backed by a copy in Unicorn. Model the
allocation, lock, failed clear and signal results. No file is executed.
"""
import argparse
import hashlib
from pathlib import Path
import struct

import unicorn as uc
from unicorn.arm_const import UC_ARM_REG_LR, UC_ARM_REG_PC

from check_driver_image import parts
from check_idle_abort import END, REGS, SENDER, TASK
from check_int55_copy import sample
from check_int55_loads import LoadsTrial
from check_int55_phnum import INIT_SHA, LOC, TABLE
from check_int55_reader import READER_SHA, RECOVERY, invoke
from check_pce_ramdisk import records
from check_rpm_route import pinned
from check_sgi_window import RING


class BssTrial(LoadsTrial):
    def __init__(self, init, mode):
        super().__init__(init, 0)
        assert mode in ('normal', 'brk-nomem', 'clear-one', 'clear-all', 'later-nomem')
        self.bss_case = mode
        self.init = init

    def finish(self, run):
        events = super().finish(run)
        vm, s = self.vm, self.s
        assert vm.reg_read(UC_ARM_REG_PC) == s['set_brk']
        _, off, addr, _, filesz, memsz, flags, page = struct.unpack_from('<8I', self.table, 32)
        start, end = addr + filesz, addr + memsz
        assert (start, end, flags, page) == (0xcb684, 0xcf834, 6, 4096)
        limit = (start + page - 1) & -page
        brk = (end + page - 1) & -page
        count = limit - start
        assert self.word(SENDER + 8) == 0xbf000000  # ARM USER_DS
        assert self.word(self.mm + 132) == 0  # no VM_LOCKED population

        def args():
            return tuple(vm.reg_read(r) for r in REGS)

        def bounds():
            return self.word(self.mm + 156), self.word(self.mm + 160)

        def log_bytes():
            return bytes(vm.mem_read(RING + 8, self.word(RING + 4)))

        prefix = log_bytes()

        def step(start_pc, stop_pc):
            vm.ctl_flush_tb()
            run(start_pc, stop_pc)
            assert log_bytes() == prefix

        def model(caller, rc=0):
            assert vm.reg_read(UC_ARM_REG_LR) == caller
            vm.reg_write(REGS[0], rc & 0xffffffff)

        def failure(start_pc, sig, caller, rc, released):
            step(start_pc, s['send_sig'])
            assert args() == (sig, TASK, 0)
            model(caller)
            run(caller, END)
            assert self.freed == released
            assert vm.reg_read(REGS[0]) == rc & 0xffffffff
            return events + [f'E5_ELF_RET rc={rc}']

        # Run the actual set_brk and vm_brk wrappers. Supply only the
        # semaphore operations and do_brk result at their call boundaries.
        assert bounds() == (0, 0)
        step(s['set_brk'], s['vm_brk'])
        assert args()[:2] == (limit, brk - limit) == (0xcc000, 0x4000)
        step(s['vm_brk'], s['down_write'])
        assert args()[0] == self.mm + 64
        model(0xc01ebe34)
        step(0xc01ebe34, s['do_brk'])
        assert args()[:2] == (limit, brk - limit)
        result = -12 if self.bss_case == 'brk-nomem' else limit
        model(0xc01ebe40, result)
        step(0xc01ebe40, s['up_write'])
        assert args()[0] == self.mm + 64
        model(0xc01ebe50)
        step(0xc01ebe50, 0xc0a6e020)
        assert args()[0] == result & 0xffffffff
        step(0xc0a6e020, 0xc0243b50)
        if result < 0:
            assert args()[0] == (-12 & 0xffffffff) and bounds() == (0, 0)
            return failure(0xc0243b50, 9, 0xc0243b74, -12, [0, TABLE, LOC])

        assert args()[0] == 0 and bounds() == (brk, brk)
        step(0xc0243b50, s['padzero'])
        assert args()[0] == start
        step(s['padzero'], s['__clear_user_std'])
        assert args()[:2] == (start, count) == (0xcb684, 2428)
        assert vm.reg_read(UC_ARM_REG_LR) == 0xc0243154
        if self.bss_case in ('clear-one', 'clear-all'):
            # Nonzero number of bytes left, no simulated fault or stores.
            model(0xc0243154, 1 if self.bss_case == 'clear-one' else count)
            step(0xc0243154, 0xc0243b88)
            assert args()[0] == (-14 & 0xffffffff) and bounds() == (brk, brk)
            return failure(0xc0243b88, 11, 0xc0243bb0, -14, [0, TABLE, LOC])

        # Normal case: the original file bytes up to EOF and zero padding.
        # The ARM clear must preserve every byte preceding elf_bss.
        page_start = limit - page
        file_start = off + filesz - (start - page_start)
        assert file_start % page == 0
        data = self.init[file_start:file_start + page].ljust(page, b'\0')
        assert any(data[-count:])
        vm.mem_map(page_start, page, uc.UC_PROT_READ | uc.UC_PROT_WRITE)
        vm.mem_write(page_start, data)
        written = bytearray(page)

        def observe(vm, access, address, size, value, user):
            assert start <= address and address + size <= limit and value == 0
            pos = address - page_start
            assert not any(written[pos:pos + size])
            written[pos:pos + size] = b'\1' * size

        vm.hook_add(uc.UC_HOOK_MEM_WRITE, observe, begin=page_start, end=limit - 1)
        step(s['__clear_user_std'], 0xc0243154)
        assert args()[0] == 0 and sum(written) == count
        assert vm.mem_read(page_start, page) == data[:-count] + bytes(count)
        step(0xc0243154, 0xc0243b88)
        assert args()[0] == 0 and bounds() == (brk, brk)
        step(0xc0243b88, s['arch_setup_additional_pages'])
        assert args()[:2] == (self.bprm, 0) and self.freed == [TABLE]
        if self.bss_case == 'later-nomem':
            # Control: an ordinary allocation failure after BSS preparation.
            model(0xc0243f00, -12)
            return failure(0xc0243f00, 9, 0xc0243f28, -12, [TABLE, LOC])
        return events


def compare(boot, reader):
    assert hashlib.sha256(reader.read_bytes()).hexdigest() == READER_SHA
    image, symbols = pinned(boot, '55')
    init = records(parts(boot.read_bytes())[1])['init'][1]
    assert hashlib.sha256(init).hexdigest() == INIT_SHA

    def record(mode, base=0):
        return sample(image, symbols, 128, base=base, trial=BssTrial(init, mode))

    def before(data, event):
        assert data.count(event) == 1
        return data[:data.rindex(b'\nE470D1 ', 0, data.index(event))]

    def verify(label, data, error=None, *, out=True, paired=True, later=b''):
        errors = [] if error is None else [f'E5_ELF_RET={error}']
        report = invoke(reader, data + later + RECOVERY, selection='selected_only',
                        errors=errors)
        sync = report['sync']
        assert sync['E5_PHNUM'] == 6 and sync['E5_STACK_RET'] == 0
        assert sync.get('E5_LOADS_OUT') == (0 if out else None)
        assert sync.get('E5_ELF_RET') == error
        maps = [['E5_MAP_IN', 0], ['E5_MAP_OK', 0], ['E5_MAP_IN', 1]]
        if paired:
            maps.append(['E5_MAP_OK', 1])
        assert report['elf_maps'] == maps
        last = 'E5_LOADS_OUT' if out else 'E5_STACK_RET'
        assert report['last_pid1_path'] == ('E5_ELF_RET' if error is not None else last)
        assert not any(name in sync for name in (
            'E5_TABLES_RET', 'E5_REGS', 'E5_HANDLER_RET', 'E5_INIT_OUT'))
        assert report['later_launches_ignored'] == int(bool(later))
        print('PASS bss', label, 'out', out, 'elf', error, 'later', bool(later))

    normal = record('normal')
    nomem, after = record('brk-nomem'), record('later-nomem')
    one, full = record('clear-one'), record('clear-all')
    # The linked error cleanup emits the same bytes for failures at
    # different sites. Truncation before the error also matches success
    # stopped at the entry of arch_setup_additional_pages.
    assert nomem == after and one == full and one != nomem
    assert normal == before(nomem, b' E5_ELF_RET') == before(one, b' E5_ELF_RET')
    verify('through-padzero', normal)
    verify('brk-nomem', nomem, -12)
    verify('additional-pages-nomem', after, -12)
    verify('one-left', one, -14)
    verify('all-left', full, -14)

    # From here, remove observations only in the synthetic CLI input.
    no_out = before(normal, b' E5_LOADS_OUT')
    verify('cut-before-out', no_out, out=False)
    verify('missing-out-nomem', no_out + nomem[len(normal):], -12, out=False)
    verify('missing-out-fault', no_out + one[len(normal):], -14, out=False)
    # Losing both the second OK and OUT can also mimic a failed map.
    ambiguous = before(no_out, b' E5_MAP_OK rc=1') + nomem[len(normal):]
    assert ambiguous == sample(image, symbols, 128, trial=LoadsTrial(init, -12))
    verify('missing-ok-and-out', ambiguous, -12, out=False, paired=False)

    verify('later-nomem', normal, later=record('brk-nomem', len(normal)))
    verify('later-fault', normal, later=record('clear-one', len(normal)))
    verify('nomem-first', nomem, -12, later=record('normal', len(nomem)))
    verify('fault-first', full, -14, later=record('brk-nomem', len(full)))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('boot', type=Path)
    parser.add_argument('reader', type=Path)
    if not __debug__:
        parser.error('assertions required')
    args = parser.parse_args()
    compare(args.boot, args.reader)
