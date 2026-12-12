"""Run linked RPM/SMD paths with deterministic interleavings in check_boot_ring.

Only the transport, allocation, locks, tasklet dispatch and completion primitives
are modeled. Injected ACKs are test inputs, never used by the kernel.
"""
from collections import Counter
import re
import struct
from unicorn import UC_HOOK_CODE
from unicorn.arm_const import UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_SP
from read_boot7 import decode


def check_ack(new, trees, prefixes, symbols, snapshot, fresh, intercept, rows):
    version = 9 if 'e470s_rpm_watch' in symbols else 8
    if 'e470s_s1_unvote' in symbols:
        version = 10
    table = '\n'.join(rows)
    for key, dt in sorted(trees.items()):
        for case in ('early', 'delayed', 'contended', 'nack', 'noirq_rx',
                     'foreign', 'busy', 'short', 'no_entry', 'wrap', 'orphan', 'high_id'):
            a = new(dt, prefixes[bool(key[1])])
            u = a.arm
            addr = 0xd0060000
            stop = 0xd0000000
            wire, rx, pool, freed, parked = [], [], [], [], {}
            tokens, locks = Counter(), {}
            task = [0]

            def put(p, *v):
                u.mem_write(p, struct.pack('<'+'I'*len(v), *v))

            def word(p):
                return struct.unpack('<I', u.mem_read(p, 4))[0]

            def arg(n):
                return u.reg_read(UC_ARM_REG_R0+n)

            def invoke(thread, fn, *args, pause=None):
                task[0] = thread
                if fn:
                    u.reg_write(UC_ARM_REG_SP, 0xd0100000-0x4000*thread-32)
                    u.reg_write(UC_ARM_REG_LR, stop)
                    for i, value in enumerate(args):
                        u.reg_write(UC_ARM_REG_R0+i, value)
                    start = symbols[fn]
                else:
                    u.context_restore(parked.pop(thread))
                    start = u.reg_read(UC_ARM_REG_PC)
                u.emu_start(start, stop, count=1500000)
                pc = u.reg_read(UC_ARM_REG_PC)
                assert pc == (symbols[pause] if pause else stop), (case, fn, hex(pc))
                if pause:
                    parked[thread] = u.context_save()
                return arg(0)

            def blockable(uc, pc, size, data):
                p = arg(0)
                if pc == symbols['rt_mutex_lock']:
                    if p in locks:
                        assert locks[p] != task[0], 'recursive acquisition'
                        uc.emu_stop()
                        return
                    locks[p] = task[0]
                elif not tokens[p]:
                    uc.emu_stop()
                    return
                else:
                    tokens[p] -= 1
                uc.reg_write(UC_ARM_REG_PC, uc.reg_read(UC_ARM_REG_LR))

            def unlock(p):
                assert locks.pop(p) == task[0]
                return 0

            def complete(p):
                assert p-20 in pool and p-20 not in freed
                tokens[p] += 1
                return 0

            def alloc(_):
                if case in ('no_entry', 'orphan'):
                    return 0
                p = addr+0x4000+len(pool)*256
                pool.append(p)
                return p

            def free(p):
                assert p in pool and p not in freed
                freed.append(p)
                return 0

            def write(_):
                packet = bytes(u.mem_read(arg(1), arg(2)))
                assert len(packet) == 40 and packet[16:20] == b'smpb'
                assert packet[20:] == struct.pack('<II4sII', 1, 12, b'swen', 4, 0)
                wire.append(struct.unpack_from('<I', packet, 8)[0])
                return 0 if case == 'short' else len(packet)

            def read(_):
                packet = rx.pop(0)
                assert arg(2) == len(packet)
                u.mem_write(arg(1), packet)
                return len(packet)

            def receive(mid, err=False, polled=False):
                if not polled:
                    n = a.calls['__tasklet_schedule']
                    invoke(2, 'msm_rpm_notify', symbols['msm_rpm_data'], 1)
                    assert a.calls['__tasklet_schedule'] == n+1
                    put(symbols['data_tasklet']+4, 0)  # dispatch clears SCHED
                extra = b'err\0'+struct.pack('<I', 4)+b'bad\0' if err else b''
                rx.append(struct.pack('<5I', 0, 12+len(extra), 0, 4, mid)+extra)
                if not polled:
                    invoke(2, 'data_fn_tasklet', 0)
                    assert not rx

            for name in ('rt_mutex_lock', 'wait_for_completion'):
                pc = symbols[name]
                u.hook_add(UC_HOOK_CODE, blockable, begin=pc, end=pc)
            for name, fn in [('rt_mutex_unlock', unlock), ('complete', complete),
                             ('kmem_cache_alloc_trace', alloc), ('__kmalloc', alloc),
                             ('__init_waitqueue_head', 0), ('kfree', free),
                             ('__tasklet_schedule', 0), ('_raw_spin_lock', 0),
                             ('_raw_spin_unlock', 0), ('smd_write_avail', 512),
                             ('smd_write', write), ('smd_is_pkt_avail', lambda _: int(bool(rx))),
                             ('smd_cur_packet_size', lambda _: len(rx[0])),
                             ('smd_read_avail', lambda _: len(rx[0])), ('smd_read', read)]:
                intercept(a, name, fn)
            put(symbols['msm_rpm_data']+8, addr)
            a.put('probe_status', 0)
            start_id = {'wrap': 0xffffffff, 'high_id': 0x7fffffff}.get(case, 147)
            a.put('msm_rpm_msg_id', start_id)
            u.mem_write(addr, b'P%d_BUILD\0' % version)
            a.call('e470s_diag_step', addr, 0)
            first = fresh(a)
            if case == 'busy':
                a.fail = 'busy'

            def send(thread, watch):
                p = addr+0x1000*(thread+1)
                put(p, 0, 0, 0, 0, 0x62706d73, 1, 12, p+128, 1, 1, p+256, 256)
                put(p+128, 0x6e657773, 4, p+160, 1)
                if version >= 9 and watch:
                    invoke(thread, 'e470s_rpm_watch', p)
                mid = invoke(thread, 'msm_rpm_send_request', p)
                assert not locks and mid == (0 if case == 'short' else wire[-1])
                return mid

            mid = send(0, case != 'foreign')
            assert wire == [2 if case == 'wrap' else start_id+1]
            wait = 'msm_rpm_wait_for_ack'
            if case == 'short':
                assert invoke(0, wait, mid) == 0xfffffff4
            elif case in ('no_entry', 'orphan'):
                if case == 'orphan':
                    receive(mid)
                    assert not tokens
                # Legacy missing-node fast return, not an ACK.
                assert not invoke(0, wait, mid)
            elif case in ('delayed', 'contended', 'noirq_rx'):
                other = send(1, False)
                assert other == mid+1
                if case == 'contended':
                    invoke(1, wait, other, pause='wait_for_completion')
                    invoke(0, wait, mid, pause='rt_mutex_lock')
                    receive(mid)
                    assert len(locks) == 1 and sum(tokens.values()) == 1
                    invoke(1, None, pause='wait_for_completion')
                    receive(other)
                    assert not invoke(1, None)
                    assert not invoke(0, None)
                else:
                    invoke(0, wait, mid, pause='wait_for_completion')
                    if case == 'noirq_rx':
                        receive(mid, polled=True)
                        receive(other, polled=True)
                        assert not invoke(1, wait+'_noirq', other) and not rx
                    else:
                        receive(other)
                        invoke(0, None, pause='wait_for_completion')
                        assert tokens[pool[0]+20] == 0
                        receive(mid)
                    assert not invoke(0, None)
                    if case == 'delayed':
                        assert not invoke(1, wait, other)
            else:
                receive(mid, case == 'nack')
                assert invoke(0, wait, mid) == (0xffffffed if case == 'nack' else 0)
            if version >= 9 and case != 'foreign':
                invoke(0, 'e470s_rpm_watch', 0)
            assert sorted(pool) == sorted(freed) and not locks and not parked
            head = symbols['msm_rpm_wait_list']
            assert word(head) == word(head+4) == head
            # Late duplicate cannot complete another waiter or use a freed node.
            prev = fresh(a)
            before = tokens.copy()
            receive(wire[0])
            assert before == tokens and fresh(a) == prev
            trace = snapshot(a)
            if version == 8 or case in ('foreign', 'busy'):
                assert trace == first
                continue
            events = re.findall(rb' P9_(\w+) rc=(-?\d+)', trace[len(first):])
            assert {int(k) & 0xffffffff for _, k in events} == {wire[0]}, events
            labels = [k.decode() for k, _ in events]
            if case == 'no_entry':
                assert labels == ['QUEUE_FAIL', 'LOOKUP', 'NO_ENTRY'], labels
            elif case == 'orphan':
                assert labels == ['QUEUE_FAIL', 'DATA', 'TASK', 'RX', 'ORPHAN',
                                  'LOOKUP', 'NO_ENTRY'], labels
            elif case == 'short':
                assert labels == ['QUEUE'], labels
            else:
                order = ['QUEUE', 'LOOKUP', 'LOCK_IN', 'LOCKED', 'WOKE']
                assert [x for x in labels if x in order] == order, labels
                rxorder = ['RX', 'MATCH'] if case == 'noirq_rx' else ['DATA', 'TASK', 'RX', 'MATCH']
                assert [x for x in labels if x not in order] == rxorder, labels
                left, right = {'delayed': ('LOCKED', 'RX'), 'contended': ('MATCH', 'LOCKED'),
                               'noirq_rx': ('LOCKED', 'RX')}.get(case, ('MATCH', 'LOOKUP'))
                assert labels.index(left) < labels.index(right)
                assert any('P9_MATCH msg_id=%d' % mid in l for l in decode(trace, table, version))
            if case == 'early' and version == 10:
                # Reuse the handle after release, with a distinct issued ID.
                # Previous/foreign packets cannot consume its RX marker.
                mid2 = send(0, True)
                assert mid2 != mid
                invoke(0, wait, mid2, pause='wait_for_completion')
                receive(mid)
                invoke(0, None, pause='wait_for_completion')
                receive(mid2)
                assert not invoke(0, None)
                invoke(0, 'e470s_rpm_watch', 0)
                assert not parked and not locks and sorted(freed) == sorted(pool)
                more = snapshot(a)[len(trace):]
                for tag in (b'QUEUE', b'LOOKUP', b'LOCKED', b'DATA', b'TASK', b'RX', b'MATCH', b'WOKE'):
                    assert more.count(b' P9_%s rc=%d\n' % (tag, mid2)) == 1
                assert b'P9_ORPHAN' not in more and b'rc=%d\n' % mid not in more
        print('PASS ARM %#x r%02d' % key, 'BOOT%d RPM send, IRQ callback, tasklet, ACK, interleaving, polling, late reply, errors (12 cases)' % version)
