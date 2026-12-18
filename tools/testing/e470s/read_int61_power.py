#!/usr/bin/env python3
"""Supplement the pinned INT61 R2 report with first-boot S1 and clock records.

The reader validates the pair and selects the session. Never resolve a VDD
class to a controller, or pair V and R by position across missing records.
"""
import argparse
import hashlib
import io
import json
from pathlib import Path
import re
import subprocess
import sys
import tarfile


READER_SHA = '79e16ca50e0527b1b4dab1a593bc2e40f554c7e0afb4bf4c8d7eacf6a0981b5a'
BUILD = 'I61_C8BDC050'
DIAG = re.compile(rb'E470D1 3\.10\.84-e470s-dsi-boot6 id=([0-9a-f]{8}) '
                  rb'([A-Z0-9_]+) rc=(-?[0-9]+)')
RETURNS = ('P7_S1_DIS_RET', 'P7_S1_MODE_RET', 'P7_S1_VOTE_RET', 'C20_DONE')
MARKERS = ('P7_S1_PUT_OUT', 'P7_DONE', 'C20_ENTER', 'C20_VDD_LIMIT')


def summarize(data, row):
    """Use only LF-based, inclusive first_lines from R2 on this exact TAR."""
    lo, hi = row['first_lines']
    lines = data.split(b'\n')
    if not 1 <= lo <= hi < len(lines):
        raise ValueError('incomplete first boot')
    single = {tag: [] for tag in RETURNS + MARKERS}
    supplies = []
    negative = []
    for number in range(lo, hi + 1):
        match = DIAG.fullmatch(lines[number - 1])
        if not match:
            continue
        if match[1].decode() != row['sid']:
            raise ValueError('mixed session')
        tag, value = match[2].decode(), int(match[3])
        if tag in single:
            field = 'rc' if tag in RETURNS else 'marker_value'
            single[tag].append({'line': number, field: value})
        elif tag.startswith(('C20_V_', 'C20_R_')):
            field = 'ordinal' if tag.startswith('C20_V_') else 'rc'
            supplies.append({'line': number, 'tag': tag, field: value})
        else:
            continue
        if field == 'rc' and value < 0:
            negative.append({'line': number, 'tag': tag, 'rc': value})

    # Preserve conflicting observations. A later zero never erases an error.
    steps = {}
    for tag, hits in single.items():
        if not hits:
            steps[tag] = {'state': 'unobserved'}
        elif len(hits) == 1:
            steps[tag] = dict(state='observed', **hits[0])
        else:
            steps[tag] = {'state': 'ambiguous', 'records': hits}
    return dict(steps=steps, supply_events=supplies, negative_returns=negative)


def read_power(reader, archive):
    if hashlib.sha256(reader.read_bytes()).hexdigest() != READER_SHA:
        raise ValueError('INT61 R2 checksum mismatch')
    result = subprocess.run([sys.executable, '-IB', str(reader.resolve()), str(archive)],
                            stdout=subprocess.PIPE, check=False)
    row = json.loads(result.stdout)
    if result.returncode or row.get('status') != 'FIRST_INT61' or row.get('build') != BUILD:
        raise ValueError(row.get('reason', 'unverified INT61 session'))

    # The reader has already checked the sidecar, capture status, unique
    # member and recovery boundary. Bind the second read to that snapshot.
    snapshot = archive.read_bytes()
    if hashlib.sha256(snapshot).hexdigest() != row['tar_sha256']:
        raise ValueError('TAR changed since R2 verification')
    with tarfile.open(fileobj=io.BytesIO(snapshot), mode='r:') as tf:
        member = next(m for m in tf if m.name in ('last_kmsg.txt', './last_kmsg.txt'))
        data = tf.extractfile(member).read()
    report = summarize(data, row)
    for key in ('build', 'tar_sha256', 'sid', 'first_lines', 'later_launches_ignored'):
        report[key] = row[key]
    report['status'] = 'FIRST_INT61_POWER'
    report['limits'] = ('Empty means unobserved. V is a cleanup ordinal and R is a return code. '
                        'No pairing or controller identity inferred. C20_DONE is local to '
                        'clock cleanup. It cannot prove individual success or boot.')
    return report


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('reader', type=Path, help='preserved INT61-LogKit-R2.pyz')
    cli.add_argument('archive', type=Path, help='E470S-logs.tar beside E470S-logs.sha256')
    args = cli.parse_args()
    try:
        report = read_power(args.reader, args.archive)
    except (OSError, ValueError, tarfile.TarError, EOFError) as exc:
        print(json.dumps({'status': 'UNKNOWN', 'reason': str(exc)}))
        return 2
    print(json.dumps(report, indent=2))
    return 0


if __name__ == '__main__':
    sys.exit(main())
