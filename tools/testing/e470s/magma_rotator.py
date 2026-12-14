"""Emulate R5 MdssRot init and first SET through libc. All FDs and devices are local models."""

from struct import pack, unpack_from

from magma_display_hwc import ERR, STOP, B, C, L, T, load
from unicorn import UC_ARCH_ARM, UC_HOOK_CODE, UC_HOOK_INTR, UC_MODE_ARM, Uc
from unicorn.arm_const import (
    UC_ARM_REG_LR,
    UC_ARM_REG_PC,
    UC_ARM_REG_R0,
    UC_ARM_REG_R7,
    UC_ARM_REG_SP,
)


def first_set(libs, submit):
    _, overlay, libc = libs
    u = Uc(UC_ARCH_ARM, UC_MODE_ARM)
    load(u, overlay, L)
    load(u, libc, B)
    u.mem_map(C, 0x10000)
    obj, src, meta, cleanup = C + 0x4000, C + 0x5000, C + 0x5400, C + 0x5800
    obs = dict(opened=[], commands=[], reset=[], cleanup=0)

    def put(p, *xs):
        u.mem_write(p, pack("<" + "I" * len(xs), *xs))

    def word(p):
        return unpack_from("<I", u.mem_read(p, 4))[0]

    def text(p):
        return bytes(u.mem_read(p, 80)).split(b"\0")[0]

    def hook(p, fn):
        def cb(u, pc, n, _):
            val = fn(*(u.reg_read(UC_ARM_REG_R0 + i) for i in range(4)))
            if val is not None:
                u.reg_write(UC_ARM_REG_R0, val & 0xFFFFFFFF)
                u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))

        u.hook_add(UC_HOOK_CODE, cb, begin=p, end=p)

    def run(off, *args):
        u.reg_write(UC_ARM_REG_SP, T)
        u.reg_write(UC_ARM_REG_LR, STOP | 1)
        for i, v in enumerate(args):
            u.reg_write(UC_ARM_REG_R0 + i, v)
        u.emu_start((L + off) | 1, STOP, count=3000)
        assert u.reg_read(UC_ARM_REG_PC) == STOP
        return u.reg_read(UC_ARM_REG_R0)

    def fill(p, b, n, _):
        assert b == 0 and n in (64, 716, 104, 8)
        if p == obj + 52:
            obs["reset"].append(n)
        u.mem_write(p, bytes(n))
        return p

    def name(dst, n, fmt, index):
        assert text(fmt) == b"/dev/graphics/fb%u" and index == 0 and n == 64
        path = text(fmt) % index
        u.mem_write(dst, path + b"\0")
        return len(path)

    def op(path, flags, *_):
        assert flags == 2 and text(path) == b"/dev/graphics/fb0"
        obs["opened"].append(text(path).decode())
        return 19

    def copy(dst, p, n, _):
        data = text(p)
        assert len(data) < n
        u.mem_write(dst, data + b"\0")
        return len(data)

    def reset(*_):
        obs["cleanup"] += 1
        return 0

    def svc(u, number, _):
        assert (
            number == 2
            and u.reg_read(UC_ARM_REG_PC) == B + 0x41254
            and u.reg_read(UC_ARM_REG_R7) == 54
        )
        fd, cmd, p = [u.reg_read(UC_ARM_REG_R0 + i) for i in range(3)]
        assert fd == 19 and p == obj + 52 and cmd == 0xC2CC6D87
        obs["commands"].append(hex(cmd))
        req = bytes(u.mem_read(p, 716))
        assert unpack_from("<3I", req) == (640, 480, 13)
        assert unpack_from("<4I", req, 12) == (0, 0, 640, 480)
        assert unpack_from("<4I", req, 28) == (0, 0, 480, 640)
        assert word(p + 64) == 0x84 and word(p + 72) == 0xFFFFFFFF
        obs["flags"] = hex(word(p + 64))
        assert req[76:] == bytes(640)
        rc, response = submit(cmd, req)
        assert len(response) == 716
        u.mem_write(p, response)
        u.reg_write(UC_ARM_REG_R0, rc & 0xFFFFFFFF)
        obs["rc"] = rc

    # Resolve the two fbPath relocations and supply the mock process' TLS state.
    assert word(L + 0xEA38) == 0xB6EC
    put(L + 0xECE4, L + 0xEA38)
    put(L + 0xEA38, L + 0xB6EC)
    put(L + 0xECC0, meta + 0x90)
    put(meta + 0x90, 0x942C8A)
    # MDPVersion is already initialised to 500 in this test.
    for op_pc, literal, dst in [
        (0x741A, 0x7450, meta + 32),
        (0x7424, 0x7454, meta),
        (0x60BC, 0x6120, meta + 32),
        (0x60C6, 0x6124, meta),
    ]:
        place = L + op_pc + 4 + word(L + literal)
        assert L + 0xEA38 <= place < L + 0xF000
        put(place, dst)
    put(meta, meta + 64)
    put(meta + 68, 500)
    put(obj, meta + 256)
    put(meta + 256 + 56, cleanup | 1)
    hook(cleanup, reset)
    for off, fn in [
        (0x4C18, lambda *_: 0),
        (0x4C30, lambda *_: 0),
        (0x4B58, fill),
        (0x4AD4, name),
        (0x4C78, op),
        (0x4CF0, copy),
        (0x4B70, lambda *_: ERR),
        (0x4A8C, lambda *_: 0),
        (0x4B7C, lambda *_: ERR + 16),
    ]:
        hook(L + off, fn)
    for p, q in [
        (L + 0x4D5C, L + 0x60B5),
        (L + 0x502C, L + 0x844B),
        (L + 0x5038, L + 0x8521),
        (L + 0x4B64, B + 0x47CBF),
        (B + 0x1577C, B + 0x41248),
    ]:
        hook(p, lambda *_, target=q: u.reg_write(UC_ARM_REG_PC, target))
    hook(B + 0x13C04, lambda *_: ERR)
    u.hook_add(UC_HOOK_INTR, svc)
    assert run(0x7414) == 1
    run(0x86E0, obj)
    assert run(0x8478, obj) == 1 and word(obj + 876) == 19
    put(src, 640, 480, 13, 0, 0, 640, 480, 0, 4)
    run(0x80BE, obj, src)
    run(0x80CC, obj, src + 12)
    run(0x80EC, obj, src + 28)
    run(0x8452, obj, src + 32)
    obs["ok"] = run(0x853C, obj)
    obs["errno"] = word(ERR)
    obs["session"] = word(obj + 768)
    assert (
        len(obs["commands"]) == 1
        and obs["opened"] == ["/dev/graphics/fb0"]
        and obs["reset"] == [716]
    )
    assert obs["ok"] == int(obs["rc"] == 0) and obs["errno"] == -obs["rc"]
    assert obs["cleanup"] == int(obs["rc"] != 0)
    return obs
