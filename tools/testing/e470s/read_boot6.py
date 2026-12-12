#!/usr/bin/env python3
"""Decode BOOT6 milestone lines only. Reads a checksum-paired TWRP LogKit TAR."""
import argparse
import hashlib
from pathlib import Path
import re
import tarfile

MARK = re.compile(rb'E470D1 3\.10\.84-e470s-dsi-boot6 id=([0-9a-f]{8}) ([A-Z_0-9]+) rc=(-?\d+)')
SLOT = re.compile(rb'([+-])([0-9a-f]{3})(?:=(-?\d+))?')


def load(path):
    pair = path.with_suffix('.sha256').read_text(encoding='utf-8-sig').split()
    if not pair or pair[0].lower() != hashlib.sha256(path.read_bytes()).hexdigest():
        raise ValueError('TAR SHA-256 mismatch')
    with tarfile.open(path, mode='r:') as t:
        result = {}
        for name, limit in (('last_kmsg.txt', 524288), ('status.tsv', 16384)):
            entries = [i for i in t if i.name in (name, './'+name)]
            if len(entries) != 1 or not entries[0].isfile() or entries[0].size > limit:
                raise ValueError('Invalid or missing '+name)
            result[name] = t.extractfile(entries[0]).read()
        data = result['last_kmsg.txt']
        if b'/proc/last_kmsg\tOK\t%d' % len(data) not in result['status.tsv'].splitlines():
            raise ValueError('last_kmsg byte count mismatch')
        return data


def decode(data, table):
    names = {r.split('\t')[0]: r.split('\t')[2] for r in table.splitlines()[1:]}
    current = None
    last = None
    for n, line in enumerate(data.splitlines(), 1):
        mark = MARK.fullmatch(line)
        if mark:
            key, stage, rc = (x.decode('ascii') for x in mark.groups())
            if current != key:
                current = key
                yield 'Session '+key
            last = '%d %s %s=%s' % (n, stage, 'cpu' if stage == 'CPU_UP_ID' else 'rc', rc)
            yield last
        elif current and (b'sbl1_ddr_init' in line or line.startswith(b'E470D1 ')):
            current = None
            yield 'Last recorded event: '+last
        elif current:
            match = SLOT.fullmatch(line)
            if not match:
                continue
            mode, slot, rc = match.groups()
            if (mode == b'+') != (rc is None):
                continue
            label = names.get(slot.decode('ascii'), 'unknown slot')
            last = '%d %s %s' % (n, line.decode('ascii'), label)
            if rc is not None and int(rc):
                yield last
    if current:
        yield 'Last recorded event: '+last
    if last is None:
        yield 'No BOOT6 markers found.'


if __name__ == '__main__':
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('capture', type=Path)
    ap.add_argument('--table', type=Path, default=Path(__file__).with_name('initcalls.tsv'))
    args = ap.parse_args()
    for event in decode(load(args.capture), args.table.read_text(encoding='utf-8')):
        print(event)
