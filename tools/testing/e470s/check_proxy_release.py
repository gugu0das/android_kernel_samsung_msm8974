"""BOOT7 ARM tests called from check_boot_ring with LogKit read-back."""
import re
import struct
from unicorn import UC_HOOK_CODE
from unicorn.arm_const import UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_PC
from check_driver_image import Tree, cells
from read_boot7 import decode as decode_log


def check_proxy(new, trees, prefixes, symbols, word, snapshot, fresh, intercept, rows, base):
    slot = base + 4*(0x362-1)
    assert word(slot) == symbols['regulator_proxy_consumer_remove_all']
    version = 8 if 'e470s_s1_disable' in symbols else 7
    if 'e470s_rpm_watch' in symbols:
        version = 9
    if 'e470s_s1_unvote' in symbols:
        version = 10
    marker = b'P%d_BUILD' % version

    def decode(data, table):
        return decode_log(data, table, version)

    table = '\n'.join(rows)
    names = {'8941_l12': 'L12', '8841_s2_corner': 'S2', '8841_s1_ao': 'S1'}
    for key, dt in sorted(trees.items()):
        tree = Tree(dt)
        votes = {}
        for path, props in tree.nodes.items():
            if 'qcom,proxy-consumer-enable' not in props:
                continue
            tree.active(path)
            assert tree.handles[props['proxy-supply']] == path
            name = props['regulator-name'].rstrip(b'\0').decode()
            assert 'qcom,proxy-consumer-current' not in props
            votes[name] = cells(props.get('qcom,proxy-consumer-voltage', bytes(8)))
        assert votes == {'8941_l12': (0, 0), '8841_s2_corner': (7, 7),
                         '8841_s1_ao': (1050000, 1050000)}

        for case in ('normal', 'errors', 'empty', 'busy'):
            a = new(dt, prefixes[bool(key[1])])
            u = a.arm

            def write(addr, *values):
                u.mem_write(addr, struct.pack('<'+'I'*len(values), *values))

            def get(addr):
                return struct.unpack('<I', u.mem_read(addr, 4))[0]

            # Linked ARM offsets from this jactivelteskt_defconfig. Model
            # registered handles, not a measured order or actual PMIC state.
            order = list(names)
            if case == 'errors':
                order.reverse()
            if case == 'empty':
                order.clear()
            head = symbols['proxy_consumer_list']
            nodes = [0xd0060000 + 0x1000*i for i in range(len(order))]
            links = [head] + nodes + [head]
            write(head, links[1], links[-2])
            expected = [('LOCK_IN', 0), ('LOCKED', 0)]
            if order:
                expected.extend([('PRINT_IN', 0), ('PRINT_OUT', 0)])
            expected_put, expected_hw, expected_votes = [], [], []
            checks = []
            for i, (node, name) in enumerate(zip(nodes, order)):
                rail = names[name] + '_'
                reg, rdev, cons, text = (node+d for d in (128, 256, 1024, 1280))
                lo, hi = votes[name]
                write(node, links[i+2], links[i], reg, 1, lo, hi, 0)
                write(reg+52, rdev)
                write(reg+28, 1)
                write(rdev+560, cons)
                write(cons, text)
                write(cons+28, 8)  # REGULATOR_CHANGE_STATUS
                u.mem_write(text, name.encode()+b'\0')
                count = 1 if case == 'errors' or name == '8841_s1_ao' else 2
                write(rdev+8, count)
                if count == 1:
                    expected_hw.append(rdev)
                rc = -5 if case == 'errors' else 0
                after = count if rc else count-1
                checks.append((rdev+8, after))
                expected += [(rail+'USERS_PRE', count), (rail+'DIS_IN', 0),
                             (rail+'DIS_RET', rc), (rail+'USERS_POST', after)]
                if hi:
                    expected_votes.append(reg)
                    expected += [(rail+'VOTE_IN', 0),
                                 (rail+'VOTE_RET', -22 if case == 'errors' else 0)]
                expected_put.append(reg)
                expected += [(rail+'PUT_IN', 0), (rail+'PUT_OUT', 0)]
            expected += [('UNLOCK_IN', 0), ('DONE', 0)]

            hardware, puts, voltage, freed = [], [], [], []

            def disable(addr):
                hardware.append(addr)
                return -5 if case == 'errors' else 0

            def vote(addr):
                assert (u.reg_read(UC_ARM_REG_R1), u.reg_read(UC_ARM_REG_R2)) == (0, 0x7fffffff)
                voltage.append(addr)
                return -22 if case == 'errors' else 0

            def put(addr):
                puts.append(addr)
                write(addr+52, 0)  # no dereference of the handle after put
                return 0

            # Run the actual slot iterator, remove_all, list deletion, name
            # resolution and regulator_disable/_regulator_disable. Replace
            # the initcall environment and device boundaries.
            def dispatch(cpu, pc, length, data):
                fn = cpu.reg_read(UC_ARM_REG_R0)
                assert fn == word(slot)
                cpu.reg_write(UC_ARM_REG_PC, fn)
            target = symbols['do_one_initcall']
            u.hook_add(UC_HOOK_CODE, dispatch, begin=target, end=target)
            for fn in ('mutex_lock', 'mutex_unlock', 'blocking_notifier_call_chain'):
                intercept(a, fn, 0)
            intercept(a, 'regulator_put', put)
            intercept(a, '_regulator_do_disable', disable)
            intercept(a, 'regulator_set_voltage', vote)
            intercept(a, 'kfree', lambda addr: freed.append(addr) or 0)
            u.mem_write(0xd0050000, marker + b'\0')
            a.call('e470s_diag_step', 0xd0050000, 0)
            initial = fresh(a)
            if case == 'busy':
                a.fail = 'busy'
            a.call('do_builtin_initcall', slot)
            assert get(head) == get(head+4) == head
            assert puts == expected_put and freed == nodes
            assert hardware == expected_hw and voltage == expected_votes
            assert all(get(addr) == count for addr, count in checks)
            trace = snapshot(a)
            if case == 'busy':
                assert trace == initial
                continue
            assert trace[len(initial):].startswith(b'+362\n')
            assert trace.endswith(b'P7_DONE rc=0\n-362=0\n')
            events = [(n.decode(), int(rc)) for n, rc in
                      re.findall(rb' P7_(\w+) rc=(-?\d+)', trace[len(initial):])]
            assert events == expected, events
            if version >= 8:
                # _regulator_do_disable is stubbed here. Only S1 may be traced.
                assert trace.count(b' P8_CORE_LOCK_IN ') == bool(order)
                assert trace.count(b' P8_PROVIDER_RET ') == bool(order)
                if order:
                    assert trace.index(b'P7_S1_DIS_IN') < trace.index(b'P8_CORE_LOCK_IN')
                    assert trace.index(b'P8_CORE_UNLOCKED') < trace.index(b'P7_S1_DIS_RET')
            if case == 'normal':
                # Separate ring and reader test. This does not run Android.
                a.call('e470s_diag_slot', 0x363, 0, 0)
                a.call('e470s_diag_slot', 0x363, 1, 0)
                # Dispatch /init via run_init_process but stub do_execve.
                # Run the actual SyS_mount entry, stopping before any path
                # is copied. No file access, mount or real task execution.
                nameptr = 0xd0051000
                u.mem_write(nameptr, b'/init\0')
                intercept(a, 'do_execve', lambda ptr: 0 if ptr == nameptr else -2)
                assert not a.call('run_init_process', nameptr)
                assert fresh(a).endswith(b'INIT_EXEC rc=0\n')
                assert b'INIT_TRY rc=0' in fresh(a)
                ti, task = 0xd00fe000, 0xd0052000
                intercept(a, 'copy_mount_string', -14)
                for pid, limit, marks in ((2, 0xbf000000, 0), (1, 0, 0),
                                          (1, 0xbf000000, 1), (1, 0xbf000000, 1)):
                    write(ti+8, limit, task)
                    write(task+576, pid)
                    assert a.call('SyS_mount', 0, 0, 0, 0) == 0xfffffff2
                    assert fresh(a).count(b' PID1_MOUNT ') == marks
                trace = snapshot(a)
                assert trace.count(b' PID1_MOUNT ') == 1
                out = list(decode(trace+b'sbl1_ddr_init\n+362\n', table))
                assert out[-1].endswith('PID1_MOUNT rc=0')
                assert any('-362=0 regulator_proxy_consumer_remove_all' in r for r in out)
                assert any('+363 clock_late_init' in r for r in out)
                assert any('P7_L12_USERS_POST users=1' in r for r in out)
                cut = trace.index(b'P7_L12_DIS_IN rc=0\n') + len(b'P7_L12_DIS_IN rc=0\n')
                assert list(decode(trace[:cut], table))[-1].endswith('P7_L12_DIS_IN')
                assert list(decode(trace.replace(marker, b'LEGACY'), table))[-1].startswith('No '+marker.decode())
        print('PASS ARM %#x r%02d' % key, 'slot 362 proxy list, shared/last, -5/-22, empty, busy, /init, PID1 mount guard, recovery and reader')
