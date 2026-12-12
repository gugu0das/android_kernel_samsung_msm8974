// SPDX-License-Identifier: GPL-2.0
/* Bounded boot milestones in the Samsung sec_log ABI used by E470S recovery. */
#include <linux/e470s_bootdiag.h>
#include <linux/fs.h>
#include <linux/io.h>
#include <linux/kernel.h>
#include <linux/memblock.h>
#include <linux/of_fdt.h>
#include <linux/spinlock.h>
#include <linux/notifier.h>
#include <generated/utsrelease.h>
#include <asm/pgtable.h>

#define LOG_BASE	0x10000000UL
#define DATA_OFFSET	8
#define RING_SIZE	0x100000UL
#define LOG_MAGIC	0x4d474f4c
/*
 * With STRICT_MEMORY_RWX, MT_MEMORY_RW has section descriptors only.
 * Splitting lowmem at 0x10101000 makes create_mapping() reject the
 * following bank. Both ends must be section aligned. The resulting
 * 0x10200000 boundary is also the end of the Samsung recovery carveout.
 * Only the header and ring may be accessed, never sec_dbg or padding.
 */
#define RESERVE_SIZE	ALIGN(DATA_OFFSET + RING_SIZE, SECTION_SIZE)

static bool __initdata log_arg, dbg_arg, claimed;
static bool __initdata bad_args;
static u8 __iomem *ring;
static DEFINE_RAW_SPINLOCK(ring_lock);
static unsigned long seen[2];
static u32 session_start;
static const char *const names[E470S_STAGE_COUNT] = {
	"BEGIN", "PANEL_REGISTER", "FRAME_WAIT", "PANEL_COMMAND",
	"DWC3_PROBE", "USB_SETUP", "USB_CONFIGURED", "INIT_TRY",
	"INIT_EXEC", "MOUNT_SYSTEM", "MOUNT_DATA", "MOUNT_CACHE",
	"SPLASH_IMPORT", "SPLASH_WAIT", "VIDEO_IOMMU", "PANIC_NOTIFY", "DSI_HOST",
	"PRE_IRQ", "IRQ_DONE", "TIME_DONE", "PANIC_ENTER",
	"MDP_TRY", "MDP_DEFER", "MDP_RET", "DSI_TRY", "DSI_DEFER", "DSI_RET", "PID1_MOUNT"
};

static int __init log_setup(char *s)
{
	if (log_arg || !s || strcmp(s, "0x100000@0x10000008"))
		bad_args = true;
	log_arg = true;
	return 0;
}
early_param("sec_log", log_setup);

static int __init dbg_setup(char *s)
{
	if (dbg_arg || !s || strcmp(s, "0x80000@0x10100008"))
		bad_args = true;
	dbg_arg = true;
	return 0;
}
early_param("sec_dbg", dbg_setup);

/* Called after firmware, DT, framebuffer and all CMA reservations, before
 * map_lowmem(). Give every existing owner priority including unknown holes. */
void __init e470s_diag_reserve(void)
{
	unsigned long root = of_get_flat_dt_root();
	const __be32 *ids;
	int length, i;
	if (!initial_boot_params || !of_flat_dt_is_compatible(root, "samsung,jactivelteskt") ||
	    !log_arg || !dbg_arg || bad_args)
		return;
	ids = of_get_flat_dt_prop(root, "qcom,msm-id", &length);
	if (!ids || (length != 3 * sizeof(*ids) && length != 6 * sizeof(*ids)))
		return;
	for (i = 0; i < length / sizeof(*ids); i += 3) {
		u32 chip = be32_to_cpu(ids[i]), rev = be32_to_cpu(ids[i + 1]);
		if ((chip != 0x7e015201 && chip != 0xb8015201) ||
		    (rev != 0 && rev != 3) || ids[i + 2])
			return;
	}
	if (!memblock_is_region_memory(LOG_BASE, RESERVE_SIZE) ||
	    memblock_is_region_reserved(LOG_BASE, RESERVE_SIZE))
		return;
	if (memblock_reserve(LOG_BASE, RESERVE_SIZE))
		return;
	if (memblock_remove(LOG_BASE, RESERVE_SIZE)) {
		memblock_free(LOG_BASE, RESERVE_SIZE);
		return;
	}
	claimed = true;
}

/* The position is committed only after the complete line is in uncached RAM.
 * Leave magic, pre-existing text and the adjacent sec_dbg allocation alone. */
static bool append_locked(const char *line, unsigned int len)
{
	u32 pos = readl_relaxed(ring + 4);
	unsigned int i;

	if (pos > U32_MAX - len)
		return false;
	for (i = 0; i < len; i++)
		writeb_relaxed(line[i], ring + DATA_OFFSET + ((pos + i) &
					(RING_SIZE - 1)));
	wmb();
	writel_relaxed(pos + len, ring + 4);
	mb();
	return true;
}

