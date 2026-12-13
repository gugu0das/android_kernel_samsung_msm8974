#!/usr/bin/env python3
"""Reopen the INT20-C3, --c4, --c5, --c6, --c7 or --c8 boot file and cross-check its ARM payload with the build and BOOT10 kit."""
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
    version = 8 if args.c8 else 7 if args.c7 else 6 if args.c6 else 5 if args.c5 else 4 if args.c4 else 3
    previous_digest = {3: '16f6a75722a8ba3f79b9dbc3218594cb7b5e4b47511492d4c18b51668bc39253',
                       4: 'adc7d82bc30ce07dc7cdb4c4d16465c7d06f4a58465a0e085782838a55b68fb0',
                       5: '17cbbd81c6b1005d35dfa1f0b1dbbcb02573478f9873aadc054467843915b86e',
                       6: 'd7f61787246c9db06f8eebef0b2ac2006b49a3e0b2e919aa2e2f4657877c78a5',
                       7: 'd31e24a140086e549340a8de23e63a3327e241e262004dcbf9dce846b47f955a',
                       8: 'bfc44d1e407f7ce50bfa0cd8a387877c460c044b16150a4446ef7f1db88b768c'}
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
    ref = args.int20.read_bytes()
    assert digest(ref) == previous_digest[version]
    assert digest((args.build/'.config').read_bytes()) == 'dcc8feb47c75b06037d4bb50ba9c7a578fd63a0bbcecee5679bf7a694835963a'
    previous = parts(base)
    assert parts(ref)[1:] == [rd, second, q]
    assert parts(ref)[0] != z
    assert data[:8]==ref[:8] and data[12:576]==ref[12:576] and data[596:2048]==ref[596:2048]
    assert args.rd1.read_bytes() == rd
    print(f'PASS INT20-C{version-1} identical RD1, QCDT, header except kernel length and boot digest')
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
    print(f'INT20-C{version}', len(data), digest(data))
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
    for i in range(1, 9):
        assert (f'I20C{i}_BUILD'.encode() in image) == (i == version)
    assert image == (args.build.parent/f'from-c{version}.elf.bin').read_bytes()
    markers = (b'X3_QUEUE_ERR', b'X3_PRE_LOCK', b'X3_MATCH', b'X3_REFS_LEFT', b'X3_WRITTEN',
               b'M2_OWNER_RET', b'M2_A_KHZ', b'M2_MATCH', b'M2_QUEUE_ERR', b'M2_UNPREP_OUT',
               b'C20_ENTER', b'C20_RPM_FAIL', b'C20_DONE', b'C20_CLK_LIMIT')
    if version >= 4:
        markers += (b'V4_SET_HZ', b'V4_OLD_HZ', b'V4_NEW_HZ', b'V4_PARENT_RET',
                    b'V4_RPM_ID', b'V4_A_RET', b'V4_S_RET')
    if version >= 5:
        markers += (b'E5_OPEN_RET', b'E5_EXEC_IN', b'E5_MAP_OK', b'E5_REGS', b'E5_ELF_RET',
                    b'E5_HANDLER_RET', b'INIT_EXEC', b'E5_INIT_OUT', b'U5_TID', b'U5_KMSG',
                    b'U5_EARLY', b'U5_MOUNT_IN', b'U5_MOUNT_OUT', b'PID1_MOUNT')
    if version >= 6:
        markers += (b'S6_SCHED_IN', b'S6_SAME', b'S6_INACTIVE', b'S6_STOP_IN', b'S6_WORK_OUT',
                    b'S6_STOP_RET', b'S6_SCHED_OUT', b'S6_MM_IN', b'S6_ALLOC_RET',
                    b'S6_STACK_IN', b'S6_STACK_RET', b'E5_MM_RET', b'S6_LOG_LOST')
    if version >= 7:
        markers += (b'R7_IRQ', b'R7_EVENT', b'R7_PACKET', b'R7_OTHER', b'R7_AGAIN',
                    b'R7_EMPTY', b'R7_WAKE', b'R7_LOG_LOST', b'X3_TASK', b'X3_DATA', b'X3_RX')
    if version >= 8:
        markers += (b'S8_CB_RET', b'S8_SIG_IN', b'S8_COMPLETE', b'S8_WAKE', b'S8_CREDIT',
                    b'S8_SIG_OUT', b'S8_SWITCH', b'S8_WAIT_IN', b'S8_WAIT_OUT', b'S8_GAP')
    for marker in markers:
        assert marker in image
    assert zlib.decompress(image.split(b'IKCFG_ST', 1)[1], 31) == (args.build/'.config').read_bytes()
    banner = image[image.index(b'Linux version 3.10.84-e470s-dsi-boot6 '):].split(b'\0', 1)[0]
    assert f'e470s@magma-int20c{version}'.encode() in banner and b'#20 ' in banner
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
    for key in ('build', 'trial', 'rollback', 'kit', 'int20', 'rd1'):
        parser.add_argument(key, type=Path)
    group = parser.add_mutually_exclusive_group()
    group.add_argument('--c8', action='store_true', help='INT20-C8')
    group.add_argument('--c7', action='store_true', help='INT20-C7')
    group.add_argument('--c6', action='store_true', help='verify C6 with C5 as its reference')
    group.add_argument('--c5', action='store_true', help='verify C5 with C4 as its reference')
    group.add_argument('--c4', action='store_true', help='verify C4 with C3 as its reference')
    parser.add_argument('--enter', action='store_true', help='emulate ARM decompression and handoff')
    verify(parser.parse_args())
