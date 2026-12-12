/* Bus adapters for the production ICE4 + SDCC2 enumeration sequence. */
#define container_of(ptr, type, member) ((type *)((char *)(ptr) - offsetof(type, member)))
#ifdef ICE4_ARM_TEST
#define DEFINE_MUTEX(name) int name
#else
#include <pthread.h>
#define DEFINE_MUTEX(name) pthread_mutex_t name = PTHREAD_MUTEX_INITIALIZER
static pthread_mutex_t test_lock = PTHREAD_MUTEX_INITIALIZER;
static pthread_cond_t step = PTHREAD_COND_INITIALIZER;
static int hold_settle, at_settle, waiting_remove;
#endif
#define mmc_dev(m) ((m)->parent)
static int test_warn(int condition) { return condition; }
#define WARN_ON(x) test_warn(!!(x))
#define pr_warn(...) ((void)0)
#define SDHCI_DEVICE_DEAD 1
#define MMC_CAP_NONREMOVABLE 2
#define SDHCI_QUIRK_BROKEN_CARD_DETECTION 4
#define SDHCI_PRESENT_STATE 0
#define SDHCI_CARD_PRESENT 1
#define IS_ERR_VALUE(n) ((unsigned long)(n) >= (unsigned long)-4095)
#define PM_SUSPEND_PREPARE 1
#define PM_HIBERNATION_PREPARE 2
#define PM_RESTORE_PREPARE 3
#define PM_POST_SUSPEND 4
#define PM_POST_HIBERNATION 5
#define PM_POST_RESTORE 6
#define NOTIFY_OK 1
struct notifier_block { int (*notifier_call)(struct notifier_block *, unsigned long, void *); int priority; };
typedef int atomic_t;
struct mmc_host {
	struct device *parent;
	struct { int kobj; } class_dev;
	struct { int enable_sdio_irq; } *ops;
	struct { int up_threshold, down_threshold, polling_delay_ms, scale_down_in_low_wr_load; } clk_scaling;
	int caps, detect, caps2, f_min, f_init, rescan_disable, pm_flags, pm_notify, led;
};
struct sdhci_host { struct mmc_host *mmc; atomic_t *virtual_cd; int flags, quirks; };
static struct device slot_dev = { &sdcc2 };
static struct mmc_host mmc = { &slot_dev };
static atomic_t presence;
static struct sdhci_host controller = { &mmc, &presence, 0, SDHCI_QUIRK_BROKEN_CARD_DETECTION };
static int claimed, inserted, removed, drains, shakes, gpio_cd = -1, native_cd, settled;
static int bound_host;
static bool bt_enable_during_settle;
#ifdef ICE4_ARM_TEST
static void mutex_lock(int *lock) { assert(!*lock); *lock = 1; }
static void mutex_unlock(int *lock) { assert(*lock); *lock = 0; }
#else
static void mutex_lock(pthread_mutex_t *lock)
{
	int ret = pthread_mutex_trylock(lock);
	if (!ret)
		return;
	assert(ret == EBUSY);
	pthread_mutex_lock(&test_lock);
	++waiting_remove;
	pthread_cond_broadcast(&step);
	pthread_mutex_unlock(&test_lock);
	assert(!pthread_mutex_lock(lock));
}
static void mutex_unlock(pthread_mutex_t *lock) { assert(!pthread_mutex_unlock(lock)); }
#endif
static int atomic_read(const atomic_t *n) { return *n; }
static void atomic_set(atomic_t *n, int v) { *n = v; }
static int mmc_gpio_get_cd(struct mmc_host *m) { return gpio_cd; }
static int sdhci_readl(struct sdhci_host *h, int offset) { return native_cd; }
static void msleep(int delay)
{
	assert(delay == 100 || delay == 200);
	if (delay == 200) {
		assert(bound_host && dummy_owned && !presence);
#ifndef ICE4_ARM_TEST
		pthread_mutex_lock(&test_lock);
		if (hold_settle) {
			at_settle = 1;
			pthread_cond_broadcast(&step);
			while (hold_settle)
				pthread_cond_wait(&step, &test_lock);
		}
		pthread_mutex_unlock(&test_lock);
#endif
		if (bt_enable_during_settle) {
			bank |= 0x10;
			bt_enable_during_settle = false;
		}
		++settled;
		if (shakes) {
			--shakes;
			bank &= ~8;
		}
	}
}
static void mmc_claim_host(struct mmc_host *m) { assert(m == &mmc && !claimed); claimed = 1; }
static void mmc_release_host(struct mmc_host *m) { assert(claimed); claimed = 0; }
#define MMC_CAP2_NO_PRESCAN_POWERUP 8
#define max(a,b) ((a) > (b) ? (a) : (b))
static const int freqs[] = { 400000 };
static int starting, powerups, poweroffs;
static void mmc_power_up(struct mmc_host *m) { ++powerups; }
static void mmc_power_off(struct mmc_host *m) { ++poweroffs; }
static void mmc_detect_change(struct mmc_host *m, int delay)
{
	assert(m == &mmc && !delay && !claimed);
	if (starting) {
		assert(!presence);
		return;
	}
	assert(bound_host);
	if (presence) {
		assert(bank & 8);
		assert(settled && dummy_owned && hw_done);
		++inserted;
	} else {
		++removed;
	}
}
static void flush_delayed_work(int *work)
{
	assert(work == &mmc.detect && !presence && !claimed);
	++drains;
}

