#!/usr/bin/env python3
"""Pair the 9370bbb0 E470S 3.10 kernel with an ext4 MagMa-NX VX PCE ramdisk."""
import argparse
import gzip
import hashlib
from pathlib import Path
import struct
import subprocess
import tempfile

from check_driver_image import parts
from pack_magma import pad

PCE_SHA = "9008dd22650477d0bb4d41482163fc6fc6c043214895ea866822748ceb591e9e"
KERNEL_IMAGE_SHA = "db3aaa231164d9e1a46b85c91cb778cdcfa643f1f27009e55e8622c0a876bc9d"
PATCH = Path(__file__).resolve().with_name("magma_pce_rd1.patch")
TEXT_FILES = ("default.prop", "fstab.qcom", "init.gugu0das.rc", "init.qcom.rc", "init.rc", "init.target.rc")
R5_TUNER = "init.gugu0das.sh"


def archive_records(raw):
    """Yield the original newc header, name padding, file contents and data padding."""
    pos = 0
    while raw[pos:pos + 6] == b"070701":
        start = pos
        size = int(raw[pos + 54:pos + 62], 16)
        namesize = int(raw[pos + 94:pos + 102], 16)
        name_end = pos + 110 + namesize
        if namesize < 1 or raw[name_end - 1:name_end] != b"\0":
            raise ValueError("invalid newc name")
        name = raw[pos + 110:name_end - 1].decode("ascii")
        body_at = (name_end + 3) & ~3
        pos = (body_at + size + 3) & ~3
        if pos > len(raw):
            raise ValueError("truncated newc record")
        yield name, raw[start:body_at], raw[body_at:body_at + size], raw[body_at + size:pos]
        if name == "TRAILER!!!":
            if size or any(raw[pos:]):
                raise ValueError("unexpected data after PCE trailer")
            return
    raise ValueError("missing PCE newc trailer")


def update_ramdisk(packed):
    records = list(archive_records(gzip.decompress(packed)))
    names = [name for name, header, body, padding in records]
    if len(names) != len(set(names)) or not set((*TEXT_FILES, R5_TUNER)).issubset(names):
        raise ValueError("unexpected PCE archive members")
    with tempfile.TemporaryDirectory() as tmp:
        directory = Path(tmp)
        for name, header, body, padding in records:
            if name in TEXT_FILES:
                (directory / name).write_bytes(body)
        subprocess.run(["patch", "-p1", "--batch", "--forward", "--fuzz=0", "-i", str(PATCH)],
                       cwd=directory, check=True)
        content = bytearray()
        for name, header, body, padding in records:
            if name == R5_TUNER:
                continue
            if name in TEXT_FILES:
                body = (directory / name).read_bytes()
                header = header[:54] + b"%08x" % len(body) + header[62:]
                padding = bytes(-len(body) % 4)
            content.extend(header + body + padding)
        content.extend(bytes(-len(content) % 512))
    return gzip.compress(content, compresslevel=9, mtime=0)


def package(donor, previous):
    for image, expected, source in ((donor, PCE_SHA, "PCE E470 R5"), (previous, KERNEL_IMAGE_SHA, "9370bbb0")):
        if hashlib.sha256(image).hexdigest() != expected:
            raise ValueError(f"expected the verified {source} boot image")
    components = parts(previous)
    components[1] = update_ramdisk(parts(donor)[1])
    header = bytearray(previous[:2048])
    struct.pack_into("<I", header, 16, len(components[1]))
    header[576:596] = hashlib.sha1(b"".join(c + struct.pack("<I", len(c)) for c in components)).digest()
    image = bytes(header) + b"".join(map(pad, components)) + b"SEANDROIDENFORCE"
    if len(image) > 20 * 1024 * 1024 or parts(image) != components:
        raise ValueError("invalid packed boot image")
    return image


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pce_e470_boot", type=Path)
    parser.add_argument("previous_310_boot", type=Path)
    parser.add_argument("output_boot", type=Path)
    args = parser.parse_args()
    result = package(args.pce_e470_boot.read_bytes(), args.previous_310_boot.read_bytes())
    with args.output_boot.open("xb") as output:
        output.write(result)
    print(hashlib.sha256(result).hexdigest(), args.output_boot.name)
