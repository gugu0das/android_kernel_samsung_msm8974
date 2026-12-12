#!/usr/bin/env python3
"""Compile the production ICE4 probe, sequencing and regulator callbacks on a mocked bus."""
import argparse
import hashlib
import re
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
DRIVER = ROOT / 'drivers/i2c/busses/i2c-e470s-ice4.c'
BITSTREAM = DRIVER.with_name('e470s-ice4-24m.inc')
TEST = Path(__file__).with_name('ice4_test.c')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--arm', action='store_true')
    args = parser.parse_args()
    data = BITSTREAM.read_text()
    stream = bytes(int(n, 16) for n in re.findall(r'\b0x([a-f0-9]{2})\b', data))
    assert len(stream) == 32216
    assert hashlib.sha256(stream).hexdigest() == '00c6bf9bcec581196b236cf92b4cc72e177eb45aa9182b4478fd5e29a2931a32'
    driver = DRIVER.read_text().split('static const u8 ice4_24m[]', 1)[1]
    driver = 'static const u8 ice4_24m[]' + driver.split('static const struct of_device_id')[0]
    qup = (DRIVER.parent / 'i2c-qup.c').read_text()
    def qup_fn(name):
        match = re.search(r'^static (?:int|void) ' + name + r'\(struct qup_i2c_dev \*dev\)\n\{.*?^\}', qup, re.M | re.S)
        assert match, name
        return match[0]
    pm = '\n'.join(qup_fn(name) for name in ('i2c_qup_gpio_request', 'i2c_qup_gpio_free',
                                             'i2c_qup_suspend', 'i2c_qup_resume'))
    before, after = TEST.read_text().split('/* driver under test */')
    before += pm

    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        body = before + driver.replace('#include "e470s-ice4-24m.inc"', data) + after
        path = tmp / 'ice4.c'
        path.write_text('#include <assert.h>\n#include <stdbool.h>\n#include <stddef.h>\n#include <errno.h>\n#include <string.h>\n' + body)
        subprocess.run(['cc', '-std=gnu99', '-Wall', '-Werror', str(path), '-o', str(tmp/'test')], check=True)
        subprocess.run([str(tmp/'test')], check=True)
        print('PASS original 32216-byte stream, QUP preparation, CDONE, pinmux, settle, supplier registration, clock and SMBus failures')
        if args.arm:
            # Run the same driver functions with a short stream, keeping the real 200 trailing clocks.
            from arm_display_test import run
            body = before + driver.replace('#include "e470s-ice4-24m.inc"', '0xa5, 0x30') + after
            run(tmp, '#define ICE4_ARM_TEST\n' + body)
            print('PASS ARMv7 production program and regulator enable/disable paths')


if __name__ == '__main__':
    main()
