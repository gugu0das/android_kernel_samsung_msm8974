"""Run a freestanding ARM build of a display regression case with its bus stubs."""
import os
from pathlib import Path
import re
import subprocess

from unicorn import Uc, UC_ARCH_ARM, UC_MODE_ARM
from unicorn.arm_const import UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_SP


def run(directory, body, instruction_limit=100000):
    directory = Path(directory)
    prefix = os.getenv("CROSS_COMPILE", "arm-eabi-")
    src, elf, raw = (directory / name for name in ("display.c", "display.elf", "display.bin"))
    src.write_text("""
#include <stdbool.h>
#include <stddef.h>
#define EIO 5
#define ENOMEM 12
#define EBUSY 16
#define ENODEV 19
#define EINVAL 22
static __attribute__((noreturn)) void failed(void) { for (;;) {} }
#define assert(expr) do { if (!(expr)) failed(); } while (0)
void *memcpy(void *dst, const void *src, size_t n)
{
    unsigned char *d = dst;
    const unsigned char *s = src;
    while (n--) *d++ = *s++;
    return dst;
}
void *memset(void *dst, int c, size_t n)
{
    unsigned char *d = dst;
    while (n--) *d++ = c;
    return dst;
}
""" + body)
    subprocess.run([prefix+"gcc", "-O0", "-std=gnu99", "-marm", "-march=armv7-a",
                    "-ffreestanding", "-fno-builtin", "-nostdlib", "-Wl,-Ttext=0x10000,-e,main",
                    str(src), "-lgcc", "-o", str(elf)], check=True)
    symbols = subprocess.check_output([prefix+"nm", str(elf)], text=True)
    entry = int(re.search(r"^([a-fA-F0-9]+) T main$", symbols, re.M)[1], 16)
    subprocess.run([prefix+"objcopy", "-O", "binary", str(elf), str(raw)], check=True)
    arm = Uc(UC_ARCH_ARM, UC_MODE_ARM)
    arm.mem_map(0x10000, 0x100000)
    arm.mem_write(0x10000, raw.read_bytes())
    arm.mem_map(0x200000, 0x10000)
    finish = 0xf0000
    arm.reg_write(UC_ARM_REG_SP, 0x20fff0)
    arm.reg_write(UC_ARM_REG_LR, finish)
    arm.emu_start(entry, finish, count=instruction_limit)
    assert arm.reg_read(UC_ARM_REG_PC) == finish and arm.reg_read(UC_ARM_REG_R0) == 0
