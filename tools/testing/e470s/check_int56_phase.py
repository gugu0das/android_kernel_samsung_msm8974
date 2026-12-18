#!/usr/bin/env python3
"""INT55 vs INT56: place the stopper sample later than the idle watch.

Use linked ARM instructions for CPU2 and the sender's recorder. Queue and
completion inputs, interleaving, SFPB, firmware, clock and IRQs are modeled.
The receiver is the pinned offline CLI. No device files are accessed.
"""
import argparse
from hashlib import sha256
import io
import json
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile
import zlib

from unicorn.arm_const import (UC_ARM_REG_CP_REG, UC_ARM_REG_CPSR, UC_ARM_REG_LR,
                               UC_ARM_REG_PC, UC_ARM_REG_SP)

from check_handoff_lock import layout, TID
from check_idle_abort import D, END, REGS, SENDER, offset
from check_int55_reader import BOOT, RECOVERY, READER_SHA
from check_pc_balance import exercise
from check_rpm_route import pinned
from check_s7_readback import Sample

READER56 = '33433795d8516e6c9f5221b081e507afb5f5a741ddb09a816232504a58461267'
MARK = {'55': 'I55_8F72A13F', '56': 'I56_F7A198A2', '57': 'I57_284AF0E5',
        '58': 'I58_AFEE50AB', '59': 'I59_A2042F29',
        '60': 'I60_97D2918F', '61': 'I61_C8BDC050'}
RING = D + 0x30000


def header(ver, base=0):
    sid = base + len(BOOT)
    tags = ['PRE_IRQ', 'BEGIN', MARK[ver], 'INIT_TRY', 'E5_OPEN_RET', 'S6_SCHED_IN']
    data = BOOT
    for item in [t + ' rc=0' for t in tags] + ['S6_STOP_IN rc=2']:
        data += f'\nE470D1 3.10.84-e470s-dsi-boot6 id={sid:08x} {item}\n'.encode()
    meta = f'{sid:08x} {56:016x} {base+len(data):08x}'
    layout = 9 if ver in ('59', '60', '61') else int(ver)-49
    head = f'S44V{layout} {meta} s0 d2 pid1 '
    crc = zlib.crc32(head.encode())
    data += f'\nS44ID {meta}\n{head}{crc:08x} '.encode()
    return data + b' ' * (-(base + len(data)) % 4), crc


class Late(Sample):
    def __init__(self, ver, case, site, reg, late, base=0):
        super().__init__(ver, case, site, reg)
        self.late = late
        self.head, self.crc = header(ver, base)
        self.width = {'55': 224, '56': 232, '57': 240, '58': 256, '59': 256,
                      '60': 256, '61': 256}[ver]

    def run(self, u, s, start, case, veto):
        def sender(fn, *args):
            ctx = u.context_save()
            u.reg_write(UC_ARM_REG_CP_REG, (15, 0, 0, 13, 0, 0, 4, offset(0)))
            u.reg_write(UC_ARM_REG_SP, SENDER + 8128)
            u.reg_write(UC_ARM_REG_LR, END)
            for r, val in zip(REGS, args):
                u.reg_write(r, val)
            u.emu_start(s[fn], END, count=5000)
            assert u.reg_read(UC_ARM_REG_PC) == END
            result = u.reg_read(REGS[0])
            u.context_restore(ctx)
            return result

        def advance(pc, stop):
            u.ctl_flush_tb()
            u.emu_start(pc, stop, count=20000)
            assert u.reg_read(UC_ARM_REG_PC) == stop
            return stop

        def read():
            return bytes(u.mem_read(RING + 136, self.width))

        if self.saved is not None or case != self.case or veto is not None:
            advance(start, END)
            if self.saved is not None:
                assert read() == self.saved
            return

        u.mem_map(RING, 4096)
        for addr, val in [(s['ring'], RING), (RING, 0x4d474f4c), (s['slot_at'], 128),
                          (s['slot_crc'], self.crc), (s['slot_live'], 1),
                          (SENDER + 4, 1), (SENDER + 20, 0)]:
            self.wr(addr, val)
        u.mem_write(RING + 136, b'.' * self.width)
        u.ctl_flush_tb()
        pc = self.reach(u, s, start)
        assert u.reg_read(UC_ARM_REG_CPSR) & 128
        sample = sender('e470s_idle_watch')
        assert sample & 255 == ord('t') and sample >> 8
        for idx, code, cpu in [(0, 'C', 0), (1, 'E', 2), (2, 'T', 2)]:
            sender('e470s_slot_stamp', idx, ord(code), cpu)
        sender('e470s_idle_report', sample)
        if self.late != 't':
            if self.contended:
                assert self.owner == 129
                self.owner = 0  # modeled release by peer
            pc = advance(pc, s['_raw_spin_unlock' if self.late == 'u' else 'scm_call_atomic1'])
        assert self.rd(s['e470s_cpu2_phase']) == (sample & ~255) | ord(self.late)
        sender('e470s_s7_report')
        self.observed = read()
        assert self.observed[96:98] == self.observed[104:106] == b't2'
        assert self.observed[216:218] == (b'B2' if self.contended else b'F2')
        if self.version in ('56', '57', '58', '59', '60', '61'):
            assert self.observed[224:226] == (self.late + '2').encode()
        if self.contended and self.late == 't':
            self.owner = 0
        advance(pc, END)
        self.saved = read()
        assert self.saved[192:194] == (b'T2' if case == 'abort' else b'Z2')
        sender('e470s_s7_report')
        assert read() == self.saved and self.saved[216:232] == self.observed[216:232]
        if self.version in ('57', '58', '59', '60', '61'):
            # The post-suspend reporter may fill the new slot first.
            delayed = self.contended and self.late == 't'
            assert self.observed[232:234] == (b'..' if delayed else b'A2')
            assert self.saved[232:234] == (b'L2' if delayed else b'A2')
        assert self.rd(s['slot_writers']) == 0


