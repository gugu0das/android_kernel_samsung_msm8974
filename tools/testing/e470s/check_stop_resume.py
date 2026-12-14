#!/usr/bin/env python3
"""ARM PID 1 stopper, completion and wait interleavings for C7 and C8.

Execute the linked completion list traversal, wait and dispatch. CPU choice,
runqueues, scheduling, locks, time and allocation have in-memory substitutes.
Execute the post-switch call site separately on a simulated PID 1 stack.
There is no hardware or real CPU migration in this test.
"""
import argparse
import re
from pathlib import Path
from subprocess import check_output

from check_exec_window import (Window, TASK, TI, WORK_TI, END, RING, UC_ARM_REG_R0,
                               UC_ARM_REG_PC, UC_ARM_REG_SP, UC_ARM_REG_LR)
from check_driver_image import parts
from check_framebuffer import release_dtbs
from read_boot6 import MARK, load
from read_int20c1 import decode

FIELD = [('E5_OPEN_RET', 0), ('S6_SCHED_IN', 0), ('S6_STOP_IN', 2), ('S6_WORK_OUT', 2)]
CASES = ('parked', 'unparked', 'credit', 'queued', 'already_awake', 'one_gap', 'lost_tail', 'return_first')


def call_site(build, sym, caller, target, size):
    pc = sym[caller]
    asm = check_output(['arm-eabi-objdump', '-d', '--start-address='+hex(pc),
                        '--stop-address='+hex(pc+size), str(build/'vmlinux')], text=True)
    body = asm.split('<'+caller+'>:', 1)[1].split('\n\n', 1)[0]
    hits = re.findall(r'(?m)^([0-9a-f]+):\s+\w+\s+bl\w*\s+\w+ <'+target+r'>', body)
    assert len(hits) == 1, (caller, target, hits)
    return int(hits[0], 16)


