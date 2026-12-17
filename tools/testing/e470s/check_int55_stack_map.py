"""INT55 argument stack return, first PT_LOAD request and its result.

Run linked ARM caller code with isolated API returns. No mapping, task
signals, or userspace execution. Inspect the original R2 CLI's JSON.
"""
import argparse
import hashlib
from pathlib import Path
import struct

from unicorn.arm_const import UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R3, UC_ARM_REG_SP

from check_driver_image import parts
from check_idle_abort import END, REGS, TASK
from check_int55_copy import TOP, sample
from check_int55_flush import FlushTrial
from check_int55_phnum import INIT_SHA, LOC, TABLE
from check_int55_reader import READER_SHA, RECOVERY, invoke
from check_pce_ramdisk import records
from check_rpm_route import pinned
from check_sgi_window import RING


class StackTrial(FlushTrial):
    def __init__(self, init, mode):
        super().__init__(init, 'shared')
        assert mode in ('success', 'stack-nomem', 'stack-fault', 'map-nomem')
        self.case = mode

    def finish(self, run):
        events = super().finish(run)
        vm, s = self.vm, self.s

        def args():
            return tuple(vm.reg_read(r) for r in REGS)

        def result(rc, caller):
            assert vm.reg_read(UC_ARM_REG_LR) == caller
            vm.reg_write(REGS[0], rc & 0xffffffff)

        def failure(start, rc, caller):
            # Observe the error path at the call boundary, model delivery
            # and check the linked ELF cleanup and return. No real signals.
            run(start, s['send_sig'])
            assert args() == (9, TASK, 0)
            result(0, caller)
            run(caller, END)
            assert self.freed == [0, TABLE, LOC]
            assert vm.reg_read(REGS[0]) == rc & 0xffffffff
            return events + [f'E5_ELF_RET rc={rc}']

        assert vm.reg_read(UC_ARM_REG_PC) == 0xc02436c4
        assert struct.unpack_from('<H', self.header, 16)[0] == 2  # ET_EXEC
        assert struct.unpack_from('<8I', self.table) == (
            1, 0, 0x8000, 0x8000, 751480, 751480, 5, 4096)
        # Synthetic 32-bit ARMv7 task, deterministic stack offset.
        vm.mem_write(TASK + 564, struct.pack('<I', 0x800000))
        run(0xc02436c4, s['cpu_architecture'])
        result(9, 0xc0105ef4)
        run(0xc0105ef4, s['setup_new_exec'])
        assert args()[0] == self.bprm
        result(0, 0xc0243738)
        run(0xc0243738, s['get_random_int'])
        result(23, 0xc024376c)
        run(0xc024376c, s['setup_arg_pages'])
        top = 0xbf000000 - 23 * 4096
        assert args() == (self.bprm, top, 1)
        rc = {'stack-nomem': -12, 'stack-fault': -14}.get(self.case, 0)
        if rc == 0:
            # Model bprm->p after relocation of the one-page test stack.
            pos = top - 4 - (TOP - self.word(self.bprm + 140))
            vm.mem_write(self.bprm + 140, struct.pack('<I', pos))
        result(rc, 0xc0243784)
        run(0xc0243784, 0xc024379c)
        assert args()[1] == rc & 0xffffffff
        run(0xc024379c, 0xc02437a0)
        events.append(f'E5_STACK_RET rc={rc}')
        if rc < 0:
            return failure(0xc02437a0, rc, 0xc0243b74)

        run(0xc02437a0, 0xc024394c)
        assert self.word(self.mm + 164) == pos and args()[1] == 0
        run(0xc024394c, 0xc0243950)
        events.append('E5_MAP_IN rc=0')
        cursor = self.word(RING + 4)
        pre_call = bytes(vm.mem_read(RING + 8, cursor))
        # Stop at elf_map before its body. Keep the parent no-map guards.
        run(0xc0243950, s['elf_map'])
        assert self.word(RING + 4) == cursor
        assert vm.mem_read(RING + 8, cursor) == pre_call
        assert args() == (self.file, 0x8000, TABLE)
        assert vm.reg_read(UC_ARM_REG_R3) == 5  # R | X
        sp = vm.reg_read(UC_ARM_REG_SP)
        assert (self.word(sp), self.word(sp + 4)) == (0x1812, 0)
        if self.case == 'map-nomem':
            result(-12, 0xc0243978)
            return failure(0xc0243978, -12, 0xc02439a0)
        result(0x8000, 0xc0243978)
        run(0xc0243978, 0xc02439bc)
        assert args()[1] == 0 and self.word(RING + 4) == cursor
        run(0xc02439bc, 0xc02439c0)
        assert self.word(RING + 4) > cursor and not self.freed
        return events + ['E5_MAP_OK rc=0']


