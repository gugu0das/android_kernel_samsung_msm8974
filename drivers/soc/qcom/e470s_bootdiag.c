// SPDX-License-Identifier: GPL-2.0
/* Bounded boot milestones in the Samsung sec_log ABI used by E470S recovery. */
#include <linux/e470s_bootdiag.h>
#include <linux/msm_remote_spinlock.h>
#include <linux/fs.h>
#include <linux/crc32.h>
#include <linux/sched.h>
#include <linux/ptrace.h>
#include <linux/uaccess.h>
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

#ifdef CONFIG_SMP
/*
 * One frame for the first traced exec. Publish an aligned pair of words
 * per event in the existing ring. No printk, allocation or additional
 * locks from runqueue, context switch or IPI paths.
 */
static bool slot_used;
static int slot_live;
static u32 slot_start, slot_at, slot_crc;
static unsigned long slot_claims;
static atomic_t slot_writers = ATOMIC_INIT(0);
static int slot_pick;
int e470s_sampling;
int e470s_tx_cpu; /* sender + 1, bounded by the traced check_preempt_curr */
int e470s_rx_cpu; /* target + 1, valid only after a TX decision */

/* A single IRQ-disabled writer on CPU2. Keep the phase and generation
 * together so a late reader cannot combine parts of two idle attempts.
 * Zero means no sample. Saturate instead of recycling a generation. */
#define IDLE_GEN(x) ((x) & ~0xffU)
u32 e470s_cpu2_phase;
/* Same generation as the phase word. Only CPU2 publishes, once per
 * handoff. The low byte is the first SFPB readback, saturated at 255.
 */
u32 e470s_s7_first;
/* Last CPU2 S:7 read equal to the requested token, tagged by idle
 * generation. No statement about subsequent hardware ownership. */
u32 e470s_s7_match;
u32 e470s_cpu1_pc;
static u32 peer_at_queue;
static u32 watched_gen;
static bool idle_closed;

void e470s_slot_end(void)
{
	ACCESS_ONCE(idle_closed) = true;
	ACCESS_ONCE(watched_gen) = 0;
	ACCESS_ONCE(slot_live) = 0;
	ACCESS_ONCE(e470s_sampling) = 0;
	ACCESS_ONCE(e470s_tx_cpu) = 0;
	ACCESS_ONCE(e470s_rx_cpu) = 0;
}

/* Called under ring_lock. Close admission before testing outstanding
 * writers. A colliding append may fail, but must never wait for a CPU.
 * No frame or coordinates are ever reused within this boot. */
static bool slot_allows_append(u32 end)
{
	if (likely(!slot_used || end - slot_start <= RING_SIZE))
		return true;
	e470s_slot_end();
	smp_mb();
	return atomic_read(&slot_writers) == 0;
}
#endif

/* The position is committed only after the complete line is in uncached RAM.
 * Leave magic, pre-existing text and the adjacent sec_dbg allocation alone. */
static bool append_locked(const char *line, unsigned int len)
{
	u32 pos = readl_relaxed(ring + 4);
	unsigned int i;

	if (pos > U32_MAX - len)
		return false;
#ifdef CONFIG_SMP
	if (!slot_allows_append(pos + len))
		return false;
#endif
	for (i = 0; i < len; i++)
		writeb_relaxed(line[i], ring + DATA_OFFSET + ((pos + i) &
					(RING_SIZE - 1)));
	wmb();
	writel_relaxed(pos + len, ring + 4);
	mb();
	return true;
}

#ifdef CONFIG_SMP
void e470s_slot_arm(unsigned int src, unsigned int dst)
{
	unsigned long flags;
	unsigned long long tick;
	char line[384];
	u32 pos, crc, len, start, at;

	if (!ring || !test_bit(E470S_BEGIN, &seen[0]) || src >= 4 || dst >= 4)
		return;
	tick = sched_clock();
	if (!tick || !raw_spin_trylock_irqsave(&ring_lock, flags))
		return;
	if (slot_used || readl_relaxed(ring) != LOG_MAGIC)
		goto out;
	pos = readl_relaxed(ring + 4);
	if (pos < session_start || pos > U32_MAX - sizeof(line))
		goto out;
	len = scnprintf(line, sizeof(line),
		"\nS44ID %08x %016llx %08x\n", session_start, tick, pos);
	start = len;
	len += scnprintf(line + len, sizeof(line) - len,
		"S44V9 %08x %016llx %08x s%u d%u pid1 ",
		session_start, tick, pos, src, dst);
	crc = crc32_le(~0U, (u8 *)line + start, len - start) ^ ~0U;
	len += scnprintf(line + len, sizeof(line) - len, "%08x ", crc);
	while ((pos + len) & 3)
		line[len++] = ' ';
	at = pos + len;
	BUILD_BUG_ON(E44_COUNT > BITS_PER_LONG);
	BUILD_BUG_ON(E44_COUNT * 8 > sizeof(line) - 128);
	memset(line + len, '.', E44_COUNT * 8);
	len += E44_COUNT * 8;
	line[len++] = '\n';
	if (!append_locked(line, len))
		goto out;
	slot_start = pos;
	slot_at = at;
	slot_crc = crc;
	slot_used = true;
	smp_wmb();
	ACCESS_ONCE(slot_live) = 1;
out:
	raw_spin_unlock_irqrestore(&ring_lock, flags);
}

