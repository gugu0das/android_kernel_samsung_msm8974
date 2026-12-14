#!/usr/bin/env python3
"""Replay Samsung / MagMa display commits against ARM Kbuild outputs. No devices."""

import json
import shlex
import subprocess
import sys
import tempfile
from pathlib import Path
from struct import pack, pack_into, unpack_from
from magma_display_hwc import inputs, simulate

from unicorn.arm_const import UC_ARM_REG_LR
from check_driver_image import Tree, cells, release_dtbs
from check_jactive_leds import Probe
from check_ssr_probe import BASE, END, Driver

OLD, NEW = 0x40B86DA4, 0x40C86DA4
EMPTY, FULL, PART = (0, 0, 0, 0), (0, 0, 1080, 1920), (24, 64, 256, 96)
USER = 0x100000
INFO, MFD, DEV, CTRL, TASK, NODE, STRING, CTL, MIX, BUF, PRE = (
    BASE + n * 4096 for n in (1, 2, 5, 6, 8, 10, 11, 12, 14, 16, 17)
)
PANEL = CTRL + 512
OV, MDP, UTIL, ATTACH = (BASE + n * 4096 for n in (20, 24, 28, 30))


def measure(build, mode):
    """Use the driver's own ARM include paths and configuration."""
    old = mode == "s34"
    cmd = (build / "drivers/video/msm/mdss/.mdss_fb.o.cmd").read_text().splitlines()[0]
    args = shlex.split(cmd.split(":=", 1)[1])
    source = Path(args[-1])
    assert source.name == "mdss_fb.c"
    flags, take = [], False
    for arg in args:
        if take or arg.startswith(
            ("-I", "-D", "-m", "-nostdinc", "-std=", "-fshort-enums", "-fno-short-enums")
        ):
            flags.append(arg)
            take = False
        elif arg in ("-include", "-isystem"):
            flags.append(arg)
            take = True
    fields = dict(
        overlay_size="sizeof(struct mdp_overlay)",
        overlay_set="MSMFB_OVERLAY_SET",
        commit="MSMFB_DISPLAY_COMMIT",
        size="sizeof(struct mdp_display_commit)",
        video="MIPI_VIDEO_PANEL",
        cmd="MIPI_CMD_PANEL",
        power_on="1" if old else "MDSS_PANEL_POWER_ON",
    )
    groups = {
        "fb_info": "par fbops var",
        "fb_ops": "fb_ioctl",
        "msm_fb_data_type": (
            "index fbi wait_for_kickoff panel.type panel_info pdev mdp.ioctl_handler "
            "op_enable ioctl_ref_cnt msm_fb_backup.disp_commit "
            "commits_pending shutdown_pending"
        ),
        "platform_device": "dev.platform_data",
        "mdss_panel_data": "panel_info.type panel_info.partial_update_enabled",
        "mdss_mdp_ctl": "panel_data mixer_left roi",
        "mdss_mdp_mixer": "width height",
        "mdp_display_commit": "flags wait_for_finish var " + ("roi" if old else "l_roi r_roi"),
    }
    groups["msm_fb_data_type"] += " mdp.private1"
    groups["mdss_overlay_private"] = "ctl mdata pipes_used rot_proc_list"
    if old:
        groups["msm_fb_data_type"] += " panel_power_on"
    else:
        groups["msm_fb_data_type"] += " panel_power_state split_mode mdp.pre_commit_fnc"
        groups["mdss_mdp_pipe"] = "mixer_left"
        groups["mdss_mdp_mixer"] += " ctl"
        groups["mdss_panel_data"] += " defer_splash_kickoff panel_info.dynamic_switch_pending"
        groups["mdss_dsi_ctrl_pdata"] = "panel_data"
        groups["mdss_util_intf"] = "iommu_ctrl"
        groups["mdss_data_type"] = "mdss_util"
        if mode == "fixed":
            groups["mdss_panel_data"] += " legacy_single_roi"
    for cls, names in groups.items():
        for name in names.split():
            fields[cls + "." + name] = "__builtin_offsetof(struct " + cls + ", " + name + ")"
    text = source.read_text().split('#include "mdss_fb.h"')[0] + '#include "mdss_mdp.h"\n'
    if not old:
        text += '#include "mdss_dsi.h"\n'
    text += 'const unsigned int layout[] __attribute__((section(".abi")))={'
    text += ",\n".join(fields.values()) + "};\n"
    with tempfile.TemporaryDirectory() as tmp:
        obj, raw = Path(tmp) / "mdss.o", Path(tmp) / "abi"
        subprocess.run(
            [
                "arm-eabi-gcc",
                *flags,
                "-O2",
                "-I" + str(source.parent),
                "-x",
                "c",
                "-c",
                "-",
                "-o",
                str(obj),
            ],
            cwd=build,
            input=text,
            text=True,
            check=True,
        )
        subprocess.run(["arm-eabi-objcopy", "-j", ".abi", "-O", "binary", obj, raw], check=True)
        a = dict(zip(fields, unpack_from("<" + "I" * len(fields), raw.read_bytes())))
    assert (a["size"], a["commit"]) == ((184, OLD) if old else (200, NEW))
    names = ["flags", "wait_for_finish", "var"] + (["roi"] if old else ["l_roi", "r_roi"])
    assert [a["mdp_display_commit." + n] for n in names] == [0, 4, 8, 168, 184][: len(names)]
    return a


