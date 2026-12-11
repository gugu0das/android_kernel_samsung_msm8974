#!/usr/bin/env python3
"""Execute the kernel's channel classifier as ARMv7 code with a simulated board ID."""
import argparse
import itertools
import os
from pathlib import Path
import re
import subprocess
import tempfile

from unicorn import Uc, UC_ARCH_ARM, UC_MODE_ARM
from unicorn.arm_const import (UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1,
                               UC_ARM_REG_R2, UC_ARM_REG_R3, UC_ARM_REG_SP)

ROOT = Path(__file__).resolve().parents[3]
NAMES = ["DATA", "DAL", "DAL0", "RPCCALL_QDSP", "RPCCALL_QDSP0", "RPCCALL_QDS", "DA"]
C_TEMPLATE = """
#include <stdbool.h>
struct smd_channel { const char *name; unsigned n, type; };
static unsigned board_id;
static int strncmp(const char *x, const char *y, unsigned length)
{
    for (; length; length--, x++, y++) {
        if (*x != *y) return (unsigned char)*x - (unsigned char)*y;
        if (!*x) return 0;
    }
    return 0;
}
static bool of_machine_is_compatible(const char *s)
{
    return board_id && !strncmp(s, "samsung,jactivelteskt", sizeof("samsung,jactivelteskt"));
}
static __attribute__((noreturn)) void unsupported(void) { for (;;) {} }
#define panic(...) unsupported()
CLASSIFIER
unsigned sample(unsigned name, unsigned channel, unsigned transfer, unsigned samsung)
{
    const char *const names[] = { NAMES };
    struct smd_channel ch = { names[name], channel, 0 };
    board_id = samsung;
    return smd_is_packet(&ch, transfer);
}
"""


def simulate(prefix, directory):
    src = (ROOT / "drivers/soc/qcom/smd.c").read_text()
    start = src.index("static bool smd_is_packet(")
    body = src[start:src.index("\n}", start) + 2]
    c = directory / "sample.c"
    c.write_text(C_TEMPLATE.replace("CLASSIFIER", body).replace(
        "NAMES", ", ".join(f'"{name}"' for name in NAMES)))
    elf, binary = directory / "sample.elf", directory / "sample.bin"
    subprocess.run([prefix + "gcc", "-march=armv7-a", "-marm", "-O2", "-ffreestanding",
                    "-fno-builtin", "-fno-stack-protector", "-nostdlib",
                    "-Wl,-Ttext=0x10000,-e,sample,--build-id=none", str(c), "-o", str(elf)],
                   check=True)
    symbols = subprocess.check_output([prefix + "nm", str(elf)], text=True)
    entry = int(re.search(r"^([0-9a-fA-F]+) T sample$", symbols, re.M)[1], 16)
    subprocess.run([prefix + "objcopy", "-O", "binary", str(elf), str(binary)], check=True)
    arm = Uc(UC_ARCH_ARM, UC_MODE_ARM)
    arm.mem_map(0x10000, 0x100000)
    arm.mem_write(0x10000, binary.read_bytes())
    arm.mem_map(0x200000, 0x10000)
    sentinel = 0xf0000
    count = 0
    for board, name, cid, transfer in itertools.product((0, 1), range(len(NAMES)), range(8), (0, 1, 2)):
        if not board and transfer == 0:
            continue
        args = (name, cid, transfer, board, 0x20fff0, sentinel)
        for reg, value in zip((UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3,
                               UC_ARM_REG_SP, UC_ARM_REG_LR), args):
            arm.reg_write(reg, value)
        arm.emu_start(entry, sentinel, count=20000)
        assert arm.reg_read(UC_ARM_REG_PC) == sentinel
        expected = (transfer == 2 if transfer else
                    not NAMES[name].startswith(("DAL", "RPCCALL_QDSP")) and (cid == 1 or cid > 4))
        assert arm.reg_read(UC_ARM_REG_R0) == int(expected), (board, NAMES[name], cid, transfer)
        count += 1
    print(f"PASS {count} ARMv7 SMD classifier cases across channel names, IDs, types and boards")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cross-prefix", default=os.getenv("CROSS_COMPILE", "arm-eabi-"))
    with tempfile.TemporaryDirectory() as temp:
        simulate(parser.parse_args().cross_prefix, Path(temp))
