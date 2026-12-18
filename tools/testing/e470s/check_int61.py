#!/usr/bin/env python3
"""Replay a pinned INT61 boot image and its offline reader. No device I/O.

The control image has the same board tables and LogKit slot layout. Only
the image under test supplies linked ARM code for the INT61 assertions.
"""
import argparse
from hashlib import sha256
from pathlib import Path
from struct import unpack_from

import check_arm_entry as entry
from check_int55_reader import RECOVERY
from check_int56_phase import MARK, header, parse
from check_int59_late import READER61, check as races
from check_int59_pick import compare
from check_int60_live import suite as live
from check_int60_next import check as proxy_to_clock
from check_int60_owner import config, suite as common
from check_int60_s1 import READER60, check as s1
from check_rpm_route import pinned


def versions(f):
    elf = f.read_bytes()
    assert elf[:6] == b'\x7fELF\x01\x01' and unpack_from('<H', elf, 18)[0] == 40
    start, = unpack_from('<I', elf, 32)
    step, count, string_idx = unpack_from('<3H', elf, 46)

    def section(i):
        off, size = unpack_from('<II', elf, start + step*i + 16)
        return elf[off:off+size]

    names = section(string_idx)

    def name(i):
        idx, = unpack_from('<I', elf, start + step*i)
        return names[idx:].split(b'\0', 1)[0]

    i, = (x for x in range(count) if name(x) == b'__versions')
    block = section(i)
    assert len(block) and len(block) % 64 == 0
    return {block[p+4:p+64].split(b'\0', 1)[0].decode(): unpack_from('<I', block, p)[0]
            for p in range(0, len(block), 64)}


def check_modules(before, after, build):
    """Read the old and new IMG export tables and Kbuild module imports."""
    def exports(pair):
        raw, syms = pair
        return {name[10:]: unpack_from('<I', raw, addr - 0xc0008000)[0]
                for name, addr in syms.items() if name.startswith('__kcrctab_')}

    old, new = exports(before), exports(after)
    assert old.keys() == new.keys()
    changed = {k for k, v in old.items() if new[k] != v}
    assert changed == {
        'clk_disable', 'clk_enable', 'clk_get_parent', 'clk_get_parent_sel',
        'clk_get_rate', 'clk_prepare', 'clk_reset', 'clk_round_rate',
        'clk_set_flags', 'clk_set_max_rate', 'clk_set_parent', 'clk_set_rate',
        'clk_unprepare', 'msm_clock_register', 'of_msm_clock_register',
        'parent_to_src_sel',
    }
    assert (build / 'arch/arm/boot/Image').read_bytes() == after[0]
    rows = (build / 'Module.symvers').read_text().splitlines()
    full = {row[1]: int(row[0], 16) for row in map(str.split, rows)}
    linked = {row[1]: int(row[0], 16) for row in map(str.split, rows)
              if row[2] == 'vmlinux'}
    assert linked == new
    files = sorted(build.rglob('*.ko'))
    assert len(files) == 17
    impacted = set()
    total = 0
    for f in files:
        used = versions(f)
        total += len(used)
        assert used and all(full[k] == val for k, val in used.items()), f.name
        delta = changed & used.keys()
        if delta:
            print('Requires matching rebuilt module', f.name, sorted(delta))
            impacted.add(f.name)
    assert impacted == {'mcDrvModule.ko', 'tspp.ko'}
    print('PASS', len(new), 'kernel exports,', len(changed), 'changed CRCs,',
          len(files), 'rebuilt modules,', total, 'import CRCs')


def verify(image, reader, control, previous, build):
    assert sha256(reader.read_bytes()).hexdigest() == READER61
    assert sha256(previous.read_bytes()).hexdigest() == READER60
    before = pinned(control, '60')
    now = pinned(image, '61')
    assert config(before[0]) == config(now[0])
    assert now[0].count(MARK['61'].encode()) == 1
    assert MARK['60'].encode() not in now[0]
    if build:
        check_modules(before, now, build)
    old = common(before, False)
    new = common(now, True)
    assert old[:2] == new[:2]
    live(before, False, False)
    live(now, True, True)
    print('PASS class 4+4 and individual 12+12, INT60 control vs INT61')
    s1(image, '61', reader)
    proxy_to_clock(image, reader, '61')
    sample = races(image, reader, '61')
    compare(image, reader, '61')
    old_sample = sample.replace(MARK['61'].encode(), MARK['60'].encode())
    assert old_sample != sample
    # Only the marker was edited for this cross-reader negative control.
    parse(previous, old_sample + RECOVERY, '60')
    parse(reader, old_sample + RECOVERY)
    parse(previous, sample + RECOVERY)
    parse(reader, sample + RECOVERY, '61')
    for first, later in [(sample, '60'), (old_sample, '61')]:
        second, _ = header(later, len(first))
        pair = first + second + b'.' * 256 + b'\n' + RECOVERY
        if later == '60':
            row = parse(reader, pair, '61')
            assert row['later_launches_ignored'] == 1
        else:
            parse(reader, pair)
    print('PASS INT60/61 CLI controls, distinct first boot markers')
    z, rd, tables = entry.parts(image.read_bytes())
    for key, blob in sorted(tables.items()):
        print('ARM entry %08x-r%02d' % key)
        entry.execute(z, rd, blob, now[0], 'busy' if key[1] else 'unmapped')


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    for name in ('int61', 'reader61', 'int60', 'reader60'):
        cli.add_argument(name, type=Path)
    cli.add_argument('--build', type=Path, help='corresponding ARM output with 17 modules')
    args = cli.parse_args()
    if not __debug__:
        cli.error('assertions required')
    verify(args.int61, args.reader61, args.int60, args.reader60, args.build)
