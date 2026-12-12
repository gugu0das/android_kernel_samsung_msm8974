#!/usr/bin/env python3
"""Show BOOT7 proxy events from a SHA-256 paired E470S LogKit TAR."""
import argparse
from pathlib import Path
from read_boot6 import load, MARK, SLOT


def decode(data, table):
    names = {r.split('\t')[0]: r.split('\t')[2] for r in table.splitlines()[1:]}
    if names.get('362') != 'regulator_proxy_consumer_remove_all':
        raise ValueError('Wrong slot table')
    session, last, seen = None, None, False
    for n, line in enumerate(data.splitlines(), 1):
        mark = MARK.fullmatch(line)
        if session and (b'sbl1_ddr_init' in line or
                        (line.startswith(b'E470D1 ') and
                         (not mark or mark[1] != session or mark[2] in (b'BEGIN', b'P7_BUILD')))):
            yield 'Last recorded event  ' + last
            last = session = None
        if mark and mark[2] == b'P7_BUILD':
            session, seen = mark[1], True
            yield 'BOOT7 session ' + session.decode()
        if not session:
            continue
        if mark:
            stage, value = mark[2].decode(), mark[3].decode()
            if stage.endswith(('_USERS_PRE', '_USERS_POST')):
                detail = ' users=' + value
            elif stage.startswith('P7_') and not stage.endswith('_RET'):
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
        yield 'No P7_BUILD marker. Cannot identify a BOOT7 session.'


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('capture', type=Path)
    parser.add_argument('--table', type=Path, default=Path(__file__).with_name('initcalls.tsv'))
    args = parser.parse_args()
    for event in decode(load(args.capture), args.table.read_text(encoding='utf-8')):
        print(event)
