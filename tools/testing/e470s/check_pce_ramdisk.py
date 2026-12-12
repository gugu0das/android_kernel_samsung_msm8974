#!/usr/bin/env python3
"""Check the RD1 boot image against both source images and the embedded kernel config."""
import argparse
import gzip
import hashlib
from pathlib import Path
import re
import shlex
import struct
import zlib

from check_driver_image import Tree, parts
from check_framebuffer import release_dtbs
from pack_pce_ramdisk import archive_records, PCE_SHA, KERNEL_IMAGE_SHA, TEXT_FILES, R5_TUNER


def embedded_config(kernel):
    for member in re.finditer(b"\x1f\x8b\x08", kernel):
        try:
            raw = zlib.decompress(kernel[member.start():], 31)
        except zlib.error:
            continue
        if b"Linux version 3.10.84-e470s-sdio-prep1 " in raw:
            marker = raw.index(b"IKCFG_ST\x1f\x8b\x08")
            return zlib.decompress(raw[marker + 8:], 31).decode().splitlines()
    raise ValueError("missing expected kernel release or embedded config")


def records(ramdisk):
    return {name: (header, body, padding) for name, header, body, padding
            in archive_records(gzip.decompress(ramdisk))}


def commands(contents):
    logical_lines = contents.decode().replace("\\\n", " ").splitlines()
    return [shlex.split(line, comments=True) for line in logical_lines
            if line.strip() and not line.lstrip().startswith("#")]


def check(donor, base, image):
    assert hashlib.sha256(donor).hexdigest() == PCE_SHA
    assert hashlib.sha256(base).hexdigest() == KERNEL_IMAGE_SHA
    old, new = parts(base), parts(image)
    assert old[0] == new[0] and old[2:] == new[2:] and old[1] != new[1]
    assert len(image) <= 20 * 1024 * 1024
    orig_header, new_header = bytearray(base[:2048]), bytearray(image[:2048])
    for field, length in ((16, 4), (576, 20)):
        orig_header[field:field + length] = new_header[field:field + length]
    assert orig_header == new_header
    tables = release_dtbs(image)
    assert tables == release_dtbs(base)
    for dt in tables.values():
        tree = Tree(dt)
        tree.active("/soc/sdhci@f9824900")
    print("PASS boot ID, footer, load addresses, command line, zImage and all four QCDT selections")
    cfg = embedded_config(new[0])
    for key in ("EXT4_FS", "EXT4_FS_SECURITY", "MMC_BLOCK", "MMC_SDHCI_MSM", "RD_GZIP",
                "BLK_DEV_INITRD", "BINFMT_ELF", "AEABI", "DM_CRYPT",
                "CRYPTO_DEV_QCE", "CRYPTO_DEV_QCE50", "CRYPTO_DEV_QCEDEV", "MSM_ADSPRPC"):
        assert "CONFIG_" + key + "=y" in cfg, key
    assert "# CONFIG_F2FS_FS is not set" in cfg
    print("PASS actual 3.10.84 zImage config for ext4, encryption and built-in QCE/QCEDEV/ADSPRPC")
    original = records(parts(donor)[1])
    result = records(new[1])
    assert list(result) == [n for n in original if n != R5_TUNER]
    for name, (header, body, padding) in result.items():
        old_header, old_body, old_padding = original[name]
        if name in TEXT_FILES:
            assert body != old_body, name
            assert header[:54] + header[62:] == old_header[:54] + old_header[62:], name
        else:
            assert (header, body, padding) == (old_header, old_body, old_padding), name
    assert result["sbin/ueventd"][1] == result["sbin/watchdogd"][1] == b"../init"
    assert struct.unpack_from("<H", result["init"][1], 18) == (40,)
    print("PASS PCE /init, sepolicy, file_contexts, ueventd rules, symlinks, member order and metadata")
    fstab = commands(result["fstab.qcom"][1])
    by_mount = {f[1]: f for f in fstab}
    for mount, part in (("/system", "system"), ("/data", "userdata"), ("/cache", "cache")):
        assert sum(f[1] == mount for f in fstab) == 1
        assert by_mount[mount][:3] == ["/dev/block/platform/msm_sdcc.1/by-name/" + part, mount, "ext4"]
    assert by_mount["/data"][4] == "wait,check,encryptable=footer"
    assert by_mount["/cache"][4] == "wait,check"
    assert "ro" in by_mount["/system"][3].split(",")
    assert all(f[2] != "f2fs" and "formattable" not in f[4].split(",") for f in fstab)
    orig_rc = commands(original["init.target.rc"][1])
    rc = commands(result["init.target.rc"][1])
    mount = rc.index(["mount_all", "fstab.qcom"])
    assert rc[mount - 1] == ["write", "/dev/kmsg", "<6>E470D1 pce-r1 mount_all enter"]
    assert rc[mount + 1] == ["write", "/dev/kmsg", "<6>E470D1 pce-r1 mount_all returned"]
    assert not any(r[0] in ("wait", "mount", "check_fs") and any(s.endswith("/cache") for s in r) for r in rc)
    for extra in ("/efs", "/persist", "/firmware", "/firmware-modem"):
        assert [r for r in rc if r[0] == "mount" and extra in r] == [
            r for r in orig_rc if r[0] == "mount" and extra in r]
    all_rc = [row for name, (_, content, _) in result.items() if name.endswith(".rc")
              for row in commands(content)]
    for driver in ("qce", "qcedev", "adsprpc"):
        assert ["insmod", "/system/lib/modules/" + driver + ".ko"] not in all_rc
    assert ["mount", "f2fs"] not in [r[:2] for r in all_rc]
    assert ["start", "gugu0das-init"] not in all_rc
    assert ["start", "postboot-init"] in all_rc
    assert ["import", "/init.gugu0das.rc"] in all_rc
    assert "init.gugu0das.rc" in result
    assert ["write", "/dev/kmsg", "<6>E470D1 pce-r1 early-init"] in all_rc
    assert b"ro.e470s.ramdisk=pce-r1" in result["default.prop"][1].splitlines()
    print("PASS ext4 /system,/data,/cache, fs_mgr flags, remaining mounts, properties and init actions")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("pce_e470_boot", "previous_310_boot", "candidate_boot"):
        parser.add_argument(arg, type=Path)
    args = parser.parse_args()
    check(args.pce_e470_boot.read_bytes(), args.previous_310_boot.read_bytes(), args.candidate_boot.read_bytes())
