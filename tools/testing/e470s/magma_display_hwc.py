"""R5 ARM32 local call-chain simulation only. No live file descriptors or system calls."""

from struct import pack, unpack_from
import sys
from hashlib import sha256
from unicorn import Uc, UC_ARCH_ARM, UC_MODE_ARM, UC_HOOK_CODE, UC_HOOK_INTR
from unicorn.arm_const import (
    UC_ARM_REG_R0,
    UC_ARM_REG_R1,
    UC_ARM_REG_R2,
    UC_ARM_REG_R4,
    UC_ARM_REG_R5,
    UC_ARM_REG_R6,
    UC_ARM_REG_R7,
    UC_ARM_REG_R8,
    UC_ARM_REG_LR,
    UC_ARM_REG_SP,
    UC_ARM_REG_PC,
)


def sha(data):
    return sha256(data).hexdigest()


H, L, C = 0x200000, 0x300000, 0x400000
B = 0x500000
T = C + 0xF000
P = C + 0x1200
R = C + 0x1400
G = C + 0x1800
U = C + 0x1C00
F = C + 0x2000
ERR = C + 0x2600
STOP = C + 0x2800


def load(u, b, addr):
    assert b[:6] == b"\x7fELF\1\1" and unpack_from("<H", b, 18)[0] == 40
    u.mem_map(addr, 0x90000)
    for i in range(unpack_from("<H", b, 44)[0]):
        typ, start, va, _, n, total = unpack_from("<6I", b, unpack_from("<I", b, 28)[0] + i * 32)
        if typ == 1:
            u.mem_write(addr + va, b[start : start + n])


