#!/usr/bin/env python3
"""E470S packed zImage regression, through the ARM branch to start_kernel.

Run with Python 3 and Unicorn 2.1.4, without -O. No device access. The
three controls are byte pinned. Only the two known head.S layouts are
supported. The simulated LK passes an unpatched DTB and synthetic R1.
"""
import argparse
import hashlib
import lzma
import struct
import zlib
from pathlib import Path

from unicorn import Uc, UC_ARCH_ARM, UC_MODE_ARM
from unicorn.arm_const import (UC_ARM_REG_R0, UC_ARM_REG_R9, UC_ARM_REG_PC,
                               UC_ARM_REG_CPSR, UC_ARM_REG_SP, UC_CPU_ARM_CORTEX_A15)

BASE, DT, RD, UART = 0x8000, 0x1e00000, 0x2000000, 0xf991e000
VIRT, MIDR, MACHINE = 0xc0000000, 0x512f06f0, 0xffffffff
CONTROLS = {
    'boot3': '37630649be9e1e9427cdc1d582b9ddaf78cfbd4aa553b8bea61bc24a4b01b670',
    'leeg': 'c033d6cfdcf75597ec8f4be83e49949d3116012af12fd7aacd200c175821115f',
    'twrp': '38b1a2cb86ead00b307fe8a364ce0dd6e91a7ba0a39a031cff4d363fc9585f4a',
}


def sha(data):
    return hashlib.sha256(data).hexdigest()


def word(data, off):
    return struct.unpack_from('<I', data, off)[0]


def parts(b):
    assert b[:8] == b'ANDROID!' and word(b, 36) == 2048 and word(b, 24) == 0
    assert (word(b, 12), word(b, 20), word(b, 32)) == (BASE, RD, DT)
    z = b[2048:2048 + word(b, 8)]
    rs = 2048 + ((len(z) + 2047) & ~2047)
    rd = b[rs:rs + word(b, 16)]
    ds = rs + ((len(rd) + 2047) & ~2047)
    q = b[ds:ds + word(b, 40)]
    assert len(q) == word(b, 40) and q[:4] == b'QCDT' and word(q, 8) == 4
    assert struct.unpack_from('<3I', z, 36) == (0x016f2818, 0, len(z))
    version = word(q, 4)
    assert version in (1, 2)
    entry = struct.Struct('<' + 'I' * (4 + version))
    tables = {}
    for i in range(4):
        e = entry.unpack_from(q, 12 + i * entry.size)
        offset, size = e[-2:]
        assert not any(e[2:-2]) and offset >= 2048 and not offset % 2048
        blob = q[offset:offset + size]
        magic, n = struct.unpack_from('>II', blob)
        assert magic == 0xd00dfeed and n <= len(blob) == size and not any(blob[n:])
        tables[e[:2]] = blob
    assert set(tables) == {(c, r) for c in (0x7e015201, 0xb8015201) for r in (0, 3)}
    assert BASE + len(z) < DT and DT + len(q) < RD and RD + len(rd) < 0x3000000
    print(f'zImage={len(z)} QCDTv{version}={len(q)} RD=[{RD:#x},{RD+len(rd):#x})')
    for key, blob in tables.items():
        print(f'  {key[0]:x}/r{key[1]:02} DT=[{DT:#x},{DT+len(blob):#x})')
    return z, rd, tables


def inflate(z, gzip):
    magic = b'\x1f\x8b\x08' if gzip else b'\xfd7zXZ\0'
    pos = 0
    while True:
        pos = z.find(magic, pos, 0x10000)
        if pos < 0:
            raise ValueError('no payload')
        try:
            dec = zlib.decompressobj(31) if gzip else lzma.LZMADecompressor()
            image = dec.decompress(z[pos:], 32 << 20)
            if dec.eof and b'Linux version ' in image:
                print('gzip' if gzip else 'XZ', hex(pos), sha(image))
                return image
        except (lzma.LZMAError, zlib.error):
            pass
        pos += 1


def runto(u, start, stop, timeout=10):
    u.emu_start(start, stop, timeout=timeout * 1000000)
    pc = u.reg_read(UC_ARM_REG_PC)
    assert pc == stop, (hex(pc), hex(stop))


def handoff(u, image):
    def reg(i):
        return u.reg_read(UC_ARM_REG_R0 + i)

    # Substitute just the MIDR read by the kernel, not the page tables or
    # processor dispatch. This is not a Krait implementation.
    mid = BASE + image.index(struct.pack('<I', 0xee109f10), 0, 0x50)
    runto(u, BASE, mid + 4)
    u.reg_write(UC_ARM_REG_R9, MIDR)
    runto(u, mid + 4, mid + 0x24)
    assert (reg(1), reg(2), reg(8), reg(9)) == (MACHINE, DT, 0, MIDR)
    assert BASE <= reg(10) < BASE + len(image)
    runto(u, mid + 0x24, mid + 0x38)
    pgd = bytes(u.mem_read(0x4000, 0x4000))
    switch = u.reg_read(UC_ARM_REG_SP)
    assert reg(4) & 0xffffc000 == 0x4000
    for p in (BASE, DT, switch - VIRT):
        assert word(pgd, ((VIRT + p) >> 20) * 4) & 0xfff00003 == (p & 0xfff00000) | 2
    runto(u, mid + 0x38, switch)
    sctlr = u.cpr_read(15, 0, 1, 0, 0, 0, False)
    ttbr = u.cpr_read(15, 0, 2, 0, 0, 0, False)
    assert sctlr & 1 and ttbr & 0xffffc000 == 0x4000
    # __mmap_switched: adr r3, __mmap_switched_data; ...; b start_kernel.
    st = switch - VIRT - BASE
    adr = word(image, st)
    assert adr & 0xffffff00 == 0xe28f3000
    off = st + 8 + (adr & 255)
    data = struct.unpack_from('<9I', image, off)
    jump = word(image, off - 4)
    assert jump >> 24 == 0xea and not jump & (1 << 23)
    start = VIRT + BASE + off + 4 + (jump & 0xffffff) * 4
    assert data[2] - VIRT == BASE + len(image) < data[3] - VIRT < DT
    runto(u, switch, start)
    saved = [word(u.mem_read(k - VIRT, 4), 0) for k in data[4:7]]
    assert saved == [MIDR, MACHINE, DT]
    print(f'SCTLR={sctlr:#x} TTBR0={ttbr:#x} switch={switch:#x} '
          f'start_kernel={start:#x} BSS_end={data[3]-VIRT:#x}', 'saved', *map(hex, saved))