/* Each cell is single-assignment. An incomplete pair contains a dot
 * or fails the per-session, per-index token check in the reader. */
void e470s_slot_stamp(unsigned int index, char what, unsigned int cpu)
{
	static const char hex[] = "0123456789abcdef";
	u32 at, crc;
	u8 __iomem *a, *b;
	u8 key[3];
	union { char ch[8]; u32 w[2]; } v;
	int i;

	if (index >= E44_COUNT || cpu >= 4 || !ACCESS_ONCE(slot_live))
		return;
	/* Avoid taking a writer reference again on later idle returns. */
	if (index >= E49_TX && test_bit(index, &slot_claims))
		return;
	atomic_inc(&slot_writers);
	smp_mb();
	if (!ACCESS_ONCE(slot_live))
		goto out;
	smp_rmb();
	if (index == E44_RUN && ACCESS_ONCE(slot_pick) != cpu + 1)
		goto out;
	if (test_and_set_bit(index, &slot_claims))
		goto out;
	at = slot_at + index * 8;
	a = ring + DATA_OFFSET + (at & (RING_SIZE - 1));
	b = ring + DATA_OFFSET + ((at + 4) & (RING_SIZE - 1));
	if (readl_relaxed(ring) != LOG_MAGIC ||
	    readl_relaxed(a) != 0x2e2e2e2e ||
	    readl_relaxed(b) != 0x2e2e2e2e)
		goto out;
	key[0] = index;
	key[1] = v.ch[0] = what;
	key[2] = v.ch[1] = '0' + cpu;
	crc = crc32_le(~slot_crc, key, sizeof(key)) ^ ~0U;
	for (i = 7; i >= 2; i--, crc >>= 4)
		v.ch[i] = hex[crc & 15];
	writel_relaxed(v.w[0], a);
	wmb();
	writel_relaxed(v.w[1], b);
	mb();
	if (index == E44_PICK)
		ACCESS_ONCE(slot_pick) = cpu + 1;
	if (index == E44_RUN)
		ACCESS_ONCE(e470s_sampling) = 0;
	if (index == E44_QUEUE && ACCESS_ONCE(slot_live))
		ACCESS_ONCE(e470s_sampling) = 1;
	if (index == E44_REQ && what == 'T' && ACCESS_ONCE(slot_live)) {
		ACCESS_ONCE(e470s_rx_cpu) = cpu + 1;
		ACCESS_ONCE(e470s_tx_cpu) = raw_smp_processor_id() + 1;
	}
out:
	smp_mb();
	atomic_dec(&slot_writers);
}

/* Sample the software path on either side of the enqueue/decision
 * instrumentation. The original queue stamp supplies the publication
 * barrier. Do not wait for CPU2, read GIC registers or infer residency. */
u32 e470s_idle_watch(void)
{
	u32 sample;

	if (!ACCESS_ONCE(slot_live))
		return 0;
	sample = ACCESS_ONCE(e470s_cpu2_phase);
	ACCESS_ONCE(peer_at_queue) = ACCESS_ONCE(e470s_cpu1_pc);
	ACCESS_ONCE(watched_gen) = IDLE_GEN(sample);
	return sample;
}

void e470s_idle_report(u32 sample)
{
	u32 after = ACCESS_ONCE(e470s_cpu2_phase);

	e470s_slot_stamp(E52_FIRST, sample ? (char)sample : 'U', 2);
	e470s_slot_stamp(E52_LAST, IDLE_GEN(after) != IDLE_GEN(sample) ?
			 'X' : after ? (char)after : 'U', 2);
}

/* Only this one generation can write persistent milestones. Publication
 * racing the watch may miss an event: blank always means unobserved.
 * Non-matching iterations touch only cached state, never the ring. */
/* The stopper samples after signalling, outside the runqueue, completion
 * and cluster locks. A subsequent generation or a closed frame is a miss.
 * These are observed tokens, not a claim about who still owns the lock.
 */
