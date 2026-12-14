"""E470S ARM32 rotation-only SET, first request on a fresh mock fd."""

import json
import sys
from pathlib import Path
from struct import pack, pack_into, unpack_from

from check_magma_display import (
    BASE,
    CTL,
    DEV,
    END,
    INFO,
    MDP,
    MFD,
    MIX,
    OV,
    PANEL,
    TASK,
    USER,
    Display,
    boards,
    inputs,
)
from magma_rotator import first_set

LEGACY = 0xC2CC6D87
NATIVE = 0xC2D46D87
SESSION = 0x40000001
BUF = BASE + 0x44000
MANAGER = BASE + 0x50000
ROT = BASE + 0x54000
PIPE = BASE + 0x58000
ROT_ID = 0x40000000


def native(message):
    assert len(message) == 716
    return message[:76] + bytes(4) + message[76:] + bytes(4)


class Rotation(Display):
    def stubs(self):
        self.u.mem_map(USER, 4096)
        # Model the slab classes used by mdp_overlay and the rotator session.
        self.put(self.sym["kmalloc_caches"] + 40, BASE + 0x47000, BASE + 0x48000, BASE + 0x49000)
        self.put(((END - 4096 - 64) & ~8191) + 8, 0xBF000000, TASK)
        for name in (
            "printk",
            "__dynamic_pr_debug",
            "mutex_lock",
            "mutex_lock_interruptible",
            "mutex_unlock",
            "__wake_up",
        ):
            if name in self.sym:
                self.hook(name, lambda *_: 0)
        if not self.old:
            self.hook(
                "of_machine_is_compatible",
                lambda key, *_: int(self.string(key).encode() in self.machine.split(b"\0")),
            )
            self.hook(
                "of_device_is_compatible",
                lambda node, key, *_: int(
                    self.string(key).encode() in self.panel["compatible"].split(b"\0")
                ),
            )
            self.hook("of_get_property", self.prop)
            self.hook("mdss_dsi_panel_parse_display_timings", self.end_probe)
        self.initialising = False
        self.real = False
        self.have_rot = False

        def allocate(*args):
            if self.initialising:
                return MANAGER
            if self.entered:
                assert "validate" in self.events
                if self.real:
                    assert not self.have_rot
                    self.u.mem_write(ROT, bytes(8192))
                    self.have_rot = True
                    return ROT
                assert self.scenario == "session_alloc"
                self.events.append("session-alloc-failed")
                return 0
            assert not self.allocated
            if self.scenario == "nomem":
                return 0
            self.allocated = True
            self.u.mem_write(BUF, bytes(1024))
            return BUF

        for name in (
            "kmem_cache_alloc",
            "kmem_cache_alloc_trace",
            "__kmalloc",
            "__kmalloc_track_caller",
        ):
            if name in self.sym:
                self.hook(name, allocate)

        def free(addr, *_):
            if addr == ROT:
                assert self.have_rot
                self.have_rot = False
                return 0
            if addr:
                assert addr == BUF and self.allocated
                self.allocated = False
            return 0

        self.hook("kfree", free)

        def read(dst, src, n, _):
            assert src == USER and n == len(self.data)
            assert dst == BUF, (hex(dst), hex(BUF), self.allocated)
            self.events.append("in%d" % n)
            if self.scenario == "read":
                return n
            self.u.mem_write(dst, bytes(self.u.mem_read(src, n)))
            return 0

        def write(dst, src, n, _):
            assert dst == USER and n == len(self.data)
            self.events.append("out%d" % n)
            if self.scenario == "write":
                return n
            self.u.mem_write(dst, bytes(self.u.mem_read(src, n)))
            return 0

        self.hook("__copy_from_user", read)
        self.hook("__copy_to_user", write)

        def wait(which):
            def fn(*_):
                self.events.append(which)
                return -110 if self.scenario == "wait" else 0

            return fn

        self.hook("mdss_fb_pan_idle", wait("idle"))
        if "mdss_fb_wait_for_kickoff" in self.sym:
            self.hook("mdss_fb_wait_for_kickoff", wait("kickoff"))

        def setup(mfd, req, *_):
            assert mfd == MFD
            self.entered = True
            self.events.append("rot")
            exp = self.data if self.old or len(self.data) == 724 else native(self.data)
            assert bytes(self.u.mem_read(req, len(exp))) == exp
            if self.scenario == "session_alloc" or self.real:
                return None
            if self.scenario == "busy":
                return -16
            self.put(req + 72, SESSION)
            return 0

        self.hook("mdss_mdp_rotator_setup", setup)
        self.hook("mdss_mdp_overlay_req_check", lambda *_: self.events.append("validate"))
        if not self.old:
            for name in ("__mutex_init", "flush_work", "mdss_mdp_data_free"):
                self.hook(name, lambda *_: 0)
            self.hook("__alloc_workqueue_key", lambda *_: BASE + 0x60000)
            self.hook(
                "mdss_mdp_wb_mixer_alloc",
                lambda *_: 0 if self.scenario == "no_mixer" else BASE + 0x5C000,
            )
            self.hook("mdss_mdp_pipe_alloc_dma", lambda *_: PIPE)
            self.hook("mdss_mdp_pipe_destroy", lambda *_: self.events.append("pipe-free") or 0)
            self.hook("mdss_mdp_ctl_mixer_switch", lambda *_: BASE + 0x62000)
            self.hook(
                "mdss_mdp_wb_mixer_destroy", lambda *_: self.events.append("mixer-free") or 0
            )

            def unset(sid, *_):
                self.events.append("unset")
                self.unsets.append(sid)

            self.hook("mdss_mdp_rotator_unset", unset)

    def init_manager(self):
        self.put(self.sym["rot_mgr"], 0)
        self.u.mem_write(MANAGER, bytes(8192))
        self.u.mem_write(PIPE, bytes(8192))
        self.put(PIPE + self.a["mdss_mdp_pipe.mixer_left"], BASE + 0x5C000)
        self.put(BASE + 0x5C000 + self.a["mdss_mdp_mixer.ctl"], BASE + 0x62000)
        self.put(BASE + 0x62000 + self.a["mdss_mdp_ctl.mixer_left"], BASE + 0x5C000)
        self.initialising = True
        assert self.call("mdss_mdp_rot_mgr_init") == 0
        self.initialising = False
        assert self.word(self.sym["rot_mgr"]) == MANAGER
        self.proc = OV + self.a["mdss_overlay_private.rot_proc_list"]
        self.put(self.proc, self.proc, self.proc)
        self.real = True

    def empty(self):
        assert not self.have_rot
        for p in (MANAGER, self.proc):
            assert self.word(p) == p and self.word(p + 4) == p

    def send(self, cmd, data, scenario="ok", index=0, video=True, split=0, kickoff=0):
        a = self.a
        self.data = data
        self.events = []
        self.entered = False
        self.allocated = False
        self.scenario = scenario
        self.unsets = []
        self.u.mem_write(INFO, bytes(3 * 4096))
        self.u.mem_write(USER, data)
        ops = self.sym["mdss_fb_ops"]
        assert self.word(ops + a["fb_ops.fb_ioctl"]) == self.sym["mdss_fb_ioctl"]
        self.put(INFO + a["fb_info.fbops"], ops)
        self.put(INFO + a["fb_info.par"], MFD)
        self.put(INFO + a["fb_info.var"], 1080, 1920, 1080, 1920)
        self.put(self.fb("fbi"), INFO)
        self.put(self.fb("pdev"), DEV)
        self.put(DEV + a["platform_device.dev.platform_data"], PANEL)
        self.put(self.fb("mdp.ioctl_handler"), self.sym["mdss_mdp_overlay_ioctl_handler"])
        self.put(self.fb("mdp.private1"), OV)
        self.put(OV + a["mdss_overlay_private.ctl"], CTL)
        self.put(OV + a["mdss_overlay_private.mdata"], MDP)
        self.put(CTL + a["mdss_mdp_ctl.mixer_left"], MIX)
        self.u.mem_write(MIX + a["mdss_mdp_mixer.width"], pack("<H", 1080))
        self.put(self.fb("index"), index)
        self.put(self.fb("op_enable"), 1)
        self.put(self.fb("wait_for_kickoff"), kickoff)
        self.put(self.fb("panel_info"), PANEL)
        kind = a["video" if video else "cmd"]
        self.u.mem_write(self.fb("panel.type"), pack("<H", kind))
        self.put(self.pd("panel_info.type"), kind)
        self.put(self.fb("panel_power_on" if self.old else "panel_power_state"), a["power_on"])
        self.u.mem_write(self.fb("shutdown_pending"), bytes([scenario == "shutdown"]))
        if not self.old:
            self.put(self.fb("split_mode"), split)
            self.u.mem_write(
                self.pd("panel_info.dynamic_switch_pending"), bytes([scenario == "switch"])
            )
        rc = self.call("do_fb_ioctl", INFO, cmd, USER)
        assert not self.allocated and self.word(self.fb("ioctl_ref_cnt")) == 0
        response = bytes(self.u.mem_read(USER, len(data)))
        expect = bytearray(data)
        if rc == 0:
            pack_into("<I", expect, 72, ROT_ID if self.real else SESSION)
            if self.real and unpack_from("<I", data, 8)[0] == 2:
                pack_into("<I", expect, 8, 6)

        assert response == expect
        self.last = dict(cmd=hex(cmd), rc=rc, events=self.events)
        return rc, response


