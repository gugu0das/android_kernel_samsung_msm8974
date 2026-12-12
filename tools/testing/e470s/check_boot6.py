"""Extra offline cases for check_boot_ring.py --boot5-log.

The slot numbers are from the candidate's final link. Target hardware is
substituted at the calls indicated below, never in the packaged image.
"""
import re
import struct
from unicorn import UC_HOOK_CODE
from unicorn.arm_const import UC_ARM_REG_R0, UC_ARM_REG_LR, UC_ARM_REG_PC


def slot_table(path, symbols, word):
    first = symbols['__initcall_start']
    last = symbols['__initcall_end']
    addresses = {}
    entries = {}
    for line in path.read_text().splitlines():
        addr, typ, name = line.split(maxsplit=2)
        addr = int(addr, 16)
        if typ in 'tTwW':
            addresses.setdefault(addr, []).append(name)
        if first <= addr < last and name.startswith('__initcall_') and name != '__initcall_start':
            assert addr not in entries
            entries[addr] = name
    assert sorted(entries) == list(range(first, last, 4))
    assert len(entries) <= 1024
    levels = [(-1, first)] + [(i, symbols['__initcall%d_start' % i]) for i in range(8)]
    rows = ['slot_hex\tlevel\tfunction\tlink_entry']
    for i, p in enumerate(sorted(entries), 1):
        level = max(n for n, a in levels if a <= p)
        names = addresses[word(p)]
        rows.append('%03x\t%s\t%s\t%s' % (i, 'pre-smp' if level < 0 else level,
                                             '|'.join(names), entries[p]))
    assert 'e470s_diag_init' in rows[23] and 'init_memory_dump' in rows[24]
    assert 'xpu_err_fatal_init' in rows[25]
    print('PASS ARM slots', len(entries), 'post-BEGIN', len(entries)-23)
    for name in ('customize_machine', 'msm_rpmcc_8974_init', 'msm_gcc_8974_init',
                 'msm_mmsscc_8974_init', 'clock_krait_8974_init',
                 'mdss_mdp_driver_init', 'mdss_dsi_driver_init', 'dwc3_msm_init'):
        row, = [r for r in rows if '\t'+name+'\t' in r]
        print(row)
    return rows


