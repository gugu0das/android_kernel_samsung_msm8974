"""Replay INT55 completion observations through the pinned LogKit R2 CLI.

Use check_resume_wait.py's saved observations, not its scheduler simulation.
The loader, ordinary trace and TAR are synthetic. Only the slot writer and
S:7 publication/closure checks execute on the linked ARM image here.
"""
import argparse
import hashlib
import io
import json
from pathlib import Path
import struct
import subprocess
import sys
import tarfile
import tempfile
import zlib

import unicorn as uc
from unicorn.arm_const import (UC_ARM_REG_CPSR, UC_ARM_REG_LR, UC_ARM_REG_PC,
                               UC_ARM_REG_SP, UC_CPU_ARM_CORTEX_A15)

from check_handoff_lock import TID
from check_idle_abort import BASE, D, END, REGS, SENDER
from check_rpm_route import pinned
from check_sgi_window import RING

READER_SHA = '1f4a1ce868d6939c2312941c78f979001abc0b9672c17a019e0e39ed8877f7c2'
BUILD = 'I55_8F72A13F'
LOADER = (b'{1} sbl1_ddr_init\ncmdline: sec_log=0x100000@0x10000008 '
          b'sec_dbg=0x80000@0x10100008\n')
BOOT = LOADER + b'Booting Linux'
RECOVERY = LOADER + b'RECOVERY BOOTING\nBooting Linux\n'
WAIT, VECTOR, FIRST = 7, 22, 27


def observations(path):
    lines = path.read_text().splitlines()
    assert any(BUILD + ' boot/config/RD/DT verified' in line for line in lines)
    rows = [line for line in lines if line.startswith('PASS caller ')]
    assert len(rows) == 4
    for irq in ('live', 'pending'):
        for order, token in [(['report', 'close'], 'F2'), (['close', 'report'], 'blank')]:
            prefix = (f"PASS caller {irq} {order} ['wait', 'block', 'signal', 'remove', "
                      f"'out', 'return'] [(0, 1), (1, 0)] IRQ {2 if irq == 'live' else 0} "
                      "W2 S8_WAIT_OUT=2 S6_STOP_RET=0 s7-first ")
            assert rows.count(prefix + token) == 1
            yield irq, order, token


def frame(image, symbols, irq, order, *, base=0, tick=55, stale=False, tail=True,
          w2=None):
    # Absolute byte offsets, distinct even when two launches share a TAR.
    sid = base + len(BOOT)

    def lines(*items):
        return b''.join(f'\nE470D1 3.10.84-e470s-dsi-boot6 id={sid:08x} {item}\n'.encode()
                        for item in items)

    prefix = BOOT + lines('PRE_IRQ rc=0', 'BEGIN rc=0', BUILD + ' rc=0', 'INIT_TRY rc=0',
                          'E5_OPEN_RET rc=0', 'S6_SCHED_IN rc=0', 'S6_STOP_IN rc=2')
    pos = base + len(prefix)
    meta = f'{sid:08x} {tick:016x} {pos:08x}'
    head = f'S44V6 {meta} s0 d2 pid1 '
    crc = zlib.crc32(head.encode())
    prefix += f'\nS44ID {meta}\n{head}{crc:08x} '.encode()
    prefix += b' ' * (-(base + len(prefix)) % 4)

    # Seed the slot header only. The kernel computes each cell checksum.
    vm = uc.Uc(uc.UC_ARCH_ARM, uc.UC_MODE_ARM)
    vm.ctl_set_cpu_model(UC_CPU_ARM_CORTEX_A15)
    vm.mem_map(0xc0000000, 0x2000000)
    vm.mem_write(BASE, image)
    vm.mem_map(D, 0x20000)
    vm.reg_write(UC_ARM_REG_CPSR, 0xd3)

    def put(addr, val):
        vm.mem_write(addr, struct.pack('<I', val))

    def call(name, *args):
        vm.reg_write(UC_ARM_REG_SP, SENDER + 8128)
        vm.reg_write(UC_ARM_REG_LR, END)
        for r, a in zip(REGS, args):
            vm.reg_write(r, a)
        vm.emu_start(symbols[name], END, count=10000)
        assert vm.reg_read(UC_ARM_REG_PC) == END

    def stamp(i, pair):
        call('e470s_slot_stamp', i, ord(pair[0]), int(pair[1]))

    cells = RING + 8 + 128
    put(RING, 0x4d474f4c)
    vm.mem_write(cells, b'.' * 224)
    for name, value in [('ring', RING), ('slot_at', 128), ('slot_crc', crc), ('slot_live', 1)]:
        put(symbols[name], value)
    generation = 0x1200
    phase = generation | ord('C' if w2 is not None else 'H')
    put(symbols['e470s_cpu2_phase'], phase)
    put(symbols['e470s_s7_first'], (generation + (256 if stale else 0)) | TID)
    stamp(0, 'C0')
    call('e470s_idle_watch')
    for index, pair in [(1, 'E2'), (2, 'T2'), (8, 'C2'), (10, '42')]:
        stamp(index, pair)
    if w2 is not None:
        # Independent observations, not a simulated suspend or a task switch.
        # Keep the ordinary text fixed at S6_STOP_IN even on a W2 return.
        vector, stop = w2
        call('e470s_idle_report', phase)
        call('e470s_idle_step', ord('S'))
        if vector:
            call('e470s_idle_step', ord('W'))
        if stop:
            stamp(WAIT, 'W2')
            call('e470s_slot_end')
        raw = bytes(vm.mem_read(cells, 224))
        for index, present in [(VECTOR, vector), (WAIT, stop)]:
            cell = raw[8*index:8*index+8]
            assert (cell[:2] == b'W2') if present else (cell == b'.' * 8)
        return prefix, raw, b'\n'
    for index, pair in [(12, 'H2'), (13, 'H2'),
                        (24, 'Z2'), (25, 'J2'), (26, 'O2'), (17, 'Y2'), (18, 'K2'),
                        (19, 'R2'), (11, 'Y2'), (20, 'D2')]:
        stamp(index, pair)
    if irq == 'live':
        stamp(9, 'A2')
        stamp(3, 'H2')
    stamp(5, 'S2')
    stamp(6, 'R2')
    after = lines('S8_SWITCH rc=2', 'S8_WAIT_IN rc=2')
    if order:
        after += lines('S8_SIG_IN rc=0', 'S8_COMPLETE rc=0', 'S8_WAKE rc=1')
    for event in order:
        if event == 'report':
            after += lines('S8_SIG_OUT rc=0')
            call('e470s_s7_report')
        else:
            after += lines('S8_WAIT_OUT rc=2', 'S6_STOP_RET rc=0')
            stamp(WAIT, 'W2')
            call('e470s_slot_end')
    raw = bytes(vm.mem_read(cells, 224))
    return prefix, raw, b'\n' + (after if tail else b'')


