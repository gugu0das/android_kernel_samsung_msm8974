/* SPDX-License-Identifier: GPL-2.0 */
/* Single soldered BCM4335 on JACTIVE SDCC2. Only process-context paths touch
 * the FPGA. MMC request/IRQ paths sample virtual_cd. */
#include <linux/delay.h>
#include <linux/init.h>
#include <linux/mmc/core.h>
#include <linux/mmc/sdhci.h>
#include <linux/mmc/e470s-sdio.h>
#include <linux/mutex.h>
#include <linux/of.h>
#include <linux/suspend.h>
#ifdef CONFIG_E470S_BCMDHD
#include <linux/module.h>
#include <linux/gpio.h>
#include <linux/of_gpio.h>
#include <linux/platform_device.h>
#include <linux/wlan_plat.h>
#endif

static DEFINE_MUTEX(slot_lock);
static struct e470s_wlan_power *supplier;
static struct sdhci_host *slot;
static bool pm_ready;
static bool sleeping;
static bool need_off;
#ifdef CONFIG_E470S_BCMDHD
static bool power_verified;
static bool deferred_off;
#endif

/* All endpoint pointers are protected by slot_lock. No work item caches them. */
static int wlan_off(void)
{
	int ret;

#ifdef CONFIG_E470S_BCMDHD
	power_verified = false;
#endif
	if (!need_off)
		return 0;
	if (!supplier)
		return -ENODEV;
	ret = supplier->bank(supplier, 0);
	if (ret)
		pr_warn("e470s-sdio: WLAN_EN low unconfirmed (%d)\n", ret);
	else
		need_off = false;
	return ret;
}

static int withdraw_card(void)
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
	return wlan_off();
}

static int slot_require_ready(void)
{
	if (sleeping)
		return -EBUSY;
	if (!pm_ready || !slot || !supplier)
		return -EPROBE_DEFER;
	if (mmc_dev(slot->mmc)->of_node != supplier->host_node)
		return -ENODEV;
	return 0;
}

static int power_up_slot(void)
{
	int attempt, ret, err;

	for (attempt = 0; attempt < 2; attempt++) {
		err = wlan_off();
		if (err)
			return err;
		need_off = true; /* Even a failed I2C write may have landed. */
		ret = supplier->bank(supplier, 1);
		if (!ret) {
			/* Samsung BCM4335 DEFAULT_WIFI_TURNON_DELAY. */
			msleep(200);
			ret = supplier->bank(supplier, -1);
			if (ret == 1)
				return 0;
			if (!ret)
				ret = -EIO;
		}
		/* Allow a real power-off interval before a second cold start. */
		err = wlan_off();
		if (err)
			return err;
		if (!attempt)
			msleep(100);
	}
	pr_warn("e470s-sdio: keeping card absent after WLAN_EN error %d\n", ret);
	return ret;
}

static void insert_card(void)
{
	atomic_set(slot->virtual_cd, 1);
	mmc_detect_change(slot->mmc, 0);
	dev_info(mmc_dev(slot->mmc), "WLAN_EN confirmed, SDIO rescan requested\n");
}

#ifdef CONFIG_E470S_BCMDHD
/* The DHD dummy SDIO driver must own its completion before the first
 * insertion. Probe, resume and rebind never offer a card on their own. */
static void offer_card(void) {}

static int dhd_slot_power(int on)
{
	int ret;

	mutex_lock(&slot_lock);
	if (!on) {
		if (sleeping) {
			deferred_off = true;
			ret = -EBUSY;
		} else {
			ret = withdraw_card();
		}
	} else {
		ret = slot_require_ready();
		if (!ret && !power_verified) {
			ret = power_up_slot();
			power_verified = !ret;
		}
	}
	mutex_unlock(&slot_lock);
	return ret;
}

