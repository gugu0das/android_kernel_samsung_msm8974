/* SPDX-License-Identifier: GPL-2.0 */
#ifndef _LINUX_MMC_E470S_SDIO_H
#define _LINUX_MMC_E470S_SDIO_H
#include <linux/errno.h>
#include <linux/types.h>

struct device_node;
struct sdhci_host;

struct e470s_wlan_power {
	struct device_node *host_node;
	/* 0/1 = set, negative = read back. Sleeping callback. */
	int (*bank)(struct e470s_wlan_power *, int);
};

#ifdef CONFIG_E470S_SDIO_CD
int e470s_wlan_register(struct e470s_wlan_power *power);
void e470s_wlan_unregister(struct e470s_wlan_power *power);
void e470s_sdio_register(struct sdhci_host *host);
void e470s_sdio_unregister(struct sdhci_host *host);
#else
static inline int e470s_wlan_register(struct e470s_wlan_power *power)
{
	return -ENODEV;
}
static inline void e470s_wlan_unregister(struct e470s_wlan_power *power) {}
static inline void e470s_sdio_register(struct sdhci_host *host) {}
static inline void e470s_sdio_unregister(struct sdhci_host *host) {}
#endif
#endif
