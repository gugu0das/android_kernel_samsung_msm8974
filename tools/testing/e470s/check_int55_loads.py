"""INT55 /init second PT_LOAD and end of the program-header loop.

Use the pinned boot and R2 CLI. Model the mapping return at the ARM
call boundary, without mapping a file or executing any user program.
"""
import argparse
import hashlib
from pathlib import Path
import struct

from unicorn.arm_const import UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R3, UC_ARM_REG_SP

from check_driver_image import parts
from check_idle_abort import END, REGS, TASK
from check_int55_copy import sample
from check_int55_phnum import INIT_SHA, LOC, TABLE
from check_int55_reader import READER_SHA, RECOVERY, invoke
from check_int55_stack_map import StackTrial
from check_pce_ramdisk import records
from check_rpm_route import pinned
from check_sgi_window import RING


class LoadsTrial(StackTrial):
    def __init__(self, init, error):
        super().__init__(init, 'success')
        assert error in (0, -12, -5)
        self.map_error = error

    def finish(self, run):
        events = super().finish(run)
        vm, s = self.vm, self.s
        assert vm.reg_read(UC_ARM_REG_PC) == 0xc02439c0
        sp = vm.reg_read(UC_ARM_REG_SP)
        headers = list(struct.iter_unpack('<8I', self.table))
        assert [i for i, h in enumerate(headers) if h[0] == 1] == [0, 1]
        _, offset, addr, _, filesz, memsz, flags, align = headers[1]
        assert (offset, addr, filesz, memsz, flags, align) == (
            0xb7790, 0xc0790, 44788, 61604, 6, 4096)

        def step(start, stop):
            # The same ARM loop runs with different observation points.
            # Discard Unicorn translations that span the next stop PC.
            vm.ctl_flush_tb()
            run(start, stop)

        def args():
            return tuple(vm.reg_read(r) for r in REGS)

        def log_bytes():
            return bytes(vm.mem_read(RING + 8, self.word(RING + 4)))

        # Finish accounting for index 0. The next request uses the same
        # call site but the second header, with a nonzero page offset.
        step(0xc02439c0, 0xc024394c)
        assert self.word(sp + 40) == args()[1] == 1
        step(0xc024394c, 0xc0243950)
        events.append('E5_MAP_IN rc=1')
        request = log_bytes()
        step(0xc0243950, s['elf_map'])
        assert vm.reg_read(UC_ARM_REG_LR) == 0xc0243978
        assert args() == (self.file, addr, TABLE + 32)
        assert vm.reg_read(UC_ARM_REG_R3) == 3  # R | W
        assert (self.word(sp), self.word(sp + 4)) == (0x1812, 0)
        assert log_bytes() == request

        # Keep the inherited no-map guards. Model only the return value.
        result = self.map_error or (addr & ~(align - 1))
        vm.reg_write(REGS[0], result & 0xffffffff)
        if self.map_error:
            step(0xc0243978, s['send_sig'])
            assert log_bytes() == request and args() == (9, TASK, 0)
            assert vm.reg_read(UC_ARM_REG_LR) == 0xc02439a0
            vm.reg_write(REGS[0], 0)  # synthetic signal result
            step(0xc02439a0, END)
            assert self.freed == [0, TABLE, LOC]
            assert vm.reg_read(REGS[0]) == self.map_error & 0xffffffff
            return events + [f'E5_ELF_RET rc={self.map_error}']

        step(0xc0243978, 0xc02439bc)
        assert args()[1] == 1 and log_bytes() == request
        step(0xc02439bc, 0xc02439c0)
        events.append('E5_MAP_OK rc=1')
        accepted = log_bytes()
        assert len(accepted) > len(request)

        # Check the remaining non-LOAD entries, including the loop bound.
        # No host writes to the loop index, header pointer or log.
        step(0xc02439c0, 0xc0243ad0)
        assert (self.word(sp + 16), self.word(sp + 28)) == (addr + filesz, addr + memsz)
        for index in range(2, self.count):
            step(0xc0243ad0, 0xc0243820)
            ptr = self.word(sp + 68)
            assert self.word(sp + 40) == index and ptr == TABLE + 32 * index
            assert self.word(ptr) == headers[index][0] != 1
            step(0xc0243820, 0xc0243ad0)
            assert log_bytes() == accepted
        step(0xc0243ad0, 0xc0243af8)
        assert self.word(sp + 40) == self.count == 6
        assert args()[1] == 0 and log_bytes() == accepted
        step(0xc0243af8, 0xc0243afc)
        completed = log_bytes()
        assert len(completed) > len(accepted)
        step(0xc0243afc, s['set_brk'])
        assert args()[:2] == (addr + filesz, addr + memsz)
        assert vm.reg_read(UC_ARM_REG_LR) == 0xc0243b50
        assert log_bytes() == completed and not self.freed
        return events + ['E5_LOADS_OUT rc=0']


