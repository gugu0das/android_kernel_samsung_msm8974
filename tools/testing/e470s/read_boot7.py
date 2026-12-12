#!/usr/bin/env python3
"""Show BOOT7 proxy events from a SHA-256 paired E470S LogKit TAR."""
import argparse
from pathlib import Path
from read_boot6 import load, MARK, SLOT


def decode(data, table, version=7):
    if version not in (7, 8, 9, 10):
        raise ValueError('Unsupported marker version')
    build = b'P%d_BUILD' % version
    names = {r.split('\t')[0]: r.split('\t')[2] for r in table.splitlines()[1:]}
    if names.get('362') != 'regulator_proxy_consumer_remove_all':
        raise ValueError('Wrong slot table')
    session, last, seen = None, None, False
    for n, line in enumerate(data.splitlines(), 1):
        mark = MARK.fullmatch(line)
        if session and (b'sbl1_ddr_init' in line or
                        (line.startswith(b'E470D1 ') and
                         (not mark or mark[1] != session or mark[2] in (b'BEGIN', b'P7_BUILD', b'P8_BUILD', b'P9_BUILD', b'P10_BUILD')))):
            yield 'Last recorded event  ' + last
            last = session = None
        if mark and mark[2] == build:
            session, seen = mark[1], True
            yield 'BOOT%d session ' % version + session.decode()
        if not session:
            continue
        if mark:
            stage, value = mark[2].decode(), mark[3].decode()
            if stage == 'P10_PEERS':
                v = int(value)
                detail = ' registered(A,S)=(%d,%d) enable(A,S)=(%d,%d)' % tuple((v >> i) & 1 for i in range(4))
            elif stage.startswith('P10_') and stage.endswith('_KEYS'):
                v = int(value)
                detail = ' mask=%#x swen=%d uv=%d' % (v, v & 1, (v >> 1) & 1)
            elif stage in ('P10_V_MIN', 'P10_V_RPM_IN', 'P10_V_OLD') or stage.endswith('_UV'):
                detail = ' request_uV=' + value
            elif stage in ('P8_CORE_LOCKED', 'P10_V_LOCKED') or stage.endswith(('_USERS_PRE', '_USERS_POST')):
                detail = ' users=' + value
            elif (stage in ('P8_A_ACK_IN', 'P8_S_ACK_IN') or
                  (stage.startswith('P9_') and stage != 'P9_BUILD')):
                detail = ' msg_id=%d' % (int(value) & 0xffffffff)
            elif stage in ('P8_ACTIVE_EN', 'P8_SLEEP_EN'):
                detail = ' enable=' + value
            elif stage in ('P8_RPM_LOCK_IN', 'P8_A_SEND_IN', 'P8_S_SEND_IN'):
                detail = ' atomic=' + value
            elif stage.startswith(('P7_', 'P8_')) and not stage.endswith('_RET'):
                detail = ''
            else:
                detail = (' cpu=' if stage == 'CPU_UP_ID' else ' rc=') + value
            last = '%d %s%s' % (n, stage, detail)
            yield last
        else:
            s = SLOT.fullmatch(line)
            if not s or (s[1] == b'+') != (s[3] is None):
                continue
            index = s[2].decode()
            last = '%d %s %s' % (n, line.decode(), names.get(index, 'unknown slot'))
            if index >= '361' or (s[3] and int(s[3])):
                yield last
    if session:
        yield 'Last recorded event  ' + last
    if not seen:
        yield 'No P%d_BUILD marker. Cannot identify a BOOT%d session.' % (version, version)


def main(version):
    parser = argparse.ArgumentParser(description='Read BOOT%d from a SHA-256 paired LogKit TAR' % version)
    parser.add_argument('capture', type=Path)
    parser.add_argument('--table', type=Path, default=Path(__file__).with_name('initcalls.tsv'))
    args = parser.parse_args()
    for event in decode(load(args.capture), args.table.read_text(encoding='utf-8'), version):
        print(event)


if __name__ == '__main__':
    main(7)
