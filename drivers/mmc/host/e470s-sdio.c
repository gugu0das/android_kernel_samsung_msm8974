/* SPDX-License-Identifier: GPL-2.0 */
/* Single soldered BCM4335 on JACTIVE SDCC2. Only probe, remove and system
 * sleep notifications touch the FPGA. MMC request/IRQ paths sample virtual_cd. */
#include <linux/delay.h>
#include <linux/init.h>
#include <linux/mmc/core.h>
#include <linux/mmc/sdhci.h>
#include <linux/mmc/e470s-sdio.h>
#include <linux/mutex.h>
#include <linux/of.h>
#include <linux/suspend.h>

static DEFINE_MUTEX(slot_lock);
static struct e470s_wlan_power *supplier;
static struct sdhci_host *slot;
static bool pm_ready;
static bool sleeping;
static bool need_off;

/* All endpoint pointers are protected by slot_lock. No work item caches them. */
static int wlan_off(void)
{
	int ret;

	if (!supplier || !need_off)
		return 0;
	ret = supplier->bank(supplier, 0);
	if (ret)
		pr_warn("e470s-sdio: WLAN_EN low unconfirmed (%d)\n", ret);
	else
		need_off = false;
	return ret;
}

static void withdraw_card(void)
{
	if (slot && atomic_read(slot->virtual_cd)) {
		/* Drain an existing command before closing the request gate. The
		 * rescan may then detach SDIO functions while the rail is live. */
		mmc_claim_host(slot->mmc);
		atomic_set(slot->virtual_cd, 0);
		mmc_release_host(slot->mmc);
		mmc_detect_change(slot->mmc, 0);
		flush_delayed_work(&slot->mmc->detect);
	}
	wlan_off();
}

static void offer_card(void)
{
	int attempt, ret = 0;

	if (!pm_ready || !slot || !supplier || sleeping || atomic_read(slot->virtual_cd) ||
	    mmc_dev(slot->mmc)->of_node != supplier->host_node)
		return;

	for (attempt = 0; attempt < 2; attempt++) {
		if (wlan_off())
			return;
		need_off = true; /* Even a failed I2C write may have landed. */
		ret = supplier->bank(supplier, 1);
		if (!ret) {
			/* Samsung BCM4335 DEFAULT_WIFI_TURNON_DELAY. */
			msleep(200);
			ret = supplier->bank(supplier, -1);
			if (ret == 1) {
				atomic_set(slot->virtual_cd, 1);
				mmc_detect_change(slot->mmc, 0);
				dev_info(mmc_dev(slot->mmc), "WLAN_EN confirmed, SDIO rescan requested\n");
				return;
			}
			if (!ret)
				ret = -EIO;
		}
		/* Allow a real power-off interval before a second cold start. */
		if (wlan_off())
			return;
		if (!attempt)
			msleep(100);
	}
	pr_warn("e470s-sdio: keeping card absent after WLAN_EN error %d\n", ret);
}

int e470s_wlan_register(struct e470s_wlan_power *power)
{
	int ret;

	mutex_lock(&slot_lock);
	if (supplier) {
		ret = -EBUSY;
		goto out;
	}
	supplier = power;
	/* A warm reset may leave the FPGA output high. */
	need_off = true;
	ret = wlan_off();
	if (ret)
		supplier = NULL;
	else
		offer_card();
out:
	mutex_unlock(&slot_lock);
	return ret;
}

void e470s_wlan_unregister(struct e470s_wlan_power *power)
{
	mutex_lock(&slot_lock);
	if (supplier == power) {
		withdraw_card();
		supplier = NULL;
	}
	mutex_unlock(&slot_lock);
}

void e470s_sdio_register(struct sdhci_host *host)
{
	mutex_lock(&slot_lock);
	if (!WARN_ON(slot && slot != host)) {
		slot = host;
		offer_card();
	}
	mutex_unlock(&slot_lock);
}

void e470s_sdio_unregister(struct sdhci_host *host)
{
	mutex_lock(&slot_lock);
	if (slot == host) {
		withdraw_card();
		slot = NULL;
	}
	mutex_unlock(&slot_lock);
}

static int e470s_sdio_pm(struct notifier_block *nb, unsigned long event, void *arg)
{
	mutex_lock(&slot_lock);
	switch (event) {
	case PM_SUSPEND_PREPARE:
	case PM_HIBERNATION_PREPARE:
	case PM_RESTORE_PREPARE:
		sleeping = true;
		withdraw_card();
		break;
	case PM_POST_SUSPEND:
	case PM_POST_HIBERNATION:
	case PM_POST_RESTORE:
		sleeping = false;
		offer_card();
		break;
	}
	mutex_unlock(&slot_lock);
	return NOTIFY_OK;
}

/* PRE must drain the removal scan before MMC disables scans and I2C sleeps.
 * On POST the MMC notifier also queues a scan after clearing rescan_disable. */
static struct notifier_block e470s_sleep = {
	.notifier_call = e470s_sdio_pm,
	.priority = 1,
};

static int __init e470s_sdio_init(void)
{
	int ret;

	if (!of_machine_is_compatible("samsung,jactivelteskt"))
		return 0;
	ret = register_pm_notifier(&e470s_sleep);
	if (ret)
		return ret;
	mutex_lock(&slot_lock);
	pm_ready = true;
	offer_card();
	mutex_unlock(&slot_lock);
	return 0;
}
subsys_initcall(e470s_sdio_init);