static int dhd_slot_detect(int present)
{
	int ret;

	/* DHD issues OFF before REMOVE, including on chip-up timeout. */
	if (!present)
		return dhd_slot_power(0);

	mutex_lock(&slot_lock);
	ret = slot_require_ready();
	if (ret)
		goto out;
	if (!power_verified) {
		ret = -EIO;
		goto out;
	}
	/* Supplier loss or a failed write between the two callbacks must
	 * never turn into a successful insertion. */
	ret = supplier->bank(supplier, -1);
	if (ret != 1) {
		if (ret >= 0)
			ret = -EIO;
		withdraw_card();
		goto out;
	}
	if (!atomic_read(slot->virtual_cd))
		insert_card();
	ret = 0;
out:
	mutex_unlock(&slot_lock);
	return ret;
}
#else
static void offer_card(void)
{
	if (!slot_require_ready() && !atomic_read(slot->virtual_cd) && !power_up_slot())
		insert_card();
}
#endif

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
#ifdef CONFIG_E470S_BCMDHD
		/* Let function 2 request MMC_PM_KEEP_POWER. Never detach a live
		 * DHD bus in the system sleep notifier. */
		if (need_off && (!slot || !atomic_read(slot->virtual_cd)))
			wlan_off();
#else
		withdraw_card();
#endif
		sleeping = true;
		break;
	case PM_POST_SUSPEND:
	case PM_POST_HIBERNATION:
	case PM_POST_RESTORE:
		sleeping = false;
#ifdef CONFIG_E470S_BCMDHD
		if (deferred_off) {
			deferred_off = false;
			withdraw_card();
		}
#else
		offer_card();
#endif
		break;
	}
	mutex_unlock(&slot_lock);
	return NOTIFY_OK;
}

/* The enumeration-only build must drain removal before MMC stops scans.
 * With DHD, MMC controls sleep of the bound function instead. */
static struct notifier_block e470s_sleep = {
	.notifier_call = e470s_sdio_pm,
#ifdef CONFIG_E470S_BCMDHD
	/* Deferred module teardown must run after MMC re-enables scans. */
	.priority = -1,
#else
	.priority = 1,
#endif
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

#ifdef CONFIG_E470S_BCMDHD
/* The DT parent owns the wake input. No board callback drives the GPIO
 * numbered 4, the Bluetooth output, or a regulator directly. */
static const struct wifi_platform_data dhd_data = {
	.set_power = dhd_slot_power,
	.set_carddetect = dhd_slot_detect,
};

static int dhd_board_probe(struct platform_device *pdev)
{
	struct resource wake = {
		.name = "bcmdhd_wlan_irq",
		.flags = IORESOURCE_IRQ | IORESOURCE_IRQ_SHAREABLE |
			 IORESOURCE_IRQ_HIGHLEVEL,
	};
	struct device *dev = &pdev->dev;
	struct platform_device *child;
	struct device_node *host;
	int gpio, irq, ret;

	if (!of_machine_is_compatible("samsung,jactivelteskt"))
		return -ENODEV;
	host = of_parse_phandle(dev->of_node, "samsung,sdio-host", 0);
	if (!host)
		return -EINVAL;
	ret = of_device_is_available(host) && of_alias_get_id(host, "sdhc") == 2 &&
	      of_property_read_bool(host, "samsung,virtual-card-detect");
	of_node_put(host);
	if (!ret)
		return -EINVAL;

	gpio = of_get_named_gpio(dev->of_node, "host-wake-gpios", 0);
	if (gpio < 0)
		return gpio;
	ret = devm_gpio_request_one(dev, gpio, GPIOF_IN, "wlan-host-wake");
	if (ret)
		return ret;
	irq = gpio_to_irq(gpio);
	if (irq <= 0)
		return irq ? irq : -EINVAL;
	wake.start = wake.end = irq;
	child = platform_device_register_resndata(dev, "bcmdhd_wlan", -1,
						&wake, 1, &dhd_data, sizeof(dhd_data));
	if (IS_ERR(child))
		return PTR_ERR(child);
	platform_set_drvdata(pdev, child);
	return 0;
}

static int dhd_board_remove(struct platform_device *pdev)
{
	platform_device_unregister(platform_get_drvdata(pdev));
	return 0;
}

static const struct of_device_id dhd_board_ids[] = {
	{ .compatible = "samsung,e470s-bcm4335" },
	{ }
};

static struct platform_driver dhd_board = {
	.probe = dhd_board_probe,
	.remove = dhd_board_remove,
	.driver = {
		.name = "e470s-bcm4335",
		.owner = THIS_MODULE,
		.of_match_table = dhd_board_ids,
		.suppress_bind_attrs = true,
	},
};
module_platform_driver(dhd_board);
#endif
