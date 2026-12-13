#!/usr/bin/env python3
"""Offline E470S PID 1 milestone tests. Separate linked ARM checkpoints, not a boot.

No host syscalls are forwarded from Android. Stop user emulation at its
first SVC. Exercise the kernel's address calculations with mock VM backing.
"""
import argparse
import hashlib
import struct
from ctypes import c_int32
from pathlib import Path

from unicorn import Uc, UC_ARCH_ARM, UC_MODE_ARM, UC_HOOK_INTR
from unicorn.arm_const import (UC_ARM_REG_R0, UC_ARM_REG_R7, UC_ARM_REG_CPSR,
                               UC_ARM_REG_FPEXC, UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_SP)
from check_clock_handoff import Clocks, BASE, END
from check_pce_ramdisk import records, parts
from check_framebuffer import release_dtbs
from read_boot6 import MARK
from read_int20c1 import decode

TASK, MM, FILE, OPS, BPRM = [BASE+0x10000*i for i in range(1, 6)]
TI = END-0x5000
SP = TI+0x1d00
RING = BASE+0x78000
BODY_HASH = 'dd9e4ae346ae188c7d88018a5de748aaade16c94121a9ba6cd9f8b805bc54f99'
TOKENS = ((b'E470D1 pce-r1 early-init', 'U5_EARLY'),
          (b'E470D1 pce-r1 mount_all enter', 'U5_MOUNT_IN'),
          (b'E470D1 pce-r1 mount_all returned', 'U5_MOUNT_OUT'))


def userspace(body):
    """Run the two static PT_LOADs under a small synthetic initial stack."""
    u = Uc(UC_ARCH_ARM, UC_MODE_ARM)
    eh = struct.unpack_from('<16s2H5I6H', body)
    assert eh[0][:6] == b'\x7fELF\x01\x01' and eh[1:3] == (2, 40)
    assert eh[7] >> 24 == 5 and eh[4] == 0x8cdc
    u.mem_map(0x8000, 0x180000)
    loads = []
    for i in range(eh[10]):
        t, p, v, _, f, m, g, al = struct.unpack_from('<8I', body, eh[5]+i*eh[9])
        assert t != 3  # no PT_INTERP
        if t == 1:
            assert al == 4096 and v % al == p % al and f <= m and p+f <= len(body)
            u.mem_write(v, body[p:p+f])
            loads.append((v & ~4095, (f+(v % al)+4095) & ~4095, g))
    assert [l[2] for l in loads] == [5, 6]
    u.mem_map(0x70000000, 0x100000)
    sp = 0x700fe000
    u.mem_write(sp+0x100, b'/init\0')
    u.mem_write(sp+0x140, b'v7l\0')
    u.mem_write(sp+0x180, b'0123456789abcdef')
    aux = [1, sp+0x100, 0, 0, 3, 0x8000+eh[5], 4, eh[9], 5, eh[10], 6, 4096,
           9, eh[4], 15, sp+0x140, 16, 0, 17, 100, 25, sp+0x180, 31, sp+0x100, 0, 0]
    u.mem_write(sp, struct.pack('<%dI' % len(aux), *aux))
    u.reg_write(UC_ARM_REG_CPSR, 0x10)
    u.reg_write(UC_ARM_REG_FPEXC, 0x40000000)
    u.reg_write(UC_ARM_REG_SP, sp)
    interrupts = []

    def stop(cpu, num, data):
        interrupts.append((num, cpu.reg_read(UC_ARM_REG_R7)))
        cpu.emu_stop()

    u.hook_add(UC_HOOK_INTR, stop)
    u.emu_start(eh[4], 0, count=250000)
    assert interrupts == [(2, 256)]  # ARM EABI set_tid_address
    return loads


def payload(blob):
    fs = records(parts(blob)[1])
    h, body, _ = fs['init']
    assert int(h[14:22], 16) == 0o100750
    assert hashlib.sha256(body).hexdigest() == BODY_HASH
    return fs, body


