#!/usr/bin/env python3
"""Reopen the INT19 boot file and cross-check its ARM payload with the build and BOOT10 kit."""
import argparse
from hashlib import sha256
from pathlib import Path
import struct
import zipfile
import zlib

import check_arm_entry as arm
from check_driver_image import parts, Tree, cells
from check_framebuffer import release_dtbs


def digest(data):
    return sha256(data).hexdigest()


def verify(args):
    data = args.trial.read_bytes()
    rollback = args.rollback.read_bytes()
    assert digest(rollback) == 'c033d6cfdcf75597ec8f4be83e49949d3116012af12fd7aacd200c175821115f'
    assert digest(args.kit.read_bytes()) == '889282c479947ba8f84b98bc4c662ebb0e59661cd2c0b71f7b9975738c070044'
    with zipfile.ZipFile(args.kit) as kit:
        assert kit.testzip() is None
        assert kit.read('rollback/3.4-5cc10ab0-boot.img') == rollback
        rd1 = kit.read('ramdisk/MagMa-PCE-E470-RD1.cpio.gz')
        base = kit.read('SHV-E470S-MagMa-3.10-BOOT10-S1-VOTE-3411a23c.img')
    assert digest(base) == 'e439aa58438c693e81fb5a45d9485c62852b11a5bf87c6b5e46cd7c02eb51f18'
    assert digest(rd1) == '29f452723f2a6406c866a5993b069052d59ee9a8cb80ee04448709d666174e2c'
    assert len(data) <= 20*1024*1024
    z, rd, second, q = parts(data)
    previous = parts(base)
    assert rd == rd1 == previous[1] and second == previous[2] == b''
    assert z != previous[0]
    header = bytearray(base[:2048])
    for start, end in ((8, 12), (40, 44), (576, 596)):
        header[start:end] = data[start:end]
    assert header == data[:2048]
    offset = 2048
    for component in (z, rd, second, q):
        end = offset + len(component)
        offset = (end + 2047) & ~2047
        assert not any(data[end:offset])
    assert data[offset:] == b'SEANDROIDENFORCE'
    print('PASS Android header, payload ID, aligned sections, RD1, rollback, trailer')
    print('INT19', len(data), digest(data))
    print('3.4', len(rollback), digest(rollback))
    print('RD1', len(rd), digest(rd))
    print('zImage', len(z), digest(z))
    print('QCDT', len(q), digest(q))
    kz, kr, tables = arm.parts(data)
    assert (kz, kr, tables) == (z, rd, release_dtbs(data))
    regions = {}
    for i in range(4):
        at = 12 + 20*i
        assert q[at:at+12] == previous[3][at:at+12]
        chip, rev, variant, start, size = struct.unpack_from('<5I', q, at)
        assert variant == 0 and not size % 2048
        assert regions.setdefault(rev, (start, size)) == (start, size)
    offset = 2048
    for start, size in sorted(regions.values()):
        assert start == offset
        offset += size
    assert offset == len(q)
    boot = args.build/'arch/arm/boot'
    assert z == (boot/'zImage').read_bytes()
    image = arm.inflate(z, True)
    assert image == (boot/'Image').read_bytes()
    assert zlib.decompress(image.split(b'IKCFG_ST', 1)[1], 31) == (args.build/'.config').read_bytes()
    banner = image[image.index(b'Linux version 3.10.84-e470s-dsi-boot6 '):].split(b'\0', 1)[0]
    assert b'e470s@magma19-7414e828e0b' in banner and b'#19 ' in banner
    assert b'P10_BUILD' in image
    print(banner.decode().strip())
    for (chip, rev), entry in sorted(tables.items()):
        dt = (boot/f'dts/qcom/msm8974-sec-jactive-r{rev:02d}.dtb').read_bytes()
        assert entry == dt + bytes(-len(dt) % 2048)
        assert struct.unpack_from('>II', dt) == (0xd00dfeed, len(dt))
        tree = Tree(dt)
        assert cells(tree.nodes['/']['qcom,msm-id'])[1] == rev
        tree.active('/soc/slim@fe12f000')
        print(f'PASS {chip:#x} r{rev:02d}', len(dt), digest(dt), flush=True)
        if args.enter:
            arm.execute(z, rd, entry, image, 'unmapped' if rev == 0 else 'busy')


if __name__ == '__main__':
    if not __debug__:
        raise RuntimeError('assertions required')
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ('build', 'trial', 'rollback', 'kit'):
        parser.add_argument(key, type=Path)
    parser.add_argument('--enter', action='store_true', help='emulate ARM decompression and handoff')
    verify(parser.parse_args())