def compare(boot, reader):
    assert hashlib.sha256(reader.read_bytes()).hexdigest() == READER_SHA
    image, symbols = pinned(boot, '55')
    init = records(parts(boot.read_bytes())[1])['init'][1]
    assert hashlib.sha256(init).hexdigest() == INIT_SHA

    def record(mode, base=0):
        return sample(image, symbols, 128, base=base, trial=StackTrial(init, mode))

    def before(data, event):
        return data[:data.rindex(b'\nE470D1 ', 0, data.index(b' ' + event + b' rc='))]

    def verify(label, data, stack, maps=(), elf=None, later=b''):
        errors = [f'{name}={value}' for name, value in
                  [('E5_STACK_RET', stack), ('E5_ELF_RET', elf)]
                  if value is not None and value < 0]
        out = invoke(reader, data + later + RECOVERY, selection='selected_only',
                     errors=errors)
        sync = out['sync']
        assert sync['S6_STACK_RET'] == sync['E5_FLUSH_RET'] == 0
        assert sync.get('E5_STACK_RET') == stack and sync.get('E5_ELF_RET') == elf
        assert out['elf_maps'] == [['E5_MAP_' + name, 0] for name in maps]
        last = 'E5_FLUSH_RET' if stack is None else 'E5_STACK_RET'
        assert out['last_pid1_path'] == ('E5_ELF_RET' if elf is not None else last)
        assert not any(name in sync for name in ('E5_LOADS_OUT', 'E5_TABLES_RET',
                                               'E5_REGS', 'E5_HANDLER_RET', 'E5_INIT_OUT'))
        assert out['later_launches_ignored'] == int(bool(later))
        print('PASS stack-map', label, stack, maps, elf, 'later', bool(later))

    entered, accepted = ('IN',), ('IN', 'OK')
    normal, nomem, fault, bad_map = (record(mode) for mode in (
        'success', 'stack-nomem', 'stack-fault', 'map-nomem'))
    verify('first-load', normal, 0, accepted)
    verify('stack-nomem', nomem, -12, elf=-12)
    verify('stack-fault', fault, -14, elf=-14)
    verify('map-nomem', bad_map, 0, entered, -12)

    # From here on, vary only visibility and session boundaries in the CLI.
    no_stack = before(normal, b'E5_STACK_RET')
    assert all(before(data, b'E5_STACK_RET') == no_stack for data in (nomem, fault, bad_map))
    stack_ok = before(normal, b'E5_MAP_IN')
    request = before(normal, b'E5_MAP_OK')
    assert request == before(bad_map, b'E5_ELF_RET')
    verify('cut-before-stack-report', no_stack, None)
    verify('cut-after-stack-error', before(fault, b'E5_ELF_RET'), -14)
    verify('cut-before-request', stack_ok, 0)
    verify('shared-map-prefix', request, 0, entered)

    verify('stack-line-lost', no_stack + request[len(stack_ok):], None, entered)
    verify('stack-line-lost-on-error', no_stack + bad_map[len(stack_ok):], None, entered, -12)
    verify('request-line-lost', stack_ok + normal[len(request):], 0, ('OK',))
    # Without both discriminators the two -ENOMEM paths are indistinguishable.
    ambiguous = no_stack + bad_map[len(request):]
    assert ambiguous == no_stack + nomem[len(before(nomem, b'E5_ELF_RET')):]
    verify('elf-error-only', ambiguous, None, elf=-12)

    verify('later-success', request, 0, entered, later=record('success', len(request)))
    verify('stack-error-first', nomem, -12, elf=-12, later=record('success', len(nomem)))
    verify('later-map-error', normal, 0, accepted, later=record('map-nomem', len(normal)))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('boot', type=Path)
    parser.add_argument('reader', type=Path)
    if not __debug__:
        parser.error('assertions required')
    args = parser.parse_args()
    compare(args.boot, args.reader)