def simulate(hwc, overlay, libc, d, dim, failure):
    no_roi = dim is None
    tag = d.mode
    ok = tag != "base" and not failure
    u = Uc(UC_ARCH_ARM, UC_MODE_ARM)
    load(u, hwc, H)
    load(u, overlay, L)
    load(u, libc, B)
    u.mem_map(C, 0x10000)

    def put(where, *v):
        u.mem_write(where, pack("<" + "I" * len(v), *v))

    def read(where):
        return unpack_from("<I", u.mem_read(where, 4))[0]

    def string(where):
        return bytes(u.mem_read(where, 150)).split(b"\0")[0].decode()

    def hook(addr, fn):
        def run(u, pc, length, _):
            args = [u.reg_read(UC_ARM_REG_R0 + i) for i in range(4)]
            val = fn(*args)
            if val is not None:
                u.reg_write(UC_ARM_REG_R0, val & 0xFFFFFFFF)
                u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))

        u.hook_add(UC_HOOK_CODE, run, begin=addr, end=addr)

    result = dict(
        build=tag,
        entry=("liboverlay fd only" if no_roi else "hwc_set display[0]"),
        ioctls=[],
        logs=[],
    )
    # Run the primary filename construction and open in initContext with a mock fd.
    u.reg_write(UC_ARM_REG_SP, T)
    u.reg_write(UC_ARM_REG_R6, T + 336)

    def snprintf(dst, n, fmt, index):
        assert string(fmt) == "/dev/graphics/fb%u" and index == 0
        s = (string(fmt) % index).encode()
        assert len(s) < n
        u.mem_write(dst, s + b"\0")
        return len(s)

    def op(path, flags, *_):
        assert string(path) == "/dev/graphics/fb0" and flags == 2
        result["mock_open"] = string(path)
        return 17

    hook(H + 0xA2A0, snprintf)
    hook(H + 0xA2AC, op)

    def execute(start, stop):
        try:
            u.emu_start(start | 1, stop, count=5000)
        except Exception:
            print(
                hex(u.reg_read(UC_ARM_REG_PC)),
                hex(u.reg_read(UC_ARM_REG_LR)),
                result,
                file=sys.stderr,
            )
            raise
        assert u.reg_read(UC_ARM_REG_PC) == stop, hex(u.reg_read(UC_ARM_REG_PC))

    execute(H + 0xF046, H + 0xF084)
    assert u.reg_read(UC_ARM_REG_R8) == 17
    # Skip resolution/refresh queries. Assume a successful initialisation; store the mock fd.
    u.reg_write(UC_ARM_REG_R4, C)
    execute(H + 0xF1AA, H + 0xF1AE)
    assert read(C + 216) == 17
    u.mem_write(C + 221, b"\x01")
    put(C + 768, *(dim or (0, 0, 0, 0)), 0)
    put(C + 1892, G)
    put(G, U)
    put(U + 8, F | 1)
    put(P, R)
    put(R + 16, 1)

    def bind(dst):
        def jump(*_):
            u.reg_write(UC_ARM_REG_PC, dst | 1)

        return jump

    hook(H + 0xA0F0, bind(L + 0x582C))
    hook(L + 0x4B88, bind(L + 0x582C))

    def fill(p, b, n, _):
        assert b == 0 and n == 184
        u.mem_write(p, bytes(n))
        return p

    hook(L + 0x4B58, fill)

    def ioctl(fd, cmd, ptr, _):
        assert fd == 17 and cmd == 0x40B86DA4
        size = (cmd >> 16) & 0x3FFF
        blob = bytes(u.mem_read(ptr, size))
        roi = (0, 0, 0, 0) if no_roi else dim
        assert blob == pack("<I", 1) + bytes(164) + pack("<4I", *roi)
        trace = d.run(cmd, blob, failure)
        result["ioctls"].append(dict(bytes=size, flags=1, roi=roi, trace=trace))
        return trace["rc"]

    # Run the R5 libc wrappers and errno conversion, modelling only the SVC boundary.
    hook(L + 0x4B64, bind(B + 0x47CBE))

    def syscall_plt(*_):
        u.reg_write(UC_ARM_REG_PC, B + 0x41248)

    hook(B + 0x1577C, syscall_plt)
    hook(B + 0x13C04, lambda *_: ERR)

    def emulate(u, number, _):
        assert (
            number == 2
            and u.reg_read(UC_ARM_REG_PC) == B + 0x41254
            and u.reg_read(UC_ARM_REG_R7) == 54
        )
        rc = ioctl(*(u.reg_read(UC_ARM_REG_R0 + n) for n in range(4)))
        u.reg_write(UC_ARM_REG_R0, rc & 0xFFFFFFFF)

    u.hook_add(UC_HOOK_INTR, emulate)
    hook(L + 0x4B70, lambda *_: ERR)

    def error(num, *_):
        result["errno"] = num
        u.mem_write(ERR + 16, b"mock error\0")
        return ERR + 16

    hook(L + 0x4B7C, error)

    def log(level, mod, fmt, _):
        result["logs"].append([string(mod), string(fmt)])
        return 0

    hook(L + 0x4A8C, log)
    hook(H + 0x9F28, log)
    hook(H + 0xB66C, lambda *_: 0)
    hook(F, lambda *_: 1)
    hook(H + 0xA0E4, lambda *_: 0)
    hook(H + 0xA0FC, lambda *_: 0)
    hook(H + 0xBAA8, lambda *_: 0)
    u.reg_write(UC_ARM_REG_SP, T)
    u.reg_write(UC_ARM_REG_LR, STOP | 1)
    if no_roi:
        u.reg_write(UC_ARM_REG_R0, C + 216)
        execute(L + 0x58AC, STOP)
        result["wrapper_bool"] = u.reg_read(UC_ARM_REG_R0)
    else:
        u.reg_write(UC_ARM_REG_R0, C)
        u.reg_write(UC_ARM_REG_R1, 1)
        u.reg_write(UC_ARM_REG_R2, P)

        def boolean(v, *_):
            result["wrapper_bool"] = v

        hook(H + 0xBEE4, boolean)
        execute(H + 0xBD74, H + 0xC020)
        result["primary_status_before_epilogue"] = unpack_from(
            "<i", pack("<I", u.reg_read(UC_ARM_REG_R5))
        )[0]
        assert result["primary_status_before_epilogue"] == (0 if ok else -1)
    assert len(result["ioctls"]) == 1
    assert result["wrapper_bool"] == int(ok)
    assert len(result["logs"]) == (0 if ok else (2 if no_roi else 3))
    if not ok:
        assert result["errno"] == (38 if tag == "base" else 5)
    else:
        assert result["ioctls"][0]["trace"]["queued"] == 1
    return result


def inputs(rom):
    common = rom / "system/lib"
    hw = rom / "nxteam/device/e470_gugu0das/system/lib/hw"
    for name in ("hwcomposer.msm8974.so", "gralloc.msm8974.so"):
        assert (hw / name).read_bytes() == (common / "hw" / name).read_bytes()
    hwc = (hw / "hwcomposer.msm8974.so").read_bytes()
    ol = (common / "liboverlay.so").read_bytes()
    assert sha(hwc) == "93bf84a4953e412bc6fa07cf49f32bed5679bd8e87c94fda14ef6753e637e61b"
    assert sha(ol) == "35337da335526ce2517ac1de769d04033884aa9bf161ea27bbee074ee2671ca7"
    assert unpack_from("<I", hwc, 0xF234)[0] == 0x40946DA6
    libc = (common / "libc.so").read_bytes()
    assert sha(libc) == "9f132d5033a66d9c534b76a3ca86cb562f9156cffc0ec9ccb39208e875c6067e"
    return hwc, ol, libc