class Stop(Window):
    def mock(self, key, args):
        if key == 'select_task_rq_fair':
            assert args[:3] == (TASK, 4, 0) and self.locks
            return 2
        if key == '__migrate_task':
            assert not self.locks and args[:3] == (TASK, 0, 2)
            # A sleeping task is off the runqueue. It may be placed on wake.
            if not self.sleeping:
                self.put(TI+20, 2)
            return 1
        if key == 'complete':
            self.signalled = args[0]
            assert self.word(args[0]) == 0
            flags = int(self.test != 'parked')+(int(self.version == 8) << 8)
            assert self.word(args[0]-8) == flags
            return None
        if key == 'wait_for_completion':
            self.wait = args[0]
            return None
        if key == '_raw_spin_trylock':
            assert not self.locks and not self.mm_locked
            if self.marks()[-1:] == [('S6_WORK_OUT', 2)]:
                if self.test == 'lost_tail':
                    return 0
                if self.test == 'one_gap' and not self.dropped:
                    self.dropped = True
                    return 0
        return super().mock(key, args)

    def stubs(self):
        super().stubs()
        self.hook('__might_sleep', lambda *_: 0)
        self.hook('try_to_wake_up', self.wake)
        self.hook('schedule_timeout', lambda t, *_: t)

    def wake(self, p, state, flags, unused):
        assert p == TASK and state == 3 and self.sleeping
        assert self.word(self.signalled) == 1 and self.locks
        self.wakes += 1
        self.put(TI+20, 2)
        self.put(TASK, 0)
        return int(self.test != 'already_awake')

    def until(self, pc, stop):
        self.u.emu_start(pc, stop, count=400000)
        assert self.u.reg_read(UC_ARM_REG_PC) == stop, (hex(pc), hex(stop))

    def switch_sample(self, site):
        # The scheduler itself is not emulated. Exercise the actual call
        # instruction on its return path using the supplied task context.
        ctx = self.u.context_save()
        self.until(site, site+4)
        self.u.context_restore(ctx)

    def hotplug(self, enabled):
        # Invoke the real empty-queue park/unpark callbacks using CPU 0's
        # synthetic per-CPU area. Never run hotplug on a real host CPU.
        u = self.u
        ctx = u.context_save()
        u.reg_write(UC_ARM_REG_SP, WORK_TI+0x1d00)
        u.reg_write(UC_ARM_REG_R0, 0)
        u.reg_write(UC_ARM_REG_LR, END)
        self.until(self.sym['cpu_stop_unpark' if enabled else 'cpu_stop_park'], END)
        u.context_restore(ctx)
        q = self.sym['cpu_stopper']+20
        assert (self.word(q-4) & 255) == int(enabled)
        assert self.word(q) == self.word(q+4) == q and not self.locks

    def replay(self, test, layout, show, samples=None):
        self.version, self.begin, self.end, resume, switch, after_signal = layout
        self.c5 = False
        self.test = test
        self.sleeping = test in ('queued', 'already_awake')
        self.wakes = 0
        self.dropped = False
        self.prepare('move')
        u = self.u
        self.put(self.word(self.sym['cpu_active_mask']), 15)
        if test in ('parked', 'unparked'):
            self.hotplug(False)
            if test == 'parked':
                self.until(self.begin, self.end)
                assert self.signalled == self.wait and self.wait
                assert not self.wakes and not self.locks
                want = FIELD[:3]
                if switch:
                    want += [('S8_WAIT_IN', 0), ('S8_WAIT_OUT', 0)]
                    assert not self.word(self.sym['e470s_exec_signal'])
                    assert not (self.word(self.sym['exec_switch_pending']) & 255)
                assert self.marks()[:len(want)+2] == want+[('S6_STOP_RET', -2), ('S6_SCHED_OUT', 0)]
                assert self.marks()[-1] == ('E5_MM_RET', 0)
                assert not any(k.startswith('S8_SIG') for k, _ in self.marks())
                if show:
                    print('parked, no callback, stop returned -2')
                return
            self.hotplug(True)
        pause = self.sym['schedule_timeout' if self.sleeping else 'wait_for_completion']
        self.until(self.begin, pause)
        caller = u.context_save()
        u.reg_write(UC_ARM_REG_SP, WORK_TI+0x1d00)
        u.reg_write(UC_ARM_REG_R0, 0)
        u.reg_write(UC_ARM_REG_LR, END)
        if switch:
            # A switch to a different task must not consume PID 1's sample.
            self.switch_sample(switch)
            assert self.word(self.sym['exec_switch_pending']) & 255
        bound = self.sym['cpu_stop_signal_done']
        self.until(self.sym['cpu_stopper_thread'], bound)
        before = self.marks()
        expected = FIELD[:3]+[('S6_WORK_OUT', 0 if self.sleeping else 2)]
        assert [(k, x) for k, x in before if not k.startswith('S8_')] == expected
        assert not self.signalled
        # Pause just after signal_done if the awakened caller runs first.
        reverse = test == 'return_first'
        self.until(bound, after_signal if reverse else END)
        assert self.signalled and self.word(self.signalled) == 1 and not self.locks
        assert self.wakes == int(self.sleeping)
        if not switch:
            assert self.marks() == before
        else:
            assert self.word(self.sym['e470s_exec_signal']) == self.signalled
        if samples is not None and test in ('credit', 'queued', 'one_gap', 'lost_tail'):
            # Worker has signalled. The model has not restored PID 1 yet.
            assert self.word(self.sym['exec_switch_pending']) & 255
            before_resume = bytes(u.mem_read(RING+8, self.word(RING+4)))
            assert not any(k in ('S8_SWITCH', 'S8_WAIT_OUT', 'S6_MM_IN')
                           for k, _ in self.marks())
        worker = u.context_save()
        u.context_restore(caller)
        if switch:
            self.switch_sample(switch)
            assert not (self.word(self.sym['exec_switch_pending']) & 255)
        self.until(pause, resume)
        # Inspect completion only while its owner's stack frame is live.
        assert self.wait == self.signalled and not self.word(self.signalled)
        assert not self.locks
        self.until(resume, self.end)
        if switch:
            assert not self.word(self.sym['e470s_exec_signal'])
            assert not (self.word(self.sym['exec_switch_pending']) & 255)
        if reverse:
            u.context_restore(worker)
            self.until(after_signal, END)
        observed = self.marks()
        end = [('S6_STOP_RET', 0), ('S6_SCHED_OUT', 2), ('S6_MM_IN', 0),
               ('S6_ALLOC_RET', 0), ('S6_STACK_IN', 0), ('S6_STACK_RET', 0), ('E5_MM_RET', 0)]
        lost = self.word(self.sym['exec_lost'])
        if test == 'lost_tail':
            assert [(k, x) for k, x in observed if not k.startswith('S8_')] == FIELD
            assert lost >= 7 and ('S6_LOG_LOST', lost) not in observed
        elif switch:
            wake = ('S8_WAKE', int(test != 'already_awake')) if self.sleeping else ('S8_CREDIT', 0)
            want = FIELD[:3]+[('S8_WAIT_IN', 0), expected[-1]]
            if test != 'one_gap':
                want.append(('S8_CB_RET', 0))
            want.extend([('S8_SIG_IN', 0), ('S8_COMPLETE', 0), wake])
            if not reverse:
                want.append(('S8_SIG_OUT', 0))
            want.extend([('S8_SWITCH', 2), ('S8_WAIT_OUT', 2)])
            if test == 'one_gap':
                want.append(('S8_GAP', 1))
            want.extend(end)
            if test == 'one_gap':
                want.append(('S6_LOG_LOST', 1))
            if reverse:
                want.append(('S8_SIG_OUT', 0))
            assert observed == want, (observed, want)
            assert lost == int(test == 'one_gap')
        elif test == 'one_gap':
            assert observed == expected+end[1:]+[('S6_LOG_LOST', 1)]
        else:
            assert observed == expected+end and not lost
        raw = bytes(u.mem_read(RING+8, self.word(RING+4)))
        if samples is not None and test in ('credit', 'queued', 'one_gap', 'lost_tail'):
            # The linked wait consumed its signal and returned. The modeled
            # caller reached self.end even if the writer missed every sample.
            assert raw.startswith(before_resume)
            samples[test] = before_resume, raw, lost
        tag = b'E470D1 3.10.84-e470s-dsi-boot6 id=00000005 I20C%d_BUILD rc=0\n' % self.version
        out = list(decode(tag+raw+b'\nsbl1_ddr_init\n'+tag+raw,
                          first=True, **{f'c{self.version}': True}))
        assert len(out) == len(observed)+2
        if switch and test != 'lost_tail':
            assert any(row.endswith('S8_SWITCH observed_cpu=2') for row in out)
            assert any(row.endswith('%s wake_accepted=%d' % wake) for row in out)
        if show:
            print(test, 'wake attempts', self.wakes, 'lost', lost, 'last', observed[-1])


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('build', type=Path)
    p.add_argument('image', type=Path)
    p.add_argument('--capture', type=Path, help='C7 LogKit TAR, with its sha256 pair')
    args = p.parse_args()
    if args.capture:
        data = load(args.capture)
        rows = data.splitlines()
        assert b'sbl1_ddr_init' in rows[4589]
        first = [(m[2].decode(), int(m[3])) for row in rows[:4589] if (m := MARK.fullmatch(row))]
        assert ('I20C7_BUILD', 0) in first and first[-4:] == FIELD
    z = args.build
    raw = args.image.read_bytes()
    assert parts(raw)[0] == (z/'arch/arm/boot/zImage').read_bytes()
    image = (z/'arch/arm/boot/Image').read_bytes()
    version, = [n for n in (7, 8) if b'I20C%d_BUILD' % n in image]
    a = Stop(z)
    a.locate(z, False)
    resume = call_site(z, a.sym, 'stop_one_cpu', 'wait_for_completion', 512)+4
    after = call_site(z, a.sym, 'cpu_stopper_thread', 'cpu_stop_signal_done', 1024)+4
    switch = call_site(z, a.sym, '__schedule', 'e470s_exec_switched', 4096) if version == 8 else None
    layout = version, a.begin, a.end, resume, switch, after
    print('version', version, 'wait return', hex(resume), 'signal return', hex(after),
          'switch call', hex(switch) if switch else None)
    dt = release_dtbs(raw)
    assert set(dt) == {(chip, rev) for chip in (0x7e015201, 0xb8015201) for rev in (0, 3)}
    samples = {} if args.capture and version == 8 else None
    for i, (chip, rev) in enumerate(sorted(dt)):
        for test in CASES:
            case = Stop(z)
            try:
                case.replay(test, layout, not i, samples if not i else None)
            except Exception:
                print('at', test, hex(case.u.reg_read(UC_ARM_REG_PC)), case.trace, case.marks())
                raise
        print('PASS', hex(chip), rev, len(CASES), 'shared ARM completion cases')

    if samples is not None:
        from check_resume_evidence import compare
        compare(samples, first[-4:])


if __name__ == '__main__':
    if not __debug__:
        raise RuntimeError('assertions required')
    main()
