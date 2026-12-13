#!/usr/bin/env python3
"""Report late handoff milestones in INT20-C1 or --c2 sessions of a paired LogKit TAR."""
import argparse
from pathlib import Path

from read_boot6 import MARK, SLOT, load


def decode(data, *, c2=False):
    tag = b'I20C2_BUILD' if c2 else b'I20C1_BUILD'
    ids = {'M2_QUEUE', 'M2_MATCH', 'M2_ORPHAN', 'M2_ACK_LOCK',
           'M2_ACK_WAIT', 'M2_WOKE', 'M2_NO_ENTRY'}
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
        if mark and mark.groups()[1:] == (tag, b'0'):
            current, found = mark[1], True
        if not current:
            continue
        if mark:
            key, value = mark[2].decode(), int(mark[3])
            ordinal = key.startswith(('C20_D_', 'C20_U_', 'C20_F_', 'C20_V_'))
            field = 'index' if ordinal else 'rc'
            if key in ids or key == 'M2_SEND_RET':
                field = 'message_id'
                value &= 0xffffffff
                if key == 'M2_SEND_RET' and value in (0, 1):
                    field = 'failed_send' if not value else 'buffered_or_empty'
            elif key in ('M2_A_KHZ', 'M2_S_KHZ'):
                field = 'requested_kHz'
            elif key in ('M2_PEER_EN', 'M2_REFS'):
                field = 'enabled' if key == 'M2_PEER_EN' else 'refs'
            last = '%d %s %s=%d' % (pos, key, field, value)
            if key.startswith(('C20_', 'M2_', 'I20C1_', 'I20C2_', 'P7_DONE', 'P7_S1_VOTE_RET',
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
        yield 'No %s marker. Cannot identify INT20-C%d.' % (tag.decode(), 2 if c2 else 1)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('capture', type=Path)
    parser.add_argument('--c2', action='store_true', help='only INT20-C2 sessions')
    args = parser.parse_args()
    for event in decode(load(args.capture), c2=args.c2):
        print(event)
