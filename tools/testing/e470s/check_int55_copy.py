"""Check the INT55 /init caller between the read result and format search.

Use only the pinned boot and LogKit R2 CLI. No real files are executed.
"""
import argparse
import hashlib
from pathlib import Path
import struct

import unicorn as uc
from unicorn.arm_const import (UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R7,
                               UC_ARM_REG_R8, UC_ARM_REG_R10)

from check_idle_abort import D, END, REGS, SENDER, TASK
from check_int55_reader import READER_SHA, RECOVERY, frame, invoke
from check_rpm_route import pinned
from check_sgi_window import RING

# Synthetic /init, argv_init and envp_init, no extra boot arguments.
NAME, ENV, ARGV = 'filename', 'envp', 'argv'
ORDER = (NAME, ENV, ARGV)
STRINGS = (b'/init\0', b'HOME=/\0', b'TERM=linux\0')
PAGE, DESC = D + 0x18000, D + 0x17100
TOP = PAGE + 4092


class CopyTrial:
    def __init__(self, fail, error):
        self.fail, self.error = fail, error
        self.calls, self.results, self.pages = [], [], []
        self.releases = []
        self.copy_count = 0

    def setup(self, vm, symbols, sp, bprm, file):
        self.vm, self.s, self.bprm = vm, symbols, bprm
        argv, env = D + 0x12000, D + 0x12020
        name, home, term = D + 0x12100, D + 0x12120, D + 0x12140

        def words(where, *values):
            vm.mem_write(where, struct.pack('<' + 'I' * len(values), *values))

        for addr, data in zip((name, home, term), STRINGS):
            vm.mem_write(addr, data)
        words(argv, name, 0)
        words(env, home, term, 0)
        words(sp + 8, argv, env, 0)
        words(bprm + 176, name)
        words(bprm + 140, TOP)
        words(TASK + 4, SENDER)
        self.vectors = {bprm + 176: NAME, env: ENV, argv: ARGV}

        # Saved caller state for do_execve's cleanup and run_init_process.
        # Account, release and page operations are models, not a live MM.
        words(bprm + 136, D + 0x17400)
        words(file + 16, D + 0x17600)
        words(TASK + 976, D + 0x17800)
        vm.reg_write(UC_ARM_REG_R7, SENDER)
        vm.reg_write(UC_ARM_REG_R8, 1)
        words(sp + 28, 1, name, 0, 0, 0, 0, 0, 0, 0xc01005f0)
        words(sp + 64, 0, 0, 0, END)
        for fn in ('might_fault', '__might_sleep', '_cond_resched', 'get_arg_page',
                   'kmap', 'flush_cache_page', 'flush_kernel_dcache_page', 'kunmap',
                   'put_page', 'mmput', 'fput', 'free_bprm'):
            self.hook(symbols[fn], self.model, fn)
        self.hook(symbols['acct_arg_size.isra.9'], self.model, 'acct_arg_size')
        self.hook(symbols['copy_strings'], self.observe, 'copy')
        for addr, stage in zip((0xc02084ac, 0xc02084cc, 0xc02084e4), ORDER):
            self.hook(addr, self.observe, stage)
        self.hook(symbols['__copy_from_user'], self.short_copy, None)
        return (1, 2)

    def hook(self, addr, fn, tag):
        self.vm.hook_add(uc.UC_HOOK_CODE, fn, tag, begin=addr, end=addr)

    def observe(self, vm, pc, size, stage):
        if stage == 'copy':
            count, vector, obj = (vm.reg_read(r) for r in REGS)
            name = self.vectors[vector]
            assert count == (2 if name == ENV else 1) and obj == self.bprm
            self.calls.append(name)
        else:
            assert self.calls[-1] == stage
            self.results.append(struct.unpack('<i', struct.pack('<I', vm.reg_read(REGS[0])))[0])

    def model(self, vm, pc, size, fn):
        result = 0
        if fn == 'get_arg_page':
            obj, pos, write = (vm.reg_read(r) for r in REGS)
            assert obj == self.bprm and PAGE <= pos < TOP and write == 1
            if self.error != -7 or self.calls[-1] != self.fail:
                result = DESC
                self.pages.append('get')
        elif fn in ('kmap', 'kunmap', 'put_page'):
            assert vm.reg_read(REGS[0]) == DESC
            self.pages.append(fn)
            if fn == 'kmap':
                result = PAGE
        elif fn in ('acct_arg_size', 'mmput', 'fput', 'free_bprm'):
            self.releases.append(fn)
        vm.reg_write(REGS[0], result)
        vm.reg_write(UC_ARM_REG_PC, vm.reg_read(UC_ARM_REG_LR))

    def short_copy(self, vm, pc, size, data):
        # Normal copies execute the linked helper. For a failed copy
        # the model returns the number of bytes left.
        self.copy_count += 1
        if self.error == -14 and self.calls[-1] == self.fail:
            vm.reg_write(REGS[0], vm.reg_read(REGS[2]))
            vm.reg_write(UC_ARM_REG_PC, vm.reg_read(UC_ARM_REG_LR))

    def finish(self, run):
        vm, s = self.vm, self.s
        count = ORDER.index(self.fail) + 1 if self.fail else 3
        acquired = count - int(self.error == -7)
        run(s['copy_strings_kernel'], 0xc0208568 if self.fail else 0xc0208500)
        assert self.calls == list(ORDER[:count])
        # The two envp strings share one acquired page.
        assert self.copy_count == acquired + int(not self.fail or self.fail == ARGV)
        assert self.results == [0] * (count - 1) + [self.error]
        assert self.pages == ['get', 'kmap', 'kunmap', 'put_page'] * acquired
        if self.fail:
            return self.failure_return(run, self.error)

        name, home, term = STRINGS
        data = name + home + term + name
        pos = TOP - len(data)
        assert vm.mem_read(self.bprm + 140, 4) == struct.pack('<I', pos)
        assert vm.mem_read(self.bprm + 196, 4) == struct.pack('<I', TOP - len(name))
        assert vm.mem_read(pos, len(data)) == data and not self.releases
        # E5_HANDLER_IN has already been appended before the dispatch BL.
        cursor = vm.mem_read(RING + 4, 4)
        run(0xc0208500, s['search_binary_handler'])
        assert vm.mem_read(RING + 4, 4) == cursor
        assert vm.reg_read(REGS[0]) == self.bprm and vm.reg_read(UC_ARM_REG_LR) == 0xc0208508
        return ['E5_HANDLER_IN rc=0']

    def failure_return(self, run, rc):
        vm = self.vm
        assert vm.reg_read(UC_ARM_REG_R10) == rc & 0xffffffff
        run(0xc0208568, 0xc01005f0)
        assert vm.reg_read(REGS[0]) == rc & 0xffffffff
        assert self.releases == ['acct_arg_size', 'mmput', 'fput', 'free_bprm']
        run(0xc01005f0, END)
        assert vm.reg_read(REGS[0]) == rc & 0xffffffff
        return [f'INIT_EXEC rc={rc}']


