#!/usr/bin/env python3
"""Exercise the compiled production decision code with synthetic topology and clocks."""
from pathlib import Path
import subprocess
import tempfile

root = Path(__file__).resolve().parents[3]
source = (root/'drivers/cpufreq/e470s_steps.c').read_text()
source = '\n'.join(s for s in source.splitlines() if not s.startswith('#include'))
source = source[:source.index("static int set_profile(")]
stubs = r'''
#include <assert.h>
#include <stdbool.h>
#include <string.h>
#include <stdio.h>
#include <stdint.h>
#include <sys/types.h>
#define NR_CPUS 4
#define E470S_NORMAL_KHZ 2572800U
#define E470S_PEAK_KHZ 2803200U
#define CPUFREQ_ENTRY_INVALID (~0U)
#define CPUFREQ_TABLE_END (~1U)
typedef int64_t s64;
struct cpufreq_frequency_table {unsigned frequency;};
struct cpufreq_policy {unsigned cpu,cpus,cur;struct {unsigned max;} user_policy;};
static struct cpufreq_policy policy;
static unsigned int siblings = 1, runnable = 1;
static s64 time_ms;
static const char *group = "/foreground";
struct task {int pid,mm,flags;} task = {123,1,0};
#define current (&task)
#define PF_KTHREAD 8
struct css {void *cgroup;} css;
#define task_subsys_state(t,s) (&css)
static int cgroup_path(void *c,char *buf,unsigned len) {return snprintf(buf,len,"%s",group) >= (int)len ? -1 : 0;}
#define rcu_read_lock() ((void)0)
#define rcu_read_unlock() ((void)0)
#define DEFINE_PER_CPU(type, name) type name[NR_CPUS]
#define DEFINE_SPINLOCK(name) int name
#define spin_lock_irqsave(lock,flags) ((void)(lock),(flags)=0)
#define spin_unlock_irqrestore(lock,flags) ((void)(lock),(void)(flags))
#define per_cpu(var,cpu) var[cpu]
#define min(a,b) ((a)<(b)?(a):(b))
#define max_t(t,a,b) max((t)(a),(t)(b))
#define jiffies time_ms
#define DEFINE_TIMER(v,f,a,b) void (*v)(unsigned long)=f
#define mod_timer(timer,when) ((void)(timer),(void)(when))
#define max(a,b) ((a)>(b)?(a):(b))
#define for_each_online_cpu(cpu) for(cpu=0;cpu<NR_CPUS;cpu++)
#define for_each_possible_cpu(cpu) for_each_online_cpu(cpu)
#define ktime_get_boottime() time_ms
#define ktime_to_ms(t) (t)
#define nr_running() runnable
#define smp_processor_id() (policy.cpu)
#define cpumask_weight(mask) siblings
struct work_struct {void (*fn)(struct work_struct *);};
#define DECLARE_WORK(var,fn) struct work_struct var={fn}
#define DECLARE_DELAYED_WORK(var,fn) DECLARE_WORK(var,fn)
#define msecs_to_jiffies(x) (x)
#define schedule_work(work) ((void)(work))
#define schedule_delayed_work(work,time) ((void)(work),(void)(time))
#define cpufreq_update_policy(cpu) ((void)(cpu))
'''
test = r'''
static struct cpufreq_frequency_table table[] = {
 {300000},{1958400},{2035200},{2112000},{2188800},{2265600},
 {2342400},{2419200},{2496000},{2572800},{2649600},{2726400},{2803200},
 {CPUFREQ_TABLE_END}
};
static void fresh(void) {
 e470s_step_thermal(true,1000); e470s_step_battery(true,5000); e470s_step_soc(true);
}
static unsigned int sample(void) {
 unsigned int cap,want;time_ms+=20;
 cap=min(policy.user_policy.max,e470s_step_limit(0));
 want=e470s_step_target(&policy,table,min(2803200U,cap),3200000U,20000);
 cap=min(policy.user_policy.max,e470s_step_limit(0));
 policy.cur=min(want,cap);return policy.cur;
}
static void start(void) {
 policy=(struct cpufreq_policy){0,1,2572800,{2803200}};
 group="/foreground";siblings=runnable=1;
 e470s_step_panel(true); e470s_step_clock(true); fresh();
}
static void bounded(void) {
 unsigned i;for(i=0;i<16;i++)assert(sample()<=E470S_NORMAL_KHZ);
}
int main(void) {
 unsigned int i,prev,next,visits=0,spent;
 start();
 policy.cur=1958400;
 for(i=2;i<=9;i++)assert(sample()==table[i].frequency);
 fresh();
 prev=policy.cur;
 for(i=0;i<25;i++){
  next=sample();
  if(next>prev){assert(next-prev==76800);visits++;}
  prev=next;
  if(next==2803200)break;
 }
 assert(visits==3 && next==2803200); spent=reserved_ms;
 policy.user_policy.max=1958400; assert(sample()<=1958400);
 e470s_step_topology_change();
 time_ms+=500; expire_clock(0); assert(e470s_step_limit(0)<=E470S_NORMAL_KHZ);
 assert(policy.user_policy.max==1958400 && reserved_ms==spent);
 start();e470s_step_clock(false);bounded();
 start();group="/background";bounded();
 start();siblings=2;bounded();
 start();runnable=2;bounded();
 start();e470s_step_panel(false);bounded();
 start();e470s_step_thermal(false,0);bounded();
 start();e470s_step_battery(false,0);bounded();
 start();e470s_step_soc(false);bounded();
 start();time_ms+=1100;bounded();
 start();for(i=0;i<200;i++){policy.user_policy.max=2265600;assert(sample()<=2265600);}
 start();policy.cur=2572800;
 /* Keep workload continuously hot and observations fresh over a full window. */
 unsigned int peaks=0,window_peaks=0;bool at_peak=false;
 s64 previous_window=window_end;
 for(i=0;i<2900;i++){
  fresh(); next=sample();
  if (window_end!=previous_window){window_peaks=0; previous_window=window_end;}
  if(next==2803200 && !at_peak){peaks++;window_peaks++;}
  assert(window_peaks<=WINDOW_BUDGET_MS/PEAK_LEASE_MS);
  at_peak=next==2803200;
  assert(reserved_ms<=WINDOW_BUDGET_MS);
  expire_clock(0);
 }
 assert(peaks>0);
 e470s_step_topology_change();start();profile=1;
 for(i=0;i<100;i++){fresh();assert(sample()<=2649600);}
 assert(policy.cur==2649600);
 e470s_step_topology_change();start();profile=0;bounded();
 printf("PASS real OPP ramp, 2803200 reachable, competing loads, user caps, "
        "missing sensors, expiry, topology, cooldown and budget (%u bursts in replay)\n",peaks);
 return 0;
}
'''
with tempfile.TemporaryDirectory() as d:
    exe = Path(d)/'steps'
    subprocess.run(['cc','-std=c99','-Wall','-Werror','-x','c','-','-o',exe],
                   input=stubs+source+test,text=True,check=True)
    subprocess.run([exe],check=True)

