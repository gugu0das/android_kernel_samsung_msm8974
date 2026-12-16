#!/usr/bin/env python3
"""Pinned ARM /init register handoff on LeeG 3.4 and INT51.

Two linked instruction slices share the pt_regs made by start_thread.
Stand in for the successful exec call chain between them. No MMU, VFS,
real scheduling, board I/O or user-mode register seeding by the host.
"""
import argparse
import json
from pathlib import Path
import struct

from unicorn import Uc, UC_ARCH_ARM, UC_MODE_ARM, UC_HOOK_CODE
from unicorn.arm_const import (
    UC_CPU_ARM_CORTEX_A15, UC_ARM_REG_CPSR, UC_ARM_REG_LR, UC_ARM_REG_PC,
    UC_ARM_REG_R0, UC_ARM_REG_R3, UC_ARM_REG_R5, UC_ARM_REG_R6, UC_ARM_REG_R7, UC_ARM_REG_R8,
    UC_ARM_REG_R9, UC_ARM_REG_R10, UC_ARM_REG_R11, UC_ARM_REG_SP,
)

from check_arm_entry import CONTROLS, inflate, sha
from check_driver_image import parts
from check_pid1 import payload

TEXT = 0xc0008000
TI = 0xd0000000
TASK, BPRM = TI + 0x4000, TI + 0x8000
FRAME = TI + 8192 - 8 - 72
RESCHED = 1 << 1
LEEG_RAW = 'd2b5317a94f89c60e2d518cbfd2c30cd9e67ed004ed3ee86b8e1353afac96630'


