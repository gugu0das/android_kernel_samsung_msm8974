/* LeeG SHV-E470S progressive clock experiment. GPLv2. */
#include <linux/cpufreq.h>
#include <linux/cgroup.h>
#include <linux/hrtimer.h>
#include <linux/sched.h>
#include <linux/workqueue.h>
#include <linux/timer.h>
#include <linux/module.h>
#include <linux/e470s_freq.h>
#include <linux/e470s_steps.h>

/* Trial time budgets, in ms. These do not establish a thermal safety limit. */
#define SAMPLE_GAP_MS 60
#define HEAVY_LEASE_MS 100
#define PEAK_LEASE_MS 240
#define REST_MS 2000
#define WINDOW_MS 60000
#define WINDOW_BUDGET_MS 2400

static DEFINE_SPINLOCK(gate_lock);
static bool bin_ok, panel_on;
static s64 thermal_until, battery_until, soc_until;
static unsigned int owner = NR_CPUS, level = E470S_NORMAL_KHZ;
static s64 expires, peak_until, rest_until, window_end;
static unsigned int reserved_ms;
#ifdef CONFIG_E470S_NORMAL_PROFILE_DEFAULT
static unsigned int profile;
#else
static unsigned int profile = 2;
#endif
static unsigned int peak_requests;
struct load_history {
	pid_t tid;
	unsigned int samples;
	s64 last;
};
static DEFINE_PER_CPU(struct load_history, history);
static void refresh_policy(struct work_struct *work);
static DECLARE_WORK(policy_work, refresh_policy);
static void expire_clock(unsigned long unused);
static DEFINE_TIMER(expiry_timer, expire_clock, 0, 0);

static s64 now_ms(void)
{
	return ktime_to_ms(ktime_get_boottime());
}

/* Called with gate_lock held. Precharged budgets survive all cancellations. */
static void release_locked(s64 now)
{
	if (owner == NR_CPUS)
		return;
	if (peak_until)
		rest_until = max(rest_until, now + REST_MS);
	per_cpu(history, owner).samples = 0;
	owner = NR_CPUS;
	level = E470S_NORMAL_KHZ;
	expires = peak_until = 0;
	schedule_work(&policy_work);
}

static bool ready_locked(s64 now)
{
	return bin_ok && panel_on && now < thermal_until && now < battery_until && now < soc_until;
}

static void refresh_policy(struct work_struct *work)
{
	unsigned int cpu;
	for_each_online_cpu(cpu)
		cpufreq_update_policy(cpu);
}

static s64 deadline_locked(void)
{
	s64 deadline = min(min(expires, soc_until), min(thermal_until, battery_until));
	return peak_until ? min(deadline, peak_until) : deadline;
}

static void arm_deadline_locked(s64 now)
{
	s64 delay = max_t(s64, 1, deadline_locked() - now);
	mod_timer(&expiry_timer, jiffies + msecs_to_jiffies(delay));
}

static void expire_clock(unsigned long unused)
{
	unsigned long flags;
	s64 now = now_ms();
	spin_lock_irqsave(&gate_lock, flags);
	if (owner != NR_CPUS) {
		if (!ready_locked(now) || now >= deadline_locked())
			release_locked(now);
		else
			arm_deadline_locked(now);
	}
	spin_unlock_irqrestore(&gate_lock, flags);
}

void e470s_step_clock(bool verified)
{
	unsigned long flags;
	spin_lock_irqsave(&gate_lock, flags);
	bin_ok = verified;
	if (!verified)
		release_locked(now_ms());
	spin_unlock_irqrestore(&gate_lock, flags);
}

void e470s_step_panel(bool awake)
{
	unsigned long flags;
	spin_lock_irqsave(&gate_lock, flags);
	panel_on = awake;
	if (!awake) {
		soc_until = battery_until = thermal_until = 0;
		release_locked(now_ms());
	}
	spin_unlock_irqrestore(&gate_lock, flags);
}

static void observation(s64 *until, bool valid, unsigned int lifetime_ms)
{
	unsigned long flags;
	s64 now = now_ms();
	spin_lock_irqsave(&gate_lock, flags);
	*until = valid && panel_on ? now + lifetime_ms : 0;
	if (!ready_locked(now))
		release_locked(now);
	else if (owner != NR_CPUS)
		arm_deadline_locked(now);
	spin_unlock_irqrestore(&gate_lock, flags);
}

void e470s_step_thermal(bool cool, unsigned int poll_ms)
{
	observation(&thermal_until, cool, min(poll_ms, 1000U));
}

void e470s_step_soc(bool valid)
{
	observation(&soc_until, valid, 5000);
}

void e470s_step_topology_change(void)
{
	unsigned int cpu;
	unsigned long flags;
	spin_lock_irqsave(&gate_lock, flags);
	release_locked(now_ms());
	for_each_possible_cpu(cpu)
		per_cpu(history, cpu).samples = 0;
	spin_unlock_irqrestore(&gate_lock, flags);
}

void e470s_step_battery(bool ready, unsigned int poll_ms)
{
	observation(&battery_until, ready, min(poll_ms, 5000U));
}

void e470s_step_cancel(unsigned int cpu)
{
	unsigned long flags;
	spin_lock_irqsave(&gate_lock, flags);
	per_cpu(history, cpu).samples = 0;
	if (owner == cpu)
		release_locked(now_ms());
	spin_unlock_irqrestore(&gate_lock, flags);
}

unsigned int e470s_step_limit(unsigned int cpu)
{
	unsigned int cap = E470S_NORMAL_KHZ;
	unsigned long flags;
	s64 now = now_ms();
	spin_lock_irqsave(&gate_lock, flags);
	if (cpu == owner && ready_locked(now) && now < expires &&
	    (!peak_until || now < peak_until))
		cap = level;
	spin_unlock_irqrestore(&gate_lock, flags);
	return cap;
}