def execute(z, rd, dt, image, mode):
    u = Uc(UC_ARCH_ARM, UC_MODE_ARM)
    u.ctl_set_cpu_model(UC_CPU_ARM_CORTEX_A15)
    u.mem_map(0, 0x3000000)
    u.mem_write(BASE, z)
    u.mem_write(DT, dt)
    u.mem_write(RD, rd)
    u.reg_write(UC_ARM_REG_CPSR, 0xd3)
    for i, value in enumerate((0, MACHINE, DT)):
        u.reg_write(UC_ARM_REG_R0 + i, value)
    reads, writes = [], []

    def read(cpu, offset, size, unused):
        reads.append(offset)
        if len(reads) >= 1025:
            cpu.emu_stop()
        if mode == 'delayed' and offset == 0xb4 and len(reads) > 6:
            return 128
        return 8 if mode == 'ready' and offset == 0xa4 else 0

    def write(cpu, offset, size, value, unused):
        writes.append((offset, value))

    if mode != 'unmapped':
        u.mmio_map(UART, 4096, read, None, write, None)

    def reg(i):
        return u.reg_read(UC_ARM_REG_R0 + i)

    # Stop at the in-place copy loop and at the relocated BL decompress_kernel.
    copy, call = {0xe10f9000: (0x148, 0x1dc), 0xe1a07001: (0xe8, 0x17c)}[word(z, 48)]
    runto(u, BASE, BASE + copy)
    src, end, dest, limit = reg(5), reg(6), reg(10), reg(9)
    assert reg(4) == BASE and end - src == limit - dest > 0
    assert BASE <= src < end <= BASE + len(z) + 32
    assert BASE + len(image) <= dest < limit < DT
    reloc = BASE + dest - src
    pc = reloc + call
    runto(u, BASE + copy, pc)
    assert (reg(0), reg(3)) == (BASE, MACHINE)
    assert limit <= reg(1) < reg(2) < DT and reg(2) - reg(1) == 65536
    print(f'{mode} copy [{src:#x},{end:#x}) -> [{dest:#x},{limit:#x}) '
          f'heap=[{reg(1):#x},{reg(2):#x}) inflate=[{BASE:#x},{BASE+len(image):#x})')
    if mode == 'stall':
        u.emu_start(pc, BASE, timeout=10000000)
        assert reads == [0xa4] + [0xb4] * 1024 and not writes
        assert u.reg_read(UC_ARM_REG_PC) == reloc + 0x8e8
        assert u.mem_read(BASE, len(z)) == z
        print(f'PASS BOOT3 reproduced 1024 TX polls at {reloc+0x8e8:#x}, no inflation')
        return
    runto(u, pc, BASE, 180)
    assert u.mem_read(BASE, len(image)) == image
    assert (reg(0), reg(1), reg(2)) == (0, MACHINE, DT)
    if mode in ('ready', 'delayed'):
        text = bytes(v for off, v in writes if off == 0x100)
        assert text.startswith(b'Uncompressing Linux') and b'booting the kernel' in text
        if mode == 'delayed':
            assert reads[:7] == [0xa4] + [0xb4] * 6
    else:
        assert not reads and not writes
    u.ctl_flush_tb()
    handoff(u, image)
    assert dt == u.mem_read(DT, len(dt)) and rd == u.mem_read(RD, len(rd))
    print('PASS ARM entry', mode, 'MMIO reads/writes', len(reads), len(writes))


def main():
    if not __debug__:
        raise RuntimeError('assertions required')
    parser = argparse.ArgumentParser(description=__doc__)
    for key in CONTROLS:
        parser.add_argument(key, type=Path)
    parser.add_argument('candidate', type=Path, nargs='?')
    args = parser.parse_args()
    for key, path in vars(args).items():
        if path is None:
            continue
        b = path.read_bytes()
        print(key, sha(b), flush=True)
        if key in CONTROLS:
            assert sha(b) == CONTROLS[key]
        z, rd, tables = parts(b)
        img = inflate(z, key in ('boot3', 'candidate'))
        dt = tables[0x7e015201, 3]
        if key == 'boot3':
            old_rd, old_tables = rd, tables
            for mode in ('stall', 'ready', 'delayed'):
                execute(z, rd, dt, img, mode)
        elif key == 'candidate':
            assert (rd, tables) == (old_rd, old_tables)
            assert any(b'Linux version 3.10.84-e470s-dsi-boot' + suffix + b' ' in img
                       for suffix in (b'4', b'5', b'6'))
            for (chip, rev), blob in sorted(tables.items()):
                print(f'testing {chip:x}/r{rev:02}')
                execute(z, rd, blob, img, 'unmapped' if rev == 0 else 'busy')
        else:
            execute(z, rd, dt, img, 'unmapped')


if __name__ == '__main__':
    main()
