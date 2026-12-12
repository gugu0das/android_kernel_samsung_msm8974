/* Bus adapters for the production ICE4 + SDCC2 enumeration sequence. */
#define container_of(ptr, type, member) ((type *)((char *)(ptr) - offsetof(type, member)))
#define DEFINE_MUTEX(name) int name
#define mmc_dev(m) ((m)->parent)
#define WARN_ON(x) (!!(x))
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
	int caps, detect, caps2, f_min, f_init, rescan_disable;
};
struct sdhci_host { struct mmc_host *mmc; atomic_t *virtual_cd; int flags, quirks; };
static struct device slot_dev = { &sdcc2 };
static struct mmc_host mmc = { &slot_dev };
static atomic_t presence;
static struct sdhci_host controller = { &mmc, &presence, 0, SDHCI_QUIRK_BROKEN_CARD_DETECTION };
static int claimed, inserted, removed, drains, shakes, gpio_cd = -1, native_cd, settled;
static int bound_host;
static void mutex_lock(int *lock) { assert(!*lock); *lock = 1; }
static void mutex_unlock(int *lock) { assert(*lock); *lock = 0; }
static int atomic_read(const atomic_t *n) { return *n; }
static void atomic_set(atomic_t *n, int v) { *n = v; }
static int mmc_gpio_get_cd(struct mmc_host *m) { return gpio_cd; }
static int sdhci_readl(struct sdhci_host *h, int offset) { return native_cd; }
static void msleep(int delay)
{
	assert(delay == 100 || delay == 200);
	if (delay == 200) {
		assert(bound_host && dummy_owned && !presence);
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

/* board and host driver code */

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
	mmc_start_host(&mmc);
	assert(!mmc.rescan_disable && powerups == 0 && poweroffs == 1);
	starting = 0;
	assert(!sdhci_do_get_cd(&controller));
	e470s_sdio_register(&controller);
	bound_host = 1;
	assert(!presence && !inserted);
	bad_slot = true;
	assert(ice4_probe(&client, NULL) == -EINVAL && !dummy_owned && !refs);
	bad_slot = false;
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
	shakes = 2;
	e470s_sdio_register(&controller);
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
}