def boards(mode, build, image):
    if mode == "fixed" or not image:
        trees = {}
        for rev in (0, 3):
            file = build / ("arch/arm/boot/dts/qcom/msm8974-sec-jactive-r%02d.dtb" % rev)
            raw = file.read_bytes()
            ids = cells(Tree(raw).nodes["/"]["qcom,msm-id"])
            assert ids == (0x7E015201, rev, 0, 0xB8015201, rev, 0)
            for chip in ids[::3]:
                trees[chip, rev] = raw
    else:
        trees = release_dtbs(image.read_bytes())
    assert sorted(trees) == [(c, r) for c in (0x7E015201, 0xB8015201) for r in (0, 3)]
    for key, data in sorted(trees.items()):
        tree = Tree(data)
        dsi = tree.unique("qcom,mdss_dsi@fd922800")
        panel = tree.ref(dsi["qcom,dsi-pref-prim-pan"])
        assert "qcom,partial-update-enabled" not in panel
        if mode == "s34":
            assert cells(panel["qcom,mdss-pan-res"]) == FULL[2:]
            assert b"video mode" in panel["label"] and b"S6D6FA0" in panel["label"]
        else:
            tree.active(tree.handles[dsi["qcom,dsi-pref-prim-pan"]])
            tree.active(tree.handles[dsi["qcom,mdss-fb-map"]])
            assert panel["compatible"] == b"samsung,e470s-s6d6fa0\0"
            assert tree.nodes["/"]["compatible"].split(b"\0")[0] == b"samsung,jactivelteskt"
            assert panel["qcom,mdss-dsi-panel-type"] == b"dsi_video_mode\0"
            assert (
                tuple(cells(panel["qcom,mdss-dsi-panel-" + n])[0] for n in ("width", "height"))
                == FULL[2:]
            )
            assert cells(tree.ref(dsi["qcom,mdss-mdp"])["qcom,max-mixer-width"])[0] >= FULL[2]
        yield key, (tree.nodes["/"]["compatible"], panel)


def payload(cmd, roi=FULL, right=EMPTY, wait=0):
    data = bytearray(184 if cmd == OLD else 200)
    pack_into("<6I", data, 0, 1, wait, 1080, 1920, 1080, 1920)
    pack_into("<4I", data, 168, *roi)
    if cmd == NEW:
        pack_into("<4I", data, 184, *right)
    return bytes(data)


