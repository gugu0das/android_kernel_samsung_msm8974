#!/usr/bin/env python3
"""Run image-oriented ARM regressions on the linked tree without a flashable build.

Use a Linux memfd for an in-memory parser fixture. Addresses, command line
and ramdisk are absent. Never pass this fixture to a bootloader.
"""
import argparse
import hashlib
import os
from pathlib import Path
from struct import pack, pack_into
import subprocess
import sys
import zlib

from check_driver_image import parts, release_dtbs

HERE = Path(__file__).resolve().parent
TESTS = ('dsi_pair', 'mmss_ahb', 'xo_handoff', 'cnoc_handoff', 'rpm_rx',
         'exec_window', 'stop_resume')


def fixture(build, c8):
    boot = build/'arch/arm/boot'
    arm = (boot/'Image').read_bytes()
    kernel = (boot/'zImage').read_bytes()
    assert zlib.decompress(kernel[kernel.index(b'\x1f\x8b\x08'):], 31) == arm
    assert b'I20C8_BUILD' in arm
    ids = list(release_dtbs(c8.read_bytes()))
    data = {r: (boot/('dts/qcom/msm8974-sec-jactive-r%02d.dtb' % r)).read_bytes()
            for r in (0, 3)}
    page = 2048

    def pad(data):
        return data + bytes(-len(data) % page)

    table = bytearray(page)
    pack_into('<4sII', table, 0, b'QCDT', 1, len(ids))
    offsets = {}
    for i, (chip, rev) in enumerate(ids):
        if rev not in offsets:
            offsets[rev] = len(table)
            table += pad(data[rev])
        pack_into('<5I', table, 12+20*i, chip, rev, 0, offsets[rev], len(data[rev]))
    fields = [kernel, b'', b'', bytes(table)]
    header = bytearray(page)
    pack_into('<8s9I', header, 0, b'ANDROID!', len(kernel), 0, 0, 0, 0, 0, 0, page, len(table))
    header[576:596] = hashlib.sha1(b''.join(b+pack('<I', len(b)) for b in fields)).digest()
    raw = bytes(header)+b''.join(map(pad, fields))+b'SEANDROIDENFORCE'
    assert parts(raw) == fields
    assert release_dtbs(raw) == {key: data[key[1]] for key in ids}
    return raw


def main():
    if not __debug__:
        raise RuntimeError('run with assertions enabled')
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('build','c8','rollback'):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    failed = []
    with os.fdopen(os.memfd_create('e470s-arm-tests'), 'wb') as stream:
        stream.write(fixture(args.build, args.c8))
        stream.flush()
        for test in TESTS:
            cmd = [sys.executable, '-B', HERE/('check_'+test+'.py'), args.build,
                   '/proc/self/fd/%d' % stream.fileno()]
            if test == 'dsi_pair':
                cmd.append(args.rollback)
            rc = subprocess.run(cmd, pass_fds=(stream.fileno(),)).returncode
            print('SUITE', test, 'FAIL' if rc else 'PASS', flush=True)
            if rc:
                failed.append(test)
    if failed:
        raise SystemExit('Failed: '+', '.join(failed))


if __name__ == '__main__':
    main()
