#ifndef _LINUX_E470S_STEPS_H
#define _LINUX_E470S_STEPS_H
#include <linux/types.h>
#ifdef CONFIG_E470S_STEPPED_BOOST
struct cpufreq_policy;
struct cpufreq_frequency_table;
#define E470S_PEAK_KHZ 2803200U
struct cpufreq_frequency_table *e470s_thermal_table(void);
void e470s_step_clock(bool verified);
void e470s_step_soc(bool valid);
void e470s_step_topology_change(void);
void e470s_step_panel(bool awake);
void e470s_step_thermal(bool cool, unsigned int poll_ms);
void e470s_step_battery(bool ready, unsigned int poll_ms);
void e470s_step_cancel(unsigned int cpu);
unsigned int e470s_step_limit(unsigned int cpu);
unsigned int e470s_step_target(struct cpufreq_policy *policy,
			       struct cpufreq_frequency_table *table,
			       unsigned int wanted, unsigned int demand,
			       unsigned int interval_us);
#endif
#endif
