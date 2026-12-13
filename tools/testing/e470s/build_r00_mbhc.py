#!/usr/bin/env python3
"""Compile MBHC test objects with BOOT10 flags. Link only for ARM replay."""
import argparse
import os
from pathlib import Path
import shlex
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[3]


def build_overlay(build, output, taiko=False, adsp=False):
    prefix = os.getenv('CROSS_COMPILE', 'arm-eabi-')

    def symbols(binary, *args):
        text = subprocess.check_output([prefix+'nm', *args, str(binary)], text=True)
        return [line.split() for line in text.splitlines() if line.strip()]

    absolute = {s: a for a, t, s in symbols(build/'vmlinux') if t.isupper()}
    with tempfile.TemporaryDirectory() as tmp:
        objs, unresolved, defined = [], set(), set()
        sources = ['sound/soc/msm/msm8974.c', 'sound/soc/codecs/wcd9xxx-mbhc.c']
        if taiko:
            sources.extend(('sound/soc/codecs/wcd9320.c',
                            'sound/soc/codecs/wcd9xxx-resmgr.c',
                            'drivers/mfd/wcd9xxx-slimslave.c'))
        if adsp:
            sources.append('drivers/soc/qcom/subsystem_notif.c')
        for name in sources:
            rel = Path(name)
            target = Path(tmp)/(rel.stem+'.o')
            # Use only flags from the original build. Do not rerun the
            # wrapper, emit dependency files or overwrite any BOOT10 object.
            record = build/rel.parent/('.'+rel.stem+'.o.cmd')
            line = record.read_text().splitlines()[0].split(':= ', 1)[1]
            flags = shlex.split(line)
            assert flags[0].endswith('/scripts/gcc-wrapper.py')
            assert flags[1].endswith('arm-eabi-gcc') and flags[-3] == '-o'
            assert flags[-1].endswith('/'+name)
            flags = [s for s in flags[2:-3] if not s.startswith('-Wp,-MD,')]
            subprocess.run([prefix+'gcc', *flags, '-o', str(target), str(ROOT/rel)],
                           check=True, cwd=build)
            objs.append(str(target))
            unresolved.update(line[-1] for line in symbols(target, '-u'))
            defined.update(line[-1] for line in symbols(target, '-g', '--defined-only'))
        unresolved.difference_update(defined)
        bindings = [f'--defsym={s}=0x{absolute[s]}' for s in sorted(unresolved)]
        subprocess.run([prefix+'ld', '-Ttext=0xc1800000', '-Tdata=0xc1900000',
                        '-e', 'wcd9xxx_mbhc_set_keycode', '-o', str(output.resolve()),
                        *objs, *bindings], check=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('build', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('--taiko', action='store_true',
                        help='include the codec, resource manager and SLIMbus channel code')
    parser.add_argument('--adsp', action='store_true',
                        help='also include the Qualcomm subsystem notifier')
    args = parser.parse_args()
    build_overlay(args.build.resolve(), args.output, args.taiko or args.adsp, args.adsp)
