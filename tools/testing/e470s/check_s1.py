"""Replay BOOT8 ARM regulator core, provider and RPM aggregation.

Called by check_boot_ring.py. Synthetic handles, votes and transport results
are not measurements. Offsets are ARM GCC 4.8 jactivelteskt_defconfig only.
"""
import re
import struct
from unicorn.arm_const import UC_ARM_REG_R0
from read_boot7 import decode


def check_s1(new, trees, prefixes, symbols, snapshot, fresh, intercept, rows):
    version = 9 if 'e470s_rpm_watch' in symbols else 8
    if 'e470s_s1_unvote' in symbols:
        version = 10
    table = '\n'.join(rows)
    for key, dt in sorted(trees.items()):
        for case in ('last', 'shared', 'error', 'zero', 'cached', 'sleep', 'busy',
                     'unarmed', 'second_user', 'kvp_error', 'atomic'):
            a = new(dt, prefixes[bool(key[1])])
            u = a.arm

            def put(p, *v):
                u.mem_write(p, struct.pack('<'+'I'*len(v), *v))

            def read(p):
                return struct.unpack('<I', u.mem_read(p, 4))[0]

            task, reg, dev, constraints, ops, text, rpm, ao, ordinary, so = [
                0xd0060000 + 0x1000*n for n in range(10)]
            ti = 0xd00fe000
            put(ti+12, task)
            u.mem_write(text, b'8841_s1_ao\0smpb\0P%d_BUILD\0' % version)
            a.call('e470s_diag_step', text+16, 0)
            first = fresh(a)
            assert first.endswith(b'P%d_BUILD rc=0\n' % version)
            put(reg+52, dev)
            put(reg+28, 1)
            put(dev, ao)  # desc is the first member of struct rpm_regulator
            users = 2 if case == 'second_user' else 1
            put(dev+8, users)
            put(dev+560, constraints)
            put(dev+652, ao)
            put(constraints, text)
            put(constraints+28, 8)
            put(ao, text)
            put(ao+20, ops)
            put(ops+36, symbols['rpm_vreg_disable'])
            put(ao+96, dev, rpm)
            head = rpm+144
            chain = [head, ao+104, ordinary+104, so+104, head]
            for i, link in enumerate(chain[:-1]):
                put(link, chain[i+1], chain[i-1 if i else -2])
            # S1 AO, S1 and S1 SO have set masks 1, 3 and 2. The diagnostic
            # changes none of the values below. Model already-sent votes.
            shared = int(case == 'shared')
            put(ao+112, 1)
            put(ao+120, 1, 1050000)
            put(ordinary+112, 0x101)
            put(ordinary+120, shared)
            put(so+112, 0x100)
            put(so+124, 675000)
            put(rpm, 1, 1050000)
            put(rpm+64, 3)
            put(rpm+72, shared, 675000)
            put(rpm+72+64, 3)
            put(rpm+152, text+11, 1, int(case == 'atomic'))
            put(rpm+236, 1, rpm+512, rpm+768)
            if case == 'sleep':
                # Synthetic pending sleep update to exercise the second ID.
                put(rpm+72, 1)
                put(so+188, 1)

            calls, boundaries = [], []

            def boundary(label):
                if case not in ('unarmed', 'busy'):
                    boundaries.append((label, fresh(a).splitlines()[-1]))

            def lock(p):
                if p == dev+68:
                    boundary('P8_CORE_LOCK_IN')
                elif p == rpm+192:
                    boundary('P8_RPM_LOCK_IN')
                return 0

            def kvp(p):
                assert p in (rpm+512, rpm+768)
                assert u.reg_read(UC_ARM_REG_R0+3) == 4
                assert read(u.reg_read(UC_ARM_REG_R0+2)) == 0
                return -22 if case == 'kvp_error' else 0

            def send(p):
                active = p == rpm+512
                assert active or p == rpm+768
                if version >= 9:
                    watched = (active or version == 10) and case not in ('unarmed', 'atomic')
                    assert read(symbols['s1_request']) == (p if watched else 0)
                boundary('P8_A_SEND_IN' if active else 'P8_S_SEND_IN')
                mid = {'zero': 0, 'cached': 1}.get(case, 137 if active else 138)
                calls.append(('send', mid))
                return mid

            def ack(mid):
                boundary('P8_S_ACK_IN' if mid == 138 else 'P8_A_ACK_IN')
                assert calls[-1] == ('send', mid)
                calls.append(('ack', mid))
                return {'error': -5, 'zero': -12}.get(case, 0)

            intercept(a, 'mutex_lock', lock)
            intercept(a, 'mutex_unlock', 0)
            intercept(a, 'blocking_notifier_call_chain', 0)
            suffix = '_noirq' if case == 'atomic' else ''
            for name, fn in [('add_kvp_data', kvp), ('send_request', send),
                             ('wait_for_ack', ack)]:
                intercept(a, 'msm_rpm_'+name+suffix, fn)
            if case == 'busy':
                a.fail = 'busy'
            fn = 'regulator_disable' if case == 'unarmed' else 'e470s_s1_disable'
            rc = {'error': -5, 'zero': -12, 'kvp_error': -22}.get(case, 0)
            assert a.call(fn, reg) == (rc & 0xffffffff), case
            assert not a.call('e470s_s1_tracing', dev)
            if version >= 9:
                assert not read(symbols['s1_request']) and not read(symbols['s1_id'])
            assert read(dev+8) == (users if rc else users-1)
            assert read(reg+28) == int(bool(rc))
            assert read(ao+120) == int(bool(rc) or users > 1)
            ids = {'shared': [], 'second_user': [], 'kvp_error': [],
                   'sleep': [137, 138], 'zero': [0], 'cached': [1]}.get(case, [137])
            assert calls == [(op, mid) for mid in ids for op in ('send', 'ack')]
            trace = snapshot(a)
            if case in ('busy', 'unarmed'):
                assert trace == first
                continue
            assert all((' '+label+' rc=').encode() in event
                       for label, event in boundaries), boundaries
            events = [(name.decode(), int(value)) for name, value in
                      re.findall(rb' P8_(\w+) rc=(-?\d+)', trace[len(first):])]
            expected = [('CORE_LOCK_IN', 0), ('CORE_LOCKED', users)]
            if users == 1:
                atomic = int(case == 'atomic')
                expected += [('PROVIDER_IN', 0), ('RPM_LOCK_IN', atomic),
                             ('RPM_LOCKED', 0), ('ACTIVE_EN', shared), ('SLEEP_EN', shared)]
                for mid in ids:
                    k = 'S_' if mid == 138 else 'A_'
                    expected += [(k+'SEND_IN', atomic), (k+'ACK_IN', mid), (k+'ACK_RET', rc)]
                expected += [('AGG_RET', rc), ('PROVIDER_RET', rc)]
            expected += [('CORE_RET', rc), ('CORE_UNLOCKED', 0)]
            assert events == expected, (case, events)
            if case == 'last':
                parsed = list(decode(trace, table, version))
                assert any('P8_A_ACK_IN msg_id=137' in line for line in parsed)
                assert any('P8_ACTIVE_EN enable=0' in line for line in parsed)
                for marker in (b'CORE_LOCK_IN', b'RPM_LOCK_IN', b'A_SEND_IN', b'A_ACK_IN'):
                    end = trace.index(b'\n', trace.index(b' P8_'+marker))
                    assert ('P8_'+marker.decode()) in list(decode(trace[:end], table, version))[-1]
        print('PASS ARM %#x r%02d' % key, 'S1 core, provider, aggregation, active/sleep, ACK pairing, errors, unarmed/busy, reader (11 cases)')
