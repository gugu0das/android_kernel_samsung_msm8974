#!/usr/bin/env python3
"""Host-only invariant check for the actual legacy boost notifier and worker."""
from pathlib import Path
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[3]
source = (ROOT / 'drivers/cpufreq/cpu-boost.c').read_text()
header = (ROOT / 'include/linux/cpufreq.h').read_text()

def function(text, signature):
    start = text.index(signature)
    i = text.index('{', start)
    depth = 1
    end = i + 1
    while depth:
        depth += (text[end] == '{') - (text[end] == '}')
        end += 1
    return text[start:end]

stubs = r'''
#include <assert.h>
#include <limits.h>
#include <stdint.h>
#define min(a,b) ((a)<(b)?(a):(b))
#define max(a,b) ((a)>(b)?(a):(b))
#define pr_debug(...) ((void)0)
#define CPUFREQ_ADJUST 1
#define CPUFREQ_START 2
#define NOTIFY_OK 0
struct notifier_block { int dummy; };
struct work_struct { int dummy; };
struct cpufreq_policy { unsigned int cpu, min, max, cur; };
struct cpu_sync {
        unsigned int boost_min, input_boost_min, cpu;
        int thread, input_boost_rem;
};
static struct cpu_sync sync_info[1];
struct input_handle { int dummy; };
typedef uint64_t u64;
static u64 last_input_time, event_time;
static int queue_available, submitted;
#define MIN_INPUT_INTERVAL 150000
#define ktime_get() event_time
#define ktime_to_us(t) (t)
#define spin_lock_irqsave(lock, flags) ((void)0)
#define spin_unlock_irqrestore(lock, flags) ((void)0)
static int try_queue(void)
{
        if (!queue_available)
                return 0;
        ++submitted;
        return 1;
}
#define queue_work(wq, work) try_queue()
static struct cpufreq_policy observed;
static unsigned int input_boost_freq, input_boost_ms, updates;
#define per_cpu(a,i) a[i]
#define set_cpus_allowed(a,b) ((void)0)
#define get_online_cpus() ((void)0)
#define put_online_cpus() ((void)0)
#define for_each_online_cpu(i) for ((i) = 0; (i) < 1; ++(i))
#define cancel_delayed_work_sync(a) ((void)0)
#define queue_delayed_work_on(a,b,c,d) ((void)0)
static int cpufreq_get_policy(struct cpufreq_policy *out, unsigned int cpu)
{
        *out = observed;
        return 0;
}
static void cpufreq_update_policy(unsigned int cpu) { ++updates; }
'''
tests = r'''
int main(void)
{
        struct cpufreq_policy p = {0, 300000, 1190400, 652800};

        /* A rejected enqueue must leave the next event eligible. */
        input_boost_freq = 652800;
        event_time = (1ULL << 32) - 1;
        cpuboost_input_event(0, 0, 0, 0);
        assert(submitted == 0 && last_input_time == 0);
        ++event_time;
        queue_available = 1;
        cpuboost_input_event(0, 0, 0, 0);
        assert(submitted == 1 && last_input_time == event_time);
        event_time += MIN_INPUT_INTERVAL - 1;
        cpuboost_input_event(0, 0, 0, 0);
        assert(submitted == 1);
        ++event_time;
        cpuboost_input_event(0, 0, 0, 0);
        assert(submitted == 2);

        observed = p;
        input_boost_freq = 2265600;
        do_input_boost(0);
        assert(updates == 1);
        assert(sync_info[0].input_boost_min == 1190400);

        observed.cur = 1190400;
        do_input_boost(0);
        assert(updates == 1);

        observed.cur = 300000;
        input_boost_freq = 652800;
        do_input_boost(0);
        assert(updates == 2);
        assert(sync_info[0].input_boost_min == 652800);

        sync_info[0].boost_min = 1958400;
        boost_adjust_notify(0, CPUFREQ_ADJUST, &p);
        assert(p.min == 1190400 && p.max == 1190400);

        /* A lower ceiling may have arrived after the worker queued a request. */
        p.min = 300000; p.max = 652800;
        boost_adjust_notify(0, CPUFREQ_ADJUST, &p);
        assert(p.min == 652800 && p.max == 652800);

        sync_info[0].boost_min = 422400;
        sync_info[0].input_boost_min = 0;
        p.min = 652800; p.max = 1190400;
        boost_adjust_notify(0, CPUFREQ_ADJUST, &p);
        assert(p.min == 652800 && p.max == 1190400);

        sync_info[0].boost_min = 0;
        p.min = 300000;
        boost_adjust_notify(0, CPUFREQ_ADJUST, &p);
        assert(p.min == 300000 && p.max == 1190400);

        sync_info[0].input_boost_min = 2265600;
        p.min = 300000; p.max = 1958400;
        boost_adjust_notify(0, CPUFREQ_ADJUST, &p);
        /* Model a later notifier imposing a stricter cap, not its full code. */
        cpufreq_verify_within_limits(&p, 0, 1190400);
        assert(p.min == 1190400 && p.max == 1190400);
        return 0;
}
'''
with tempfile.TemporaryDirectory(prefix='e470-boost-') as d:
    test = Path(d) / 'check.c'
    exe = Path(d) / 'check'
    test.write_text('\n'.join([
        stubs,
        function(header, 'static inline void cpufreq_verify_within_limits('),
        function(source, 'static int boost_adjust_notify('),
        function(source, 'static void do_input_boost('),
        function(source, 'static void cpuboost_input_event('),
        tests,
    ]))
    subprocess.run(['cc', '-std=c99', str(test), '-o', str(exe)], check=True)
    subprocess.run([str(exe)], check=True)
print('PASS: touch event rate limit, worker and boost policy ceiling (host test; no device)')

with tempfile.TemporaryDirectory(prefix='e470-boost-lab-') as d:
    test = Path(d) / 'input.c'
    exe = Path(d) / 'input'
    test.write_text(stubs + function(source, 'static void cpuboost_input_event(') + '''
int main(void) {
    input_boost_freq = 2265600; queue_available = 1;
    for (event_time=150000; event_time<3000000; event_time+=150000)
        cpuboost_input_event(0, 0, 0, 0);
    assert(submitted==0 && last_input_time==0);
    return 0;
}
''')
    subprocess.run(['cc','-std=c99','-DCONFIG_MACH_JACTIVESKT',str(test),'-o',str(exe)],check=True)
    subprocess.run([str(exe)],check=True)
print('PASS: E470S repeated input never queues forced CPU floors')
