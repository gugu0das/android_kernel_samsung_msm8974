"""INT55 signal-page registration and what the first boot log can show.

Run the linked ARM control flow on the existing BSS fixture. The page,
address search, registration and semaphore operations are models only.
"""
import argparse
import hashlib
from pathlib import Path
import struct

import unicorn as uc
from unicorn.arm_const import UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_SP

from check_driver_image import parts
from check_idle_abort import D, END, REGS, TASK
from check_int55_bss import BssTrial
from check_int55_copy import sample
from check_int55_phnum import INIT_SHA, LOC, TABLE
from check_int55_reader import BASE, READER_SHA, RECOVERY, invoke
from check_pce_ramdisk import records
from check_rpm_route import pinned
from check_sgi_window import RING

# Opaque synthetic results. Neither a signal page nor a VMA is created.
PAGE_TOKEN, AREA_TOKEN = D + 0x1b000, 0x1000000


class SigpageTrial(BssTrial):
    def __init__(self, init, fail=None, cached=False):
        super().__init__(init, 'normal')
        assert fail in (None, 'page', 'area', 'install')
        assert not (cached and fail == 'page')
        self.fail_at, self.cached = fail, cached

    def finish(self, run):
        events = super().finish(run)
        vm, s = self.vm, self.s
        entry = s['arch_setup_additional_pages']
        assert vm.reg_read(UC_ARM_REG_PC) == entry
        assert vm.reg_read(UC_ARM_REG_LR) == 0xc0243f00
        cache, slot = s['signal_page'], self.mm + 388
        assert self.word(cache) == self.word(slot) == 0
        if self.cached:
            # Model a page already available on entry, not a mapped task.
            vm.mem_write(cache, struct.pack('<I', PAGE_TOKEN))
        calls, stores = [], []

        def log_bytes():
            return bytes(vm.mem_read(RING + 8, self.word(RING + 4)))

        prefix = log_bytes()

        def record_store(u, access, address, size, value, opaque):
            assert address == slot and size == 4
            assert u.reg_read(UC_ARM_REG_PC) == 0xc010737c
            stores.append(value)

        def api(u, pc, size, name):
            lr = u.reg_read(UC_ARM_REG_LR)
            assert entry < lr < 0xc010739c
            a, b, c = (u.reg_read(r) for r in REGS)
            calls.append(name)
            rc = 0
            if name == 'page':
                assert lr == 0xc0107318 and not self.word(cache)
                rc = 0 if self.fail_at == name else PAGE_TOKEN
            elif name in ('lock', 'unlock'):
                assert a == self.mm + 64 and self.word(cache) == PAGE_TOKEN
                assert lr == (0xc0107334 if name == 'lock' else 0xc0107388)
                assert self.word(slot) == (AREA_TOKEN if stores else 0)
            elif name == 'area':
                assert lr == 0xc010734c and (a, b, c) == (0, 0, 4096)
                rc = -12 if self.fail_at == name else AREA_TOKEN
            else:
                assert name == 'install' and lr == 0xc0107378
                assert (a, b, c) == (self.mm, AREA_TOKEN, 4096)
                assert self.word(u.reg_read(UC_ARM_REG_SP)) == cache
                assert self.word(cache) == PAGE_TOKEN and not stores
                rc = -12 if self.fail_at == name else 0
            u.reg_write(REGS[0], rc & 0xffffffff)
            u.reg_write(UC_ARM_REG_PC, lr)

        for name, fn in (('page', 'get_signal_page'), ('lock', 'down_write'),
                         ('area', 'get_unmapped_area'), ('install', 'install_special_mapping'),
                         ('unlock', 'up_write')):
            self.hook(s[fn], api, name)
        vm.hook_add(uc.UC_HOOK_MEM_WRITE, record_store, begin=slot, end=slot + 3)
        vm.ctl_flush_tb()
        run(entry, 0xc0243f00)

        expected = [] if self.cached else ['page']
        if self.fail_at != 'page':
            expected += ['lock', 'area']
            if self.fail_at != 'area':
                expected.append('install')
            expected.append('unlock')
        assert calls == expected, calls
        assert self.word(cache) == (0 if self.fail_at == 'page' else PAGE_TOKEN)
        assert stores == ([] if self.fail_at else [AREA_TOKEN])
        assert self.word(slot) == (0 if self.fail_at else AREA_TOKEN)
        assert vm.reg_read(REGS[0]) == ((-12 & 0xffffffff) if self.fail_at else 0)
        assert log_bytes() == prefix
        if not self.fail_at:
            # Stop on the caller success branch before credential processing.
            run(0xc0243f00, 0xc0243f2c)
            assert self.freed == [TABLE] and log_bytes() == prefix
            return events

        run(0xc0243f00, s['send_sig'])
        assert tuple(vm.reg_read(r) for r in REGS) == (9, TASK, 0)
        assert vm.reg_read(UC_ARM_REG_LR) == 0xc0243f28
        assert log_bytes() == prefix
        vm.reg_write(REGS[0], 0)  # synthetic signal return
        run(0xc0243f28, END)
        assert self.freed == [TABLE, LOC] and vm.reg_read(REGS[0]) == (-12 & 0xffffffff)
        return events + ['E5_ELF_RET rc=-12']