static void report_first_token(u32 gen)
{
	u32 first = ACCESS_ONCE(e470s_s7_first);
	char code;

	if (IDLE_GEN(first) != gen)
		return;
	switch (first & 0xff) {
	case REMOTE_SPINLOCK_TID_START + 2: code = 'F'; break; /* CPU2 token on first read */
	case REMOTE_SPINLOCK_TID_START + 0: code = 'A'; break;
	case REMOTE_SPINLOCK_TID_START + 1: code = 'B'; break;
	case REMOTE_SPINLOCK_TID_START + 3: code = 'D'; break;
	case 0: code = 'Z'; break;
	case 1: code = 'P'; break;
	default: code = 'U'; break;
	}
	e470s_slot_stamp(E55_S7_FIRST, code, 2);
}

void e470s_s7_report(void)
{
	u32 gen = ACCESS_ONCE(watched_gen);
	u32 phase, peer, after;

	if (!gen)
		return;
	peer = ACCESS_ONCE(peer_at_queue);
	after = ACCESS_ONCE(e470s_cpu1_pc);
	report_first_token(gen);
	/* One later observation by the stopper after complete(). CPU2 may
	 * already be in another iteration. Never attribute that phase to
	 * this attempt. A closed frame rejects late stamps.
	 */
	phase = ACCESS_ONCE(e470s_cpu2_phase);
	e470s_slot_stamp(E56_AFTER_SIGNAL,
			 IDLE_GEN(phase) == gen ? (char)phase : 'X', 2);
	/* Sample independently of the phase. A match can precede 'u'. */
	if (IDLE_GEN(phase) == gen && ACCESS_ONCE(e470s_s7_match) == gen)
		e470s_slot_stamp(E57_S7_MATCH, 'A', 2);

	/* Two passive CPU1 samples. No MMIO or logging in the spin loop.
	 * X means a different attempt, even if the phase looks the same.
	 */
	if (IDLE_GEN(peer) && peer != ~0U) {
		e470s_slot_stamp(E58_PEER_QUEUE, (char)peer, 1);
		e470s_slot_stamp(E58_PEER_SIGNAL,
				 after != ~0U && IDLE_GEN(peer) == IDLE_GEN(after) ?
				 (char)after : 'X', 1);
	}
}

void e470s_idle_step(enum e470s_idle_phase phase)
{
	u32 gen;
	unsigned int cell;

	if (ACCESS_ONCE(idle_closed))
		return;
	gen = IDLE_GEN(ACCESS_ONCE(e470s_cpu2_phase));
	if (phase == E52_START) {
		gen += 0x100;
		if (!gen) {
			ACCESS_ONCE(e470s_cpu2_phase) = 0;
			ACCESS_ONCE(idle_closed) = true;
			return;
		}
	}
	if (!gen)
		return;
	ACCESS_ONCE(e470s_cpu2_phase) = gen | phase;
	if (likely(ACCESS_ONCE(watched_gen) != gen))
		return;
	switch (phase) {
	case E52_READY: case E52_REFUSED: cell = E52_PREP; break;
	case E52_CALL: cell = E52_ENTER; break;
	case E52_PC: cell = E52_SPM_IN; break;
	case E53_SET: case E53_NO_SAW: case E53_SET_ERR:
		cell = E53_CONFIG;
		break;
	case E53_VECTOR_RET: cell = E53_VECTOR; break;
	case E53_SUSPEND: cell = E53_BEFORE; break;
	case E59_S7_BUSY: case E53_RESUME: case E53_FALLTHRU: case E53_REJECT:
		cell = E53_RESULT;
		break;
	case E53_AFTER: cell = E53_POST; break;
	case E53_GATE: case E53_GATE_ERR: cell = E53_GATING; break;
	case E52_PC_OK: case E52_PC_ABORT: cell = E52_SPM_RET; break;
	case E52_CLOCK: case E52_CLOCK_ERR: case E52_NO_RAMP:
		cell = E52_RAMP;
		break;
	case E52_OK: case E52_ABORT: cell = E52_RET; break;
	case E52_DONE: case E52_CANCELLED: case E52_VETO_DONE:
		cell = E52_CLEAN;
		break;
	default: return;
	}
	e470s_slot_stamp(cell, phase, 2);
	/* If the stopper sampled too early, CPU2 can report the same
	 * generation after cpu_suspend returns. First writer wins.
	 */
	if (cell == E53_RESULT && ACCESS_ONCE(e470s_s7_match) == gen)
		e470s_slot_stamp(E57_S7_MATCH, 'L', 2);
}
#endif

/* Init thread and bounded S1 receive-side milestones, including IRQ.
 * Drop a sample on contention. Never wait for a failed CPU or log from
 * the secondary CPU startup code. No addresses or user strings here.
 */
