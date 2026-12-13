#!/usr/bin/env python3
"""Report late handoff milestones in INT20-C1 sessions of a paired LogKit TAR."""
import argparse
from pathlib import Path

from read_boot6 import MARK, SLOT, load


def decode(data):
    current, last = None, None
    found = False
    for pos, raw in enumerate(data.splitlines(), 1):
        mark = MARK.fullmatch(raw)
        if current and (b'sbl1_ddr_init' in raw or
                        (raw.startswith(b'E470D1 ') and
                         (not mark or mark[1] != current or mark[2] == b'BEGIN'
                          or mark[2].endswith(b'_BUILD')))):
            yield 'Last recorded event  '+last
            current = last = None
        if mark and mark.groups()[1:] == (b'I20C1_BUILD', b'0'):
            current, found = mark[1], True
        if not current:
            continue
        if mark:
            key, value = mark[2].decode(), int(mark[3])
            ordinal = key.startswith(('C20_D_', 'C20_U_', 'C20_F_', 'C20_V_'))
            last = '%d %s %s=%d' % (pos, key, 'index' if ordinal else 'rc', value)
            if key.startswith(('C20_', 'I20C1_', 'P7_DONE', 'P7_S1_VOTE_RET',
                               'INIT_', 'MOUNT_', 'PANIC_', 'FRAME_', 'PANEL_', 'DWC3_', 'USB_')):
                yield last
        else:
            slot = SLOT.fullmatch(raw)
            if not slot or (slot[1] == b'+') != (slot[3] is None):
                continue
            last = '%d %s' % (pos, raw.decode())
            if int(slot[2], 16) >= 0x362:
                yield last
    if last:
        yield 'Last recorded event  '+last
    if not found:
        yield 'No I20C1_BUILD marker. Cannot identify INT20-C1.'


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('capture', type=Path)
    for event in decode(load(parser.parse_args().capture)):
        print(event)