def compare(boot, reader):
    assert hashlib.sha256(reader.read_bytes()).hexdigest() == READER_SHA
    image, symbols = pinned(boot, '55')
    init = records(parts(boot.read_bytes())[1])['init'][1]
    assert hashlib.sha256(init).hexdigest() == INIT_SHA

    def record(fail=None, cached=False, base=0):
        return sample(image, symbols, 128, base=base, trial=SigpageTrial(init, fail, cached))

    def verify(label, data, *, error=False, tables=None, loads=True, later=b''):
        errors = ['E5_ELF_RET=-12'] if error else []
        if tables is not None and tables < 0:
            errors.append(f'E5_TABLES_RET={tables}')
        out = invoke(reader, data + later + RECOVERY, selection='selected_only', errors=errors)
        sync = out['sync']
        assert sync.get('E5_LOADS_OUT') == (0 if loads else None)
        assert sync.get('E5_ELF_RET') == (-12 if error else None)
        assert sync.get('E5_TABLES_RET') == tables
        last = 'E5_LOADS_OUT' if loads else 'E5_STACK_RET'
        if tables is not None:
            last = 'E5_TABLES_RET'
        assert out['last_pid1_path'] == ('E5_ELF_RET' if error else last)
        assert not any(name in sync for name in ('E5_REGS', 'E5_HANDLER_RET', 'E5_INIT_OUT'))
        assert out['later_launches_ignored'] == int(bool(later))
        print('PASS sigpage', label, out['last_pid1_path'], errors, 'later', bool(later))

    normal, cached = record(), record(cached=True)
    assert normal == cached == sample(image, symbols, 128, trial=BssTrial(init, 'normal'))
    verify('first-page', normal)
    verify('cached-page', cached)
    failed = record('page')
    assert failed == sample(image, symbols, 128, trial=BssTrial(init, 'brk-nomem'))
    verify('no-page', failed, error=True)
    for phase, reused in [('area', False), ('install', False), ('install', True)]:
        trial = record(phase, reused)
        assert trial == failed
        verify(phase + ('-cached' if reused else ''), trial, error=True)

    # The only new text on failure is the generic ELF error. No positive
    # registration marker exists. Later table results are CLI fixtures only.
    error_line = failed[failed.rindex(b'\nE470D1 '):]
    assert failed == normal + error_line and error_line.endswith(b' E5_ELF_RET rc=-12\n')
    cut = normal[:normal.rindex(b'\nE470D1 ')]
    verify('cut-before-loads', cut, loads=False)
    verify('lost-loads', cut + error_line, loads=False, error=True)

    # Check the linked name at the table-report site without executing
    # the intervening credential or user-table code.
    ptr, = struct.unpack_from('<I', image, 0xc0244374 + 8 - 140 - BASE)
    assert image[ptr - BASE:ptr - BASE + 14] == b'E5_TABLES_RET\0'

    def tables(data, rc):
        line = data[data.rindex(b'\nE470D1 '):]
        assert line.endswith(b' E5_LOADS_OUT rc=0\n')
        return data + line.replace(b'E5_LOADS_OUT rc=0', f'E5_TABLES_RET rc={rc}'.encode())

    verify('table-control', tables(normal, 0), tables=0)
    verify('table-error-control', tables(normal, -14), tables=-14)
    verify('later-error', normal, later=record('install', base=len(normal)))
    verify('later-tables', normal, later=tables(record(base=len(normal)), 0))
    verify('error-first', failed, error=True, later=tables(record(base=len(failed)), 0))
    verify('table-first', tables(normal, 0), tables=0,
           later=record('page', base=len(tables(normal, 0))))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('boot', type=Path)
    parser.add_argument('reader', type=Path)
    if not __debug__:
        parser.error('assertions required')
    args = parser.parse_args()
    compare(args.boot, args.reader)