class Probe(Clocks):
    def stubs(self):
        for k in ('_raw_spin_lock_irqsave', '_raw_spin_unlock_irqrestore'):
            self.hook(k, lambda *_: 0)
        self.hook('_raw_spin_trylock', lambda *_: int(not self.busy))
        self.hook('do_execve', self.exec_boundary)
        self.hook('printk_emit', self.emit)
        self.hook('__copy_from_user', self.from_user)
        self.hook('unshare_files', lambda *_: -12)
        self.hook('__task_pid_nr_ns', lambda *_: 1)
        self.hook('schedule_tail', lambda *_: 0)
        for k in ('kernel_init_freeable', 'async_synchronize_full', 'free_initmem',
                  'flush_delayed_fput'):
            self.hook(k, lambda *_: 0)
        self.hook('kmem_cache_alloc_trace', self.alloc)
        self.hook('__kmalloc', self.alloc)
        self.hook('kfree', lambda *_: 0)
        self.hook('kernel_read', self.read_elf)
        self.hook('flush_old_exec', lambda *_: -12 if self.mode == 'flush' else 0)
        self.hook('setup_new_exec', lambda *_: 0)
        self.hook('setup_arg_pages', lambda *_: -12 if self.mode == 'stack' else 0)
        self.hook('get_random_int', lambda *_: 0)
        self.hook('vm_mmap', self.map_file)
        self.hook('set_brk', self.end_maps)
        self.hook('send_sig', lambda *_: 0)
        self.hook('printk', lambda *_: 0)

    def alloc(self, *_):
        self.heap += 4096
        assert self.heap < RING
        return self.heap

    def read_elf(self, f, unused, lo, hi):
        assert f == FILE and hi == 0
        sp = self.u.reg_read(UC_ARM_REG_SP)
        dest, n = self.word(sp), self.word(sp+4)
        assert lo == 52 and n == 6*32
        if self.mode == 'read':
            return -5
        self.u.mem_write(dest, self.body[lo:lo+n])
        return n

    def map_file(self, f, v, n, prot):
        assert f == FILE
        self.maps.append((v, n, prot))
        return -12 if self.mode == 'map%d' % len(self.maps) else v

    def end_maps(self, *_):
        # Stop before the remaining VM work. Never emulate credential changes.
        self.u.emu_stop()

    def exec_boundary(self, path, argv, *_):
        assert self.string(path) == '/init' and self.word(argv) == path
        if self.mode == 'hold':
            self.u.emu_stop()
            return None
        if self.mode == 'unshare':
            return None
        return self.mode

    def reset_pid(self, mode, pid=1):
        self.reset()
        self.mode, self.busy, self.maps, self.heap = mode, False, [], BASE+0x60000
        self.u.mem_write(TI, bytes(8192))
        self.u.mem_write(TASK, bytes(4096))
        # GCC 4.8 jactivelteskt_defconfig offsets for this 32-bit image.
        self.put(TI+8, 0xbf000000, TASK)
        self.put(TI+16, self.sym['default_exec_domain'])
        self.put(self.sym['__cpu_architecture'], 9)  # CPU_ARCH_ARMv7
        self.put(TASK+4, TI)
        self.put(TASK+576, pid)
        self.put(TASK+532, MM)
        self.put(TI+8112+64, 0x10)
        self.put(self.sym['ring'], RING)
        self.put(self.sym['session_start'], 5)
        self.put(self.sym['seen'], 1, 0)
        self.put(RING, 0x4d474f4c, 0)
        self.u.mem_write(BASE, b'/init\0')

    def call(self, symbol, *args, stop=None):
        u = self.u
        u.reg_write(UC_ARM_REG_SP, SP)
        u.reg_write(UC_ARM_REG_LR, END)
        for i, a in enumerate(args):
            u.reg_write(UC_ARM_REG_R0+i, a & 0xffffffff)
        pc = self.sym[stop] if stop else END
        u.emu_start(self.sym[symbol], pc, count=2500000)
        assert u.reg_read(UC_ARM_REG_PC) == pc, (symbol, hex(u.reg_read(UC_ARM_REG_PC)))
        return c_int32(u.reg_read(UC_ARM_REG_R0)).value

    def marks(self):
        n = self.word(RING+4)
        assert self.word(RING) == 0x4d474f4c and n < 8192
        raw = bytes(self.u.mem_read(RING+8, n))
        m = [MARK.fullmatch(l) for l in raw.splitlines() if l]
        assert all(i and i[1] == b'00000005' for i in m)
        return [(i[2].decode(), int(i[3])) for i in m]

    def exec_cases(self):
        for mode in ('hold', 0, -2, -8, -12, -13, 'unshare'):
            self.reset_pid(mode)
            if mode == 'hold':
                self.call('run_init_process', BASE, stop='do_execve')
                assert self.marks() == [('INIT_TRY', 0)]
                continue
            out = self.call('run_init_process', BASE)
            expect = -12 if mode == 'unshare' else mode
            marks = [('INIT_TRY', 0)]
            if mode == 'unshare':
                marks.append(('E5_EXEC_IN', 0))
            assert out == expect
            assert self.marks() == marks+[('INIT_EXEC', expect)], self.marks()
            assert self.call('e470s_pid1_loading') == 0

    def elf_cases(self, body, loads):
        self.body = body
        for mode in ('read', 'flush', 'stack', 'map1', 'map2', 'segments'):
            self.reset_pid(mode)
            self.call('e470s_diag_mark', 7, 0)
            assert self.call('e470s_pid1_loading') == 1
            self.u.mem_write(BPRM, bytes(1024))
            self.u.mem_write(BPRM, body[:128])
            self.put(BPRM+152, FILE)
            self.put(FILE+20, OPS)
            self.put(OPS+44, 1)
            if mode == 'segments':
                self.call('load_elf_binary', BPRM, stop='set_brk')
                assert self.marks()[-1] == ('E5_LOADS_OUT', 0), self.marks()
            else:
                rc = self.call('load_elf_binary', BPRM)
                assert rc == (-5 if mode == 'read' else -12), self.marks()
                assert self.marks()[-1] == ('E5_ELF_RET', rc)
            count = 2 if mode in ('map2', 'segments') else 1 if mode == 'map1' else 0
            assert [pair[:2] for pair in self.maps] == [pair[:2] for pair in loads[:count]], self.maps
            assert [v for k, v in self.marks() if k == 'E5_MAP_OK'] == list(range(
                    count-int(mode.startswith('map'))))

    def emit(self, facility, level, *_):
        assert (facility, level) == (1, 6)
        sp = self.u.reg_read(UC_ARM_REG_SP)
        assert self.string(self.word(sp+4)).encode() == self.data_in
        self.emitted += 1
        return len(self.data_in)

    def from_user(self, dest, src, n, *_):
        assert 0x10000 <= src and src+n <= 0x10000+len(self.message_in)
        if self.copy_fail:
            return n
        self.u.mem_write(dest, self.message_in[src-0x10000:src-0x10000+n])
        return 0

    def user_cases(self, c6=False):
        def message(data, fail=False):
            # Real ARM /dev/kmsg writev and priority parser. User copy
            # and console output stay entirely in this emulated process.
            self.data_in, self.message_in = data, b'<6>'+data
            self.copy_fail, self.emitted = fail, 0
            self.put(BASE+0x400, 0x10000, 3, 0x10003, len(data))
            rc = self.call('devkmsg_writev', 0, BASE+0x400, 2, 0)
            assert rc == (-14 if fail else len(self.message_in)), rc
            assert self.emitted == int(not fail)

        for pid, limit, psr in [(2, 0xbf000000, 16), (1, 0xffffffff, 16),
                                (1, 0xbf000000, 19), (1, 0xbf000000, 16)]:
            self.reset_pid(0, pid)
            if (pid, limit, psr) != (1, 0xbf000000, 16):
                self.call('e470s_diag_mark', 7, 0)
            self.put(TI+8, limit)
            self.put(TI+8112+64, psr)
            before = self.marks()
            self.call('e470s_pid1_tid')
            message(TOKENS[0][0])
            assert self.marks() == before

        for rc in (0, -8):
            self.reset_pid(rc)
            self.put(self.sym['ramdisk_execute_command'], BASE)
            self.u.reg_write(UC_ARM_REG_R0+5, self.sym['kernel_init'])
            # Success reaches the return stub. Stop the error before any
            # fallback. No user registers are restored in this kernel test.
            self.call('ret_from_fork', stop='printk' if rc else 'ret_slow_syscall')
            expect = [('P7_SYNC_DONE', 0), ('INIT_TRY', 0), ('INIT_EXEC', rc)]
            if not rc:
                expect.append(('E5_INIT_OUT', 0))
            assert self.marks() == expect, self.marks()
        assert self.word(self.sym['sys_call_table']+256*4) == self.sym['sys_set_tid_address']
        self.reset_pid(0)
        assert self.call('run_init_process', BASE) == 0
        before = [('INIT_TRY', 0), ('INIT_EXEC', 0)]
        self.busy = True
        self.call('e470s_pid1_tid')
        message(TOKENS[0][0])
        assert self.marks() == before
        self.busy = False
        assert self.call('sys_set_tid_address', 0) == 1
        self.call('e470s_pid1_tid')
        self.call('e470s_diag_mark', 27, 0)
        message(TOKENS[0][0], fail=True)
        assert self.marks()[-1] == ('PID1_MOUNT', 0)
        for token, label in TOKENS:
            message(token+b' text')
        before.extend([('U5_TID', 0), ('PID1_MOUNT', 0), ('U5_KMSG', 0)])
        assert self.marks() == before, self.marks()
        for token, label in TOKENS:
            message(token+(b'\n' if label != 'U5_MOUNT_IN' else b''))
            message(token)
            before.append((label, 0))
            assert self.marks() == before
        for target, tag_name in ((b'/system', 'MOUNT_SYSTEM'), (b'/data', 'MOUNT_DATA'),
                                 (b'/cache', 'MOUNT_CACHE')):
            self.u.mem_write(BASE+0x600, target+b'\0')
            self.call('e470s_diag_mount', BASE+0x600, 1 << 5, 0)  # remount
            assert self.marks() == before
            for rc in (-5, 0):
                self.call('e470s_diag_mount', BASE+0x600, 0, rc)
                before.append((tag_name, rc))
                assert self.marks() == before
        raw = bytes(self.u.mem_read(RING+8, self.word(RING+4)))
        tag = b'E470D1 3.10.84-e470s-dsi-boot6 id=00000005 I20C5_BUILD rc=0\n'
        if c6:
            tag = tag.replace(b'C5_BUILD', b'C6_BUILD')
        log = tag+raw+b'\nsbl1_ddr_init\n'+tag+raw
        lines = list(decode(log, first=True, c5=not c6, c6=c6))
        assert sum('U5_MOUNT_OUT' in x and not x.startswith('Last') for x in lines) == 1
        bad = (log.replace(b'C6_BUILD', b'C5_BUILD', 1) if c6 else
               log.replace(b'C5_BUILD', b'C4_BUILD', 1))
        skipped = list(decode(bad, first=True, c5=not c6, c6=c6))
        assert len(skipped) == 1 and skipped[0].startswith('No I20C%d_BUILD' % (6 if c6 else 5))