class Display(Driver):
    """Run do_fb_ioctl through real pan validation and backup, with idle devices."""

    call = Probe.call

    def __init__(self, build, mode):
        self.mode = mode
        self.a = measure(build, mode)
        self.old = mode == "s34"
        super().__init__(build)

    def fb(self, field):
        return MFD + self.a["msm_fb_data_type." + field]

    def pd(self, field):
        return PANEL + self.a["mdss_panel_data." + field]

    def stubs(self):
        self.u.mem_map(USER, 4096)
        self.put(((END - 4096 - 64) & ~8191) + 8, 0xBF000000, TASK)
        for name in ("printk", "__dynamic_pr_debug", "mutex_lock", "mutex_unlock", "__wake_up"):
            if name in self.sym:
                self.hook(name, lambda *_: 0)

        def free(p, *_):
            assert not p
            return 0

        def copy(dst, src, n, _):
            assert src == USER and n == len(self.request)
            self.seen.append("copy" + str(n))
            if self.failure == "copy":
                return 4
            self.u.mem_write(dst, bytes(self.u.mem_read(src, n)))
            return 0

        def idle(*_):
            self.seen.append("idle")
            if self.failure == "idle" or (self.failure == "finish" and "pre" in self.seen):
                return -110
            return 0

        def pre(mfd, *_):
            assert mfd == MFD
            self.seen.append("pre")
            return -5 if self.failure == "pre" else 0

        def pan(info, ptr, *_):
            assert info == INFO
            self.seen.append("pan")
            assert bytes(self.u.mem_read(ptr, self.a["size"])) == self.expected

        def roi_boundary(ctl, l_roi, r_roi, _):
            assert ctl == CTL
            if self.old:
                assert bytes(self.u.mem_read(l_roi, 184)) == self.expected
            else:
                assert unpack_from("<4H", self.u.mem_read(l_roi, 8)) == FULL
            self.roi_entered = True
            # End the isolated overlay run as soon as the real set_roi returns.
            self.u.reg_write(UC_ARM_REG_LR, END)

        self.hook("mdss_mdp_set_roi", roi_boundary)
        for name in ("mdss_mdp_overlay_start", "mdss_mdp_ctl_notify", "mdss_mdp_clk_ctrl"):
            self.hook(name, lambda *_: 0)
        self.sym["mock_attach"] = ATTACH
        self.hook("mock_attach", lambda *_: 0)
        self.sym["fake_pre"] = PRE
        self.hook("fake_pre", pre)
        self.hook("kfree", free)
        self.hook("__copy_from_user", copy)
        self.hook("mdss_fb_pan_idle", idle)
        self.hook("mdss_fb_pan_display_ex", pan)
        self.hook("mdss_mdp_overlay_ioctl_handler", lambda *_: self.seen.append("fallback"))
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

    def prop(self, node, key, length, _):
        assert node == NODE
        data = self.panel[self.string(key)]
        if length:
            self.put(length, len(data))
        ptr = STRING if len(data) != 256 else STRING + 512
        self.u.mem_write(ptr, data)
        return ptr

    def end_probe(self, *_):
        self.checked = True
        return -22  # Stop at the boundary before timing and hardware configuration.

    def select(self, board, matched=True):
        self.u.mem_write(CTRL, bytes(8192))
        if self.old:
            return
        self.machine, self.panel = board
        self.checked = False
        ctrl = PANEL - self.a["mdss_dsi_ctrl_pdata.panel_data"]
        assert self.call("mdss_dsi_panel_init", NODE, ctrl, 0) == -22 and self.checked
        assert self.u.mem_read(self.pd("defer_splash_kickoff"), 1)[0] == matched
        if self.mode == "fixed":
            assert self.u.mem_read(self.pd("legacy_single_roi"), 1)[0] == matched

    def run(self, cmd, data, failure="", index=0, split=0, video=True):
        a = self.a
        self.u.mem_write(INFO, bytes(3 * 4096))
        self.seen, self.request, self.failure = [], data, failure
        self.expected = data.ljust(a["size"], b"\0")
        self.u.mem_write(USER, data + b"\xa5" * 16)
        ops = self.sym["mdss_fb_ops"]
        assert self.word(ops + a["fb_ops.fb_ioctl"]) == self.sym["mdss_fb_ioctl"]
        self.put(INFO + a["fb_info.fbops"], ops)
        self.put(INFO + a["fb_info.par"], MFD)
        self.put(INFO + a["fb_info.var"], 1080, 1920, 1080, 1920)
        self.put(self.fb("pdev"), DEV)
        self.put(DEV + a["platform_device.dev.platform_data"], PANEL)
        self.put(self.fb("mdp.ioctl_handler"), self.sym["mdss_mdp_overlay_ioctl_handler"])
        self.put(self.fb("index"), index)
        self.put(self.fb("op_enable"), 1)
        self.put(self.fb("panel_info"), PANEL)
        kind = a["video" if video else "cmd"]
        self.u.mem_write(self.fb("panel.type"), pack("<H", kind))
        self.put(self.pd("panel_info.type"), kind)
        self.u.mem_write(self.fb("shutdown_pending"), bytes([failure == "shutdown"]))
        self.put(
            self.fb("panel_power_on" if self.old else "panel_power_state"),
            0 if failure == "off" else a["power_on"],
        )
        if not self.old:
            self.put(self.fb("split_mode"), split)
            self.put(self.fb("mdp.pre_commit_fnc"), PRE)
            self.u.mem_write(
                self.pd("panel_info.dynamic_switch_pending"), bytes([failure == "switch"])
            )
        rc = self.call("do_fb_ioctl", INFO, cmd, USER)
        assert self.word(self.fb("ioctl_ref_cnt")) == 0
        queued = self.word(self.fb("commits_pending"))
        assert queued == int(rc == 0 or (failure == "finish" and "pre" in self.seen))
        record = dict(cmd=hex(cmd), events=self.seen, rc=rc, queued=queued)
        if queued:
            saved = bytes(self.u.mem_read(self.fb("msm_fb_backup.disp_commit"), a["size"]))
            assert saved == self.expected
            record["left"] = unpack_from("<4I", saved, 168)
            if not self.old:
                record["right"] = unpack_from("<4I", saved, 184)
            record["effective"] = self.verify_roi(saved)
        return record

    def verify_roi(self, saved):
        # Replay the queued payload with one mixer, no pipes and no physical I/O.
        a = self.a
        self.u.mem_write(CTL, bytes(3 * 4096))
        self.put(CTL + a["mdss_mdp_ctl.panel_data"], PANEL)
        self.put(CTL + a["mdss_mdp_ctl.mixer_left"], MIX)
        for n, value in zip(("width", "height"), FULL[2:]):
            self.u.mem_write(MIX + a["mdss_mdp_mixer." + n], pack("<H", value))
        assert self.u.mem_read(self.pd("panel_info.partial_update_enabled"), 1)[0] == 0
        self.put(self.fb("mdp.private1"), OV)
        self.put(OV + a["mdss_overlay_private.ctl"], CTL)
        self.put(OV + a["mdss_overlay_private.mdata"], MDP)
        head = OV + a["mdss_overlay_private.pipes_used"]
        self.put(head, head, head)
        if not self.old:
            self.put(MDP + a["mdss_data_type.mdss_util"], UTIL)
            self.put(UTIL + a["mdss_util_intf.iommu_ctrl"], ATTACH)
        self.roi_entered = False
        self.u.mem_write(BUF, saved)
        self.call("mdss_mdp_overlay_kickoff", MFD, BUF)
        assert self.roi_entered
        roi = unpack_from("<4H", self.u.mem_read(CTL + a["mdss_mdp_ctl.roi"], 8))
        assert roi == FULL
        return roi