def check(driver, board, libs, fixed):
    d = driver
    d.select(board)
    logs = {}
    ok = fixed or d.old

    def send(cmd, req):
        d.req = req
        return d.send(cmd, req)

    result = first_set(libs, send)
    assert result["rc"] == (0 if ok else -38) and result["session"] == (SESSION if ok else 0), (
        result
    )
    logs["first"] = [result, d.last]

    def test(tag, cmd, request, rc, **kw):
        actual, _ = d.send(cmd, request, **kw)
        assert actual == rc, (tag, d.last, rc)
        logs[tag] = d.last

    if d.old:
        assert d.a["overlay_size"] == 716 and d.a["overlay_set"] == LEGACY
        return logs
    old = d.req
    new = native(old)
    for cmd, data, suf in [(NATIVE, new, "native"), (LEGACY, old, "R5")]:
        if cmd == LEGACY and not fixed:
            continue
        assert d.a["overlay_size"] == 724 and d.a["overlay_set"] == NATIVE
        for scenario, rc in [
            ("ok", 0),
            ("busy", -16),
            ("session_alloc", -12),
            ("nomem", -12),
            ("wait", -110),
            ("switch", -1),
            ("shutdown", -108),
        ]:
            test(suf + "-" + scenario, cmd, data, rc, scenario=scenario)
        for scenario, rc in [("ok", 0), ("wait", -110)]:
            test(suf + "-kick-" + scenario, cmd, data, rc, scenario=scenario, kickoff=1)
            assert d.events[0] == "kickoff"
        test(suf + "-retry", cmd, data, 0)
        control = bytearray(data)
        off = 76 if cmd == LEGACY else 80
        pack_into("<6I", control, off, 1, 2, 3, 4, 5, 6)
        if cmd == NATIVE:
            control[76] = 1
        test(suf + "-user-data", cmd, bytes(control), 0)
    for suf, cmd, data in [("native", NATIVE, new), ("R5", LEGACY, old)]:
        if cmd == LEGACY and not fixed:
            continue
        for scenario, rc in [("no_mixer", -16), ("ok", 0)]:
            d.init_manager()
            test(suf + "-setup-" + scenario, cmd, data, rc, scenario=scenario)
            assert "validate" in d.events
            if not rc:
                assert d.have_rot and d.word(ROT) == ROT_ID
                assert d.call("mdss_mdp_rotator_unset", ROT_ID) == 0
            d.empty()
            d.real = False
        d.init_manager()
        yuv = bytearray(data)
        pack_into("<I", yuv, 8, 2)
        test(suf + "-yuv90", cmd, bytes(yuv), 0)
        assert d.call("mdss_mdp_rotator_unset", ROT_ID) == 0
        d.empty()
        d.real = False
    # The control comparisons use the previous primary display and unrelated devices.
    for name, kw in [
        ("secondary", dict(index=1)),
        ("command", dict(video=False)),
        ("split", dict(split=1)),
    ]:
        test(name, LEGACY, old, -38, **kw)
        assert not d.entered
    for name, cmd in [("get", 0x82CC6D8C), ("direction", 0x42CC6D87), ("size", 0xC2D06D87)]:
        test(name, cmd, bytes((cmd >> 16) & 0x3FFF), -38)
        assert not d.entered
    machine, panel = board
    for name, other in [
        ("machine", (b"generic\x00", panel)),
        ("panel", (machine, dict(panel, compatible=b"generic\x00"))),
    ]:
        d.select(other, False)
        test(name, LEGACY, old, -38)
        assert not d.entered
        test(name + "-native", NATIVE, new, 0)
    d.select(board)
    plain = bytearray(old)
    pack_into("<I", plain, 64, 0)
    test("ordinary-layer", LEGACY, bytes(plain), -38)
    assert not d.entered
    if fixed:
        for scenario, rc in [("ok", 0), ("no_mixer", -16), ("wait", -110)]:
            d.init_manager()
            res = first_set(libs, lambda c, r: d.send(c, r, scenario))
            assert res["rc"] == rc and res["session"] == (0 if rc else ROT_ID)
            if not rc:
                assert d.call("mdss_mdp_rotator_unset", ROT_ID) == 0
            d.empty()
            d.real = False
            logs["R5-arm-" + scenario] = [res, d.last]
        d.init_manager()
        test("R5-read", LEGACY, old, -14, scenario="read")
        assert not d.entered
        d.empty()
        test("R5-write-new", LEGACY, old, -14, scenario="write")
        assert d.unsets == [ROT_ID]
        d.empty()
        d.init_manager()
        test("R5-create", LEGACY, old, 0)
        repeat = bytearray(old)
        pack_into("<I", repeat, 72, ROT_ID)
        test("R5-write-existing", LEGACY, bytes(repeat), -14, scenario="write")
        assert not d.unsets and d.have_rot
        test("R5-existing", LEGACY, bytes(repeat), 0)
        assert d.call("mdss_mdp_rotator_unset", ROT_ID) == 0
        d.empty()
        d.real = False
    return logs


if __name__ == "__main__":
    rom, bd, mode, img = sys.argv[1:]
    if not __debug__:
        raise RuntimeError("run without -O for ARM checks")
    assert mode in ("pre", "post", "s34", "base")
    libs = inputs(Path(rom))
    build = Path(bd)
    d = Rotation(build, {"pre": "fixed", "post": "fixed"}.get(mode, mode))
    out = {}
    for (chip, rev), board in boards(d.mode, build, None if img == "-" else Path(img)):
        out["%08x-r%02d" % (chip, rev)] = check(d, board, libs, mode == "post")
    print(json.dumps(out, indent=2))