/* MMC class-device registration and notifier boundaries. */
#define MMC_CAP_SDIO_IRQ 16
#define MMC_PM_IGNORE_PM_NOTIFY 1
#define pr_err(...) ((void)0)
#define pm_runtime_set_active(dev) 0
#define mmc_use_core_runtime_pm(h) 1
#define pm_runtime_enabled(dev) runtime_on
#define pm_runtime_enable(dev) (++runtime_on)
#define pm_runtime_disable(dev) (--runtime_on)
#define device_add(dev) class_result
#define device_enable_async_suspend(dev) ((void)0)
#define led_trigger_register_simple(name, led) ((void)0)
#define mmc_host_clk_sysfs_init(h) ((void)0)
#define sysfs_create_group(k, g) 0
#define register_pm_notifier(n) (++notifiers)
static int runtime_on, class_result, notifiers;

/* board and host driver code */

#ifndef ICE4_ARM_TEST
static void *attach_slot(void *arg)
{
	e470s_sdio_register(&controller);
#ifdef CONFIG_E470S_BCMDHD
	assert(!dhd_slot_power(1));
#endif
	return NULL;
}
static void *detach_supplier(void *arg)
{
	assert(!ice4_remove(&client));
	return NULL;
}

/* Pause a real production power-up in its settle interval, start I2C unbind
 * on another thread and prove teardown waits for the in-flight callback. */
static void check_unbind_race(void)
{
	pthread_t attach, detach;
	int before = inserted;
	assert(!ice4_probe(&client, NULL));
	bound_host = 1;
	hold_settle = 1;
	assert(!pthread_create(&attach, NULL, attach_slot, NULL));
	pthread_mutex_lock(&test_lock);
	while (!at_settle)
		pthread_cond_wait(&step, &test_lock);
	assert(!pthread_create(&detach, NULL, detach_supplier, NULL));
	while (!waiting_remove)
		pthread_cond_wait(&step, &test_lock);
	hold_settle = 0;
	pthread_cond_broadcast(&step);
	pthread_mutex_unlock(&test_lock);
	assert(!pthread_join(attach, NULL) && !pthread_join(detach, NULL));
	assert(!presence && !dummy_owned && !refs && !(bank & 8));
#ifdef CONFIG_E470S_BCMDHD
	assert(dhd_slot_detect(1) == -EPROBE_DEFER);
#else
	++before;
#endif
	assert(inserted == before && removed == drains);
	e470s_sdio_pm(NULL, PM_POST_SUSPEND, NULL);
	assert(inserted == before);
	e470s_sdio_unregister(&controller);
	bound_host = 0;
}
#endif

/* Sweep the real callbacks with every possible initial output-bank byte.
 * A prior warm boot may leave WLAN high, and BT_EN/BT_WAKE are independent. */
static void check_shared_bank(void)
{
	for (int initial = 0; initial < 256; ++initial) {
		int peer_bits = initial & ~8;
		int before = inserted;

		bank = initial;
		assert(!ice4_probe(&client, NULL));
		assert(!presence && bank == peer_bits);
		bound_host = 1;
		e470s_sdio_register(&controller);
		assert(presence && inserted == before + 1 && bank == (peer_bits | 8));
		e470s_sdio_pm(NULL, PM_SUSPEND_PREPARE, NULL);
		assert(!presence && bank == peer_bits);
		/* Model a change in BT_EN/BT_WAKE while the host is asleep.
		 * Resume must preserve the new state, even across a retry. */
		peer_bits ^= 0x30;
		bank = peer_bits;
		shakes = 1;
		e470s_sdio_pm(NULL, PM_POST_SUSPEND, NULL);
		assert(presence && inserted == before + 2 && bank == (peer_bits | 8));
		e470s_sdio_unregister(&controller);
		bound_host = 0;
		assert(!presence && bank == peer_bits);
		assert(!ice4_remove(&client) && !dummy_owned && !refs);
	}
}

