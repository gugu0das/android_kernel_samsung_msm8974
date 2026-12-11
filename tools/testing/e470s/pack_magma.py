#!/usr/bin/env python3
"""Package an E470S ARM zImage and its r00/r03 DTBs using the Magma boot header."""
import argparse
import hashlib
from pathlib import Path
import struct

from check_driver_image import parts
from check_framebuffer import release_dtbs


def pad(blob):
    return blob + bytes(-len(blob) % 2048)


def pack(base, build):
    components = parts(base)
    release_dtbs(base)
    header = bytearray(base[:2048])
    qcdt = bytearray(components[3][:2048])
    region = bytearray()
    entries = {}
    for rev in (0, 3):
        path = build / f"arch/arm/boot/dts/qcom/msm8974-sec-jactive-r{rev:02}.dtb"
        blob = path.read_bytes()
        assert struct.unpack_from(">II", blob) == (0xd00dfeed, len(blob))
        aligned = pad(blob)
        entries[rev] = (2048 + len(region), len(aligned))
        region.extend(aligned)
    for i in range(4):
        _, rev, variant = struct.unpack_from("<3I", qcdt, 12 + i * 20)
        assert variant == 0
        struct.pack_into("<II", qcdt, 24 + i * 20, *entries[rev])
    components[0] = (build / "arch/arm/boot/zImage").read_bytes()
    components[3] = bytes(qcdt + region)
    for offset, blob in zip((8, 16, 24, 40), components):
        struct.pack_into("<I", header, offset, len(blob))
    header[576:596] = hashlib.sha1(b"".join(b + struct.pack("<I", len(b)) for b in components)).digest()
    kernel_addr, = struct.unpack_from("<I", header, 12)
    ramdisk_addr, = struct.unpack_from("<I", header, 20)
    assert kernel_addr + len(components[0]) < ramdisk_addr
    image = bytes(header) + b"".join(map(pad, components)) + b"SEANDROIDENFORCE"
    assert len(image) <= 20971520 and parts(image) == components
    assert struct.unpack_from("<I", components[0], 36) == (0x016f2818,)
    return image


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("booted_34", type=Path)
    parser.add_argument("build", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    image = pack(args.booted_34.read_bytes(), args.build)
    with args.output.open("xb") as output:
        output.write(image)
    print(hashlib.sha256(image).hexdigest(), args.output.name)