def verify(d, board, libs):
    results = {}
    d.select(board)
    for name, roi in (("full", FULL), ("empty", EMPTY), ("partial", PART)):
        for cmd in (OLD, NEW):
            case = name + ("-34" if cmd == OLD else "-310")
            accepted = cmd == d.a["commit"] or d.mode == "fixed"
            t = d.run(cmd, payload(cmd, roi))
            assert t["rc"] == (0 if accepted else -38)
            assert ("fallback" in t["events"]) == (not accepted)
            assert ("pan" in t["events"]) == accepted
            if accepted and not d.old:
                assert t["events"] == ["copy" + str((cmd >> 16) & 0x3FFF), "pan", "idle", "pre"]
            results[case] = t
    results["hwc-full"] = simulate(*libs, d, FULL, "")
    results["hwc-empty"] = simulate(*libs, d, None, "")
    results["hwc-partial"] = simulate(*libs, d, PART, "")
    if d.old:
        return results

    if d.mode == "fixed":
        results["hwc-pre-error"] = simulate(*libs, d, FULL, "pre")
    for cmd in [OLD, NEW] if d.mode == "fixed" else [NEW]:
        for error, expected in (
            ("pre", -5),
            ("off", -1),
            ("shutdown", -108),
            ("switch", -1),
            ("idle", -110),
            ("finish", -110),
            ("copy", -14 if cmd == OLD else 4),
            ("wait", 0),
        ):
            req = payload(
                cmd, PART, FULL if cmd == NEW else EMPTY, wait=int(error in ("wait", "finish"))
            )
            result = d.run(cmd, req, error)
            assert result["rc"] == expected, (error, result)
            if error == "wait":
                assert result["events"][-2:] == ["pre", "idle"]
            results[error + ("-34" if cmd == OLD else "-310")] = result

    for case, change in [
        ("secondary", dict(index=1)),
        ("command", dict(video=False)),
        ("split", dict(split=1)),
    ]:
        result = d.run(OLD, payload(OLD), **change)
        assert result["rc"] == -38 and result["events"] == ["idle", "fallback"]
        results[case] = result
    for name, cmd in [("other-size", 0x40BC6DA4), ("other-direction", 0x80B86DA4)]:
        result = d.run(cmd, bytes((cmd >> 16) & 0x3FFF))
        assert result["rc"] == -38 and result["events"] == ["idle", "fallback"]
        results[name] = result
    machine, panel = board
    for name, other in [
        ("other-machine", (b"generic\0", panel)),
        ("other-panel", (machine, dict(panel, compatible=b"generic\0"))),
    ]:
        d.select(other, False)
        result = d.run(OLD, payload(OLD))
        assert result["rc"] == -38 and result["events"] == ["idle", "fallback"]
        results[name] = result
        native = d.run(NEW, payload(NEW, PART, PART))
        assert native["rc"] == 0
        results[name + "-310"] = native
    return results


def check(build, mode, image, libs):
    d = Display(build, mode)
    trials = {}
    for key, board in boards(mode, build, image):
        trials["%08x-r%02d" % key] = verify(d, board, libs)
    assert len(trials) == 4
    print(
        "PASS",
        build.name,
        mode,
        len(trials),
        "selectors,",
        len(next(iter(trials.values()))),
        "cases per selector",
        file=sys.stderr,
    )
    return trials


if __name__ == "__main__":
    if not __debug__ or len(sys.argv) != 5:
        raise SystemExit("Usage: check_magma_display.py ROM BUILD {s34|base|fixed} IMAGE_OR_DASH")
    rom, build, mode, img = sys.argv[1:]
    assert mode in ("s34", "base", "fixed")
    image = None if img == "-" else Path(img)
    assert (mode != "s34" or image) and (mode != "fixed" or not image)
    print(json.dumps(check(Path(build), mode, image, inputs(Path(rom))), indent=2))