def parse(app, buf, version=None, *, selection='unobserved'):
    with tempfile.TemporaryDirectory() as d:
        path = Path(d) / 'E470S-logs.tar'
        with tarfile.open(path, 'w') as f:
            status = f'/proc/last_kmsg\tOK\t{len(buf)}\n'.encode()
            for name, body in [('last_kmsg.txt', buf), ('status.tsv', status)]:
                h = tarfile.TarInfo(name)
                h.size = len(body)
                f.addfile(h, io.BytesIO(body))
        digest = sha256(path.read_bytes()).hexdigest()
        path.with_suffix('.sha256').write_text(digest + '  E470S-logs.tar\n')
        proc = subprocess.run([sys.executable, '-IB', str(app), str(path)],
                              capture_output=True, timeout=20)
        row = json.loads(proc.stdout)
        if version is None:
            assert proc.returncode == 2 and row['status'] == 'UNKNOWN'
        else:
            assert proc.returncode == 0 and row['status'] == 'FIRST_INT' + version, row
            assert row['tar_sha256'] == digest and row['build'] == MARK[version]
            assert row['selection'] == selection and not row['user']
        return row


def check(ver, path, app):
    assert sha256(app.read_bytes()).hexdigest() == (READER_SHA if ver == '55' else READER56)
    image, s = pinned(path, ver)
    reg = layout(path.read_bytes())
    frames = {}

    def trial(site, phase, case, base=0):
        p = Late(ver, case, site, reg, phase, base)
        assert exercise(image, s, 'fixed', 3, 2, observer=p, handoff=p) == 4
        assert p.owner == 0 and len(p.calls) == 3 and all(c[-1] == TID for c in p.calls)
        return p.head + p.observed + b'\n'

    for site in ('before-u', 'remote-busy'):
        for phase in 'tuH':
            a, b = [trial(site, phase, case) for case in ('abort', 'resume')]
            assert a == b
            row = parse(app, a + RECOVERY, ver)
            assert row['s7_token'] == (130 if site == 'before-u' else 129)
            if ver == '56':
                assert row['post_signal_cpu2'] == phase + '2'
                assert row['pid1_evidence'] == dict(picked=None, restored=None,
                                                    switch_record=False, wait_out=False,
                                                    stop_return=None, exec_rc=None, user_tid=False)
            frames[site, phase] = a
        group = [frames[site, phase] for phase in 'tuH']
        assert len({f[:-9] for f in group}) == 1
        assert len(set(group)) == (1 if ver == '55' else 3)
    print('PASS INT' + ver, '12 windows, 48 transitions, distinct early snapshots',
          len(set(frames.values())))
    if ver == '56':
        a = frames['before-u', 't']
        b = trial('remote-busy', 'H', 'resume', len(a))
        row = parse(app, a + b + RECOVERY, ver)
        assert row['post_signal_cpu2'] == 't2' and row['later_launches_ignored'] == 1
        for invalid in (a[:-5] + b'....\n', a[:-5], a[:-9] + b[-9:]):
            parse(app, invalid + RECOVERY)
        print('PASS later launch excluded, partial, truncated and foreign cells rejected')
    return frames['before-u', 't']


def check_caller(path):
    """Model scheduler and IRQ timing, run the ARM stopper and wait path."""
    from check_handoff_lock import Window
    from check_resume_wait import ResumeWait, changed

    image, s = pinned(path, '56')
    reg = layout(path.read_bytes())
    results = {}
    for pause in (None, 'S8_SIG_OUT'):
        for irq in ('live', 'pending'):
            probe = ResumeWait(irq, reg, pause)
            window = Window('56', 'resume', 'scm_call_atomic1', 'H', reg)
            assert exercise(image, s, 'fixed', 3, 2, handoff=window, post_resume=probe) == 1
            probe.verify()  # original 28 cells, same completion consumed exactly once
            probe.check_slot(28, None if pause else 'D2')
            results[irq, pause] = probe.returned
        assert changed(results['live', pause], results['pending', pause]) == [3, 9]
    for irq in ('live', 'pending'):
        assert changed(results[irq, None], results[irq, 'S8_SIG_OUT']) == [27]
    print('PASS INT56 4 stopper orders, W2 with post-signal D2 or closed frame')


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    for key in ('int55', 'reader55', 'int56', 'reader56'):
        cli.add_argument(key, type=Path)
    args = cli.parse_args()
    if not __debug__:
        cli.error('assertions required')
    old = check('55', args.int55, args.reader55)
    new = check('56', args.int56, args.reader56)
    parse(args.reader55, new + RECOVERY)
    parse(args.reader56, old + RECOVERY)
    print('PASS cross-version rejection')
    check_caller(args.int56)
