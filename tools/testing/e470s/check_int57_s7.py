#!/usr/bin/env python3
"""Compare S:7 readback and retry snapshots with the pinned INT57 CLI.

Run linked CPU1/CPU2 ARM instructions and the CPU0 reporting code. Model
SFPB arbitration, peer firmware release, scheduling order, caches and IRQs.
The recovery envelope and malformed log controls use synthetic bytes.
"""
import argparse
from hashlib import sha256
from pathlib import Path
from zlib import crc32

from check_handoff_lock import Window, layout
from check_int56_phase import Late, RECOVERY, header, parse
from check_int56_s7_peer import Peer
from check_pc_balance import exercise
from check_resume_wait import ResumeWait
from check_rpm_route import pinned
from check_s7_readback import transactions

READER57 = '541549785a3feb1148002a40989145ee6f330ffe9ab3e632746c9fe22b046ad5'
MATCH = 29 * 8


def check(boot, reader):
    assert sha256(reader.read_bytes()).hexdigest() == READER57
    image, s = pinned(boot, '57')
    reg = layout(boot.read_bytes())
    transactions('57', image, s, reg)

    def run(probe):
        assert exercise(image, s, 'fixed', 3, 2, observer=probe, handoff=probe) == 4
        return probe

    def snapshot(probe, final, late, token, matched):
        raw = probe.saved if final else probe.observed
        assert len(raw) == 240
        payload = probe.head + raw + b'\n'
        decoded = parse(reader, payload + RECOVERY, '57')
        cells = decoded['slots']
        assert len(cells) == 30 and cells['s7-first'] == token
        assert cells['phase-after-signal'] == late
        assert cells['s7-match'] == matched
        assert decoded['s7_match_source'] == {
            'A2': 'stopper', 'L2': 'after_suspend', None: None}[matched]
        assert decoded['s7_acquire'] == ('matched' if matched else 'unobserved')
        rc = 'T2' if probe.case == 'abort' else 'Z2'
        assert cells['suspend-result'] == (rc if final else None)
        assert not decoded['continuation'] and not decoded['user']
        assert all(cells[x] is None for x in (
            'iar-source', 'rx-observed', 'resumed', 'picked', 'stop-return'))
        return payload

    traces = {}
    for order in ('returned', 'retrying', 'published'):
        probe = run(Peer(reg, order, '57'))
        late = 'u2' if probe.published else 't2'
        traces[order] = snapshot(probe, False, late, 'B2', None if probe.delayed else 'A2')
        snapshot(probe, True, late, 'B2', 'L2' if probe.delayed else 'A2')
        print('PASS', order, late, 'before/after modeled SCM fallthrough')
    acquired, waiting = traces['returned'], traces['retrying']
    assert acquired[:-9] == waiting[:-9]
    assert acquired[-9:-7] == b'A2' and waiting[-9:-1] == b'.' * 8
    assert acquired[:-17] == traces['published'][:-17]
    print('PASS same 29 cells, retry vs acquired before phase publication distinguished')

    for case in ('abort', 'resume'):
        for site, late in [('before-u', 't'), ('remote-busy', 't'),
                           ('remote-busy', 'u'), ('remote-busy', 'H')]:
            obs = run(Late('57', case, site, reg, late))
            token = 'B2' if obs.contended else 'F2'
            delayed = obs.contended and late == 't'
            snapshot(obs, False, late + '2', token, None if delayed else 'A2')
            snapshot(obs, True, late + '2', token, 'L2' if delayed else 'A2')
        print('PASS', case, 'first match, delayed release, u2 and H2')

    # CPU2 is already returning when the source starts tracing.
    # The late match survives even if PID 1 closes before the worker sample.
    for pause in (None, 'S8_SIG_OUT'):
        for irq in ('live', 'pending'):
            wait = ResumeWait(irq, reg, pause)
            window = Window('57', 'resume', 'scm_call_atomic1', 'H', reg)
            assert exercise(image, s, 'fixed', 3, 2, handoff=window, post_resume=wait) == 1
            wait.verify(expect_late_match=True)
            wait.check_slot(28, None if pause else 'D2')
            wait.check_slot(29, 'L2')
    print('PASS L2 survives both stopper orders, IRQ dispatch and deferral')

    # Synthetic CLI controls. No deduction about time from a blank slot.
    def replace(code, crc):
        tag = crc32(bytes([MATCH // 8]) + code, crc) & 0xffffff
        return acquired[:-9] + code + f'{tag:06x}\n'.encode() + RECOVERY

    for bad in (acquired[:-5] + b'....\n' + RECOVERY,
                acquired[:-5] + RECOVERY,
                replace(b'A2', probe.crc ^ 1),
                replace(b'A1', probe.crc),
                replace(b'L2', probe.crc),
                acquired.replace(b'I57_284AF0E5', b'I56_F7A198A2') + RECOVERY):
        parse(reader, bad)
    # The later launch needs its own cursor, session ID and per-cell CRCs.
    head, key = header('57', len(waiting))
    body = bytearray(acquired[-241:-1])
    for i in range(30):
        off = 8 * i
        if body[off:off+2] != b'..':
            tag = crc32(bytes([i]) + body[off:off+2], key) & 0xffffff
            body[off+2:off+8] = f'{tag:06x}'.encode()
    mixed = parse(reader, waiting + head + body + b'\n' + RECOVERY, '57')
    assert mixed['later_launches_ignored'] == 1 and mixed['s7_acquire'] == 'unobserved'
    print('PASS 6 invalid controls rejected, later-boot-only A2 ignored')


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('int57', type=Path)
    cli.add_argument('reader57', type=Path)
    args = cli.parse_args()
    if not __debug__:
        cli.error('assertions required')
    check(args.int57, args.reader57)
