#!/usr/bin/env python3
"""Exercise the INT61 power supplement and original R2 CLI with synthetic pairs."""
import argparse
from hashlib import sha256
import io
import json
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile


SCRIPT = Path(__file__).with_name('read_int61_power.py')
LOADER = (b'{1} sbl1_ddr_init\ncmdline: sec_log=0x100000@0x10000008 '
          b'sec_dbg=0x80000@0x10100008\n')
BOOT = LOADER + b'Booting Linux'
RECOVERY = LOADER + b'RECOVERY BOOTING\nBooting Linux\n'
BUILD = 'I61_C8BDC050'
DIS, VOTE = 'P7_S1_DIS_RET', 'P7_S1_VOTE_RET'
V, R = 'C20_V_VDD_DIG', 'C20_R_VDD_DIG'
ENTER, DONE = 'C20_ENTER', 'C20_DONE'
START = [(DIS, 0), (VOTE, 0), ('P7_DONE', 0), (ENTER, 0)]
END = [(V, 1), (R, 0), (DONE, 0)]


def boot(events, offset=0, build=BUILD):
    sid = offset + len(BOOT)
    rows = [('PRE_IRQ', 0), ('BEGIN', 0), (build, 0)] + events
    return BOOT + b''.join(
        f'\nE470D1 3.10.84-e470s-dsi-boot6 id={sid:08x} {tag} rc={rc}\n'.encode()
        for tag, rc in rows)


def check(reader, directory):
    archive = directory / 'E470S-logs.tar'

    def run(first, *, reject=False, checksum=True, program=reader):
        data = first + RECOVERY
        with tarfile.open(archive, 'w') as tf:
            for name, blob in [('last_kmsg.txt', data),
                               ('status.tsv', b'/proc/last_kmsg\tOK\t%d\n' % len(data))]:
                item = tarfile.TarInfo(name)
                item.size = len(blob)
                tf.addfile(item, io.BytesIO(blob))
        digest = sha256(archive.read_bytes()).hexdigest() if checksum else '0' * 64
        archive.with_suffix('.sha256').write_text(digest + '  E470S-logs.tar\n')
        proc = subprocess.run([sys.executable, '-IB', str(SCRIPT), str(program), str(archive)],
                              stdout=subprocess.PIPE, check=False)
        row = json.loads(proc.stdout)
        if reject:
            assert proc.returncode == 2 and row['status'] == 'UNKNOWN'
            assert 'steps' not in row and 'supply_events' not in row
            return
        assert proc.returncode == 0 and row['status'] == 'FIRST_INT61_POWER'
        assert row['tar_sha256'] == digest and row['build'] == BUILD
        for event in row['supply_events'] + row['negative_returns']:
            assert b' ' + event['tag'].encode() + b' rc=' in data.split(b'\n')[event['line'] - 1]
        return row

    ok = run(boot(START + END))
    assert not ok['negative_returns'] and ok['steps'][DIS]['rc'] == 0
    assert ok['steps'][ENTER]['marker_value'] == 0 and 'rc' not in ok['steps'][ENTER]
    assert ok['steps'][DONE]['rc'] == 0 and ok['steps'][VOTE]['rc'] == 0
    assert ok['steps']['P7_S1_MODE_RET'] == {'state': 'unobserved'}

    nack = run(boot([(DIS, -22)] + START[1:] + END))
    assert nack['steps'][DIS]['rc'] == -22 and nack['steps'][VOTE]['rc'] == 0
    assert nack['steps']['P7_DONE']['state'] == 'observed' and nack['steps'][DONE]['rc'] == 0
    assert [(e['tag'], e['rc']) for e in nack['negative_returns']] == [(DIS, -22)]

    partial = run(boot([(ENTER, 0)]))
    assert partial['steps'][ENTER]['state'] == 'observed'
    assert all(partial['steps'][k]['state'] == 'unobserved' for k in (DIS, VOTE, DONE))
    assert partial['supply_events'] == []

    multiple = run(boot(START + [(V, 1), (R, 0), (V, 2), (R, -5), (DONE, 0)]))
    events = multiple['supply_events']
    assert [{k: v for k, v in e.items() if k != 'line'} for e in events] == [
        {'tag': V, 'ordinal': 1}, {'tag': R, 'rc': 0},
        {'tag': V, 'ordinal': 2}, {'tag': R, 'rc': -5}]
    assert multiple['steps'][DONE]['rc'] == 0 and multiple['negative_returns'] == [events[-1]]

    missing = run(boot(START + [(V, 1), (V, 2), (R, -5), (R, 0), (V, 3)]))
    assert [e['tag'] for e in missing['supply_events']] == [V, V, R, R, V]
    assert all('ordinal' not in e for e in missing['supply_events'] if e['tag'] == R)
    assert missing['steps'][DONE]['state'] == 'unobserved'

    duplicate = run(boot([(DIS, -22), (DIS, 0), (ENTER, 0), (DONE, -5), (DONE, 0)]))
    for tag, error in [(DIS, -22), (DONE, -5)]:
        step = duplicate['steps'][tag]
        assert step['state'] == 'ambiguous' and 'rc' not in step
        assert [e['rc'] for e in step['records']] == [error, 0]

    cut = RECOVERY + boot(START + [(V, 1)], len(RECOVERY))
    later = run(cut + boot([(DIS, -22)] + START[1:] + END, len(cut)))
    assert later['later_launches_ignored'] == 1 and not later['negative_returns']
    assert later['steps'][DONE]['state'] == 'unobserved'
    assert [e['tag'] for e in later['supply_events']] == [V]
    assert later['first_lines'][0] == 1 + RECOVERY.count(b'\n')

    limit = run(boot([(VOTE, -5), ('C20_VDD_LIMIT', 65), (DONE, -22)]))
    assert limit['steps'][ENTER]['state'] == 'unobserved' and not limit['supply_events']
    assert [e['rc'] for e in limit['negative_returns']] == [-5, -22]

    wrong = boot(START, build='I60_97D2918F')
    run(wrong + boot(START + END, len(wrong)), reject=True)
    run(boot(START + END).replace(b' P7_DONE rc=0', b' I60_97D2918F rc=0'), reject=True)
    run(boot(START + END).replace(b' C20_DONE rc=0', b' C20_DONE rc='), reject=True)
    run(boot(START + END), checksum=False, reject=True)
    run(boot(START + END), program=SCRIPT, reject=True)
    print('PASS INT61 power supplement: 8 accepted, 5 rejected (synthetic TAR pairs)')


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('reader', type=Path)
    args = cli.parse_args()
    if not __debug__:
        cli.error('assertions required')
    with tempfile.TemporaryDirectory() as root:
        check(args.reader.resolve(), Path(root))