def main():
    p = argparse.ArgumentParser()
    for k in ('build', 'trial', 'previous', 'rollback'):
        p.add_argument(k, type=Path)
    args = p.parse_args()
    trial = args.trial.read_bytes()
    old = args.previous.read_bytes()
    fs, body = payload(trial)
    assert payload(old)[1] == payload(args.rollback.read_bytes())[1] == body
    assert parts(old)[1] == parts(trial)[1]
    assert b'androidboot.hardware=qcom' in trial[:2048]
    assert b'import /init.${ro.hardware}.rc' in fs['init.rc'][1].splitlines()
    assert b'import init.target.rc' in fs['init.qcom.rc'][1].splitlines()
    rc = fs['init.target.rc'][1]
    assert b'<6>'+TOKENS[0][0] in fs['init.rc'][1]
    assert rc.index(TOKENS[1][0]) < rc.index(b'mount_all fstab.qcom') < rc.index(TOKENS[2][0])
    loads = userspace(body)
    image = (args.build/'arch/arm/boot/Image').read_bytes()
    assert parts(trial)[0] == (args.build/'arch/arm/boot/zImage').read_bytes()
    c6 = b'I20C6_BUILD' in image
    assert c6 != (b'I20C5_BUILD' in image)
    print('C5/C6/3.4 init' if c6 else 'C4/C5/3.4 init', BODY_HASH, 'PT_LOADs', loads, 'SVC 256')
    a = Probe(args.build)
    trees = release_dtbs(trial)
    assert trees == release_dtbs(old)
    # The tested code path is shared. No peripheral model is implied.
    for chip, rev in sorted(trees):
        a.exec_cases()
        a.elf_cases(body, loads)
        a.user_cases(c6)
        print('PASS %08x r%02d shared ARM exec boundaries, PT_LOAD, PID 1, first session' % (chip, rev))


if __name__ == '__main__':
    if not __debug__:
        raise RuntimeError('assertions required')
    main()
