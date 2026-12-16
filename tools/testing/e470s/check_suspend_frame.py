#!/usr/bin/env python3
"""Compare INT52's ambiguous C/C sites with INT53's pinned ARM image.

The idle path is interrupted at a symbol boundary to run the CPU0 observer.
Peripheral services, firmware, time and interleaving are synthetic. H covers
both a pending monitor call and a return before cpu_suspend reaches its caller.
"""
import argparse
import json
from pathlib import Path

import check_init_handoff as handoff
import check_pc_balance as pc
import check_sgi_window as sgi
import check_stopper_race as stopper
from check_idle_frame import Observer, FrameRace
from check_vboard import digest, read_boot


# Same twelve observations as the predecessor. SPM/boot-vector and JTAG
# services are stubs here. check_spm_pair runs the real SAW/vectors too.
SITES = [
    ('resume', 'msm_pm_spm_power_collapse', 'C'),
    ('resume', 'msm_spm_set_low_power_mode', 'C'),
    ('resume', 'msm_pm_boot_config_before_pc', 'S'),
    ('resume', 'cpu_suspend', 'I'),
    ('abort', 'cpu_suspend', 'I'),
    ('resume', 'msm_pm_collapse', 'I'),
    ('resume', 'scm_call_atomic1', 'H'),
    ('resume', 'cpu_resume_after_mmu', 'H'),
    ('abort', 'cpu_suspend_abort', 'H'),
    ('resume', 'msm_pm_boot_config_after_pc', 'Z'),
    ('abort', 'msm_pm_boot_config_after_pc', 'T'),
    ('nomap', 'msm_pm_boot_config_after_pc', 'G'),
]
EXTRA = [
    (case, 'cpu_pm_enter', 'P') for case in
    ('veto', 'resume', 'abort', 'nomap', 'early', 'unready')
] + [
    ('resume', 'msm_jtag_save_state', 'W'),
    ('resume', 'lpm_cpu_pre_pc_cb', 'M'),
    ('resume', '_remote_spin_lock_rlock_id', 'M'),
    ('abort', 'msm_jtag_restore_state', 'T'),
    ('resume', 'clk_enable', 'Y'),
    ('abort', 'clk_enable', 'N'),
    ('resume', 'lpm_stats_cpu_exit', 'R'),
    ('abort', 'lpm_stats_cpu_exit', 'r'),
]


def expected(case, phase):
    if case == 'veto':
        return '.PPF.....V......'
    if case == 'unready':
        return 'NPPABCNKrds.....'
    result = {'resume': 'Z', 'abort': 'T', 'nomap': 'G', 'early': 'Z'}[case]
    after = 'YKRD' if result == 'Z' else 'NKrd'
    # Initial samples cover the paused site. The other cells are milestones
    # still to come in this same invocation, never borrowed from a retry.
    prefix = after[0] + phase * 2
    if phase in 'Rr':
        return '.' + phase * 2 + '......' + after[-1] + '......'
    if phase in 'YN':
        return prefix + '....' + after[1:] + '......'
    earlier = 'ABC' if phase == 'P' else '...'
    later = 'SWI' + result + 'JO'
    skip = dict(P=0, C=0, S=1, W=2, I=3, M=3, Q=3, q=3, t=3, u=3, H=3, Z=4, T=4, G=4)[phase]
    return prefix + earlier + after + '.' * skip + later[skip:]


def test(boot, version="53"):
    root = Path(__file__).parent
    common = (root / 'vboard_int50.json').read_bytes()
    manifest = json.loads((root / ('vboard_int' + version + '.json')).read_bytes())
    assert digest(common) == manifest['common_manifest']
    pins = json.loads(common)
    pins['builds'][version] = manifest
    image, syms, _, _ = read_boot(boot, version, pins)
    snapshots = {}
    for index, (case, site, phase) in enumerate(SITES + EXTRA):
        if version in ('54', '55') and site == '_remote_spin_lock_rlock_id':
            phase = 't'
        observer = Observer(case, site, expected(case, phase))
        veto = case == 'veto'
        pc.exercise(image, syms, 'fixed', 3, 2, veto_probe=veto,
                    count_fixed=veto, reject_entry=veto, observer=observer,
                    saw_retry=case == 'unready')
        assert observer.saved is not None
        assert observer.snapshot[:16] == observer.saved[96:112]
        if index < len(SITES):
            snapshots.setdefault(observer.snapshot, []).append((case, site))
    assert len(SITES) == 12 and len(snapshots) == 7
    assert sorted(map(len, snapshots.values())) == [1, 1, 1, 1, 2, 3, 3]
    print('PASS 12 prior sites, 7 snapshot groups plus', len(EXTRA), 'controls')
    assert pc.exercise(image, syms, 'fixed', 3, 0, saw_retry=True) == 3
    for boundary in (False, True):
        sgi.check(image, syms, False, boundary=boundary)
    body = handoff.payload(boot)[1]
    for usp in (0x700fe000, 0x706ab000):
        for pending in (False, True):
            print('PASS init', handoff.trial(image, body, False, usp, pending, linked=syms))
    stopper.run_orders(image, syms, probe_type=FrameRace)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('boot', type=Path)
    parser.add_argument('--version', choices=('53', '54', '55'), default='53')
    args = parser.parse_args()
    if not __debug__:
        parser.error('assertions required')
    test(args.boot.read_bytes(), args.version)
