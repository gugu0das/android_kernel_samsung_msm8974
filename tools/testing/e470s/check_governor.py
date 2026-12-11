#!/usr/bin/env python3
"""Compile the E470S demand gate, policy limiter and input hook on the host."""
import pathlib
import subprocess
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[3]


def function(file, name):
    source = (ROOT / file).read_text()
    start = source.index(name)
    end = source.index('{', start) + 1
    nesting = 1
    while nesting:
        nesting += int(source[end] == '{') - int(source[end] == '}')
        end += 1
    return source[start:end]


stubs = r'''
#include <stdbool.h>
#include <assert.h>
#include <stdio.h>
#include <linux/e470s_freq.h>
#define min(a,b) ((a)<(b)?(a):(b))
#define max(a,b) ((a)>(b)?(a):(b))
#define ACCESS_ONCE(x) (x)
#define CPUFREQ_INCOMPATIBLE 3
#define NOTIFY_OK 1
#define NOTIFY_DONE 0
struct notifier_block;
struct cpufreq_policy {unsigned min,max,cpus,cpu; void *governor;};
struct cpu_limit {unsigned suspend_max_freq,resume_max_freq,suspend_min_freq;};
struct cpu_limit limit[4];
static bool state_suspended, freq_control = true;
#define per_cpu(v,n) (v[n])
#define for_each_cpu(n,mask) for(n=0;n<4;n++) if((mask)&(1U<<n))
#define cpumask_weight(mask) __builtin_popcount(mask)
static int cpufreq_gov_leegactive;
struct cpufreq_leegactive_cpuinfo {bool governor_enabled; struct e470s_demand demand;};
static struct cpufreq_leegactive_cpuinfo cpuinfo[4];
'''
body = r'''
int main(void)
{
	struct cpufreq_policy p = {300000, 2649600, 1, 0, &cpufreq_gov_leegactive};
	struct e470s_demand *d = &cpuinfo[0].demand;
	unsigned i;
	assert(e470s_trial_ceiling()==E470S_NORMAL_KHZ);
	trial_normal_khz=2265600;
	assert(e470s_normal_limit()==2265600 && e470s_trial_ceiling()==2342400);
	trial_normal_khz=2572800;
	assert(E470S_TABLE_MAX_KHZ < 2803200);
	cpuinfo[0].governor_enabled = true;
	for (i = 0; i < 2; i++) {
		e470s_sample(d, true, E470S_TABLE_MAX_KHZ, e470s_normal_limit());
		assert(!e470s_heavy_allowed(&p));
	}
	e470s_sample(d, true, E470S_TABLE_MAX_KHZ, e470s_normal_limit());
	assert(e470s_heavy_allowed(&p));
	e470s_sample(d, true, 300000, e470s_normal_limit());
	assert(e470s_heavy_allowed(&p));
	e470s_sample(d, true, E470S_TABLE_MAX_KHZ, e470s_normal_limit());
	assert(e470s_heavy_allowed(&p));
	e470s_sample(d, true, 300000, e470s_normal_limit());
	e470s_sample(d, true, 300000, e470s_normal_limit());
	assert(!e470s_heavy_allowed(&p));
	for(i=0;i<3;i++) e470s_sample(d, true, E470S_TABLE_MAX_KHZ, e470s_normal_limit());
	p.cpus=3; assert(!e470s_heavy_allowed(&p)); p.cpus=1;
	state_suspended=true; assert(!e470s_heavy_allowed(&p)); state_suspended=false;
	p.governor=NULL; assert(!e470s_heavy_allowed(&p)); p.governor=&cpufreq_gov_leegactive;
	cpuinfo[0].governor_enabled=false; assert(!e470s_heavy_allowed(&p));
	e470s_sample(d, false, E470S_TABLE_MAX_KHZ, e470s_normal_limit());
	cpuinfo[0].governor_enabled=true; assert(!e470s_heavy_allowed(&p));
	for(i=0;i<4;i++) limit[i]=(struct cpu_limit){1958400,2572800,300000};
	p.max=1190400; e470s_limiter_adjust(NULL,3,&p); assert(p.max==1190400);
	p.max=2649600; e470s_limiter_adjust(NULL,3,&p); assert(p.max==2572800);
	p.cpus=3;limit[1].resume_max_freq=1497600;
	e470s_limiter_adjust(NULL,3,&p); assert(p.max==1497600);
	state_suspended=true; p.max=2649600;p.min=2572800;
	e470s_limiter_adjust(NULL,3,&p); assert(p.max==1958400 && p.min==1958400);
	return 0;
}
'''
src = stubs + function('include/linux/cpufreq.h','static inline void cpufreq_verify_within_limits')
src += 'static unsigned int trial_normal_khz;'
for decl in ('unsigned int e470s_normal_limit','unsigned int e470s_trial_ceiling','bool e470s_heavy_allowed'):
    src += function('drivers/cpufreq/cpufreq_leegactive.c',decl)
src += function('arch/arm/mach-msm/msm_limiter.c','static int e470s_limiter_adjust') + body
with tempfile.TemporaryDirectory() as tmp:
    exe = str(pathlib.Path(tmp) / 'governor')
    subprocess.run(['cc','-Wall','-Werror','-DCONFIG_E470S_HEAVY_TRIAL',
                    '-I', str(ROOT/'include'), '-xc','-','-o',exe],input=src,text=True,check=True)
    subprocess.run([exe],check=True)
print('PASS demand hysteresis, reset, shared policy, governor, suspend, limiter and user bounds')
