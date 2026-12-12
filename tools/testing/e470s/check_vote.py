"""Compare linked S1 proxy cleanup with a modeled AP consumer graph.

Use actual BOOT9/10 list removal, regulator constraints, voltage and enable
providers, aggregation, KVP selection and recovery ring. Replace locks, other
hardware, SMD transport, notifier and put/free with guarded test boundaries.
"""
import struct
from unicorn.arm_const import UC_ARM_REG_R0
from check_driver_image import Tree, cells
from read_boot7 import decode


def check_vote(new, trees, prefixes, symbols, snapshot, fresh, intercept, rows):
    version = 10 if 'e470s_s1_unvote' in symbols else 9
    table = '\n'.join(rows)
    for key, dt in sorted(trees.items()):
        tr = Tree(dt)
        root = '/soc/qcom,rpm-smd/rpm-regulator-smpb1'
        assert 'qcom,apps-only' not in tr.nodes[root]
        ao_node = tr.nodes[root+'/regulator-s1-ao']
        assert 'qcom,always-send-voltage' not in ao_node
        lo, hi = [cells(ao_node['regulator-'+f+'-microvolt'])[0] for f in ('min', 'max')]
        assert cells(ao_node['qcom,proxy-consumer-voltage']) == (hi, hi)
        assert cells(tr.nodes[root+'/regulator-s1-so']['qcom,init-voltage']) == (lo,)
        assert [cells(tr.nodes[root+'/regulator-s1'+k]['qcom,set'])[0]
                for k in ('', '-ao', '-so')] == [3, 1, 2]
        for case in ('last', 'held_voltage', 'held_enabled', 'vote_error', 'denied', 'busy'):
            a = new(dt, prefixes[bool(key[1])])
            u = a.arm

            def put(p, *v):
                u.mem_write(p, struct.pack('<'+'I'*len(v), *v))

            def word(p):
                return struct.unpack('<I', u.mem_read(p, 4))[0]

            def arg(n):
                return u.reg_read(UC_ARM_REG_R0+n)

            task, reg, dev, con, ops, text, rpm, ao, regular, so, node = [
                0xd0060000 + 0x1000*n for n in range(11)]
            put(0xd00fe000+12, task)
            intercept(a, 'platform_driver_register', 0)
            assert a.call('rpm_smd_regulator_driver_init') == 0
            u.mem_write(text, b'8841_s1_ao\0smpb\0P%d_BUILD\0' % version)
            a.call('e470s_diag_step', text+16, 0)
            first = fresh(a)

            # ARM GCC 4.8 offsets for jactivelteskt_defconfig.
            proxy = symbols['proxy_consumer_list']
            put(proxy, node, node)
            put(node, proxy, proxy, reg, 1, hi, hi, 0)
            put(reg+52, dev)
            put(reg+20, hi, hi, 1)
            put(dev, ao)
            put(dev+8, 1)
            put(dev+28, reg+4, reg+4)
            put(reg+4, dev+28, dev+28)
            put(dev+560, con)
            put(dev+652, ao)
            put(con, text, lo, hi)
            put(con+28, 8 if case == 'denied' else 9)
            put(ao, text)
            put(ao+20, ops)
            for offset, op in ((4, 'set_voltage'), (16, 'get_voltage'),
                               (36, 'disable'), (40, 'is_enabled')):
                put(ops+offset, symbols['rpm_vreg_'+op])
            put(ao+96, dev, rpm)
            links = [rpm+144, ao+104, regular+104, so+104]
            for i, link in enumerate(links):
                put(link, links[(i+1) % len(links)], links[i-1])
            enabled = int(case == 'held_enabled')
            held = hi if case in ('held_enabled', 'held_voltage') else 0
            put(ao+112, 1)
            put(ao+120, 1, hi)
            put(regular+112, 0x101)
            put(regular+120, enabled, held)
            put(so+112, 0x100)
            put(so+124, lo)
            put(rpm, 1, hi)
            put(rpm+64, 3)
            put(rpm+72, enabled, max(held, lo))
            put(rpm+72+64, 3)
            put(rpm+152, text+11, 1, 0)
            put(rpm+236, 1, rpm+512, rpm+768)
            kvps, sent, replies, puts, frees = [], [], [], [], []

            def kvp(handle):
                assert handle == rpm+512 and arg(3) == 4
                name = struct.pack('<I', arg(1)).rstrip(b'\0')
                kvps.append((name, word(arg(2))))
                return 0

            def send(handle):
                assert handle == rpm+512 and len(sent) == len(replies)
                watched = version == 10 or kvps[-1][0] == b'swen'
                assert word(symbols['s1_request']) == (handle if watched else 0)
                sent.append(201+len(sent))
                return sent[-1]

            def ack(mid):
                assert mid == sent[-1]
                replies.append(mid)
                return -5 if case == 'vote_error' and kvps[-1][0] == b'uv' else 0

            for name, fn in [('mutex_lock', 0), ('mutex_unlock', 0),
                             ('blocking_notifier_call_chain', 0),
                             ('msm_rpm_add_kvp_data', kvp), ('msm_rpm_send_request', send),
                             ('msm_rpm_wait_for_ack', ack),
                             ('regulator_put', lambda p: puts.append(p) or 0),
                             ('kfree', lambda p: frees.append(p) or 0)]:
                intercept(a, name, fn)
            if case == 'busy':
                a.fail = 'busy'
            assert not a.call('regulator_proxy_consumer_remove_all')
            expect = [] if enabled else [(b'swen', 0)]
            if not held and case != 'denied':
                expect.append((b'uv', lo))
            assert kvps == expect and sent == replies and len(sent) == len(expect), (case, kvps)
            assert puts == [reg] and frees == [node] and word(proxy) == proxy
            assert not a.call('e470s_s1_tracing', dev)
            assert word(symbols['s1_request']) == word(symbols['s1_id']) == 0
            assert word(dev+8) == word(reg+28) == word(ao+120) == 0
            rc = {'denied': -1, 'vote_error': -5}.get(case, 0)
            assert word(ao+124) == word(reg+20) == (hi if rc else lo)
            trace = snapshot(a)
            if case == 'busy':
                assert trace == first
                continue
            assert b'P7_S1_VOTE_RET rc=%d\n' % rc in trace
            assert trace.index(b'P7_S1_DIS_RET rc=0') < trace.index(b'P7_S1_VOTE_IN')
            if version != 10:
                assert b'P10_' not in trace
                continue
            assert b'P10_V_LOCKED rc=0' in trace
            assert b'P10_PEERS rc=%d\n' % (15 if enabled else 3) in trace
            assert b'P10_OTHER_A_UV rc=%d\n' % held in trace
            assert b'P10_OTHER_S_UV rc=%d\n' % max(held, lo) in trace
            second = trace.split(b'P7_S1_VOTE_IN', 1)[1]
            if case == 'denied':
                assert b'P10_V_MIN' not in second
                continue
            assert b'P10_V_MIN rc=%d' % lo in second
            assert b'P10_V_OLD rc=%d' % hi in second
            assert b'P10_A_UV rc=%d' % max(held, lo) in second
            assert b'P10_A_KEYS rc=%d\n' % (0 if held else 2) in second
            assert b'P10_S_KEYS rc=0\n' in second
            assert b'P10_V_RPM_RET rc=%d\n' % rc in second
            assert (b'P8_A_ACK_IN' in second) == (not held)
            parsed = list(decode(trace, table, version))
            assert any('P10_V_OLD request_uV=%d' % hi in row for row in parsed)
        print('PASS ARM %#x r%02d' % key, 'BOOT%d S1 disable to voltage release, peer holds, denial, errors, busy (6 cases)' % version)
