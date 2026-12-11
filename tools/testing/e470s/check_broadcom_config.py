#!/usr/bin/env python3
"""Resolve the BCM BT/FM tristates through the real ARM Kconfig entry point."""
import os
from pathlib import Path
import re
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[3]
SYMBOLS = ("LGE_BLUETOOTH_PM", "LINE_DISCIPLINE_DRIVER", "BT_PROTOCOL_DRIVER", "V4L2_FM_DRIVER")


def configured(path):
    result = dict.fromkeys(SYMBOLS, "n")
    for name, value in re.findall(r"^CONFIG_(\w+)=([ym])$", path.read_text(), re.M):
        if name in result:
            result[name] = value
    return "".join(result.values())


with tempfile.TemporaryDirectory() as temp:
    work = Path(temp)
    make = ["make", "-s", "-C", str(ROOT), "ARCH=arm", "O=" + temp]
    env = dict(os.environ, KCONFIG_NOTIMESTAMP="1")
    subprocess.run(make + ["jactivelteskt_defconfig"], env=env, check=True)
    cfg = work / ".config"
    original = cfg.read_text()
    assert configured(cfg) == "nnnn"
    for request, expected in (("nyyy", "nnnn"), ("myyy", "mmmm"), ("ymyy", "ymmm"),
                              ("ynyy", "ynnn"), ("yyyy", "yyyy"), ("yymn", "yymn")):
        cfg.write_text(original)
        args = [str(ROOT / "scripts/config"), "--file", str(cfg)]
        for name, state in zip(SYMBOLS, request):
            args.extend([{"y": "--enable", "m": "--module", "n": "--disable"}[state], name])
        subprocess.run(args, check=True)
        subprocess.run(make + ["olddefconfig"], env=env, check=True, stdout=subprocess.DEVNULL)
        assert configured(cfg) == expected, (request, expected, configured(cfg))
        print("PASS", request, "->", expected, "(LG PM, shared UART, BT client, FM client)")