driver = (root/'arch/arm/mach-msm/cpufreq.c').read_text()
begin = driver.index('static int e470s_expand_steps')
end = driver.index('\n#endif',begin)
expand = r'''
#include <stdint.h>
#include <string.h>
#include <assert.h>
typedef uint32_t u32;
#define ARRAY_SIZE(a) (sizeof(a)/sizeof((a)[0]))
#define nr_cpu_ids 4
#define for_each_possible_cpu(i) for(i=0;i<4;i++)
unsigned long limits[4]={2803200000UL,2803200000UL,2803200000UL,2803200000UL};
unsigned long *cpu_clk[4]={limits,limits+1,limits+2,limits+3};
static unsigned long clk_round_rate(unsigned long *c,unsigned long hz) {return hz>*c ? *c:hz;}
''' + driver[begin:end] + r'''
int main(void) {
 const u32 orig[]={1958400,1728000,7102,2265600,1728000,7102};
 u32 rows[15];int i,first=0;
 memcpy(rows,orig,sizeof(orig));assert(e470s_expand_steps(rows,2,&first)==5 && first==1);
 for(i=0;i<5;i++) {
   assert(rows[i*3]==1958400+i*76800);
   assert(rows[i*3+1]==1728000 && rows[i*3+2]==7102);
 }
 memcpy(rows,orig,sizeof(orig));limits[3]=2112000000UL;
 assert(e470s_expand_steps(rows,2,&first)==4 && rows[9]==2265600);
 memcpy(rows,orig,sizeof(orig));limits[3]=1958400000UL;
 assert(e470s_expand_steps(rows,2,&first)==2 && !memcmp(rows,orig,sizeof(orig)));
 memcpy(rows,orig,sizeof(orig));rows[5]++;assert(e470s_expand_steps(rows,2,&first)==2);
 return 0;
}
'''
with tempfile.TemporaryDirectory() as d:
    exe = Path(d)/'table'
    subprocess.run(['cc','-std=c99','-Wall','-Werror','-xc','-','-o',exe],
                   input=expand,text=True,check=True)
    subprocess.run([exe],check=True)
print('PASS three intermediate OPPs, partial PVS support, unequal bus votes and table boundaries')