/* Identify real Android foreground cpuset membership on this sampled CPU. */
static bool foreground_thread(void)
{
	char path[64];
	bool match;
	if (!current->mm || (current->flags & PF_KTHREAD))
		return false;
	rcu_read_lock();
	match = !cgroup_path(task_subsys_state(current, cpuset_subsys_id)->cgroup,
			     path, sizeof(path)) &&
		(!strcmp(path, "/foreground") || !strcmp(path, "/foreground/boost"));
	rcu_read_unlock();
	return match;
}

unsigned int e470s_step_target(struct cpufreq_policy *p,
			       struct cpufreq_frequency_table *table,
			       unsigned int wanted, unsigned int demand,
			       unsigned int interval_us)
{
	struct load_history *h = &per_cpu(history, p->cpu);
	unsigned int cur = p->cur, next = 0, first_high = 0;
	unsigned long flags;
	s64 now = now_ms();
	bool qualified, heavy_only;

	for (; table && table->frequency != CPUFREQ_TABLE_END; table++) {
		unsigned int f = table->frequency;
		if (f == CPUFREQ_ENTRY_INVALID)
			continue;
		if (!first_high && f > E470S_NORMAL_KHZ)
			first_high = f;
		if (!next && f > cur)
			next = f;
	}
	/* Every upward decision is capped at the next real runtime OPP. */
	if (next && wanted > cur)
		wanted = min(wanted, next);
	if (cur < E470S_NORMAL_KHZ) {
		e470s_step_cancel(p->cpu);
		return min(wanted, E470S_NORMAL_KHZ);
	}
	qualified = smp_processor_id() == p->cpu && cpumask_weight(p->cpus) == 1 &&
		interval_us <= SAMPLE_GAP_MS * 1000 && foreground_thread() &&
		nr_running() == 1 && demand > E470S_NORMAL_KHZ;
	spin_lock_irqsave(&gate_lock, flags);
	if (!profile || !qualified || !ready_locked(now) || (owner != NR_CPUS && owner != p->cpu)) {
		h->samples = 0;
		if (owner == p->cpu)
			release_locked(now);
		goto out;
	}
	if (owner == p->cpu && (now >= expires || (peak_until && now >= peak_until))) {
		release_locked(now);
		goto out;
	}
	if (now - h->last > SAMPLE_GAP_MS || h->tid != current->pid) {
		if (owner == p->cpu)
			release_locked(now);
		h->samples = 0;
	}
	h->tid = current->pid;
	h->last = now;
	if (h->samples < 3)
		h->samples++;
	if (owner == p->cpu && level == first_high && !peak_until)
		expires = now + HEAVY_LEASE_MS;
	if (h->samples < 3 || !next || next > demand || !first_high ||
	    cur != level || p->user_policy.max < next)
		goto out;
	heavy_only = next == first_high;
	if (!heavy_only && profile < 2)
		goto out;
	if (!heavy_only && !peak_until) {
		if (now < rest_until)
			goto out;
		if (now >= window_end) {
			window_end = now + WINDOW_MS;
			reserved_ms = 0;
		}
		if (window_end - now < PEAK_LEASE_MS ||
		    reserved_ms + PEAK_LEASE_MS > WINDOW_BUDGET_MS)
			goto out;
		reserved_ms += PEAK_LEASE_MS;
		peak_until = now + PEAK_LEASE_MS;
	}
	owner = p->cpu;
	level = next;
	if (level == E470S_PEAK_KHZ)
		peak_requests++;
	expires = heavy_only ? now + HEAVY_LEASE_MS : peak_until;
	h->samples = 0;
	schedule_work(&policy_work);
	arm_deadline_locked(now);
out:
	/* choose_freq will see the widened policy on a subsequent sample. */
	wanted = min(wanted, owner == p->cpu ? level : E470S_NORMAL_KHZ);
	spin_unlock_irqrestore(&gate_lock, flags);
	return wanted;
}


static int set_profile(const char *val, const struct kernel_param *kp)
{
	unsigned int n;
	unsigned long flags;
	if (kstrtouint(val, 0, &n) || n > 2)
		return -EINVAL;
	spin_lock_irqsave(&gate_lock, flags);
	if (profile != n) {
		release_locked(now_ms());
		profile = n;
	}
	spin_unlock_irqrestore(&gate_lock, flags);
	return 0;
}

static int show_status(char *buf, const struct kernel_param *kp)
{
	unsigned long flags;
	int len;
	s64 now = now_ms();
	spin_lock_irqsave(&gate_lock, flags);
	len = scnprintf(buf, PAGE_SIZE,
		"profile=%u verified_bin=%u panel=%u thermal_ok=%u battery_ok=%u soc_ok=%u owner=%d admitted_khz=%u peak_requests=%u reserved_ms=%u\n",
		profile, bin_ok, panel_on, now < thermal_until, now < battery_until,
		now < soc_until, owner == NR_CPUS ? -1 : (int)owner,
		owner != NR_CPUS && ready_locked(now) && now < deadline_locked() ?
		level : E470S_NORMAL_KHZ, peak_requests, reserved_ms);
	spin_unlock_irqrestore(&gate_lock, flags);
	return len;
}

static const struct kernel_param_ops profile_ops = {
	.set = set_profile,
	.get = param_get_uint,
};
static const struct kernel_param_ops status_ops = { .get = show_status };
module_param_cb(profile, &profile_ops, &profile, 0644);
module_param_cb(status, &status_ops, NULL, 0444);
