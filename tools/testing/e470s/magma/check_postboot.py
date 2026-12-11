#!/usr/bin/env python3
"""Run the shipped init service against a small MagMa userspace fixture."""
import gzip
import os
import shlex
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from pack import NEW_SERVICE, OLD_SERVICE, WRAPPER, entries, split_boot


def archive(packed):
    return {name: (fields, body) for name, fields, body, _ in entries(gzip.decompress(packed))}


def compare_images(original, trial, control):
    images = [Path(p).read_bytes() for p in (original, trial, control)]
    headers = []
    for image in images:
        header = bytearray(image[:2048])
        for offset, length in ((8, 4), (16, 4), (576, 20)):
            header[offset:offset + length] = bytes(length)
        headers.append(header)
    assert headers[0] == headers[1] == headers[2]
    old, peak, normal = [split_boot(image) for image in images]
    assert old[0] == peak[0] != normal[0]
    assert old[2:] == peak[2:] == normal[2:] and peak[1] == normal[1]
    prior, after = archive(old[1]), archive(peak[1])
    hook = WRAPPER.name.encode()
    assert set(after) == set(prior) | {hook}
    for name, (old_fields, old_body) in prior.items():
        fields, body = after[name]
        if name == b"init.qcom.rc":
            assert body == old_body.replace(OLD_SERVICE, NEW_SERVICE)
            assert fields[:6] + fields[7:] == old_fields[:6] + old_fields[7:]
        else:
            assert (fields, body) == (old_fields, old_body)
    assert after[hook][1] == WRAPPER.read_bytes()
    for key in (1, 2, 3, 4):
        assert after[hook][0][key] == prior[b"init.qcom.sh"][0][key]
    print("PASS packed service, both kernels, unchanged DTs, init policy and ramdisk metadata")
    line = next(x for x in after[b"init.qcom.rc"][1].decode().splitlines()
                if x.startswith("service qcom-post-boot "))
    return shlex.split(line)[2:], after[hook][1].decode()


def run_case(service, hook, *, soc="126", previous=None, altered=False, fail=False,
             board="msm8974", available=True, offline=False, override=False):
    previous = previous or ["leegactive"] * 4
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        def write(path, text, executable=False):
            path = root / path.lstrip("/")
            path.parent.mkdir(exist_ok=True, parents=True)
            path.write_text(text)
            if executable:
                path.chmod(0o755)
            return path

        # Relocate only absolute system paths. Keep the release shell code and the
        # fixture's observed six-line vendor selector intact.
        ports = [(prefix, tmp + prefix) for prefix in ("/system/bin/", "/system/etc/", "/sys/")]
        remapped = hook
        for src, dest in ports:
            remapped = remapped.replace(src, dest)
        write(service[1], remapped)
        interpreter = root / service[0].lstrip("/")
        interpreter.parent.mkdir(parents=True, exist_ok=True)
        interpreter.symlink_to("/bin/sh")
        write("bin/getprop", '#!/bin/sh\n[ "$1" = ro.board.platform ] && echo "$board"\n', True)
        write("bin/log", '#!/bin/sh\necho "$*" >> "$fixture/messages"\n', True)
        write("/sys/devices/soc0/soc_id", soc)
        write("/sys/module/e470s_steps/parameters/profile", "2")
        cpu_root = "/sys/devices/system/cpu"
        nodes = []
        for c in range(4):
            nodes.append(write(f"{cpu_root}/cpu{c}/cpufreq/scaling_governor", previous[c]))
            write(f"{cpu_root}/cpu{c}/online", "1")
        write(f"{cpu_root}/cpu0/cpufreq/scaling_available_governors",
              "interactive performance" + (" leegactive" if available else ""))
        limiter = write("/sys/kernel/msm_limiter/scaling_governor",
                        " ".join(f"{i}:{g}" for i, g in enumerate(previous)))
        rom = '/system/etc/init.qcom.post_boot.sh'
        body = ['#!/bin/sh', 'echo "$0|$*" >> "$fixture/invocations"',
                'soc_id=$(cat "$fixture/sys/devices/soc0/soc_id")']
        body += ['#'] * (300 - len(body))
        if altered:
            body += ['# changed ROM layout'] * 7
        body += ['if [ "$soc_id" != "0" ]; then']
        body += [f'  echo "interactive" > "$fixture{cpu_root}/cpu{i}/cpufreq/scaling_governor"'
                 for i in range(4)]
        body += ['fi', 'cat "$fixture"/sys/devices/system/cpu/cpu*/cpufreq/scaling_governor > "$fixture/tuners"']
        if override:
            body += [f'echo performance > "$fixture{cpu_root}/cpu2/cpufreq/scaling_governor"']
        if offline:
            body += [f'rm "$fixture{cpu_root}/cpu3/cpufreq/scaling_governor"',
                     f'echo 0 > "$fixture{cpu_root}/cpu3/online"',
                     'echo "0:interactive 1:interactive 2:interactive 3:interactive" > "$fixture/sys/kernel/msm_limiter/scaling_governor"']
        body += ["exit 47" if fail else "exit 0"]
        script = write(rom, "\n".join(body) + "\n")
        env = dict(os.environ, fixture=tmp, board=board, PATH=tmp + "/bin:" + os.environ["PATH"])
        result = subprocess.run([interpreter, root / service[1].lstrip("/"), "one", "two"],
                                env=env, capture_output=True, text=True)
        assert result.returncode == (47 if fail else 0), result.stderr
        assert (root / "invocations").read_text().splitlines() == [str(script) + "|one two"]
        assert (root / "tuners").read_text().splitlines() == ["interactive"] * 4
        expected = (["interactive"] * 4 if fail or altered or not available or soc != "126" or
                    board != "msm8974" else previous.copy())
        if override:
            expected[2] = "performance"
        for c, node in enumerate(nodes):
            if c == 3 and offline:
                assert not node.exists() and limiter.read_text().strip() == "3:leegactive"
            else:
                assert node.read_text().strip() == expected[c], (c, expected, result.stderr)
        messages = (root / "messages").read_text()
        assert "readback=" not in messages
        if fail:
            assert "vendor exit=47" in messages
        elif altered or not available or soc != "126" or board != "msm8974":
            assert "did not match" in messages
        else:
            assert "vendor finished" in messages


if __name__ == "__main__":
    if len(sys.argv) != 4:
        sys.exit("usage: check_postboot.py original-D.img trial.img control.img")
    service, hook = compare_images(*sys.argv[1:])
    for settings in ({}, {"previous": ["interactive", "leegactive", "performance", "leegactive"]},
                     {"offline": True}, {"override": True}, {"soc": "184"}, {"board": "other"},
                     {"altered": True}, {"available": False}, {"fail": True}):
        run_case(service, hook, **settings)
    print("PASS 9 post-boot service cases, 4 policies, interactive tuners, saved offline policy, opt-outs and vendor exit status")
