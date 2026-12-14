#!/usr/bin/env python3
"""Report late handoff milestones in INT20-C1, --c2, --c3, --c4, --c5, --c6, --c7 or --c8 sessions of a paired LogKit TAR."""
import argparse
from pathlib import Path

from read_boot6 import MARK, SLOT, load


def decode(data, *, c2=False, c3=False, c4=False, c5=False, c6=False, c7=False, c8=False, first=False):
    if sum((c2, c3, c4, c5, c6, c7, c8)) > 1:
        raise ValueError('select a single build')
    version = 8 if c8 else 7 if c7 else 6 if c6 else 5 if c5 else 4 if c4 else 3 if c3 else 2 if c2 else 1
    tag = ('I20C%d_BUILD' % version).encode()
    builds = {('I20C%d_BUILD' % i).encode() for i in range(1, 9)}
    started = seen_build = False
    ids = {'M2_QUEUE', 'M2_MATCH', 'M2_ORPHAN', 'M2_ACK_LOCK',
           'M2_ACK_WAIT', 'M2_WOKE', 'M2_NO_ENTRY', 'X3_QUEUE', 'X3_RX',
           'X3_MATCH', 'X3_ORPHAN', 'X3_LOOKUP', 'X3_NO_ENTRY', 'X3_ACK_LOCK',
           'X3_ACK_WAIT', 'X3_WOKE', 'R7_WAKE'}
    current, last = None, None
    found = False
    for pos, raw in enumerate(data.splitlines(), 1):
        if first and b'sbl1_ddr_init' in raw:
            if started:
                break
            started = True
        mark = MARK.fullmatch(raw)
        if first and mark and mark[2] == b'BEGIN':
            if current:
                break
            started = True
        if first and mark and mark[2] in builds:
            if seen_build:
                break
            started = seen_build = True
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
            if key in ids or key in ('M2_SEND_RET', 'X3_SEND_RET'):
                field = 'message_id'
                value &= 0xffffffff
                if key in ('M2_SEND_RET', 'X3_SEND_RET') and value in (0, 1):
                    field = 'failed_send' if not value else 'buffered_or_empty'
            elif key in ('M2_A_KHZ', 'M2_S_KHZ'):
                field = 'requested_kHz'
            elif key in ('M2_PEER_EN', 'X3_PEER_EN', 'X3_RPM_OUT',
                        'V4_LOCKED', 'V4_RPM_LOCKED', 'V4_PEER_EN'):
                field = 'enabled'
            elif key in ('M2_REFS', 'X3_REFS', 'X3_REFS_LEFT'):
                field = 'refs'
            elif key in ('X3_DATA', 'X3_TASK', 'R7_IRQ', 'R7_EVENT', 'R7_PACKET',
                          'R7_OTHER', 'R7_EMPTY', 'R7_AGAIN'):
                field = 'watched_id'  # channel activity is not proof of a match
                value &= 0xffffffff
            elif key.startswith('V4_') and key.endswith('_HZ'):
                field = 'Hz'
                value &= 0xffffffff
            elif key in ('X3_RPM_LOCK', 'V4_RPM_ID'):
                field = 'resource_id'
            elif key == 'X3_WRITTEN':
                field = 'bytes' if value >= 0 else 'errno'
            elif key in ('X3_A_REQ', 'X3_S_REQ'):
                field = 'requested_value'
                value &= 0xffffffff
            elif key in ('S6_SCHED_IN', 'S6_SCHED_OUT', 'S6_WORK_OUT', 'S8_SWITCH',
                          'S8_WAIT_IN', 'S8_WAIT_OUT'):
                field = 'observed_cpu'
            elif key in ('S6_STOP_IN', 'S6_SAME', 'S6_INACTIVE'):
                field = 'selected_cpu'
            elif key in ('S6_LOG_LOST', 'R7_LOG_LOST', 'S8_GAP'):
                field = 'lost_samples'
            elif key in ('S8_CREDIT', 'S8_WAKE'):
                field = 'wake_accepted'
            elif key in ('E5_MAP_IN', 'E5_MAP_OK'):
                field = 'phdr_index'
            elif key == 'E5_PHNUM':
                field = 'count'
            elif key == 'E5_READ_RET' and value >= 0:
                field = 'bytes'
            last = '%d %s %s=%d' % (pos, key, field, value)
            if key.startswith(('S8_', 'I20C8_', 'R7_', 'I20C7_', 'S6_', 'I20C6_', 'E5_', 'U5_', 'I20C5_', 'PID1_MOUNT', 'CALLS_OUT',
                               'BASIC_OUT', 'P7_SYNC_DONE', 'C20_', 'M2_', 'X3_',
                               'I20C1_', 'I20C2_', 'I20C3_', 'I20C4_', 'V4_',
                               'P7_DONE', 'P7_S1_VOTE_RET', 'INIT_', 'MOUNT_',
                               'PANIC_', 'FRAME_', 'PANEL_', 'DWC3_', 'USB_')):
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
        yield 'No %s marker. Cannot identify INT20-C%d.' % (tag.decode(), version)


