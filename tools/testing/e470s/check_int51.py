#!/usr/bin/env python3
"""Verify the pinned INT51 Boot file, independent of the INT49/50 baseline."""
import argparse
import json
from pathlib import Path

import check_cpu_pm_veto as pm
import check_stopper_race as race
import check_vboard as board


def run(data, symbols, enter=False):
    folder = Path(__file__).parent
    manifest = json.loads((folder / 'vboard_int51.json').read_bytes())
    common = (folder / 'vboard_int50.json').read_bytes()
    if board.digest(common) != manifest['common_manifest']:
        raise ValueError('wrong common manifest')
    pins = json.loads(common)
    if '51' in pins['builds'] or board.digest(symbols) != manifest['system_map']:
        raise ValueError('unexpected build or wrong INT51 System.map')
    pins['builds']['51'] = manifest
    kernel = board.read_boot(data, '51', pins)
    image, syms, _, rd = kernel
    assert image.count(manifest['marker'].encode()) == 1
    for old in ('49', '50'):
        assert pins['builds'][old]['marker'].encode() not in image
    assert b'e470s@magma-int51' in image
    board.compare_saw({'51': kernel}, True)
    board.sgi.check(image, syms, False)
    pm.run(image, symbols.decode(), 'fixed')
    race.run_orders(image, syms)
    if enter:
        z, ramdisk, tables = board.entry.parts(data)
        assert ramdisk == rd and len(tables) == 4
        for selector, dt in sorted(tables.items()):
            print('ARM entry %08x-r%02d' % selector)
            board.entry.execute(z, ramdisk, dt, image, 'unmapped')
    print('PASS INT51 packaged ARM, synthetic timing and IRQ delivery')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('boot', type=Path)
    parser.add_argument('system_map', type=Path)
    parser.add_argument('--enter', action='store_true', help='also run each ARM entry to start_kernel')
    args = parser.parse_args()
    if not __debug__:
        parser.error('assertions required')
    run(args.boot.read_bytes(), args.system_map.read_bytes(), args.enter)
