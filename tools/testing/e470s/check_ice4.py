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
    board = (ROOT / 'drivers/mmc/host/e470s-sdio.c').read_text()
    board = board[board.index('static DEFINE_MUTEX'):board.index('static struct notifier_block e470s_sleep')]
    decl = (ROOT / 'include/linux/mmc/e470s-sdio.h').read_text()
    decl = decl[decl.index('struct e470s_wlan_power {'):decl.index('#ifdef CONFIG_')]
    sdhci = (ROOT / 'drivers/mmc/host/sdhci.c').read_text()
    def host_fn(name):
        match = re.search(r'^static int ' + name + r'\([^;]*?\)\n\{.*?^\}', sdhci, re.M | re.S)
        assert match, name
        return match[0]
    # Check the wiring into the probe, hardware request and sleep entry points.
    # These assertions supplement the functions executed below on each architecture.
    msm = (ROOT / 'drivers/mmc/host/sdhci-msm.c').read_text()
    probe = msm.split('static int sdhci_msm_probe(')[1].split('static int sdhci_msm_remove(')[0]
    chain = ['host->virtual_cd =', 'init_completion(&msm_host->pwr_irq_completion)',
             'devm_request_threaded_irq(', 'ret = sdhci_add_host(host);',
             'goto remove_host;', 'device_enable_async_suspend(', 'e470s_sdio_register(host);']
    assert [probe.index(step) for step in chain] == sorted(probe.index(step) for step in chain)
    assert 'ret = msm_host->pwr_irq;' in probe and 'goto free_pwr_irq;' in probe
    assert 'MMC_CAP2_NO_PRESCAN_POWERUP' in probe
    remove = msm.split('static int sdhci_msm_remove(')[1].split('#ifdef CONFIG_PM')[0]
    chain = ['e470s_sdio_unregister(host);','sdhci_remove_host(host, dead);',
             'devm_free_irq(', 'sdhci_pltfm_free(pdev);']
    assert [remove.index(step) for step in chain] == sorted(remove.index(step) for step in chain)
    assert 'ret = mmc_add_host(mmc);\n\tif (!ret)\n\t\treturn 0;' in sdhci
    assert '(sdhci_slot_cd(host) < 0)' in sdhci
    assert 'present = sdhci_slot_cd(host);' in sdhci
    request = sdhci.split('static void sdhci_request(struct mmc_host *mmc, struct mmc_request *mrq)\n{')[1]
    early = request[request.index('if (host->virtual_cd'):request.index('sdhci_runtime_pm_get(host);')]
    assert 'mrq->cmd->error = -ENOMEDIUM;' in early and 'mmc_request_done(mmc, mrq);' in early
    core = (ROOT / 'drivers/mmc/core/core.c').read_text()
    start = core[core.index('void mmc_start_host('):core.index('void mmc_stop_host(')]
    mmc_class = (ROOT / 'drivers/mmc/core/host.c').read_text()
    add = mmc_class[mmc_class.index('int mmc_add_host('):mmc_class.index('EXPORT_SYMBOL(mmc_add_host)')]
    stubs, cases = TEST.with_name('sdio_slot_test.c').read_text().split('/* board and host driver code */')
    before += pm + decl + stubs + board + host_fn('sdhci_slot_cd') + '\n' + host_fn('sdhci_do_get_cd') + '\n' + start + add
    after = cases + after

    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        body = before + driver.replace('#include "e470s-ice4-24m.inc"', data) + after
        path = tmp / 'ice4.c'
        path.write_text('#include <assert.h>\n#include <stdbool.h>\n#include <stddef.h>\n#include <errno.h>\n#include <string.h>\n' + body)
        subprocess.run(['cc', '-std=gnu99', '-Wall', '-Werror', '-pthread', str(path), '-o', str(tmp/'test')], check=True)
        subprocess.run([str(tmp/'test')], check=True)
        print('PASS original 32216-byte stream, QUP preparation, CDONE, pinmux, settle, supplier registration, clock and SMBus failures')
        print('PASS MMC initial scan gate, two power-up attempts, uncertain off, and concurrent supplier unbind during settle')
        if args.arm:
            # Run the same driver functions with a short stream, keeping the real 200 trailing clocks.
            from arm_display_test import run
            body = before + driver.replace('#include "e470s-ice4-24m.inc"', '0xa5, 0x30') + after
            run(tmp, '#define ICE4_ARM_TEST\n' + body, instruction_limit=8000000)
            print('PASS ARMv7 ICE4 probe/remove, SDHCI get_cd, probe order, failure and retry, power-off and sleep cycles')
        print('PASS all 256 initial ICE4 bank bytes, BT_EN/BT_WAKE changes during sleep, failed settle and retry')
        subprocess.run(['cc', '-std=gnu99', '-Wall', '-Werror', '-pthread', '-DCONFIG_E470S_BCMDHD',
                        str(path), '-o', str(tmp/'dhd')], check=True)
        subprocess.run([str(tmp/'dhd')], check=True)
        print('PASS module-owned SDCC2, late supplier, settle/unbind race, failed reads and suspend')
        if args.arm:
            run(tmp, '#define CONFIG_E470S_BCMDHD 1\n#define ICE4_ARM_TEST\n' + body,
                instruction_limit=8000000)
            print('PASS ARMv7 DHD slot power/detect separation, 256 bank patterns, rollback and suspend')


if __name__ == '__main__':
    main()