def invoke(reader, buf, reject=False, *, selection='restored'):
    with tempfile.TemporaryDirectory() as temp:
        path = Path(temp) / 'E470S-logs.tar'
        with tarfile.open(path, 'w') as archive:
            status = f'/proc/last_kmsg\tOK\t{len(buf)}\n'.encode()
            for name, content in [('last_kmsg.txt', buf), ('status.tsv', status)]:
                member = tarfile.TarInfo(name)
                member.size = len(content)
                archive.addfile(member, io.BytesIO(content))
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        path.with_suffix('.sha256').write_text(digest + '  E470S-logs.tar\n')
        run = subprocess.run([sys.executable, '-IB', str(reader), str(path)],
                             capture_output=True, timeout=20)
        out = json.loads(run.stdout)
        if reject:
            assert run.returncode == 2 and out['status'] == 'UNKNOWN', out
            assert 'cell CRC' in out['reason'] and 'slots' not in out
            return
        assert run.returncode == 0 and out['status'] == 'FIRST_INT55', out
        assert out['build'] == BUILD and out['tar_sha256'] == digest
        assert out['frame'] == 'validated' and out['loader_segment'] == 1
        assert not out['user'] and 'INIT_EXEC' not in out['sync'] and not out['errors']
        assert not any(out['mount_rc'].values()) and out['selection'] == selection
        return out


def check(out, irq, wait, match):
    s = out['slots']
    assert s['stop-return'] == ('W2' if wait else None)
    assert ('stop_one_cpu 반환 CPU2' in out['evidence']) == wait
    assert s['s7-first'] == ('F2' if match else None)
    assert out['s7_first_read'] == ('match' if match else 'unobserved')
    assert out['s7_token'] == (130 if match else None)
    assert out['rescheduling'] == ('rx_in_window_uncorrelated' if irq == 'live'
                                   else 'sgir_written_delivery_unobserved')
    print('PASS', irq, s['stop-return'], s['s7-first'], out['s7_first_read'],
          out['last_pid1_path'], out['rescheduling'])


