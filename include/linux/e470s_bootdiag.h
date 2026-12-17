#ifndef _LINUX_E470S_BOOTDIAG_H
#define _LINUX_E470S_BOOTDIAG_H

#include <linux/compiler.h>
#include <linux/init.h>
#include <linux/types.h>

enum e470s_stage {
	E470S_BEGIN, E470S_PANEL, E470S_FRAME_WAIT, E470S_PANEL_COMMAND,
	E470S_USB_PROBE, E470S_USB_SETUP, E470S_USB_CONFIG,
	E470S_INIT_TRY, E470S_INIT_EXEC, E470S_SYSTEM, E470S_DATA, E470S_CACHE,
	E470S_IMPORT, E470S_SPLASH_WAIT, E470S_IOMMU, E470S_PANIC, E470S_DSI_HOST,
	E470S_PRE_IRQ, E470S_IRQ_DONE, E470S_TIME_DONE,
	E470S_PANIC_ENTER, E470S_MDP_TRY, E470S_MDP_DEFER, E470S_MDP_RET,
	E470S_DSI_TRY, E470S_DSI_DEFER, E470S_DSI_RET,
	E470S_PID1_MOUNT, E470S_STAGE_COUNT
};
struct clk;
#ifdef CONFIG_ARCH_MSM8974
int __init e470s_mmss_late(void);
bool e470s_mmss_clock(struct clk *clk);
bool e470s_rpm_source(struct clk *clk);
bool e470s_mmss_rpm(u32 type, u32 id, u32 key);
bool e470s_a2_rpm(u32 type, u32 id, u32 key);
bool e470s_cnoc_rpm(u32 type, u32 id, u32 key);
#else
static inline int e470s_mmss_late(void) { return 0; }
static inline bool e470s_mmss_clock(struct clk *clk) { return false; }
static inline bool e470s_rpm_source(struct clk *clk) { return false; }
static inline bool e470s_a2_rpm(u32 type, u32 id, u32 key) { return false; }
static inline bool e470s_cnoc_rpm(u32 type, u32 id, u32 key) { return false; }
static inline bool e470s_mmss_rpm(u32 type, u32 id, u32 key) { return false; }
#endif

enum e470s_idle_phase {
	E52_START = 'P', E52_READY = 'A', E52_REFUSED = 'F',
	E52_CALL = 'B', E52_PC = 'C', E52_PC_OK = 'Y', E52_PC_ABORT = 'N',
	E52_CLOCK = 'K', E52_CLOCK_ERR = 'E', E52_NO_RAMP = 'L',
	E52_OK = 'R', E52_ABORT = 'r', E52_DONE = 'D',
	E52_CANCELLED = 'd', E52_VETO_DONE = 'V',
	E53_SET = 'S', E53_NO_SAW = 's', E53_SET_ERR = 'e',
	E53_VECTOR_RET = 'W', E53_SUSPEND = 'I', E53_FINISHER = 'M',
	E53_HANDOFF = 'H', E53_RESUME = 'Z', E53_FALLTHRU = 'T',
	E53_REJECT = 'G', E53_AFTER = 'J', E53_GATE = 'O', E53_GATE_ERR = 'o',
	E54_NO_CLUSTER = 'm', E54_CLUSTER_IN = 'Q', E54_CLUSTER_HELD = 'q',
	E54_REMOTE_IN = 't', E54_REMOTE_HELD = 'u', E59_S7_BUSY = 'b'
};

#if defined(CONFIG_E470S_BOOTDIAG) && defined(CONFIG_SMP)
struct completion;
enum e470s_cell {
	E44_WORK, E44_QUEUE, E44_REQ, E44_RX, E44_MOVE, E44_PICK, E44_RUN,
	E44_WAIT, E49_TX, E49_IAR, E49_IDLE, E49_BACK,
	E52_FIRST, E52_LAST, E52_PREP, E52_ENTER, E52_SPM_IN, E52_SPM_RET,
	E52_RAMP, E52_RET, E52_CLEAN,
	E53_CONFIG, E53_VECTOR, E53_BEFORE, E53_RESULT, E53_POST, E53_GATING,
	E55_S7_FIRST, E56_AFTER_SIGNAL, E57_S7_MATCH,
	E58_PEER_QUEUE, E58_PEER_SIGNAL, E44_COUNT
};
extern int e470s_sampling;
extern int e470s_rx_cpu;
extern int e470s_tx_cpu;
extern const unsigned int e470s_reschedule_ipi;
void e470s_slot_arm(unsigned int src, unsigned int dst);
void e470s_slot_end(void);
void e470s_slot_stamp(unsigned int index, char what, unsigned int cpu);
bool e470s_exec_stop(int (*fn)(void *), void *arg);
extern struct completion *e470s_exec_signal;
void e470s_idle_step(enum e470s_idle_phase phase);
u32 e470s_idle_watch(void);
void e470s_idle_report(u32 sample);

/* One IRQ-disabled writer. Only update cached words in
 * the MMU-on finisher, before final cache maintenance. Never touch
 * the persistent ring, acquire locks or call into the logger here.
 */
