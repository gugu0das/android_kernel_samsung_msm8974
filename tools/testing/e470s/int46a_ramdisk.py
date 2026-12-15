#!/usr/bin/env python3
"""Build INT46A from the verified RD1 archive. Never write the input."""
import gzip
import hashlib
import sys
from pathlib import Path

from pack_pce_ramdisk import archive_records


def transform(rd):
    if hashlib.sha256(rd).hexdigest() != '29f452723f2a6406c866a5993b069052d59ee9a8cb80ee04448709d666174e2c':
        raise ValueError('expected the INT45 RD1 ramdisk')
    old = b'    write /dev/kmsg "<6>E470D1 pce-r1 early-init"\n'
    out = bytearray()
    edits = 0
    for name, header, body, padding in archive_records(gzip.decompress(rd)):
        if name == 'init.rc':
            if body.count(b'on early-init\n' + old) != 1 or body.count(old) != 1:
                raise ValueError('unexpected early-init order')
            body = body.replace(old, b'')
            header = header[:54] + b'%08x' % len(body) + header[62:]
            padding = bytes(-len(body) % 4)
            edits += 1
        out.extend(header + body + padding)
    if edits != 1:
        raise ValueError('expected a single init.rc')
    out.extend(bytes(-len(out) % 512))
    return gzip.compress(bytes(out), compresslevel=9, mtime=0)


if __name__ == '__main__':
    raw, dst = map(Path, sys.argv[1:])
    packed = transform(raw.read_bytes())
    with dst.open('xb') as stream:
        stream.write(packed)
