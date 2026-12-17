"""Observe INT55's pre-ELF and in-ELF error returns through LogKit R2.

Run the ARM caller and recorder, modelling format dispatch as a boundary.
No format list, policy decision, file execution or device is involved.
"""
import argparse
import hashlib
import struct
from pathlib import Path

from unicorn.arm_const import UC_ARM_REG_LR, UC_ARM_REG_SP

from check_driver_image import parts
from check_idle_abort import END, REGS
from check_int55_copy import CopyTrial, sample
from check_int55_reader import READER_SHA, RECOVERY, invoke
from check_pce_ramdisk import records
from check_rpm_route import pinned
from check_sgi_window import RING


class FormatTrial(CopyTrial):
    def __init__(self, header, enter_elf):
        super().__init__(None, 0)
        self.header = header
        self.enter_elf = enter_elf

    def finish(self, run):
        result = super().finish(run)
        vm, s = self.vm, self.s
        assert vm.mem_read(self.bprm, 128) == self.header
        caller = vm.reg_read(UC_ARM_REG_LR)
        assert caller == 0xc0208508

        # Same negative result in both cases. The pre-ELF result is
        # injected at the API boundary, with no cause assumed.
        rc = -12
        if self.enter_elf:
            # Invoke the linked ELF entry independently. Return NULL for
            # its first allocation, before the handler examines any bytes.
            state = vm.context_save()
            sp = vm.reg_read(UC_ARM_REG_SP)
            before = vm.mem_read(RING + 4, 4)
            vm.reg_write(UC_ARM_REG_LR, END)
            run(s['load_elf_binary'], s['kmem_cache_alloc_trace'])
            assert vm.reg_read(UC_ARM_REG_LR) == 0xc02433ac
            assert vm.reg_read(REGS[2]) == 104
            after = vm.mem_read(RING + 4, 4)
            assert before != after
            vm.reg_write(REGS[0], 0)
            run(vm.reg_read(UC_ARM_REG_LR), END)
            assert vm.reg_read(UC_ARM_REG_SP) == sp
            assert vm.mem_read(RING + 4, 4) != after
            rc = vm.reg_read(REGS[0]) - (1 << 32)
            assert rc == -12
            vm.context_restore(state)
            result += ['E5_ELF_IN rc=0', f'E5_ELF_RET rc={rc}']

        # Model propagation back to do_execve. Execute both the real
        # E5_HANDLER_RET call and the existing failure cleanup harness.
        vm.reg_write(REGS[0], rc & 0xffffffff)
        run(caller, 0xc0208568)
        result.append(f'E5_HANDLER_RET rc={rc}')
        return result + self.failure_return(run, rc)


def compare(boot, reader):
    assert hashlib.sha256(reader.read_bytes()).hexdigest() == READER_SHA
    image, symbols = pinned(boot, '55')
    init = records(parts(boot.read_bytes())[1])['init'][1]
    header = init[:128]
    assert len(header) == 128 and header.startswith(b'\x7fELF')

    def record(elf, base=0):
        return sample(image, symbols, len(header), base=base, trial=FormatTrial(header, elf))

    direct, nested = record(False), record(True)

    def before(data, event):
        return data[:data.rindex(b'\nE470D1 ', 0, data.index(b' ' + event + b' rc='))]

    def verify(name, data, events, later=b'', *, maps=(), user=()):
        errors = [f'{key}={rc}' for key, rc in events if rc < 0]
        out = invoke(reader, data + later + RECOVERY, selection='selected_only',
                     init_rc=dict(events).get('INIT_EXEC'), errors=errors, user=user)
        assert out['later_launches_ignored'] == int(bool(later))
        assert out['loss_observed'] and out['worker_wait']['S6_LOG_LOST'] == 1
        sync = out['sync']
        assert 'E5_MM_RET' not in sync and sync['E5_READ_RET'] == 128
        assert {k: v for k, v in sync.items() if k not in prior} == dict(events)
        assert out['last_pid1_path'] == events[-1][0]
        assert out['elf_maps'] == list(maps)
        if errors:
            assert errors[0] in out['next']
        print('PASS format', name, out['last_pid1_path'], errors, out['user'])

    prior = set('PRE_IRQ BEGIN I55_8F72A13F INIT_TRY E5_OPEN_RET S6_SCHED_IN '
                'S6_STOP_IN S8_WAIT_IN S8_WAIT_OUT S6_STOP_RET S6_SCHED_OUT '
                'S6_MM_IN S6_ALLOC_RET S6_STACK_IN S6_STACK_RET E5_READ_RET'.split())
    dispatch = [('E5_HANDLER_IN', 0)]
    entered = dispatch + [('E5_ELF_IN', 0)]
    returned = entered + [('E5_ELF_RET', -12)]
    failure = [('E5_HANDLER_RET', -12), ('INIT_EXEC', -12)]
    verify('before-ELF', direct, dispatch + failure)
    verify('allocation', nested, returned + failure)

    # The two paths have identical tails after the handler returns.
    # Dropping both ELF lines exactly reproduces the other full record.
    common = before(nested, b'E5_ELF_IN')
    assert common == before(direct, b'E5_HANDLER_RET')
    prefix = before(nested, b'E5_ELF_RET')
    both = before(nested, b'E5_HANDLER_RET')
    tail = nested[len(both):]
    assert common + tail == direct
    verify('dispatch-tail-cut', common, dispatch)
    verify('ELF-tail-cut', prefix, entered)
    verify('ELF-return-cut', both, returned)
    verify('before-init-return', before(nested, b'INIT_EXEC'), returned + failure[:1])
    verify('missing-ELF-in', common + nested[len(prefix):], dispatch + returned[-1:] + failure)
    verify('missing-ELF-ret', prefix + tail, entered + failure)
    verify('later-ELF-only', direct, dispatch + failure, record(True, len(direct)))
    verify('later-error-only', prefix, entered, record(False, len(prefix)))

    # CLI-only positive controls. Use the real first PT_LOAD index for a
    # single mapping observation. No mapping or user entry takes place.
    phoff, = struct.unpack_from('<I', header, 28)
    stride, count = struct.unpack_from('<HH', header, 42)
    idx = next(i for i in range(count) if struct.unpack_from('<I', init, phoff + i * stride)[0] == 1)
    tag = prefix[len(common):].split(b' E5_ELF_IN ')[0]

    def lines(items):
        return b''.join(tag + f' {key} rc={rc}\n'.encode() for key, rc in items)

    maps = [['E5_MAP_IN', idx], ['E5_MAP_OK', idx]]
    mapping = prefix + lines(maps)
    verify('synthetic-one-mapping', mapping, entered, maps=maps)
    regs = [('E5_LOADS_OUT', 0), ('E5_TABLES_RET', 0), ('E5_REGS', 0)]
    prepared = mapping + lines(regs)
    verify('synthetic-registers', prepared, entered + regs, maps=maps)
    success = [('E5_ELF_RET', 0), ('E5_HANDLER_RET', 0), ('INIT_EXEC', 0)]
    kernel = prepared + lines(success)
    verify('synthetic-kernel-return', kernel, entered + regs + success, maps=maps)
    tid = lines([('U5_TID', 0)])
    verify('synthetic-user-marker', kernel + tid, entered + regs + success,
           maps=maps, user=('U5_TID',))
    invoke(reader, prepared + tid + lines(success) + RECOVERY, reject='user before exec return')
    print('PASS format UNKNOWN user before INIT_EXEC')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('boot', type=Path)
    parser.add_argument('reader', type=Path)
    if not __debug__:
        parser.error('assertions required')
    args = parser.parse_args()
    compare(args.boot, args.reader)