/* Only the synchronous built-in init thread emits these extra records.
 * Drop a sample on contention. Never wait for a failed CPU or log from
 * the secondary CPU startup code. No addresses or user strings here.
 */
static bool __init boot_append(const char *line, unsigned int len)
{
	unsigned long flags;
	bool ok;

	if (!raw_spin_trylock_irqsave(&ring_lock, flags))
		return false;
	ok = append_locked(line, len);
	raw_spin_unlock_irqrestore(&ring_lock, flags);
	return ok;
}

void __init e470s_diag_step(const char *name, int value)
{
	char line[96];
	unsigned int len;

	if (!ring || !test_bit(E470S_BEGIN, &seen[0]))
		return;
	len = scnprintf(line, sizeof(line), "\nE470D1 " UTS_RELEASE
			" id=%08x %s rc=%d\n", session_start, name, value);
	boot_append(line, len);
}

/* One-based link order. The paired table travels with this exact image.
 * Only the two bounded loops in init/main.c call this. At most 25 KiB
 * per boot even for 1024 slots all returning INT_MIN.
 */
bool __init e470s_diag_slot(unsigned int slot, bool done, int rc)
{
	char line[24];
	unsigned int len;

	if (!slot || slot > 1024 || !ring || !test_bit(E470S_BEGIN, &seen[0]))
		return false;
	if (done)
		len = scnprintf(line, sizeof(line), "-%03x=%d\n", slot, rc);
	else
		len = scnprintf(line, sizeof(line), "+%03x\n", slot);
	return boot_append(line, len);
}

void e470s_diag_mark(enum e470s_stage stage, int result)
{
	char line[96];
	unsigned long flags;
	unsigned int len;
	unsigned int failed = result < 0;

	BUILD_BUG_ON(E470S_STAGE_COUNT > BITS_PER_LONG);
	if (!ring || (unsigned int)stage >= E470S_STAGE_COUNT)
		return;
	if (stage == E470S_PANIC || stage >= E470S_PANIC_ENTER) {
		if (!raw_spin_trylock_irqsave(&ring_lock, flags))
			return;
	} else {
		raw_spin_lock_irqsave(&ring_lock, flags);
	}
	if (test_bit(stage, &seen[failed]))
		goto out;
	len = scnprintf(line, sizeof(line), "\nE470D1 " UTS_RELEASE " id=%08x %s rc=%d\n",
			session_start, names[stage], result);
	if (append_locked(line, len))
		__set_bit(stage, &seen[failed]);
out:
	raw_spin_unlock_irqrestore(&ring_lock, flags);
}

static int e470s_diag_panic(struct notifier_block *nb, unsigned long code,
			    void *message)
{
	e470s_diag_mark(E470S_PANIC, 0);
	return NOTIFY_DONE;
}

static struct notifier_block panic_note = {
	.notifier_call = e470s_diag_panic,
};

/* Both calls run on the boot CPU before smp_init(). Never map the ring
 * before the reservation, lowmem exclusion and vmalloc_init() have run.
 * A failed early attempt leaves the original initcall free to retry.
 */
static bool __init e470s_diag_attach(void)
{
	u8 __iomem *map;
	if (ring)
		return true;
	if (!claimed)
		return false;
	map = ioremap_nocache(LOG_BASE, DATA_OFFSET + RING_SIZE);
	if (!map)
		return false;
	/* A previously initialized manufacturer log is required. */
	if (readl_relaxed(map) != LOG_MAGIC) {
		iounmap(map);
		return false;
	}
	session_start = readl_relaxed(map + 4);
	ring = map;
	return true;
}

void __init e470s_diag_pre_irq(void)
{
	if (e470s_diag_attach())
		e470s_diag_mark(E470S_PRE_IRQ, 0);
}

static int __init e470s_diag_init(void)
{
	int rc;

	if (!e470s_diag_attach())
		return 0;
	e470s_diag_mark(E470S_BEGIN, 0);
	rc = atomic_notifier_chain_register(&panic_notifier_list, &panic_note);
	e470s_diag_step("PANIC_REG", rc);
	return 0;
}
early_initcall(e470s_diag_init);

void e470s_diag_mount(const char *path, unsigned long flags, int result)
{
	if (!ring || flags & (MS_REMOUNT | MS_BIND | MS_MOVE | MS_SHARED |
			       MS_PRIVATE | MS_SLAVE | MS_UNBINDABLE))
		return;
	if (!strcmp(path, "/system"))
		e470s_diag_mark(E470S_SYSTEM, result);
	else if (!strcmp(path, "/data"))
		e470s_diag_mark(E470S_DATA, result);
	else if (!strcmp(path, "/cache"))
		e470s_diag_mark(E470S_CACHE, result);
}
