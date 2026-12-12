#!/usr/bin/env python3
"""Show BOOT6-family PMIC checkpoints from a checksum-paired LogKit TAR."""
import argparse
from pathlib import Path
from read_boot6 import load, MARK, SLOT, decode


def checkpoints(data, table):
    names = {r.split('\t')[0]: r.split('\t')[2] for r in table.splitlines()[1:]}
    if names.get('17b') != 'qpnp_pin_init':
        raise ValueError('Wrong initcall table')
    current = None
    for n, line in enumerate(data.splitlines(), 1):
        mark = MARK.fullmatch(line)
        if mark:
            session = mark.group(1)
            if current != session:
                current = session
                yield 'Session '+session.decode()
        elif b'sbl1_ddr_init' in line or line.startswith(b'E470D1 '):
            current = None
        elif current is not None:
            slot = SLOT.fullmatch(line)
            if not slot:
                continue
            sign, key, rc = slot.groups()
            if (sign == b'+') != (rc is None):
                continue
            key = key.decode()
            if key in ('17a', '17b', '17c', '17d', '17e', '1e0', '29f'):
                yield '%d %s %s' % (n, line.decode(), names[key])


if __name__ == '__main__':
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('capture', type=Path, nargs='?', default=Path('E470S-logs.tar'))
    data = load(ap.parse_args().capture)
    table = Path(__file__).with_name('initcalls.tsv').read_text(encoding='utf-8')
    print('BOOT6 family only. Identify the flashed build by its boot.img SHA-256.')
    print('--- PMIC and adjacent slots ---')
    for event in checkpoints(data, table):
        print(event)
    print('--- Milestones and last recorded event ---')
    for event in decode(data, table):
        print(event)