def check(Arm, trees, symbols, word, build, capture, save_table, ring, size,
          make_ring, read_back):
    lines = capture.splitlines(keepends=True)
    assert len(capture) == 31274 and len(lines) == 810 and capture.count(b'E470D1') == 12
    assert read_back(make_ring(capture)) == capture
    prefixes = []
    for n, off in zip((193, 399, 605), (7482, 15412, 23342)):
        assert sum(map(len, lines[:n])) == off
        assert lines[n-1] == b'Booting Linux\n' and b'sbl1_ddr_init' in lines[n+8]
        stages = (b'PRE_IRQ', b'IRQ_DONE', b'TIME_DONE', b'BEGIN')
        assert b''.join(lines[n:n+8]) == b''.join(
            b'\nE470D1 3.10.84-e470s-dsi-boot5 id=%08x %s rc=0\n' % (off, x) for x in stages)
        prefixes.append(b''.join(lines[:n]).rsplit(b'cmdline: ', 1)[1].split(b'Updating device tree:', 1)[0])
    assert all(len(arg)==246 for arg in prefixes)
    assert all(b'sec_log=0x100000@0x10000008' in arg.split() and
               b'sec_dbg=0x80000@0x10100008' in arg.split() for arg in prefixes)
    assert [re.search(rb'sec_debug[.]reset_reason=(0x[0-9]+)', arg)[1]
            for arg in prefixes] == [b'0x9', b'0x0', b'0x0']
    assert len({re.sub(rb'sec_debug[.]reset_reason=0x[09]',b'',arg) for arg in prefixes}) == 1
    print('PASS BOOT5 actual three matched cursors and ARM recovery byte copy')
    rows = slot_table(build/'System.map', symbols, word)
    base = symbols['__initcall_start']
    cut = 7482
    suffix = b''.join(lines[201:])
    guard = b'guard'*1024

    def new(dt, args):
        a = Arm(dt, args)
        assert a.ingest() == args
        assert not a.call('memblock_add', 0, 0x40000000) and a.reserve()
        a.arm.mem_write(ring, make_ring(capture[:cut]))
        a.arm.mem_write(ring+8+size, guard)
        assert not a.call('e470s_diag_slot', 24, 0, 0)
        assert not a.call('e470s_diag_init')
        assert not a.call('e470s_diag_slot', 0, 0, 0)
        assert not a.call('e470s_diag_slot', 1025, 0, 0)
        return a

    def fresh(a):
        raw = bytes(a.arm.mem_read(ring, 8+size))
        end = struct.unpack_from('<I', raw, 4)[0]
        assert raw[8:8+cut] == capture[:cut] and cut <= end < cut+32768
        assert a.arm.mem_read(ring+8+size, len(guard)) == guard
        return raw[8+cut:8+end]

    def snapshot(a):
        trace = fresh(a)
        sample = capture[:cut]+trace+suffix
        assert read_back(make_ring(sample)) == sample
        return trace

    def intercept(a, name, reply):
        target = symbols[name]
        assert target not in a.hooks

        def callback(u, pc, length, data):
            assert pc == target
            a.calls[name] += 1
            rc = reply(u.reg_read(UC_ARM_REG_R0)) if callable(reply) else reply
            u.reg_write(UC_ARM_REG_R0, rc & 0xffffffff)
            u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))

        a.arm.hook_add(UC_HOOK_CODE, callback, begin=target, end=target)

    for key, dt in trees.items():
        a = new(dt, prefixes[1 if key[1] else 0])
        # Call the real built-in iterator body, replacing its target. Check an
        # interrupted sample before simulating the target's return as well.
        invoked = []
        def target(fn):
            invoked.append(fn)
            if len(invoked) == 1:
                assert snapshot(a).endswith(b'+018\n')
                return -19
            return 0

        intercept(a, 'do_one_initcall', target)
        a.call('do_builtin_initcall', base+23*4)
        a.call('do_builtin_initcall', base+24*4)
        assert invoked == [symbols['init_memory_dump'], symbols['xpu_err_fatal_init']]
        assert fresh(a).endswith(b'+018\n-018=-19\n+019\n-019=0\n')
        a.fail = 'busy'
        before = fresh(a)
        a.call('do_builtin_initcall', base+25*4)
        assert len(invoked) == 3 and fresh(a) == before
        a.fail = None

        cpus = []
        online = [1]
        def cpu_up(cpu):
            cpus.append(cpu)
            if cpu == 2:
                return -110
            online[0] |= 1 << cpu
            a.put('cpu_online_bits', online[0])
            return 0
        intercept(a, 'cpu_up', cpu_up)
        intercept(a, 'idle_threads_init', 0)
        intercept(a, 'smp_cpus_done', 0)
        a.put('cpu_present_bits', 15)
        a.put('cpu_online_bits', 1)
        a.put('setup_max_cpus', 1)
        a.call('smp_init')
        assert not cpus
        a.put('setup_max_cpus', 4)
        a.call('smp_init')
        assert cpus == [1, 2, 3]
        assert re.findall(rb'CPU_UP_(?:ID|RET) rc=(-?\d+)', snapshot(a)) == [
            b'1', b'0', b'2', b'-110', b'3', b'0']

        for f in ('devtmpfs_init', 'devices_init', 'buses_init', 'classes_init',
                  'firmware_init', 'hypervisor_init', 'cpu_dev_init', 'memory_dev_init'):
            if f in symbols:
                intercept(a, f, 0)
        intercept(a, 'platform_bus_init', -12)
        a.call('driver_init')
        assert b'PLAT_RET rc=-12' in fresh(a)
        assert a.calls['cpu_dev_init'] == 1

        # The machine callback and the registration functions are real.
        # Substitute device population and firmware/regulator suppliers.
        for f in ('of_find_node_by_path', 'msm_smem_init', 'msm_8974_init_gpiomux',
                  'regulator_has_full_constraints', 'msm_smd_init', 'msm_rpm_driver_init',
                  'msm_pm_sleep_status_init', 'rpm_smd_regulator_driver_init',
                  'msm_spm_device_init', 'krait_power_init'):
            intercept(a, f, -517 if f == 'msm_spm_device_init' else 0)
        intercept(a, 'socinfo_init', -22)
        intercept(a, 'of_platform_populate', lambda _: -5 if a.calls['of_platform_populate'] == 1 else 0)
        a.put('machine_desc', symbols['__mach_desc_MSM8974_DT'])
        assert a.call('customize_machine') == 0
        seq = re.findall(rb' (\w+)_RET rc=(-?\d+)', snapshot(a))
        assert seq[-10:] == [(b'DT_ROOT', b'-5'), (b'DT_SOC', b'0'), (b'SMEM', b'0'),
                             (b'SOCINFO', b'-22'), (b'SMD', b'0'), (b'RPM', b'0'),
                             (b'SLEEP', b'0'), (b'RPM_REG', b'0'), (b'SPM', b'-517'),
                             (b'KRAIT', b'0')], seq

        # No OF node on the mock platform device, no completed MDP on DSI.
        dummy = ring+size+0x1800
        assert a.call('mdss_mdp_probe', dummy) == (-524 & 0xffffffff)
        assert a.call('mdss_dsi_ctrl_probe', dummy) == (-517 & 0xffffffff)
        assert b'MDP_RET rc=-524' in fresh(a) and b'DSI_DEFER rc=-517' in fresh(a)
        a.call('e470s_diag_panic', 0, 0, 0)
        assert snapshot(a).endswith(b'PANIC_NOTIFY rc=0\n')
        print('PASS ARM', key, 'initcall pair/interruption, trylock, SMP, platform, board, MDP, DSI, panic callback')

    if 'e470s_proxy_snapshot' in symbols:
        from check_proxy_release import check_proxy
        check_proxy(new, trees, prefixes, symbols, word, snapshot, fresh, intercept, rows, base)

    if 'e470s_s1_disable' in symbols:
        from check_s1 import check_s1
        check_s1(new, trees, prefixes, symbols, snapshot, fresh, intercept, rows)
        from check_rpm_ack import check_ack
        check_ack(new, trees, prefixes, symbols, snapshot, fresh, intercept, rows)
        if 'e470s_rpm_watch' in symbols:
            from check_vote import check_vote
            check_vote(new, trees, prefixes, symbols, snapshot, fresh, intercept, rows)

    # One complete log with real linked iterator bodies and stubbed targets.
    # Keep the original LK text intact. The user-facing reader must map the
    # final slot and a nonzero return, even with a subsequent recovery tail.
    from read_boot6 import decode
    a = new(next(iter(trees.values())), prefixes[0])
    seen = []
    def stub(fn):
        seen.append(fn)
        return -19 if len(seen) == 1 else 0
    intercept(a, 'do_one_initcall', stub)
    for i in range(23, len(rows)-1):
        a.call('do_builtin_initcall', base+4*i)
    assert seen == [word(base+4*i) for i in range(23, len(rows)-1)]
    log = snapshot(a)
    assert len(re.findall(rb'(?m)^\+[0-9a-f]{3}$', log)) == len(seen)
    assert len(re.findall(rb'(?m)^-[0-9a-f]{3}=-?\d+$', log)) == len(seen)
    report = list(decode(capture[:cut]+log+suffix, '\n'.join(rows)))
    assert any('-018=-19 init_memory_dump' in r for r in report)
    assert report[-1].endswith('-%03x=0 %s' % (len(rows)-1, rows[-1].split('\t')[2]))
    print('PASS all ARM iterator entries with simulated targets', len(seen),
          'bytes including BEGIN and registration', len(log), 'recovery and reader')
    if save_table:
        save_table.write_text('\n'.join(rows)+'\n')