def pid1_evidence(rows):
    """Summarize positive observations in one already delimited C7/C8 boot."""
    steps = {}
    for line in rows:
        parts = line.split()
        if len(parts) == 3 and parts[0].isdigit() and '=' in parts[2]:
            steps[parts[1]] = int(parts[2].split('=', 1)[1])
    if not any(k in steps for k in ('I20C7_BUILD', 'I20C8_BUILD')):
        return 'PID1 build unavailable'
    # SIG_OUT can be printed after the waiter proceeds. A switch can also
    # predate the wait. Keep observations independent of the last line.
    markers = ('S6_WORK_OUT', 'S8_CB_RET', 'S8_SIG_IN', 'S8_COMPLETE',
               'S8_CREDIT', 'S8_WAKE', 'S8_SIG_OUT', 'S8_SWITCH',
               'S8_WAIT_OUT', 'S6_STOP_RET', 'S6_SCHED_OUT', 'S6_MM_IN',
               'E5_MM_RET', 'S8_GAP', 'S6_LOG_LOST')
    observed = ' '.join('%s=%d' % (k, steps[k]) for k in markers if k in steps)
    if not observed:
        return 'PID1 no migration or MM evidence'
    if 'S6_MM_IN' in steps or 'E5_MM_RET' in steps:
        result = 'MM path observed'
    elif any(k in steps for k in ('S8_WAIT_OUT', 'S6_STOP_RET', 'S6_SCHED_OUT')):
        result = 'caller return observed'
    else:
        result = 'caller return unconfirmed, missing tail possible'
    return 'PID1 '+result+' | '+observed


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('capture', type=Path)
    parser.add_argument('--first', action='store_true', help='stop at the next loader, even if the first build differs')
    group = parser.add_mutually_exclusive_group()
    group.add_argument('--c8', action='store_true', help='INT20-C8')
    group.add_argument('--c7', action='store_true', help='INT20-C7')
    group.add_argument('--c6', action='store_true', help='only INT20-C6 sessions')
    group.add_argument('--c5', action='store_true', help='only INT20-C5 sessions')
    group.add_argument('--c4', action='store_true', help='only INT20-C4 sessions')
    group.add_argument('--c3', action='store_true', help='only INT20-C3 sessions')
    group.add_argument('--c2', action='store_true', help='only INT20-C2 sessions')
    parser.add_argument('--pid1', action='store_true', help='summarize first C7/C8 resume evidence')
    args = parser.parse_args()
    if args.pid1 and not (args.first and (args.c7 or args.c8)):
        parser.error('--pid1 requires --first and either --c7 or --c8')
    events = decode(load(args.capture), c2=args.c2, c3=args.c3, c4=args.c4, c5=args.c5,
                    c6=args.c6, c7=args.c7, c8=args.c8, first=args.first)
    if args.pid1:
        print(pid1_evidence(events))
    else:
        for event in events:
            print(event)