def compare(boot, reader):
    assert hashlib.sha256(reader.read_bytes()).hexdigest() == READER_SHA
    image, symbols = pinned(boot, '55')
    init = records(parts(boot.read_bytes())[1])['init'][1]
    assert hashlib.sha256(init).hexdigest() == INIT_SHA

    def record(error, base=0):
        return sample(image, symbols, 128, base=base, trial=LoadsTrial(init, error))

    def before(data, event):
        assert data.count(event) == 1
        return data[:data.rindex(b'\nE470D1 ', 0, data.index(event))]

    first = (('IN', 0), ('OK', 0))
    entered = first + (('IN', 1),)
    accepted = entered + (('OK', 1),)

    def verify(label, data, maps, *, out=False, error=None, later=b''):
        errors = [] if error is None else [f'E5_ELF_RET={error}']
        report = invoke(reader, data + later + RECOVERY, selection='selected_only',
                        errors=errors)
        sync = report['sync']
        assert sync['E5_PHNUM'] == 6 and sync['E5_STACK_RET'] == 0
        assert report['elf_maps'] == [['E5_MAP_' + tag, n] for tag, n in maps]
        assert sync.get('E5_LOADS_OUT') == (0 if out else None)
        assert sync.get('E5_ELF_RET') == error
        last = 'E5_LOADS_OUT' if out else 'E5_STACK_RET'
        assert report['last_pid1_path'] == ('E5_ELF_RET' if error is not None else last)
        assert not any(name in sync for name in (
            'E5_TABLES_RET', 'E5_REGS', 'E5_HANDLER_RET', 'E5_INIT_OUT'))
        assert report['later_launches_ignored'] == int(bool(later))
        print('PASS loads', label, maps, 'out', out, 'error', error, 'later', bool(later))

    normal, nomem, io = (record(rc) for rc in (0, -12, -5))
    verify('complete-loop', normal, accepted, out=True)
    verify('second-nomem', nomem, entered, error=-12)
    verify('second-io', io, entered, error=-5)

    # CLI-only cuts. A trailing request is identical across all three
    # outcomes. The second MAP_OK precedes the loop-end observation.
    start = before(normal, b' E5_MAP_IN rc=1')
    request = before(normal, b' E5_MAP_OK rc=1')
    assert request == before(nomem, b' E5_ELF_RET') == before(io, b' E5_ELF_RET')
    mapped = before(normal, b' E5_LOADS_OUT')
    verify('first-only', start, first)
    verify('common-request', request, entered)
    verify('before-loop-end', mapped, accepted)

    # Remove whole lines, retaining the original program-header indices.
    ok = mapped[len(request):]
    done = normal[len(mapped):]
    verify('missing-in', start + ok + done, first + (('OK', 1),), out=True)
    verify('missing-ok', request + done, entered, out=True)
    verify('missing-pair', start + done, first, out=True)
    verify('missing-in-on-error', start + io[len(request):], first, error=-5)
    first_in = before(normal, b' E5_MAP_OK rc=0')
    verify('different-indices', first_in + ok + done, (('IN', 0), ('OK', 1)), out=True)
    verify('missing-both-ok', first_in + request[len(start):] + done,
           (('IN', 0), ('IN', 1)), out=True)

    # The next boot must contribute neither individual mappings nor OUT.
    verify('later-accepted', request, entered, later=record(0, len(request)))
    verify('later-out', mapped, accepted, later=record(0, len(mapped)))
    verify('failure-first', nomem, entered, error=-12, later=record(0, len(nomem)))
    verify('later-error', normal, accepted, out=True, later=record(-5, len(normal)))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('boot', type=Path)
    parser.add_argument('reader', type=Path)
    if not __debug__:
        parser.error('assertions required')
    args = parser.parse_args()
    compare(args.boot, args.reader)
