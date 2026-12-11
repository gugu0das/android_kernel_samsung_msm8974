#!/usr/bin/env python3
"""Compare the JACTIVE DTBs with the framebuffer reservation in a LeeG boot.img."""
import argparse
import re
import struct
import subprocess
from pathlib import Path


def release_dtbs(image):
    if image[:8] != b"ANDROID!":
        raise ValueError("expected a legacy Android boot image")
    kernel, _, ramdisk, _, second, _, _, page, dt_size = struct.unpack_from("<9I", image, 8)
    start = page + sum((n + page - 1) // page * page for n in (kernel, ramdisk, second))
    table = image[start:start + dt_size]
    magic, version, count = struct.unpack_from("<4sII", table)
    if (magic, version, count) != (b"QCDT", 1, 4):
        raise ValueError("expected four JACTIVE QCDT v1 entries")
    entries = {}
    for index in range(count):
        chip, revision, variant, offset, size = struct.unpack_from("<5I", table, 12 + 20 * index)
        if variant or offset + size > len(table):
            raise ValueError("invalid QCDT entry")
        entries[chip, revision] = table[offset:offset + size]
    if set(entries) != {(chip, rev) for chip in (0x7e015201, 0xb8015201) for rev in (0, 3)}:
        raise ValueError("unexpected device IDs")
    return entries


def reservation(dtc, blob):
    dts = subprocess.run([dtc, "-q", "-I", "dtb", "-O", "dts"], input=blob,
                         stdout=subprocess.PIPE, check=True).stdout.decode()
    nodes = re.findall(r'\bqcom,mdss_fb_primary\s*\{([^{}]*)\}', dts)
    if len(nodes) != 1:
        raise ValueError("expected one primary framebuffer")
    match = re.search(r'qcom,memblock-reserve\s*=\s*<([^>]+)>;', nodes[0])
    if not match:
        raise ValueError("missing framebuffer reservation")
    address, size = (int(cell, 0) for cell in match[1].split())
    return address, size


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("release_boot", type=Path)
    parser.add_argument("dtb_dir", type=Path)
    parser.add_argument("--dtc", default="dtc")
    args = parser.parse_args()
    for (chip, rev), blob in release_dtbs(args.release_boot.read_bytes()).items():
        name = f"msm8974-sec-jactive-r{rev:02d}.dtb"
        expected = reservation(args.dtc, blob)
        actual = reservation(args.dtc, (args.dtb_dir / name).read_bytes())
        if actual != expected:
            raise SystemExit(f"{name} {chip:#x}: got {actual}, expected {expected}")
        print(f"PASS {name} {chip:#x}: {actual[0]:#x} + {actual[1]:#x}")


if __name__ == "__main__":
    main()
