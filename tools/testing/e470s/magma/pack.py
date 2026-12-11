#!/usr/bin/env python3
"""Repack the measured MagMa D image with a one-shot governor handoff."""
import argparse
import gzip
import hashlib
from pathlib import Path
import struct

BASE_SHA256 = "64e35c38616b5377cedc661c62ae44397cf1a76f4090df838c37c6d5e0eaeae7"
OLD_SERVICE = b"service qcom-post-boot /system/bin/sh /system/etc/init.qcom.post_boot.sh\n"
NEW_SERVICE = b"service qcom-post-boot /system/bin/sh /init.e470s-post-boot.sh\n"
WRAPPER = Path(__file__).with_name("init.e470s-post-boot.sh")
SIZE_FIELDS = (8, 16, 24, 40)
FOOTER = b"SEANDROIDENFORCE"


def aligned(n, size):
    return (n + size - 1) // size * size


def boot_id(parts):
    digest = hashlib.sha1()
    for part in parts:
        digest.update(part)
        digest.update(struct.pack("<I", len(part)))
    return digest.digest()


def split_boot(image):
    if image[:8] != b"ANDROID!" or struct.unpack_from("<I", image, 36)[0] != 2048:
        raise ValueError("unexpected boot image header")
    pos = 2048
    parts = []
    for field in SIZE_FIELDS:
        size, = struct.unpack_from("<I", image, field)
        parts.append(image[pos:pos + size])
        pos += aligned(size, 2048)
    if image[pos:] != FOOTER or image[576:596] != boot_id(parts):
        raise ValueError("boot ID or footer mismatch")
    return parts


def entries(data):
    pos = 0
    while data[pos:pos + 6] == b"070701":
        start = pos
        fields = [int(data[i:i + 8], 16) for i in range(pos + 6, pos + 110, 8)]
        pos += 110
        name = data[pos:pos + fields[11] - 1]
        pos = aligned(pos + fields[11], 4)
        body = data[pos:pos + fields[6]]
        pos = aligned(pos + fields[6], 4)
        yield name, fields, body, data[start:pos]
        if name == b"TRAILER!!!" and not any(data[pos:]):
            return
    raise ValueError("unsupported ramdisk archive")


def encode_entry(name, fields, body):
    fields = fields.copy()
    fields[6] = len(body)
    fields[11] = len(name) + 1
    raw = b"070701" + b"".join(b"%08x" % value for value in fields) + name + b"\0"
    return raw.ljust(aligned(len(raw), 4), b"\0") + body.ljust(aligned(len(body), 4), b"\0")


def update_ramdisk(packed):
    archive = list(entries(gzip.decompress(packed)))
    names = [name for name, *_ in archive]
    new_name = WRAPPER.name.encode("ascii")
    if names.count(b"init.qcom.rc") != 1 or names.count(b"init.qcom.sh") != 1 or new_name in names:
        raise ValueError("unexpected MagMa init layout")
    template = archive[names.index(b"init.qcom.sh")][1].copy()
    template[0] = max(fields[0] for _, fields, _, _ in archive) + 1
    out = bytearray()
    for name, fields, body, raw in archive:
        if name == b"init.qcom.rc":
            if body.count(OLD_SERVICE) != 1:
                raise ValueError("post-boot service changed")
            raw = encode_entry(name, fields, body.replace(OLD_SERVICE, NEW_SERVICE))
        elif name == b"TRAILER!!!":
            out.extend(encode_entry(new_name, template, WRAPPER.read_bytes()))
        out.extend(raw)
    return gzip.compress(out.ljust(aligned(len(out), 512), b"\0"), compresslevel=9, mtime=0)


def read_control_kernel(build):
    cfg = set((build / ".config").read_text().splitlines())
    required = {"CONFIG_MACH_JACTIVESKT=y", "CONFIG_E470S_STEPPED_BOOST=y",
                "CONFIG_E470S_NORMAL_PROFILE_DEFAULT=y", "CONFIG_CPU_FREQ_DEFAULT_GOV_LEEGACTIVE=y",
                "CONFIG_CPU_FREQ_GOV_INTERACTIVE=y"}
    if not required.issubset(cfg):
        raise ValueError("expected E470S profile-0 control configuration")
    return (build / "arch/arm/boot/zImage").read_bytes()


def pack(base, control_build=None):
    if hashlib.sha256(base).hexdigest() != BASE_SHA256:
        raise ValueError("expected the original 0930aec1 MagMa D boot image")
    parts = split_boot(base)
    parts[1] = update_ramdisk(parts[1])
    if control_build:
        parts[0] = read_control_kernel(control_build)
    header = bytearray(base[:2048])
    if parts[0][36:40] != struct.pack("<I", 0x016f2818):
        raise ValueError("invalid ARM zImage")
    for field, part in zip(SIZE_FIELDS, parts):
        struct.pack_into("<I", header, field, len(part))
    header[576:596] = boot_id(parts)
    image = bytes(header) + b"".join(p.ljust(aligned(len(p), 2048), b"\0") for p in parts) + FOOTER
    if len(image) > 20 * 1024 * 1024 or split_boot(image) != parts:
        raise ValueError("invalid E470S boot partition image")
    return image


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("original_d_boot", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--control-build", type=Path)
    args = parser.parse_args()
    image = pack(args.original_d_boot.read_bytes(), args.control_build)
    with args.output.open("xb") as stream:
        stream.write(image)
    print(hashlib.sha256(image).hexdigest(), args.output)