def w2_matrix(image, symbols, reader):
    def verify(data, vector, stop, ignored=0):
        out = invoke(reader, data + RECOVERY, selection='unobserved')
        s = out['slots']
        assert s['saw-set'] == 'S2'
        assert s['vector-call-return'] == ('W2' if vector else None)
        assert s['stop-return'] == ('W2' if stop else None)
        assert ('vector-call-return 벡터 설정 함수 반환' in out['evidence']) == vector
        assert ('stop_one_cpu 반환 CPU2' in out['evidence']) == stop
        assert ('S6_MM_IN' in out['next']) == stop
        assert out['later_launches_ignored'] == ignored
        assert out['last_pid1_path'] == 'S6_STOP_IN' and not out['continuation']
        assert out['s7_first_read'] == 'unobserved'
        assert out['rescheduling'] == 'sgir_written_delivery_unobserved'
        assert all(s[k] is None for k in ('idle-return', 'sleep-return', 'suspend-result',
                                          'iar-source', 'rx-observed', 'picked', 'resumed'))
        print('PASS W2 vector', s['vector-call-return'], 'stop', s['stop-return'],
              'ignored', ignored)

    frames = {}
    for pair in [(True, False), (False, True), (True, True), (False, False)]:
        frames[pair] = frame(image, symbols, 'pending', (), w2=pair)
        verify(b''.join(frames[pair]), *pair)
    first = b''.join(frames[True, False])
    retry = frame(image, symbols, 'pending', (), base=len(first), tick=56, w2=(False, True))
    verify(first + b''.join(retry), True, False, ignored=1)

    # Both fields accept W2. Copying the whole eight-byte token from the
    # other field in the same frame must fail even with a fresh TAR digest.
    prefix, raw, suffix = frames[True, True]
    for src, dst in [(VECTOR, WAIT), (WAIT, VECTOR)]:
        mixed = raw[:8*dst] + raw[8*src:8*src+8] + raw[8*dst+8:]
        assert mixed != raw
        invoke(reader, prefix + mixed + suffix + RECOVERY, reject=True)
        print('PASS UNKNOWN W2 cell', src, 'to', dst)


def compare(boot, reader, log):
    assert hashlib.sha256(reader.read_bytes()).hexdigest() == READER_SHA
    image, symbols = pinned(boot, '55')
    cases = {}
    for irq, order, token in observations(log):
        data = b''.join(frame(image, symbols, irq, order))
        out = invoke(reader, data + RECOVERY)
        check(out, irq, True, token == 'F2')
        assert out['sync']['S8_WAIT_OUT'] == 2 and out['sync']['S6_STOP_RET'] == 0
        cases[irq, token] = out['slots']
    for irq in ('live', 'pending'):
        a, b = cases[irq, 'F2'], cases[irq, 'blank']
        assert [k for k in a if a[k] != b[k]] == ['s7-first']
    normal = ('report', 'close')
    early = b''.join(frame(image, symbols, 'pending', ()))
    retry = b''.join(frame(image, symbols, 'live', normal, base=len(early)))
    out = invoke(reader, early + retry + RECOVERY)
    check(out, 'pending', False, False)
    assert out['later_launches_ignored'] == 1 and out['last_pid1_path'] == 'S8_WAIT_IN'
    # Same CPU2 token, different internal idle generation. The kernel
    # withholds the stamp. The reader cannot infer why it is absent.
    stale = b''.join(frame(image, symbols, 'pending', normal, stale=True))
    out = invoke(reader, stale + RECOVERY)
    check(out, 'pending', True, False)
    assert out['slots'] == cases['pending', 'blank']
    # Lose the ordinary text tail while retaining only persistent evidence.
    prefix, cells, suffix = frame(image, symbols, 'pending', normal, tail=False)
    out = invoke(reader, prefix + cells + suffix + RECOVERY)
    check(out, 'pending', True, True)
    assert 'S8_WAIT_OUT' not in out['sync'] and 'S6_STOP_RET' not in out['sync']
    # Different frame tick, same CPU and index. Keep the original eight
    # bytes from the other frame and recompute only the outer TAR checksum.
    _, other, _ = frame(image, symbols, 'pending', normal, tick=56)
    for i in (WAIT, FIRST):
        start = 8 * i
        mixed = cells[:start] + other[start:start+8] + cells[start+8:]
        assert mixed != cells
        invoke(reader, prefix + mixed + suffix + RECOVERY, reject=True)
        print('PASS UNKNOWN foreign frame cell', i)
    w2_matrix(image, symbols, reader)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('boot', type=Path)
    parser.add_argument('reader', type=Path)
    parser.add_argument('ordering_log', type=Path)
    if not __debug__:
        parser.error('assertions required')
    args = parser.parse_args()
    compare(args.boot, args.reader, args.ordering_log)
