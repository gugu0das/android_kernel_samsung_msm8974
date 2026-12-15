"""VM-only MagMa check. A pinned VExpress guest, never a phone kernel."""
import gzip
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time

from check_driver_image import dt_nodes


def digest(data):
    return hashlib.sha256(data).hexdigest()


def machine(plan):
    return ['qemu-system-arm', '-machine', plan['machine'], '-cpu', 'cortex-a15',
            '-m', '%dM' % plan['ram_mib'], '-smp', str(plan['cores']),
            '-accel', 'tcg,thread=multi', '-nodefaults', '-display', 'none',
            '-nic', 'none', '-audio', 'none', '-no-reboot', '-sandbox',
            'on,obsolete=deny,elevateprivileges=deny,spawn=deny,resourcecontrol=deny']


def check_machine(plan):
    # Inspect the virtual hardware before providing any disks or kernel.
    raw = subprocess.check_output(machine(plan) + ['-S', '-monitor', 'stdio'],
                                  input='info qtree\nquit\n', text=True, timeout=15)
    group, = re.findall(r'^  dev: arm_gic,.*?\n((?:    [^\n]*\n)+)', raw, re.M)
    for field, key in [('num-cpu', 'cores'), ('revision', 'gic_revision'), ('num-irq', 'gic_irqs')]:
        assert re.search(r'^    %s = %d ' % (field, plan[key]), group, re.M), field
    print('VM verified Cortex-A15 x4, QEMU GICv2 (96 IRQs)')


def run_guest(root, plan, cpio, sd, out):
    """No network, physical devices, host shares, persistent disks or console input."""
    fd = os.memfd_create('vexpress-initramfs')
    try:
        assert os.write(fd, cpio) == len(cpio)
        os.lseek(fd, 0, 0)
        cmd = machine(plan) + [
            '-monitor', 'none', '-serial', 'stdio', '-kernel', str(root/'observer/zImage'),
            '-dtb', str(root/'guest/vexpress-v2p-ca15-quad.dtb'),
            '-initrd', '/proc/self/fd/%d' % fd,
            '-append', 'console=ttyAMA0,115200 earlyprintk loglevel=8 ignore_loglevel '
            'printk.time=1 rdinit=/init androidboot.hardware=qcom androidboot.bootdevice=msm_sdcc.1',
            '-drive', 'file=/proc/self/fd/%d,format=raw,if=sd,index=0' % sd,
        ]
        start = time.monotonic()
        with out.open('xb') as log, subprocess.Popen(
                cmd, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                pass_fds=(sd, fd)) as proc:
            try:
                while time.monotonic() - start < 110:
                    time.sleep(.5)
                    data = out.read_bytes()
                    if proc.poll() is not None or b'Kernel panic' in data:
                        raise RuntimeError('VM exited early, inspect ' + str(out))
                    if (b'app=surfaceflinger cmd=version rc=0' in data and
                            b'app=servicemanager cmd=manager rc=0' in data and
                            b'VM44 mount pid=1 ' in data and b'dst=/efs type=ext4' in data):
                        time.sleep(2)
                        break
            finally:
                if proc.poll() is None:
                    proc.terminate()
                    try:
                        proc.wait(timeout=6)
                    except subprocess.TimeoutExpired:
                        proc.kill()
            assert proc.returncode == 0, proc.returncode
    finally:
        os.close(fd)
    return out.read_bytes().replace(b'\0', b'').decode(errors='replace')


def check_binder(verify, log):
    # Check real version/manager responses per PID, then reject altered copies.
    ok = verify.services(log)
    assert all(ok.values()), ok
    for app, cmd in [('servicemanager', 'manager'), ('surfaceflinger', 'version')]:
        label = 'app=%s cmd=%s rc=0' % (app, cmd)
        assert label in log and not verify.services(log.replace(label, label[:-1] + '-5'))[app]
    return sorted(ok)


def run(root, rom, rd, manifest, out):
    plan = manifest['vm']
    for path, pin in plan['assets'].items():
        assert digest((root/path).read_bytes()) == pin, path
    assert digest(rd) == manifest['ramdisk']
    assert subprocess.check_output(['qemu-system-arm', '--version'],
                                   text=True).splitlines()[0] == plan['qemu']
    check_machine(plan)
    assert (root/'guest/base-commit.txt').read_text().strip() == plan['source']
    assert b'CONFIG_ARM_GIC=y' in (root/'guest/config').read_bytes()
    tree = dt_nodes((root/'guest/vexpress-v2p-ca15-quad.dtb').read_bytes())
    assert b'arm,cortex-a15-gic' in tree['/interrupt-controller@2c001000']['compatible']
    # The private INT44 lab contains the original disk builder and trace parser.
    sys.path.insert(0, str(root))
    import alias
    import disk
    import romfs
    import verify
    assert list(romfs.LAYERS) == plan['layers']
    assert rom.is_file() and romfs.PIN == plan['system']['rom']
    os.environ['PCE_ZIP'] = str(rom.resolve())
    out.mkdir(parents=True, exist_ok=False, mode=0o700)
    start = time.monotonic()
    print('VM preparing sealed SD with MagMa system + E470 overlay', flush=True)
    runs = []
    with disk.template(5) as master:
        for omit in ['none', 'efs']:
            # The pinned parser uses presence of control for the two mount_all
            # markers. INT50 already contains the early-init fix. Do not edit it.
            info = dict(disk='five', omit=omit, observer=True, control='INT50')
            cpio = alias.alias(rd, info)
            assert digest(gzip.decompress(cpio)) == plan['cpio'][omit]
            assert all(manifest['rd_files'][k] == v for k, v in info['unchanged'].items())
            print('VM omit', omit, 'start', round(time.monotonic()-start, 1), flush=True)
            with disk.card('five', info, master) as sd:
                system = info['partitions'][0]
                assert all(system[k] == v for k, v in plan['system'].items())
                assert system['selection']['overlay_files'] == 110
                log = run_guest(root, plan, cpio, sd, out/(omit+'.serial'))
            assert 'Brought up 4 CPUs' in log
            codes = verify.volumes(log, info)
            verify.checks(log, info)
            services = check_binder(verify, log)
            result = dict(omit=omit, mount_rc=codes, binder=services,
                          card=info['card_sha256'], system=system['files_digest'],
                          seconds_from_start=round(time.monotonic()-start, 2))
            runs.append(result)
            print('VM observed', result, flush=True)
    assert runs[0]['card'] == runs[1]['card']
    assert runs[0]['mount_rc'] == [0]*5 and runs[1]['mount_rc'] == [0]*4 + [-2]
    (out/'results.json').write_text(json.dumps(runs, indent=2) + '\n')
    print('PASS VM 2 boots, 10 mount results, 20 mountinfo views, 4 Binder replay controls')
