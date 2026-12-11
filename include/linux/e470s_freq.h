#ifndef _LINUX_E470S_FREQ_H
#define _LINUX_E470S_FREQ_H

/* kHz. The clock driver still validates these against the selected PVS. */
#define E470S_NORMAL_KHZ 2572800U
#ifdef CONFIG_E470S_STEPPED_BOOST
#define E470S_TABLE_MAX_KHZ 2803200U
static inline unsigned int e470s_trial_ceiling(void)
{
	return E470S_TABLE_MAX_KHZ;
}
#elif defined(CONFIG_E470S_HEAVY_TRIAL)
#define E470S_TABLE_MAX_KHZ 2649600U

struct cpufreq_policy;
unsigned int e470s_normal_limit(void);
unsigned int e470s_trial_ceiling(void);
bool e470s_heavy_allowed(struct cpufreq_policy *policy);

/* Counts are trial parameters. A cold or discontinuous sample cannot qualify. */
struct e470s_demand {
	unsigned int high_samples;
	unsigned int low_samples;
	bool heavy;
};

static inline void e470s_sample(struct e470s_demand *s, bool eligible,
				unsigned int wanted, unsigned int normal)
{
	if (!eligible) {
		s->high_samples = s->low_samples = 0;
		s->heavy = false;
	} else if (wanted > normal) {
		s->low_samples = 0;
		if (s->high_samples < 3)
			s->high_samples++;
		if (s->high_samples == 3)
			s->heavy = true;
	} else {
		s->high_samples = 0;
		if (s->low_samples < 2)
			s->low_samples++;
		if (s->low_samples == 2)
			s->heavy = false;
	}
}
#else
#define E470S_TABLE_MAX_KHZ E470S_NORMAL_KHZ
static inline unsigned int e470s_trial_ceiling(void)
{
	return E470S_NORMAL_KHZ;
}
#endif

#endif