def sample(image, symbols, rc, fail=None, error=0, base=0, trial=None):
    if trial is None:
        trial = CopyTrial(fail, error)
    events = [('S8_SWITCH', 1), ('S8_WAIT_IN', 1), ('S8_WAIT_OUT', 1),
              ('S6_STOP_RET', 0), ('S6_SCHED_OUT', 1), ('S6_MM_IN', 0),
              ('S6_ALLOC_RET', 0), ('S6_STACK_IN', 0), ('S6_STACK_RET', 0),
              ('E5_MM_RET', 0)]
    return b''.join(frame(image, symbols, 'pending', (), base=base, tick=56 if base else 55,
                          loss_trial=(events, {'E5_MM_RET'}), release_before_report=True,
                          read_case=rc, copy_trial=trial))


def compare(boot, reader):
    assert hashlib.sha256(reader.read_bytes()).hexdigest() == READER_SHA
    image, symbols = pinned(boot, '55')

    def verify(data, rc, stage, error=0, retry=b''):
        errors = [f'INIT_EXEC={error}'] if error else []
        out = invoke(reader, data + retry + RECOVERY, selection='selected_only',
                     init_rc=error or None, errors=errors)
        assert out['later_launches_ignored'] == int(bool(retry))
        sync = out['sync']
        assert out['loss_observed'] and out['worker_wait']['S6_LOG_LOST'] == 1
        assert 'E5_MM_RET' not in sync and sync['E5_READ_RET'] == rc
        assert not out['elf_maps'] and not any(k.startswith('E5_ELF') for k in sync)
        assert 'E5_HANDLER_RET' not in sync and 'E5_INIT_OUT' not in sync
        if stage == 'dispatch':
            assert out['last_pid1_path'] == 'E5_HANDLER_IN' and sync['E5_HANDLER_IN'] == 0
        else:
            assert 'E5_HANDLER_IN' not in sync
            assert out['last_pid1_path'] == ('INIT_EXEC' if error else 'E5_READ_RET')
        print('PASS copy', rc, stage, error, out['last_pid1_path'], 'retry', bool(retry))

    for rc in (128, 4, 0):
        good = sample(image, symbols, rc)
        verify(good, rc, 'dispatch')
        # CLI-only tail loss. The full ARM frames at each failure site
        # must match for a given errno. All prefixes must match as well.
        cut = good[:good.rindex(b'\nE470D1 ')]
        assert cut.endswith(f' E5_READ_RET rc={rc}\n'.encode())
        for error in (-7, -14):
            records = []
            for stage in ORDER:
                failure = sample(image, symbols, rc, stage, error)
                verify(failure, rc, stage, error)
                records.append(failure)
                assert failure[:failure.rindex(b'\nE470D1 ')] == cut
            assert len(set(records)) == 1
        verify(cut, rc, 'truncated')
        if rc == 128:
            for stage, err in ((None, 0), (ENV, -7)):
                later = sample(image, symbols, rc, stage, err, base=len(cut))
                verify(cut, rc, 'truncated', retry=later)
            # Deliberately misorder the final two lines in a CLI fixture.
            start = cut.rindex(b'\nE470D1 ')
            bad = cut[:start] + good[len(cut):] + cut[start:]
            invoke(reader, bad + RECOVERY, reject='PID1 synchronous order')
            print('PASS copy UNKNOWN handler before read')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('boot', type=Path)
    parser.add_argument('reader', type=Path)
    if not __debug__:
        parser.error('assertions required')
    args = parser.parse_args()
    compare(args.boot, args.reader)
