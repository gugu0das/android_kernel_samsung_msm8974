#!/usr/bin/env python3
"""Check production boot images and all packed DT selectors, including the recovery."""
import argparse
import hashlib
from pathlib import Path
import struct
import zlib

from check_driver_image import Tree, cells, compare, parts
from check_framebuffer import release_dtbs

PAGE = 4096
BASE = 0x10000000
END = BASE + 8 + (1 << 20)
MAPPED_END = (END + PAGE - 1) & -PAGE
DEBUG_END = END + 0x80000


def recovery_trees(image):
    # This TWRP uses QCDT v2; the other three use v1.
    page, = struct.unpack_from('<I', image, 36)
    offset = page + sum((struct.unpack_from('<I', image, field)[0]+page-1)//page*page
                        for field in (8,16,24))
    table = image[offset:]
    assert struct.unpack_from('<4sII',table) == (b'QCDT',2,4)
    trees = {}
    for i in range(4):
        chip,rev,subtype,variant,start,size = struct.unpack_from('<6I',table,12+24*i)
        assert not subtype and not variant and start+size <= len(table)
        trees[chip,rev] = Tree(table[start:start+size])
    return trees


def reservations(tree):
    fixed = []
    for path, props in tree.nodes.items():
        for key in ('qcom,memblock-remove','qcom,memblock-reserve'):
            if key in props:
                raw=cells(props[key]); fixed.extend(zip(raw[::2],raw[1::2]))
        if path.startswith(('/memory/','/reserved-memory/')) and 'reg' in props:
            start,size=cells(props['reg'])
            if start:
                fixed.append((start,size))
    return set(fixed)


def verify_version(zimage, release):
    offset = 0
    while (offset := zimage.find(b'\x1f\x8b\x08', offset)) >= 0:
        try:
            kernel=zlib.decompress(zimage[offset:],31)
        except zlib.error:
            offset+=1
            continue
        if ('Linux version '+release+' ').encode() in kernel:
            assert ('E470D1 '+release+' id=').encode() in kernel
            for stage in (b'PANEL_REGISTER',b'SPLASH_IMPORT',b'FRAME_WAIT',b'USB_SETUP',
                          b'INIT_EXEC',b'MOUNT_SYSTEM',b'PANIC_NOTIFY'):
                assert stage+b'\x00' in kernel
            return
        offset+=1
    raise ValueError('expected Linux release and milestones in zImage')


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ('booted34','base310','recovery','control','display'):
        parser.add_argument(name,type=Path)
    parser.add_argument('--control-release', default='3.10.84-e470s-logdiag1')
    parser.add_argument('--display-release', default='3.10.84-e470s-display1')
    args=parser.parse_args()
    old,base,recovery,control,display=[getattr(args,n).read_bytes() for n in
                                        ('booted34','base310','recovery','control','display')]
    hashes=('c033d6cfdcf75597ec8f4be83e49949d3116012af12fd7aacd200c175821115f',
            '2e506d664d14ab20d38050eaa933a527582a70c46159f53595d241ffe92199a2',
            '38b1a2cb86ead00b307fe8a364ce0dd6e91a7ba0a39a031cff4d363fc9585f4a')
    for blob,digest in zip((old,base,recovery),hashes):
        assert hashlib.sha256(blob).hexdigest()==digest
    trees=recovery_trees(recovery)
    refs=release_dtbs(base)
    assert set(trees)==set(refs)
    assert BASE%PAGE==0 and MAPPED_END==0x10101000 and DEBUG_END==0x10180008
    assert BASE<END<MAPPED_END<DEBUG_END<=0x10200000
    assert all(parts(base)[1:3]==parts(x)[1:3] for x in (old,control,display))
    for blob,stamp in ((control,args.control_release),(display,args.display_release)):
        z,_,_,dt=parts(blob)
        assert parts(base)[3]==dt and len(blob)<=20<<20
        a,b=bytearray(base[:2048]),bytearray(blob[:2048])
        for off,n in ((8,4),(576,20)):
            a[off:off+n]=b[off:off+n]
        assert a==b
        verify_version(z,stamp)
    for key,blob in refs.items():
        good=Tree(release_dtbs(old)[key])
        now=Tree(blob)
        for tree in (trees[key],good):
            assert (0x6c00000,0x9600000) in reservations(tree)
        assert reservations(now)=={(0x3200000,0x1f00000),(0x5d00000,0x7d00000),(0xfa00000,0x500000)}
        for start,length in reservations(now):
            assert start+length<=BASE or start>=MAPPED_END
        for name in (control,display):
            assert release_dtbs(name)[key]==blob
            compare(good,Tree(release_dtbs(name)[key]))
        old_panel=good.ref(good.unique("qcom,mdss_dsi@fd922800")["qcom,dsi-pref-prim-pan"])
        new_panel=now.ref(now.unique("qcom,mdss_dsi@fd922800")["qcom,dsi-pref-prim-pan"])
        assert new_panel["qcom,mdss-dsi-panel-type"] == b"dsi_video_mode\0"
        assert "qcom,dynamic-mode-switch-enabled" not in new_panel
        assert new_panel["qcom,mdss-dsi-on-command-state"] == b"dsi_hs_mode\0"
        assert 'qcom,cont-splash-enabled' in old_panel and 'qcom,cont-splash-enabled' in new_panel
        assert cells(old_panel['qcom,mdss-pan-bpp'])==cells(new_panel['qcom,mdss-dsi-bpp'])==(24,)
        assert cells(old_panel['qcom,mdss-pan-underflow-clr'])==cells(new_panel['qcom,mdss-dsi-underflow-color'])==(255,)
        print('PASS chip=%#x r%02d protected 3.4/TWRP hole, 3.10 fixed ranges, panel/PHY/commands/framebuffer, identical A/B DT' % key)
    print('PASS both packaged release identifiers/markers; original load addresses, header arguments, Magma ramdisk and DT')
    print('Runtime command line, CMA placement, old magic and retention through warm reset require device evidence.')


if __name__=='__main__':
    main()