static bool boot_append(const char *line, unsigned int len)
{
	unsigned long flags;
	bool ok;

	if (!raw_spin_trylock_irqsave(&ring_lock, flags))
		return false;
	ok = append_locked(line, len);
	raw_spin_unlock_irqrestore(&ring_lock, flags);
	return ok;
}

static bool try_diag_step(const char *name, int value)
{
	char line[96];
	unsigned int len;

	if (!ring || !test_bit(E470S_BEGIN, &seen[0]))
		return false;
	len = scnprintf(line, sizeof(line), "\nE470D1 " UTS_RELEASE
			" id=%08x %s rc=%d\n", session_start, name, value);
	return boot_append(line, len);
}

/* Count failed X3/R7 appends only. Report on a later successful sample
 * in this boot, never spin or retry a lost record. This cannot detect
 * reset truncation or a lost final sample.
 */
static atomic_t rpm_lost = ATOMIC_INIT(0);

void e470s_diag_step(const char *name, int value)
{
	bool saved = try_diag_step(name, value);
	int lost;

	if (strncmp(name, "X3_", 3) && strncmp(name, "R7_", 3))
		return;
	if (!saved) {
		atomic_inc(&rpm_lost);
		return;
	}
	if (!atomic_read(&rpm_lost))
		return;
	lost = atomic_xchg(&rpm_lost, 0);
	if (lost && !try_diag_step("R7_LOG_LOST", lost))
		atomic_add(lost, &rpm_lost);
}

/* Only PID 1's first exec window and its synchronous migration callback.
 * A missed sample never blocks or retries. The loss report is best effort.
 */
static atomic_t exec_lost = ATOMIC_INIT(0);

void e470s_exec_step(const char *name, int value)
{
	if (!try_diag_step(name, value)) {
		atomic_inc(&exec_lost);
		return;
	}
	/* Give the waiter an earlier chance to report missing samples.
	 * Keep the cumulative S6 count through MM setup as a second check.
	 */
	if (atomic_read(&exec_lost) && !strcmp(name, "S8_WAIT_OUT"))
		try_diag_step("S8_GAP", atomic_read(&exec_lost));
}

void e470s_exec_mm_done(int rc)
{
	int lost;

	e470s_exec_step("E5_MM_RET", rc);
	lost = atomic_read(&exec_lost);
	if (lost)
		e470s_diag_step("S6_LOG_LOST", lost);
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

/* Only the kernel's first /init attempt, never a subsequent re-exec. */
bool e470s_pid1_loading(void)
{
	return ring && is_global_init(current) &&
		test_bit(E470S_INIT_TRY, &seen[0]) &&
		!test_bit(E470S_INIT_EXEC, &seen[0]) &&
		!test_bit(E470S_INIT_EXEC, &seen[1]);
}

static unsigned long user_seen;

static bool pid1_user(void)
{
	return ring && is_global_init(current) &&
		segment_eq(get_fs(), USER_DS) && user_mode(current_pt_regs()) &&
		test_bit(E470S_INIT_TRY, &seen[0]);
}

/* All callers run synchronously in PID 1. Retry on ring contention. */
static void pid1_once(unsigned int bit, const char *tag)
{
	char buf[80];
	unsigned int len;

	if (test_bit(bit, &user_seen))
		return;
	len = scnprintf(buf, sizeof(buf), "\nE470D1 " UTS_RELEASE
			" id=%08x %s rc=0\n", session_start, tag);
	if (boot_append(buf, len))
		__set_bit(bit, &user_seen);
}

void e470s_pid1_tid(void)
{
	if (pid1_user())
		pid1_once(0, "U5_TID");
}

/* Only compare the three fixed RD1 tokens after devkmsg has copied and
 * emitted the record. No user strings or syscall arguments enter sec_log.
 */
void e470s_pid1_kmsg(const char *line, size_t len)
{
	static const struct {
		const char *token;
		const char *tag;
	} rd1[] = {
		{ "E470D1 pce-r1 early-init", "U5_EARLY" },
		{ "E470D1 pce-r1 mount_all enter", "U5_MOUNT_IN" },
		{ "E470D1 pce-r1 mount_all returned", "U5_MOUNT_OUT" },
	};
	unsigned int i;

	if (!pid1_user())
		return;
	pid1_once(1, "U5_KMSG");
	if (len && line[len - 1] == '\n')
		len--;
	for (i = 0; i < ARRAY_SIZE(rd1); i++) {
		if (len == strlen(rd1[i].token) && !memcmp(line, rd1[i].token, len)) {
			pid1_once(i + 2, rd1[i].tag);
			break;
		}
	}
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