extern u32 e470s_cpu2_phase;
extern u32 e470s_s7_first;
extern u32 e470s_s7_match;

/* CPU1 alone updates this word. A generation tags a register-save
 * attempt, not an S:7 owner. Saturate rather than reuse a tag.
 */
extern u32 e470s_cpu1_pc;
static __always_inline void e470s_peer_begin(unsigned int cpu, bool save)
{
	u32 gen;

	if (cpu != 1)
		return;
	gen = ACCESS_ONCE(e470s_cpu1_pc) & ~0xffU;
	ACCESS_ONCE(e470s_cpu1_pc) = gen == ~0xffU ? ~0U :
				    (gen + 256) | (save ? 'I' : 'N');
}

static __always_inline void e470s_peer_return(unsigned int cpu, int ret)
{
	u32 v;
	char code;

	if (cpu != 1)
		return;
	v = ACCESS_ONCE(e470s_cpu1_pc);
	if (v == ~0U)
		return;
	/* This is cpu_suspend's result, never a raw SCM return value. */
	code = ret < 0 ? 'G' : (v & 0xff) != 'H' ? 'N' : ret ? 'T' : 'Z';
	ACCESS_ONCE(e470s_cpu1_pc) = (v & ~0xffU) | code;
}

void e470s_s7_report(void);
static __always_inline void e470s_finisher_step(unsigned int cpu,
				enum e470s_idle_phase prev, enum e470s_idle_phase next)
{
	u32 v;

	if (cpu == 1 && (next == E54_REMOTE_HELD || next == E53_HANDOFF)) {
		v = ACCESS_ONCE(e470s_cpu1_pc);
		if ((v & 0xff) == (next == E54_REMOTE_HELD ? 'I' : 'U'))
			ACCESS_ONCE(e470s_cpu1_pc) = (v & ~0xffU) |
					(next == E54_REMOTE_HELD ? 'U' : 'H');
		return;
	}
	if (cpu != 2)
		return;
	v = ACCESS_ONCE(e470s_cpu2_phase);
	if ((v & 0xff) == prev)
		ACCESS_ONCE(e470s_cpu2_phase) = (v & ~0xffU) | next;
}
#else
static inline void e470s_peer_begin(unsigned int cpu, bool save) {}
static inline void e470s_peer_return(unsigned int cpu, int ret) {}
static inline void e470s_s7_report(void) {}
static inline void e470s_finisher_step(unsigned int cpu,
		enum e470s_idle_phase prev, enum e470s_idle_phase next) {}
static inline void e470s_idle_step(enum e470s_idle_phase phase) {}
#endif

struct regulator;
struct regulator_dev;
struct msm_rpm_request;
#if defined(CONFIG_E470S_BOOTDIAG) && defined(CONFIG_MSM_RPM_SMD)
void e470s_rpm_irq_step(void);
#else
static inline void e470s_rpm_irq_step(void) {}
#endif
#ifdef CONFIG_E470S_BOOTDIAG
const char *__init e470s_proxy_snapshot(struct regulator *reg, unsigned int *users);
int __init e470s_s1_disable(struct regulator *reg);
int __init e470s_s1_unvote(struct regulator *reg);
bool e470s_s1_tracing(struct regulator_dev *rdev);
void e470s_rpm_watch(struct msm_rpm_request *handle);
bool e470s_rpm_releasing(void);
bool e470s_pid1_loading(void);
void e470s_exec_step(const char *name, int value);
void e470s_exec_mm_done(int rc);
void e470s_pid1_tid(void);
void e470s_pid1_kmsg(const char *line, size_t len);
void e470s_diag_step(const char *name, int value);
bool __init e470s_diag_slot(unsigned int slot, bool done, int rc);
void __init e470s_diag_reserve(void);
void __init e470s_diag_pre_irq(void);
void e470s_diag_mark(enum e470s_stage stage, int result);
void e470s_diag_mount(const char *path, unsigned long flags, int result);
#else
static inline const char *e470s_proxy_snapshot(struct regulator *reg,
					       unsigned int *users)
{
	*users = 0;
	return NULL;
}
static inline bool e470s_s1_tracing(struct regulator_dev *rdev)
{
	return false;
}
static inline void e470s_rpm_watch(struct msm_rpm_request *handle) {}
static inline bool e470s_rpm_releasing(void) { return false; }
static inline bool e470s_pid1_loading(void) { return false; }
static inline void e470s_exec_step(const char *name, int value) {}
static inline void e470s_exec_mm_done(int rc) {}
static inline void e470s_pid1_tid(void) {}
static inline void e470s_pid1_kmsg(const char *line, size_t len) {}
static inline void e470s_diag_step(const char *name, int value) {}
static inline bool e470s_diag_slot(unsigned int slot, bool done, int rc)
{
	return false;
}
static inline void e470s_diag_reserve(void) {}
static inline void e470s_diag_pre_irq(void) {}
static inline void e470s_diag_mark(enum e470s_stage stage, int result) {}
static inline void e470s_diag_mount(const char *path, unsigned long flags, int result) {}
#endif
#endif