static void check_slot(void)
{
	struct sdhci_host physical = { &mmc, NULL, 0, 0 };
	struct e470s_wlan_power duplicate = { };
	int initial_inserts, initial_drains, previous;
	/* Original GPIO, broken-slot, native, dead and nonremovable paths. */
	assert(!sdhci_do_get_cd(&physical));
	native_cd = 1;
	assert(sdhci_do_get_cd(&physical));
	gpio_cd = 0;
	assert(!sdhci_do_get_cd(&physical));
	physical.quirks = SDHCI_QUIRK_BROKEN_CARD_DETECTION;
	assert(!sdhci_do_get_cd(&physical));
	gpio_cd = -1;
	assert(sdhci_do_get_cd(&physical));
	mmc.caps = MMC_CAP_NONREMOVABLE;
	assert(sdhci_do_get_cd(&physical));
	physical.flags = SDHCI_DEVICE_DEAD;
	assert(!sdhci_do_get_cd(&physical));
	mmc.caps = 0;

	pm_ready = true;
	virtual_binding = true;
	bank = 0x3a;
	cd_low = 0;
	/* Early scan with broken CD must be absent even if native bit is high. */
	starting = 1;
	mmc.caps2 = MMC_CAP2_NO_PRESCAN_POWERUP;
	class_result = -EIO;
	assert(mmc_add_host(&mmc) == -EIO && !runtime_on && !notifiers);
	assert(!powerups && !poweroffs && !presence && !inserted);
	class_result = 0;
	assert(!mmc_add_host(&mmc) && runtime_on == 1 && notifiers == 1);
	assert(!mmc.rescan_disable && powerups == 0 && poweroffs == 1);
	starting = 0;
	assert(!sdhci_do_get_cd(&controller));
	e470s_sdio_register(&controller);
	bound_host = 1;
	assert(!presence && !inserted);
	bad_slot = true;
	assert(ice4_probe(&client, NULL) == -EINVAL && !dummy_owned && !refs);
	bad_slot = false;
#ifdef CONFIG_E470S_BCMDHD
	assert(dhd_slot_power(1) == -EPROBE_DEFER);
	assert(!ice4_probe(&client, NULL) && !presence && !(bank & 8));
	assert(dhd_slot_detect(1) == -EIO);
	slot_dev.of_node = &root;
	assert(dhd_slot_power(1) == -ENODEV);
	slot_dev.of_node = &sdcc2;
	shakes = 2;
	assert(dhd_slot_power(1) == -EIO && !presence && !(bank & 8));
	shakes = 1;
	assert(!dhd_slot_power(1) && !presence && (bank & 8));
	/* Sleep between power and detect cancels the unfinished request. */
	e470s_sdio_pm(NULL, PM_SUSPEND_PREPARE, NULL);
	assert(!(bank & 8) && dhd_slot_power(1) == -EBUSY);
	e470s_sdio_pm(NULL, PM_POST_SUSPEND, NULL);
	assert(!presence && dhd_slot_detect(1) == -EIO);
	assert(!dhd_slot_power(1));
	read_failures = 2;
	assert(dhd_slot_detect(1) == -EIO && !presence && !(bank & 8));
	assert(!dhd_slot_power(1) && !dhd_slot_detect(1));
	assert(!dhd_slot_detect(1) && inserted == 1 && sdhci_do_get_cd(&controller));
	/* MMC owns suspend while an SDIO function is attached. */
	e470s_sdio_pm(NULL, PM_SUSPEND_PREPARE, NULL);
	assert(presence && (bank & 8) && dhd_slot_detect(1) == -EBUSY);
	e470s_sdio_pm(NULL, PM_POST_SUSPEND, NULL);
	assert(presence && inserted == 1);
	write_land = 0;
	write_failures = 2;
	assert(dhd_slot_power(0) == -EIO && !presence && need_off);
	assert(!dhd_slot_detect(0) && !need_off && !(bank & 8));
	assert(removed == 1 && drains == 1);
	for (int j = 0; j < 256; ++j) {
		bank = j & ~8;
		assert(!dhd_slot_power(1) && !presence && bank == (j | 8));
		assert(!dhd_slot_detect(1) && presence);
		bank ^= 0x10;
		assert(!dhd_slot_power(0) && !dhd_slot_detect(0) && !presence);
		assert(bank == ((j & ~8) ^ 0x10));
	}
	assert(!dhd_slot_power(1) && !dhd_slot_detect(1));
	e470s_sdio_pm(NULL, PM_SUSPEND_PREPARE, NULL);
	assert(dhd_slot_power(0) == -EBUSY && deferred_off);
	e470s_sdio_pm(NULL, PM_POST_SUSPEND, NULL);
	assert(!presence && !(bank & 8) && !deferred_off);
	assert(!dhd_slot_power(1));
	e470s_sdio_unregister(&controller);
	assert(!presence && !(bank & 8) && dhd_slot_detect(1) == -EPROBE_DEFER);
	assert(!ice4_remove(&client));
#ifndef ICE4_ARM_TEST
	check_unbind_race();
#endif
	return;
#endif
	assert(!ice4_probe(&client, NULL) && presence && !registered);
	assert(sdhci_do_get_cd(&controller) && inserted == 1 && bank == 0x3a);
	assert(e470s_wlan_register(&duplicate) == -EBUSY && presence);
	e470s_wlan_unregister(&duplicate);
	e470s_sdio_register(&controller);
	assert(inserted == 1 && presence);
	for (int i = 0; i < 3; i++) {
		assert(e470s_sdio_pm(NULL, PM_SUSPEND_PREPARE+i, NULL) == NOTIFY_OK);
		assert(!presence && bank == 0x32 && removed == i+1 && drains == removed);
		e470s_sdio_pm(NULL, PM_SUSPEND_PREPARE+i, NULL);
		assert(removed == i+1);
		e470s_sdio_pm(NULL, PM_POST_SUSPEND+i, NULL);
		assert(presence && bank == 0x3a && inserted == i+2);
	}
	assert(!ice4_remove(&client) && !presence && bank == 0x32 && !dummy_owned && !refs);
	e470s_sdio_unregister(&controller);
	bound_host = 0;

	/* Supplier first, host arrives during sleep, no insert until POST. */
	e470s_sdio_pm(NULL, PM_SUSPEND_PREPARE, NULL);
	assert(!ice4_probe(&client, NULL) && !presence && bank == 0x32);
	initial_inserts = inserted;
	initial_drains = drains;
	bound_host = 1;
	e470s_sdio_register(&controller);
	assert(!presence && inserted == initial_inserts);
	/* Losing the output after settling causes a fresh cold attempt. */
	shakes = 1;
	previous = settled;
	e470s_sdio_pm(NULL, PM_POST_SUSPEND, NULL);
	assert(settled == previous+2 && presence && inserted == initial_inserts+1);
	e470s_sdio_unregister(&controller);
	bound_host = 0;
	assert(!presence && drains == initial_drains+1 && !(bank & 8));
	/* Unregistered host is never notified; mismatched DT cannot insert. */
	e470s_sdio_pm(NULL, PM_POST_SUSPEND, NULL);
	slot_dev.of_node = &root;
	bound_host = 1;
	e470s_sdio_register(&controller);
	assert(!presence && inserted == initial_inserts+1);
	e470s_sdio_unregister(&controller);
	slot_dev.of_node = &sdcc2;
	/* Two failed verifications leave no queued insertion or high output. */
	bank &= ~0x10;
	bt_enable_during_settle = true;
	shakes = 2;
	e470s_sdio_register(&controller);
	assert(!bt_enable_during_settle && (bank & 0x10));
	assert(!presence && !(bank & 8) && inserted == initial_inserts+1);
	/* Persistent failure driving low hides the card even if the pin stays high. */
	e470s_sdio_pm(NULL, PM_POST_SUSPEND, NULL);
	assert(presence);
	write_failures = 2;
	write_land = 0;
	e470s_sdio_pm(NULL, PM_SUSPEND_PREPARE, NULL);
	assert(!presence && (bank & 8) && need_off);
	write_failures = 2;
	e470s_sdio_pm(NULL, PM_POST_SUSPEND, NULL);
	assert(!presence && need_off);
	e470s_sdio_pm(NULL, PM_POST_SUSPEND, NULL);
	assert(presence);
	cd_low = 1;
	assert(!ice4_remove(&client) && !presence && !dummy_owned);
	cd_low = 0;
	/* A re-bound supplier must first clear an inherited high level. */
	corrupt_ack = 1;
	assert(ice4_probe(&client, NULL) == -EIO && !dummy_owned && !presence);
	corrupt_ack = 0;
	assert(!ice4_probe(&client, NULL) && presence && !registered);
	e470s_sdio_unregister(&controller);
	bound_host = 0;
	assert(!ice4_remove(&client) && !refs && drains == removed);
#ifndef ICE4_ARM_TEST
	check_unbind_race();
#endif
	check_shared_bank();
}