def trial(raw, body, old, usp, pending, linked=None):
    # Offsets in the two exact linked ARM payloads. The kernel's load_elf_binary
    # frame, task, post-elf_set_personality state and user stack are fixtures.
    entry = struct.unpack_from('<I', body, 24)[0]
    assert entry == 0x8cdc and body[entry-0x8000:entry-0x8000+4] == bytes.fromhex('00482de9')
    assert struct.unpack_from('<I', body, 36)[0] >> 24 == 5
    vm = Uc(UC_ARCH_ARM, UC_MODE_ARM)
    vm.ctl_set_cpu_model(UC_CPU_ARM_CORTEX_A15)
    vm.mem_map(TEXT, (len(raw) + 4095) & ~4095)
    vm.mem_write(TEXT, raw)
    vm.mem_map(TI, 0x10000)
    vm.mem_map(0x8000, 4096)
    vm.mem_write(0x8000, body[:4096])
    vm.mem_map(usp - 4096, 8192)
    vm.mem_write(usp - 32, b'\xa5' * 32)
    vm.mem_write(usp, struct.pack('<4I', 1, usp + 64, 0, 0))
    vm.mem_write(usp + 64, b'/init\0')
    read, write = vm.reg_read, vm.reg_write
    trace = []

    def put(addr, value):
        vm.mem_write(addr, struct.pack('<I', value))

    def execute(start, end):
        vm.emu_start(start, end, count=2048)
        assert read(UC_ARM_REG_PC) == end, (hex(start), hex(read(UC_ARM_REG_PC)))

    def observe(cpu, addr, size, label):
        trace.append(label)
        if label == 'return':
            assert read(UC_ARM_REG_R9) == TI and read(UC_ARM_REG_SP) == FRAME
            assert bytes(cpu.mem_read(FRAME, 72)) == expected
        elif label == 'entry':
            assert read(UC_ARM_REG_CPSR) == 0x10 and read(UC_ARM_REG_SP) == usp
            assert not read(UC_ARM_REG_LR) and not read(UC_ARM_REG_R0)

    def watch(addr, label):
        vm.hook_add(UC_HOOK_CODE, observe, label, begin=addr, end=addr)

    write(UC_ARM_REG_CPSR, 0x13)  # SVC
    put(TI, RESCHED if pending else 0)
    put(TI + 12, TASK)
    put(TASK + (548 if old else 564), 0x800000)  # ADDR_LIMIT_32BIT
    put(BPRM + 140, usp)
    put(0xc1118458 if old else 0xc116c410, 4)  # HWCAP_THUMB, even e_entry
    ret = 0xc0105ce0 if old else 0xc0105f7c
    schedule = 0xc0a185e0 if old else 0xc0a7737c
    if linked is not None:
        assert not old
        for name, addr in [('elf_hwcap', 0xc116c410), ('ret_to_user', ret),
                           ('work_pending', 0xc0105f5c), ('ret_from_fork', 0xc0105fac),
                           ('do_work_pending', 0xc01093ec)]:
            assert linked[name] == addr
        schedule = linked['schedule']
    watch(ret, 'return')
    watch(0xc0105cb4 if old else 0xc0105f5c, 'work')
    watch(ret + 0x10, 'restore')
    watch(entry, 'entry')
    ksp = TI + 0x1900
    if old:
        # kernel_execve builds a temporary register frame on its own stack.
        write(UC_ARM_REG_SP, TI + 0x1e00)
        execute(0xc0109918, 0xc0264fa4)  # stop on the call to do_execve
        frame, resume = read(UC_ARM_REG_R3), read(UC_ARM_REG_LR)
        assert frame == read(UC_ARM_REG_SP) == read(UC_ARM_REG_R5) == TI + 0x1d98
        assert resume == 0xc0109950
        put(ksp + 44, frame)
        write(UC_ARM_REG_R10, TI)
        write(UC_ARM_REG_R8, entry)
        start, end = 0xc02a0070, 0xc02a00dc  # load_elf_binary + 0xfd8 .. +0x1044
    else:
        # current_pt_regs() is derived from a saved kernel stack address.
        frame, resume = FRAME, 0xc0105fc0  # ret_from_fork after kernel_init
        put(ksp + 64, ksp)
        put(ksp + 16, entry)
        put(ksp + 36, 1)  # PID 1 diagnostic enabled
        write(UC_ARM_REG_R7, TI)
        start, end = 0xc0244448, 0xc03e3a7c  # +0x1114 to E5_REGS call, not persistence
        if linked is not None:
            start = linked['load_elf_binary'] + 0x1114
            end = linked['e470s_diag_step']
    vm.mem_write(frame, b'\xa5' * 72)
    write(UC_ARM_REG_R6, BPRM)
    write(UC_ARM_REG_SP, ksp)
    execute(start, end)
    expected = struct.pack('<18I', *([0] * 13), usp, 0, entry, 0x10, 0)
    assert bytes(vm.mem_read(frame, 72)) == expected
    if not old:
        assert bytes(vm.mem_read(read(UC_ARM_REG_R0), 8)) == b'E5_REGS\0'

    # Model the intervening successful return. Neither frame contents nor
    # user PC, SP or CPSR are supplied here. 3.4 must execute its memmove.
    write(UC_ARM_REG_SP, frame)
    write(UC_ARM_REG_R0, 0)
    if old:
        assert read(UC_ARM_REG_R5) == frame
        watch(0xc0193984, 'copy')
    else:
        watch(0xc01093ec, 'pending')
    prefix = ['copy', 'return'] if old else ['return']
    execute(resume, schedule if pending else entry + 12)
    if pending:
        assert trace == prefix + (['work'] if old else ['work', 'pending'])
        assert read(UC_ARM_REG_CPSR) & 0x1f == 0x13
        assert bytes(vm.mem_read(usp - 32, 32)) == b'\xa5' * 32
    else:
        assert trace == prefix + ['restore', 'entry']
        assert read(UC_ARM_REG_SP) == usp - 24 and read(UC_ARM_REG_R11) == usp - 4
        assert bytes(vm.mem_read(usp - 8, 8)) == bytes(8)
        assert read(UC_ARM_REG_CPSR) == 0x10
    return trace


def run(boot, old):
    pins = json.loads(Path(__file__).with_name('vboard_int51.json').read_bytes())
    if sha(boot) != (CONTROLS['leeg'] if old else pins['boot']):
        raise ValueError('wrong 3.4 or INT51 boot image')
    raw = inflate(parts(boot)[0], not old)
    assert sha(raw) == (LEEG_RAW if old else pins['image'])
    body = payload(boot)[1]
    for usp in (0x700fe000, 0x706ab000):
        for pending in (False, True):
            trace = trial(raw, body, old, usp, pending)
            print('PASS', '3.4' if old else 'INT51', hex(usp), trace,
                  'schedule entry' if pending else 'user PC 0x8cdc -> 0x8ce8')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('leeg', type=Path)
    parser.add_argument('int51', type=Path)
    args = parser.parse_args()
    if not __debug__:
        parser.error('assertions required')
    run(args.leeg.read_bytes(), True)
    run(args.int51.read_bytes(), False)
