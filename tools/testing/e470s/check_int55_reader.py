"""Replay INT55 completion observations through the pinned LogKit R2 CLI.

Use check_resume_wait.py's saved observations, not its scheduler simulation.
The events, loader, task, ordinary prefix and TAR are synthetic. In the
switch and loss trials the linked kernel writes the frame and text tail.
The header trials also execute linked do_execve and header read fragments.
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
                               UC_ARM_REG_SP, UC_CPU_ARM_CORTEX_A15,
                               UC_ARM_REG_R3, UC_ARM_REG_R4, UC_ARM_REG_R5,
                               UC_ARM_REG_R10)

from check_handoff_lock import TID
from check_idle_abort import BASE, D, END, IDLE, REGS, SENDER, TASK
from check_irq_pick import PICK, PID, RUN
from check_rpm_route import pinned
from check_sgi_window import RING

READER_SHA = '1f4a1ce868d6939c2312941c78f979001abc0b9672c17a019e0e39ed8877f7c2'
BUILD = 'I55_8F72A13F'
LOADER = (b'{1} sbl1_ddr_init\ncmdline: sec_log=0x100000@0x10000008 '
          b'sec_dbg=0x80000@0x10100008\n')
BOOT = LOADER + b'Booting Linux'
RECOVERY = LOADER + b'RECOVERY BOOTING\nBooting Linux\n'
WAIT, SLEEP, VECTOR, FIRST = 7, 19, 22, 27
INDICES = {'W2': (VECTOR, WAIT), 'R2': (SLEEP, RUN)}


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
          probe=None, cpu_trial=None, text_trial=None, loss_trial=None,
          release_before_report=False, read_case=None, copy_trial=None):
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

    # The kernel computes each cell checksum.
    vm = uc.Uc(uc.UC_ARCH_ARM, uc.UC_MODE_ARM)
    vm.ctl_set_cpu_model(UC_CPU_ARM_CORTEX_A15)
    vm.mem_map(0xc0000000, 0x2000000)
    vm.mem_write(BASE, image)
    vm.mem_map(D, 0x20000)
    vm.reg_write(UC_ARM_REG_CPSR, 0xd3)

    def put(addr, val):
        vm.mem_write(addr, struct.pack('<I', val))

    def call(name, *args, stack=SENDER, until=END):
        vm.reg_write(UC_ARM_REG_SP, stack + 8128)
        vm.reg_write(UC_ARM_REG_LR, END)
        for r, a in zip(REGS, args):
            vm.reg_write(r, a)
        limit = 100000 if name == 'e470s_slot_arm' else 10000
        vm.emu_start(symbols[name], until, count=limit)
        assert vm.reg_read(UC_ARM_REG_PC) == until

    def stamp(i, pair):
        call('e470s_slot_stamp', i, ord(pair[0]), int(pair[1]))

    def switched(cpu, *, pid=1, pending=False):
        # Synthetic thread_info and current->pid.
        put(SENDER + 12, TASK)
        put(SENDER + 20, cpu)
        put(TASK + PID, pid)
        assert vm.mem_read(symbols['exec_switch_pending'], 1) == bytes([pending])
        call('e470s_exec_switched')

    if cpu_trial is not None:
        attempts = []

        def trace_stamp(u, addr, size, data):
            if u.reg_read(REGS[0]) == RUN:
                attempts.append((u.reg_read(REGS[1]), u.reg_read(REGS[2])))

        stamp_pc = symbols['e470s_slot_stamp']
        vm.hook_add(uc.UC_HOOK_CODE, trace_stamp, begin=stamp_pc, end=stamp_pc)

    put(RING, 0x4d474f4c)
    if text_trial is not None or loss_trial is not None:
        # Simulate the trace window just after S6_STOP_IN. Only the clock
        # is stubbed. The linked slot arm writes the header and advances pos.
        def clock(u, addr, size, data):
            u.reg_write(REGS[0], tick)
            u.reg_write(REGS[1], 0)
            u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))

        addr = symbols['sched_clock']
        vm.hook_add(uc.UC_HOOK_CODE, clock, begin=addr, end=addr)
        put(symbols['ring'], RING)
        put(symbols['session_start'], sid)
        put(symbols['seen'], 1 | (1 << 7))  # BEGIN and INIT_TRY
        put(RING + 4, pos)
        vm.mem_write(RING + 8 + base, prefix[:pos-base])
        call('e470s_slot_arm', 0, 2)
        cells = RING + 8 + base + len(prefix)
        text_at = cells + 224 + 1
        assert int.from_bytes(vm.mem_read(RING + 4, 4), 'little') == text_at - RING - 8
        assert vm.mem_read(RING + 8 + base, len(prefix)) == prefix
        assert vm.mem_read(cells, 225) == b'.' * 224 + b'\n'
        vm.mem_write(symbols['exec_switch_pending'], b'\1')
    else:
        cells = RING + 8 + 128
        vm.mem_write(cells, b'.' * 224)
        for name, value in [('ring', RING), ('slot_at', 128), ('slot_crc', crc), ('slot_live', 1)]:
            put(symbols[name], value)
    generation = 0x1200
    phase = generation | ord('C' if probe is not None else 'H')
    put(symbols['e470s_cpu2_phase'], phase)
    put(symbols['e470s_s7_first'], (generation + (256 if stale else 0)) | TID)
    stamp(0, 'C0')
    call('e470s_idle_watch')
    for index, pair in [(1, 'E2'), (2, 'T2'), (8, 'C2'), (10, '42')]:
        stamp(index, pair)
    if loss_trial is not None:
        # Drive the linked recorders, not the operations they describe.
        # Model contention by holding an emulated ticket for one call.
        events, missed = loss_trial
        assert missed <= {name for name, _ in events}
        if release_before_report:
            assert missed == {'E5_MM_RET'} and events[-1][0] == 'E5_MM_RET'
        lock = symbols['ring_lock']
        # The emulated holder has its own ARM stack, task and CPU throughout.
        put(IDLE + 12, D + 0x10000)
        put(IDLE + 20, 3)

        def bad_lock(*args):
            raise AssertionError('ARM spinlock diagnostic')

        vm.hook_add(uc.UC_HOOK_CODE, bad_lock, begin=symbols['spin_bug'], end=symbols['spin_bug'])
        stamp(PICK, 'S2')
        expected = []
        lost = 0
        for name, rc in events:
            if name == 'S6_STOP_RET':
                stamp(WAIT, 'W1')
                call('e470s_slot_end')
            if name in missed:
                call('_raw_spin_trylock', lock, stack=IDLE)
                assert vm.reg_read(REGS[0]) == 1
            if release_before_report and name == 'E5_MM_RET':
                # Pause at the actual tail call after the failed append.
                # CPU3 unlocks on its own stack before the report runs.
                report = symbols['e470s_diag_step']
                cursor = vm.mem_read(RING + 4, 4)
                if read_case is None:
                    call('e470s_exec_mm_done', rc, until=report)
                else:
                    enter_mm_report(vm, symbols, rc)
                assert vm.mem_read(RING + 4, 4) == cursor
                assert vm.mem_read(vm.reg_read(REGS[0]), 12) == b'S6_LOG_LOST\0'
                assert vm.reg_read(REGS[1]) == 1
                assert vm.mem_read(symbols['exec_lost'], 4) == struct.pack('<I', 1)
                paused = vm.context_save()
                call('_raw_spin_unlock', lock, stack=IDLE)
                assert vm.mem_read(lock, 2) == vm.mem_read(lock + 2, 2)
                vm.context_restore(paused)
                resume = END if read_case is None else MM_RETURN
                vm.emu_start(vm.reg_read(UC_ARM_REG_PC), resume, count=10000)
                assert vm.reg_read(UC_ARM_REG_PC) == resume
                assert vm.mem_read(symbols['exec_lost'], 4) == struct.pack('<I', 1)
                expected.append('S6_LOG_LOST rc=1')
                continue
            if name == 'S8_SWITCH':
                switched(rc, pending=True)
            elif name == 'E5_MM_RET':
                call('e470s_exec_mm_done', rc)
            else:
                addr = image.index(name.encode() + b'\0')
                call('e470s_exec_step', BASE + addr, rc)
            if name in missed:
                call('_raw_spin_unlock', lock, stack=IDLE)
                assert vm.mem_read(lock, 2) == vm.mem_read(lock + 2, 2)
                lost += 1
            else:
                expected.append(f'{name} rc={rc}')
                if lost and name == 'S8_WAIT_OUT':
                    expected.append(f'S8_GAP rc={lost}')
                if lost and name == 'E5_MM_RET':
                    expected.append(f'S6_LOG_LOST rc={lost}')
            assert int.from_bytes(vm.mem_read(symbols['exec_lost'], 4), 'little') == lost
        if read_case is not None:
            assert release_before_report
            expected.extend(exec_read_tail(vm, symbols, events[-1][1], read_case, copy_trial))
        end = RING + 8 + int.from_bytes(vm.mem_read(RING + 4, 4), 'little')
        assert end == text_at + len(lines(*expected))
        actual = bytes(vm.mem_read(text_at, end - text_at))
        assert actual == lines(*expected), actual
        return prefix, bytes(vm.mem_read(cells, 224)), b'\n' + actual
    if text_trial is not None:
        events, busy = text_trial
        stamp(PICK, 'S2')
        if busy:
            # Model one outstanding ticket on the ring lock.
            lock = symbols['ring_lock']
            tickets = int.from_bytes(vm.mem_read(lock, 4), 'little')
            assert tickets >> 16 == tickets & 0xffff
            put(lock, tickets + (1 << 16))
        first = None
        for pid, cpu in events:
            switched(cpu, pid=pid, pending=first is None)
            if pid == 1 and first is None:
                first = cpu
            assert vm.mem_read(symbols['exec_switch_pending'], 1) == bytes([first is None])
        lost = int.from_bytes(vm.mem_read(symbols['exec_lost'], 4), 'little')
        assert lost == int(busy and first is not None)
        end = RING + 8 + int.from_bytes(vm.mem_read(RING + 4, 4), 'little')
        assert text_at <= end <= text_at + 96
        actual = bytes(vm.mem_read(text_at, end - text_at))
        expected = lines(f'S8_SWITCH rc={first}') if first is not None and not busy else b''
        assert actual == expected
        return prefix, bytes(vm.mem_read(cells, 224)), b'\n' + actual
    if cpu_trial is not None:
        # PICK is an input. Let the ARM code decide whether to publish RUN.
        pick, switches = cpu_trial

        def read(name):
            return int.from_bytes(vm.mem_read(symbols[name], 4), 'little')

        stamp(PICK, f'S{pick}')
        assert read('slot_pick') == pick + 1 and read('e470s_sampling') == 1
        for i, cpu in enumerate(switches):
            switched(cpu)
            assert attempts == [(ord('R'), c) for c in switches[:i+1]]
            assert read('slot_pick') == pick + 1 and read('slot_writers') == 0
            assert read('e470s_sampling') == int(cpu != pick)
            assert bool(read('slot_claims') & (1 << RUN)) == (cpu == pick)
            if cpu != pick:
                assert vm.mem_read(cells + 8*RUN, 8) == b'.' * 8
        raw = bytes(vm.mem_read(cells, 224))
        for index, tag in [(PICK, 'S'), (RUN, 'R')]:
            cell = raw[8*index:8*index+8]
            if index == RUN and pick not in switches:
                assert cell == b'.' * 8
            else:
                key = f'{tag}{pick}'.encode()
                check = zlib.crc32(bytes([index]) + key, crc) & 0xffffff
                assert cell == key + b'%06x' % check
        return prefix, raw, b'\n'
    if probe is not None:
        # Keep ordinary text fixed at S6_STOP_IN. These are recording calls,
        # not a simulated sleep, scheduler decision or context switch.
        token, idle, task = probe
        call('e470s_idle_report', phase)
        if token == 'W2':
            call('e470s_idle_step', ord('S'))
            if idle:
                call('e470s_idle_step', ord('W'))
            if task:
                stamp(WAIT, 'W2')
                call('e470s_slot_end')
        else:
            assert token == 'R2'
            if idle:
                call('e470s_idle_step', ord('R'))
            # Hold selection fixed, so only E44_RUN can establish resumption.
            stamp(PICK, 'S2')
            if task:
                switched(2)
        raw = bytes(vm.mem_read(cells, 224))
        for index, present in zip(INDICES[token], (idle, task)):
            cell = raw[8*index:8*index+8]
            if present:
                assert cell[:2] == token.encode()
            else:
                assert cell == b'.' * 8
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


def invoke(reader, buf, *, reject=None, selection='restored', errors=(), init_rc=None,
           user=()):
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
            assert reject in out['reason'] and 'slots' not in out, out
            return
        assert run.returncode == 0 and out['status'] == 'FIRST_INT55', out
        assert out['build'] == BUILD and out['tar_sha256'] == digest
        assert out['frame'] == 'validated' and out['loader_segment'] == 1
        assert out['user'] == list(user) and out['sync'].get('INIT_EXEC') == init_rc
        assert out['errors'] == list(errors), out['errors']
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


def check_w2(out, vector, stop):
    s = out['slots']
    assert s['saw-set'] == 'S2'
    assert s['vector-call-return'] == ('W2' if vector else None)
    assert s['stop-return'] == ('W2' if stop else None)
    assert ('vector-call-return 벡터 설정 함수 반환' in out['evidence']) == vector
    assert ('stop_one_cpu 반환 CPU2' in out['evidence']) == stop
    assert ('S6_MM_IN' in out['next']) == stop
    assert all(s[k] is None for k in ('sleep-return', 'picked', 'resumed'))


def check_r2(out, sleep, resumed):
    s = out['slots']
    assert s['picked'] == 'S2' and 'PID 1 선택 CPU2' in out['evidence']
    assert s['sleep-return'] == ('R2' if sleep else None)
    assert s['resumed'] == ('R2' if resumed else None)
    assert ('sleep-return R2' in out['evidence']) == sleep
    assert ('문맥 복원 뒤 PID 1 재개 CPU2' in out['evidence']) == resumed
    assert ('S8_WAIT_OUT' in out['next']) == resumed
    assert s['stop-return'] is None and s['vector-call-return'] is None


def token_matrix(image, symbols, reader, token):
    def verify(data, idle, task, ignored=0):
        selection = 'unobserved'
        if token == 'R2':
            selection = 'restored' if task else 'selected_only'
        out = invoke(reader, data + RECOVERY, selection=selection)
        if token == 'W2':
            check_w2(out, idle, task)
        else:
            check_r2(out, idle, task)
        assert out['later_launches_ignored'] == ignored
        assert out['last_pid1_path'] == 'S6_STOP_IN' and not out['continuation']
        assert out['s7_first_read'] == 'unobserved'
        assert out['rescheduling'] == 'sgir_written_delivery_unobserved'
        assert all(out['slots'][k] is None for k in ('idle-return', 'suspend-result',
                                                     'iar-source', 'rx-observed'))
        print('PASS', token, 'idle', idle, 'task', task, out['selection'], 'ignored', ignored)

    frames = {}
    for pair in [(True, False), (False, True), (True, True), (False, False)]:
        frames[pair] = frame(image, symbols, 'pending', (), probe=(token, *pair))
        verify(b''.join(frames[pair]), *pair)
    for idle in ([True, False] if token == 'R2' else [True]):
        first = b''.join(frames[idle, not idle])
        retry = frame(image, symbols, 'pending', (), base=len(first), tick=56,
                      probe=(token, not idle, idle))
        verify(first + b''.join(retry), idle, not idle, ignored=1)

    # Same text, different cell index. Copying the other eight-byte token
    # in the same frame must fail even with a fresh TAR digest.
    prefix, raw, suffix = frames[True, True]
    a, b = INDICES[token]
    for src, dst in [(a, b), (b, a)]:
        mixed = raw[:8*dst] + raw[8*src:8*src+8] + raw[8*dst+8:]
        assert mixed != raw
        invoke(reader, prefix + mixed + suffix + RECOVERY, reject='cell CRC')
        print('PASS UNKNOWN', token, 'cell', src, 'to', dst)


def cpu_matrix(image, symbols, reader):
    # Keep the original destination at CPU2. The CPUs at pick and switch
    # are independent fixture inputs, not the result of task placement.
    def sample(pick, *switches):
        return frame(image, symbols, 'pending', (), cpu_trial=(pick, switches))

    def verify(parts, pick, restored):
        out = invoke(reader, b''.join(parts) + RECOVERY,
                     selection='restored' if restored else 'selected_only')
        s = out['slots']
        assert s['picked'] == f'S{pick}'
        assert s['resumed'] == (f'R{pick}' if restored else None)
        assert f'PID 1 선택 CPU{pick}' in out['evidence']
        runs = [e for e in out['evidence'] if e.startswith('문맥 복원 뒤 PID 1 재개')]
        assert runs == ([f'문맥 복원 뒤 PID 1 재개 CPU{pick}'] if restored else [])
        assert ('S8_WAIT_OUT' in out['next']) == restored
        assert not out['continuation'] and out['last_pid1_path'] == 'S6_STOP_IN'
        assert not s['stop-return'] and not s['sleep-return']
        assert out['rescheduling'] == 'sgir_written_delivery_unobserved'
        return out['selection']

    matched, absent = {}, {}
    for cpu in range(4):
        matched[cpu] = sample(cpu, cpu)
        absent[cpu] = sample(cpu)
        print('PASS matching CPU', cpu, verify(matched[cpu], cpu, True))
        print('PASS no callback CPU', cpu, verify(absent[cpu], cpu, False))

    for pick in range(4):
        for cpu in range(4):
            if pick == cpu:
                continue
            suppressed = sample(pick, cpu)
            assert suppressed == absent[pick]
            # A rejected write must not consume the single-assignment cell.
            assert sample(pick, cpu, pick) == matched[pick]
            print('PASS ARM mismatch', pick, cpu, verify(suppressed, pick, False),
                  'later match identical')

            # CLI-only negative control. Use an intact RUN from a matched
            # frame with the same header and index. Both CRCs remain valid.
            prefix, raw, suffix = suppressed
            head, donor, tail = matched[cpu]
            assert (prefix, suffix) == (head, tail)
            start = 8 * RUN
            mixed = raw[:start] + donor[start:start+8] + raw[start+8:]
            invoke(reader, prefix + mixed + suffix + RECOVERY,
                   reject='restore without matching selection')
            print('PASS UNKNOWN synthetic mismatch', pick, cpu)


def switch_text_matrix(image, symbols, reader):
    # Fix the slot at S2 with no matching PID 1 RUN. Only the text can
    # distinguish the synthetic callback on a different CPU.
    def sample(*events, busy=False, base=0, tick=55):
        return frame(image, symbols, 'pending', (), base=base, tick=tick,
                     text_trial=(events, busy))

    def verify(label, parts, cpu=None, retry=b''):
        out = invoke(reader, b''.join(parts) + retry + RECOVERY, selection='selected_only')
        assert out['later_launches_ignored'] == int(bool(retry))
        assert out['slots']['picked'] == 'S2' and out['slots']['resumed'] is None
        assert out['slots']['stop-return'] is None and out['last_pid1_path'] == 'S6_STOP_IN'
        assert out['worker_wait'].get('S8_SWITCH') == cpu
        assert out['continuation'] == ([] if cpu is None else ['S8_SWITCH'])
        assert ('일반 로그의 문맥 복원 표식 S8_SWITCH' in out['evidence']) == (cpu is not None)
        assert ('S8_WAIT_OUT' in out['next']) == (cpu is not None)
        assert out['rescheduling'] == 'sgir_written_delivery_unobserved'
        assert not out['loss_observed']
        print('PASS S8_SWITCH', label, out['selection'], cpu, out['later_launches_ignored'])

    empty = sample()
    verify('no callback', empty)
    peer = sample((27, 2))
    assert peer == empty
    verify('other task', peer)
    for cpu in (0, 1, 3):
        observed = sample((1, cpu))
        assert observed[:2] == empty[:2]
        verify('PID 1', observed, cpu)

    # An unrelated task does not consume the one-shot. A second PID 1
    # callback cannot overwrite the first S8_SWITCH record.
    once = sample((27, 2), (1, 1), (1, 3))
    assert once == sample((1, 1))
    verify('first PID 1 only', once, 1)
    dropped = sample((1, 1), (1, 3), busy=True)
    assert dropped == empty
    verify('busy log, no later loss report', dropped)
    clipped = (once[0], once[1], b'\n')
    assert clipped == empty
    verify('text tail removed', clipped)

    retry = sample((1, 1), base=len(b''.join(empty)), tick=56)
    assert b'S8_SWITCH rc=1' in retry[2]
    verify('later boot only', empty, retry=b''.join(retry))
    invoke(reader, empty[0] + empty[1] + retry[2] + RECOVERY,
           reject='mixed kernel identifiers')
    print('PASS UNKNOWN S8_SWITCH foreign session')
    invoke(reader, b''.join(once) + once[2] + RECOVERY,
           reject='multiple attempts or duplicate S8_SWITCH')
    print('PASS UNKNOWN S8_SWITCH duplicate')

    # Same session ID, but put the real text before S6_STOP_IN. Replace a
    # whole optional line without changing the position of the S44 frame.
    line = once[2][1:]
    old = line.replace(b'S8_SWITCH rc=1', b'S6_SCHED_IN rc=0')
    assert empty[0].count(old) == 1
    early = empty[0].replace(old, line.ljust(len(old), b'\n'))
    assert len(early) == len(empty[0])
    invoke(reader, early + empty[1] + empty[2] + RECOVERY, reject='frame outside attempt')
    print('PASS UNKNOWN S8_SWITCH before migration')


def loss_matrix(image, symbols, reader):
    # Ordered recording inputs. No execution of the waiter, worker or MM.
    wait = [('S8_SWITCH', 1), ('S8_WAIT_IN', 1), ('S8_COMPLETE', 0),
            ('S8_WAKE', 1), ('S8_WAIT_OUT', 1)]
    mm = wait + [('S6_STOP_RET', 0), ('S6_SCHED_OUT', 1), ('S6_MM_IN', 0),
                 ('S6_ALLOC_RET', 0), ('S6_STACK_IN', 0), ('S6_STACK_RET', 0),
                 ('E5_MM_RET', 0)]

    def sample(events, *misses, base=0, tick=55):
        return b''.join(frame(image, symbols, 'pending', (), base=base, tick=tick,
                              loss_trial=(events, set(misses))))

    def verify(label, data, last, gap=None, lost=None, *, absent=(), retry=b''):
        out = invoke(reader, data + retry + RECOVERY, selection='selected_only')
        marks = out['worker_wait']
        assert out['later_launches_ignored'] == int(bool(retry))
        assert out['loss_observed'] == bool(gap or lost)
        assert marks.get('S8_GAP') == gap and marks.get('S6_LOG_LOST') == lost
        assert out['last_pid1_path'] == last
        assert set(absent).isdisjoint(marks) and set(absent).isdisjoint(out['sync'])
        assert ('S8_SWITCH' in marks) == ('S8_SWITCH' not in absent)
        assert ('S8_WAIT_OUT' in out['sync']) == ('S8_WAIT_OUT' not in absent)
        assert ('S6_MM_IN' in out['sync']) == (last != 'S8_WAIT_OUT')
        assert ('E5_MM_RET' in out['sync']) == (last == 'E5_MM_RET')
        assert out['slots']['stop-return'] == (None if last == 'S8_WAIT_OUT' else 'W1')
        assert out['rescheduling'] == 'sgir_written_delivery_unobserved'
        print('PASS loss', label, gap, lost, last, out['later_launches_ignored'])

    clean_wait = sample(wait)
    verify('clean wait', clean_wait, 'S8_WAIT_OUT')
    early = sample(wait, 'S8_SWITCH')
    verify('early gap', early, 'S8_WAIT_OUT', 1, absent=('S8_SWITCH',))
    clean = sample(mm)
    verify('clean MM', clean, 'E5_MM_RET')
    verify('same loss twice', sample(mm, 'S8_SWITCH'), 'E5_MM_RET', 1, 1,
           absent=('S8_SWITCH',))
    verify('loss after first report', sample(mm, 'S8_SWITCH', 'S6_STACK_IN'),
           'E5_MM_RET', 1, 2, absent=('S8_SWITCH', 'S6_STACK_IN'))
    verify('wait record missed', sample(mm, 'S8_WAIT_OUT'), 'E5_MM_RET',
           lost=1, absent=('S8_WAIT_OUT',))
    verify('late loss only', sample(mm, 'S6_ALLOC_RET'), 'E5_MM_RET',
           lost=1, absent=('S6_ALLOC_RET',))

    # Different completion branches can lose their only distinguishing line.
    credit = [('S8_CREDIT', 0) if k == 'S8_WAKE' else (k, v) for k, v in mm]
    wake_lost = sample(mm, 'S8_WAKE')
    credit_lost = sample(credit, 'S8_CREDIT')
    assert wake_lost == credit_lost
    for label, data in [('wake lost', wake_lost), ('credit lost', credit_lost)]:
        verify(label, data, 'E5_MM_RET', 1, 1, absent=('S8_WAKE', 'S8_CREDIT'))

    # The MM result and its best-effort loss report use the same busy ring.
    # A whole-line truncation and never reaching this recorder look identical.
    failed = sample(mm, 'E5_MM_RET')
    stopped = sample(mm[:-1])
    clipped = clean[:clean.rindex(b'\nE470D1 ')]
    assert failed == stopped == clipped
    for label, data in [('MM writes blocked', failed), ('no MM result call', stopped),
                        ('MM tail removed', clipped)]:
        verify(label, data, 'S6_STACK_RET')
    truncated = early[:early.rindex(b'\nE470D1 ')]
    verify('gap tail removed', truncated, 'S8_WAIT_OUT', absent=('S8_SWITCH',))

    retry = sample(mm, 'S8_SWITCH', base=len(clean_wait), tick=56)
    assert b'S8_GAP rc=1' in retry and b'S6_LOG_LOST rc=1' in retry
    verify('later boot only', clean_wait, 'S8_WAIT_OUT', retry=retry)
    foreign = retry[retry.rindex(b'\nE470D1 '):]
    invoke(reader, clean_wait + foreign + RECOVERY, reject='mixed kernel identifiers')
    print('PASS UNKNOWN foreign loss report')


def mm_report_matrix(image, symbols, reader):
    # Same synthetic PID 1 prelude. A failed mm_alloc has no stack calls.
    prelude = [('S8_SWITCH', 1), ('S8_WAIT_IN', 1), ('S8_WAIT_OUT', 1),
               ('S6_STOP_RET', 0), ('S6_SCHED_OUT', 1), ('S6_MM_IN', 0)]
    outcomes = {
        'ok': [('S6_ALLOC_RET', 0), ('S6_STACK_IN', 0), ('S6_STACK_RET', 0)],
        'stack': [('S6_ALLOC_RET', 0), ('S6_STACK_IN', 0), ('S6_STACK_RET', -12)],
        'alloc': [('S6_ALLOC_RET', -12)],
    }

    def sample(case, busy, base=0):
        prior = outcomes[case]
        events = prelude + prior + [('E5_MM_RET', prior[-1][1])]
        return b''.join(frame(image, symbols, 'pending', (), base=base, tick=56 if base else 55,
                              loss_trial=(events, {'E5_MM_RET'} if busy else set()),
                              release_before_report=busy))

    def verify(data, case, busy, *, reduced=False, retry=b''):
        prior = outcomes[case]
        visible = prior[:-1] if reduced else prior
        if not busy:
            visible = visible + [('E5_MM_RET', prior[-1][1])]
        errors = [f'{name}={rc}' for name, rc in visible if rc < 0]
        out = invoke(reader, data + retry + RECOVERY, selection='selected_only', errors=errors)
        assert out['later_launches_ignored'] == int(bool(retry))
        assert out['loss_observed'] == busy and 'S8_GAP' not in out['worker_wait']
        assert out['worker_wait'].get('S6_LOG_LOST') == (1 if busy else None)
        assert out['last_pid1_path'] == visible[-1][0]
        assert ('E5_MM_RET' in out['continuation']) == (not busy)
        for name in ('S6_ALLOC_RET', 'S6_STACK_IN', 'S6_STACK_RET', 'E5_MM_RET'):
            assert out['sync'].get(name) == dict(visible).get(name)
        assert out['rescheduling'] == 'sgir_written_delivery_unobserved'
        print('PASS MM report', case, busy, reduced, out['last_pid1_path'],
              errors, out['later_launches_ignored'])
        return out

    partial = {}
    for case in outcomes:
        clean = sample(case, False)
        verify(clean, case, False)
        partial[case] = sample(case, True)
        verify(partial[case], case, True)
    assert partial['ok'] != partial['stack']

    # CLI-only erasure, not another failed write. Keep the ARM loss count
    # and compare both surviving byte streams, including the entire frame.
    reduced = []
    for case in ('ok', 'stack'):
        data = partial[case]
        start = data.rindex(b'\nE470D1 ', 0, data.index(b' S6_STACK_RET '))
        stop = data.index(b'\n', start + 1) + 1
        stripped = data[:start] + data[stop:]
        reduced.append((stripped, verify(stripped, case, True, reduced=True)))
    assert reduced[0] == reduced[1]

    # Neither a later success nor a later error can fill in the missing rc.
    first = reduced[0][0]
    for case in ('ok', 'stack'):
        retry = sample(case, False, base=len(first))
        verify(first, 'ok', True, reduced=True, retry=retry)


# Addresses below belong only to the hash-pinned INT55 ARM image.
MM_RETURN = 0xc020843c


def enter_mm_report(vm, symbols, mm_rc):
    # Linked do_execve from its trace_init test. Registers, empty argument
    # vectors, the MM result and linux_binprm/file objects are fixtures.
    bprm, file = D + 0x14000, D + 0x15000
    sp = SENDER + 0x1f00
    vm.reg_write(UC_ARM_REG_SP, sp)
    vm.reg_write(UC_ARM_REG_R4, bprm)
    vm.reg_write(UC_ARM_REG_R5, 1)  # trace_init
    vm.reg_write(UC_ARM_REG_R10, mm_rc & 0xffffffff)
    vm.mem_write(sp + 8, bytes(8))
    vm.mem_write(bprm + 152, struct.pack('<I', file))
    assert symbols['do_execve'] == 0xc0208068 and symbols['prepare_binprm'] == 0xc02075d8

    report = symbols['e470s_diag_step']
    vm.emu_start(0xc020842c, report, count=10000)
    assert vm.reg_read(UC_ARM_REG_PC) == report


def exec_read_tail(vm, symbols, mm_rc, case, copy_trial=None):
    """Continue the INT55 caller after the lost-MM report. No filesystem."""
    assert vm.reg_read(UC_ARM_REG_PC) == MM_RETURN
    assert vm.reg_read(UC_ARM_REG_R10) == mm_rc & 0xffffffff
    sp, bprm = vm.reg_read(UC_ARM_REG_SP), vm.reg_read(UC_ARM_REG_R4)
    file, = struct.unpack('<I', vm.mem_read(bprm + 152, 4))

    def unexpected_read(*args):
        raise AssertionError('unexpected kernel_read')

    if not isinstance(case, int):
        addr = symbols['kernel_read']
        vm.hook_add(uc.UC_HOOK_CODE, unexpected_read, begin=addr, end=addr)

    def run(start, stop):
        vm.emu_start(start, stop, count=10000)
        assert vm.reg_read(UC_ARM_REG_PC) == stop, (hex(start), hex(stop))

    if mm_rc:
        run(MM_RETURN, 0xc0208588)  # out_file
        assert case == 'mm-failed'
        return []
    counts = (0, 0)
    if copy_trial is not None:
        assert isinstance(case, int) and case >= 0
        counts = copy_trial.setup(vm, symbols, sp, bprm, file)
    run(MM_RETURN, symbols['prepare_binprm'])
    assert vm.reg_read(REGS[0]) == bprm and vm.reg_read(UC_ARM_REG_LR) == 0xc020847c
    assert vm.mem_read(bprm + 168, 8) == struct.pack('<II', *counts)
    if case == 'before-prepare':
        return []
    if case == 'no-ops':
        # A distinct pre-read return. The file has no operations table.
        assert vm.mem_read(file + 20, 4) == bytes(4)
        run(symbols['prepare_binprm'], 0xc02076fc)
        run(0xc02076fc, 0xc020847c)
        rc = -13  # -EACCES
    else:
        # Independent post-preparation fragment. No credential setup or
        # policy code is modelled. Supply the saved ARM frame for this
        # fragment with the observed caller's LR and nonvolatile registers.
        rc = case
        vm.mem_write(file + 20, struct.pack('<I', D + 0x16000))
        saved = (*range(UC_ARM_REG_R4, UC_ARM_REG_R4 + 5), UC_ARM_REG_LR)
        vm.mem_write(sp - 24, struct.pack('<6I', *(vm.reg_read(r) for r in saved)))
        vm.reg_write(UC_ARM_REG_SP, sp - 32)
        run(0xc02076dc, symbols['kernel_read'])
        run(symbols['kernel_read'], symbols['vfs_read'])
        assert tuple(vm.reg_read(r) for r in REGS) == (file, bprm, 128)
        assert vm.mem_read(vm.reg_read(UC_ARM_REG_R3), 8) == bytes(8)
        # Format trials supply bytes from the pinned ramdisk in memory.
        if rc > 0:
            payload = getattr(copy_trial, 'header', b'X' * rc)
            assert len(payload) == rc
            vm.mem_write(bprm, payload)
        vm.reg_write(REGS[0], rc & 0xffffffff)
        run(vm.reg_read(UC_ARM_REG_LR), 0xc020847c)
    assert vm.reg_read(UC_ARM_REG_SP) == sp
    assert vm.reg_read(REGS[0]) == rc & 0xffffffff
    run(0xc020847c, 0xc0208490)  # BL e470s_diag_step
    assert vm.mem_read(vm.reg_read(REGS[0]), 12) == b'E5_READ_RET\0'
    assert vm.reg_read(REGS[1]) == rc & 0xffffffff
    run(0xc0208490, 0xc0208568 if rc < 0 else symbols['copy_strings_kernel'])
    assert vm.reg_read(UC_ARM_REG_R10) == rc & 0xffffffff
    result = [f'E5_READ_RET rc={rc}']
    if copy_trial is not None:
        result.extend(copy_trial.finish(run))
    return result


def read_matrix(image, symbols, reader):
    prelude = [('S8_SWITCH', 1), ('S8_WAIT_IN', 1), ('S8_WAIT_OUT', 1),
               ('S6_STOP_RET', 0), ('S6_SCHED_OUT', 1), ('S6_MM_IN', 0),
               ('S6_ALLOC_RET', 0), ('S6_STACK_IN', 0)]

    def sample(case, base=0):
        mm = -12 if case == 'mm-failed' else 0
        events = prelude + [('S6_STACK_RET', mm), ('E5_MM_RET', mm)]
        return b''.join(frame(image, symbols, 'pending', (), base=base, tick=56 if base else 55,
                              loss_trial=(events, {'E5_MM_RET'}), release_before_report=True,
                              read_case=case))

    def verify(data, case, later=b''):
        rc = case if isinstance(case, int) else None
        if case == 'no-ops':
            rc = -13
        errors = ['S6_STACK_RET=-12'] if case == 'mm-failed' else []
        if rc is not None and rc < 0:
            errors.append(f'E5_READ_RET={rc}')
        out = invoke(reader, data + later + RECOVERY, selection='selected_only', errors=errors)
        assert out['later_launches_ignored'] == int(bool(later))
        assert out['loss_observed'] and out['worker_wait']['S6_LOG_LOST'] == 1
        sync = out['sync']
        assert 'E5_MM_RET' not in sync and 'E5_HANDLER_IN' not in sync
        assert sync.get('E5_READ_RET') == rc
        assert out['last_pid1_path'] == ('S6_STACK_RET' if rc is None else 'E5_READ_RET')
        assert not out['elf_maps'] and 'E5_MM_RET' not in out['continuation']
        if errors:
            assert errors[0] in out['next']
        elif rc is not None:
            assert 'E5_MM_RET' in out['next']  # R2 advice is conservative.
        print('PASS header', case, out['last_pid1_path'], rc, errors,
              'retry', bool(later), 'stack', sync.get('S6_STACK_RET'))

    trials = {}
    for case in (128, 4, 0, -5, -13, 'no-ops', 'mm-failed', 'before-prepare'):
        trials[case] = sample(case)
        verify(trials[case], case)
    # Identical bytes despite distinct ARM paths. A missing suffix does
    # not identify where execution stopped or whether any I/O took place.
    assert trials[-13] == trials['no-ops']
    first = trials['before-prepare']
    for case in (128, -5):
        assert trials[case].startswith(first)
        verify(first, 'before-prepare', sample(case, base=len(first)))

    # CLI-only erasure: no redundant stack result for the reader to use.
    # Also splice a deliberately impossible order, with a fresh TAR hash.
    full = trials[128]
    stack = full.index(b'\nE470D1 ', full.index(b' S6_STACK_IN '))
    lost = full.index(b'\nE470D1 ', stack + 1)
    read = full.index(b'\nE470D1 ', lost + 1)
    assert b' S6_STACK_RET ' in full[stack:lost] and b' S6_LOG_LOST ' in full[lost:read]
    verify(full[:stack] + full[lost:], 128)
    invoke(reader, full[:stack] + full[read:] + full[stack:read] + RECOVERY,
           reject='PID1 synchronous order')
    print('PASS header UNKNOWN read before stack result')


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
        invoke(reader, prefix + mixed + suffix + RECOVERY, reject='cell CRC')
        print('PASS UNKNOWN foreign frame cell', i)
    token_matrix(image, symbols, reader, 'W2')
    token_matrix(image, symbols, reader, 'R2')
    cpu_matrix(image, symbols, reader)
    switch_text_matrix(image, symbols, reader)
    loss_matrix(image, symbols, reader)
    mm_report_matrix(image, symbols, reader)
    read_matrix(image, symbols, reader)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('boot', type=Path)
    parser.add_argument('reader', type=Path)
    parser.add_argument('ordering_log', type=Path)
    if not __debug__:
        parser.error('assertions required')
    args = parser.parse_args()
    compare(args.boot, args.reader, args.ordering_log)
