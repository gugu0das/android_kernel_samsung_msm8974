/* Exercise the kernel driver as compiled, using simulated E470S peripherals. */
#include <assert.h>
#include <errno.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define CONFIG_PM_SLEEP 1
#define IRQF_TRIGGER_RISING 1
#define IRQF_TRIGGER_FALLING 2
#define IRQ_HANDLED 1
#define GPIOF_IN 1
#define GPIOF_OUT_INIT_LOW 0
#define GPIOF_OUT_INIT_HIGH 2
#define KEY_MEDIA 226
#define KEY_VOLUMEUP 115
#define KEY_VOLUMEDOWN 114
#define EV_KEY 1
#define BUS_HOST 0x19
#define P_MUX4_1_3 0x23
#define GFP_KERNEL 0
#define WQ_FREEZABLE 1
#define THIS_MODULE NULL
#define PTR_ERR(p) ((int)(intptr_t)(p))
#define IS_ERR(p) ((uintptr_t)(p) >= (uintptr_t)-4095)
#define dev_dbg(dev, fmt, ...) ((void)0)
#define container_of(p,t,m) ((t *)((char *)(p) - offsetof(t, m)))
#define to_delayed_work(p) container_of(p, struct delayed_work, work)
#define INIT_DELAYED_WORK(d,fn) ((d)->work.fnptr = (fn))
#define msecs_to_jiffies(ms) (ms)
#define time_before(a,b) ((long)((a)-(b))<0)
#define SIMPLE_DEV_PM_OPS(name,s,r) struct pm_ops name = {s,r}
#define MODULE_DEVICE_TABLE(a,b)
#define MODULE_LICENSE(s)
#define module_platform_driver(d) static void *driver_used __attribute__((used)) = &(d)
typedef int irqreturn_t;
typedef int atomic_t;
static int atomic_read(atomic_t *p) { return *p; }
static void atomic_inc(atomic_t *p) { ++*p; }
enum of_gpio_flags { OF_GPIO_ACTIVE_LOW = 1 };
struct device { void *of_node, *data; bool wake; };
struct platform_device { struct device dev; };
struct input_dev { const char *name; struct { int bustype; } id; };
struct qpnp_vadc_chip { int unused; };
struct qpnp_vadc_result { long long physical; };
struct switch_dev { const char *name; int state; };
struct work_struct { void (*fnptr)(struct work_struct *); };
struct delayed_work { struct work_struct work; bool pending; unsigned long when; };
struct workqueue_struct { int unused; };
struct pm_ops { int (*suspend)(struct device *); int (*resume)(struct device *); };
struct of_device_id { const char *compatible; };
struct platform_driver { int (*probe)(struct platform_device *);
	struct { const char *name; void *owner; const struct of_device_id *of_match_table;
	struct pm_ops *pm; } driver; };

static unsigned long jiffies;
static struct qpnp_vadc_chip adc;
static struct workqueue_struct queue;
static struct input_dev input;
static int pins[80], taken[80], wakes[80];
static int inputs, switches, queues, irqs, fail_step, step, wake_fail;
static int raw_error, reads, down, up, last_code, change_after, change_pin;
static long long raw_uv;
static bool missing_sample;
static int (*handlers[80])(int, void *);
static void *cookies[80];
static struct { void (*action)(void *); void *arg; } resources[24];
static int used;
static bool fail_now(void) { return ++step == fail_step; }
static void remember(void (*fn)(void *), void *arg)
{
	assert(used < 24); resources[used].action=fn; resources[used++].arg=arg;
}
static void unwind(void)
{
	while (used) { --used; resources[used].action(resources[used].arg); }
}
static void *devm_kzalloc(struct device *dev, size_t n, int flags)
{
	void *p;
	if (fail_now()) return NULL;
	p = calloc(1, n); assert(p); remember(free, p); return p;
}
static struct qpnp_vadc_chip *qpnp_get_vadc(struct device *dev, const char *name)
{
	assert(!strcmp(name,"earjack")); return fail_now() ? (void *)(intptr_t)-517 : &adc;
}
static int of_get_named_gpio_flags(void *np, const char *name, int i, enum of_gpio_flags *f)
{
	assert(!i); *f = 0;
	if (fail_now()) return -517;
	if (!strcmp(name, "detect-gpios")) { *f = OF_GPIO_ACTIVE_LOW; return 22; }
	if (!strcmp(name, "enable-gpios")) return 23;
	if (!strcmp(name, "micbias-gpios")) return 34;
	assert(!strcmp(name, "button-gpios")); return 76;
}
static void free_pin(void *p) { int i=(intptr_t)p; assert(taken[i]); taken[i]=0; }
static int devm_gpio_request_one(struct device *dev, int gpio, int init, const char *name)
{
	if (fail_now()) return -EBUSY;
	assert(!taken[gpio]); taken[gpio]=1;
	if (init != GPIOF_IN) pins[gpio]=(init==GPIOF_OUT_INIT_HIGH);
	remember(free_pin,(void *)(intptr_t)gpio); return 0;
}
static int gpio_to_irq(int pin) { return fail_now() ? -EINVAL : pin; }
static int gpio_get_value_cansleep(int pin) { assert(taken[pin]); return pins[pin]; }
static void gpio_set_value_cansleep(int pin, int v) { assert(taken[pin]); pins[pin]=v; }
static void irq_edge(int pin, int value)
{
	pins[pin]=value;
	assert(handlers[pin]); assert(handlers[pin](pin,cookies[pin])==IRQ_HANDLED);
}
static int qpnp_vadc_read(struct qpnp_vadc_chip *v, int ch, struct qpnp_vadc_result *r)
{
	assert(v==&adc && ch==P_MUX4_1_3 && pins[34]); ++reads;
	if (reads==change_after) irq_edge(change_pin,!pins[change_pin]);
	if (raw_error) return raw_error;
	if (!missing_sample) r->physical=raw_uv;
	return 0;
}
static void input_gone(void *p) { assert(inputs==1); inputs=0; }
static struct input_dev *devm_input_allocate_device(struct device *d)
{ return fail_now() ? NULL : &input; }
static int input_register_device(struct input_dev *d)
{
	if (fail_now()) return -ENOMEM;
	++inputs; remember(input_gone,d); return 0;
}
static void input_set_capability(struct input_dev *d, int type, int code)
{ assert(type==EV_KEY && (code==KEY_MEDIA || code==KEY_VOLUMEUP || code==KEY_VOLUMEDOWN)); }
static void input_report_key(struct input_dev *d, int code, int press)
{
	assert(inputs && code);
	if (press) { assert(down==up); ++down; last_code=code; }
	else { assert(down==up+1 && code==last_code); ++up; }
}
static void input_sync(struct input_dev *d) { assert(inputs); }
static int switch_dev_register(struct switch_dev *s)
{ if (fail_now()) return -EBUSY; ++switches; return 0; }
static void switch_dev_unregister(struct switch_dev *s) { assert(switches>0); --switches; }
static void switch_set_state(struct switch_dev *s,int v)
{ assert(switches>0); s->state=v; }
static struct workqueue_struct *alloc_ordered_workqueue(const char *n,int flags)
{ assert(flags==WQ_FREEZABLE); if (fail_now()) return NULL; ++queues; return &queue; }
static void destroy_workqueue(struct workqueue_struct *q) { assert(queues==1 && !irqs); --queues; }
static void mod_delayed_work(struct workqueue_struct *q,struct delayed_work *w,int delay)
{ assert(queues); w->pending=true; w->when=jiffies+delay; }
static void queue_delayed_work(struct workqueue_struct *q,struct delayed_work *w,int delay)
{ if (!w->pending) mod_delayed_work(q,w,delay); }
static void cancel_delayed_work_sync(struct delayed_work *w) { w->pending=false; }
static void run(struct delayed_work *w)
{
	assert(w->pending); if (jiffies<w->when) jiffies=w->when;
	w->pending=false; w->work.fnptr(&w->work);
}
static void msleep(int ms) { jiffies+=ms; }
static void usleep_range(int lo,int hi) { jiffies+=lo/1000; }
static int device_init_wakeup(struct device *d,bool b)
{ if (b && fail_now()) return -ENOMEM; d->wake=b; return 0; }
static void pm_wakeup_event(struct device *d,int ms) { assert(d->wake && ms>0); }
static bool device_may_wakeup(struct device *d) { return d->wake; }
static int enable_irq_wake(int irq)
{ if (wake_fail==irq) return -EIO; assert(!wakes[irq]); wakes[irq]=1; return 0; }
static void disable_irq_wake(int irq) { assert(wakes[irq]); wakes[irq]=0; }
static int devm_add_action(struct device *d,void (*fn)(void *),void *p)
{ if (fail_now()) return -ENOMEM; remember(fn,p); return 0; }
static void free_irq_stub(void *p)
{ int irq=(intptr_t)p; assert(handlers[irq]); handlers[irq]=NULL; --irqs; }
static int devm_request_irq(struct device *d,int irq,int (*fn)(int,void *),int flags,
			    const char *name,void *cookie)
{
	if (fail_now()) return -EBUSY;
	assert(flags==3 && !handlers[irq]); handlers[irq]=fn; cookies[irq]=cookie; ++irqs;
	remember(free_irq_stub,(void *)(intptr_t)irq); return 0;
}
static void platform_set_drvdata(struct platform_device *p,void *v) { p->dev.data=v; }
static void *dev_get_drvdata(struct device *d) { return d->data; }

#include "r03_driver.c"

static void boundaries(void)
{
	static const int limits[]={3,936,2400,9999};
	static const int buttons[][2]={{-1,0},{0,KEY_MEDIA},{162,KEY_MEDIA},{163,KEY_VOLUMEUP},
		{325,KEY_VOLUMEUP},{326,KEY_VOLUMEDOWN},{645,KEY_VOLUMEDOWN},{646,0}};
	unsigned int hits[ZONE_COUNT]={};
	int i,j;
	for (i=0;i<4;i++) {
		int mv;
		for (mv=(i?limits[i-1]+1:0);mv<=limits[i];mv++) {
			memset(hits,0,sizeof(hits));
			for (j=0;j<10;j++) assert(!record_sample(mv,hits));
			assert(record_sample(mv,hits)==(i<2?HEADPHONE:HEADSET_MIC));
		}
	}
	memset(hits,0,sizeof(hits));
	for (i=0;i<40;i++) assert(!record_sample(limits[i%4],hits));
	assert(record_sample(936,hits)==HEADPHONE);
	for (i=0;i<sizeof(buttons)/sizeof(buttons[0]);i++)
		assert(button_code(buttons[i][0])==buttons[i][1]);
}
static void probe_failure_paths(int steps)
{
	int i,j;
	for (i=1;i<=steps;i++) {
		struct platform_device p={};
		step=0; fail_step=i;
		assert(e470s_headset_probe(&p)<0); unwind();
		assert(!inputs && !switches && !queues && !irqs && !p.dev.wake);
		for (j=0;j<80;j++) assert(!taken[j] && !wakes[j]);
	}
}
int main(void)
{
	struct platform_device p={};
	struct e470s_headset *jack;
	int probe_steps, count;
	boundaries();
	pins[22]=1;
	assert(!e470s_headset_probe(&p)); probe_steps=step; jack=p.dev.data;
	run(&jack->detect_work);
	assert(!jack->h2w.state && !reads && pins[23]);
	irq_edge(22,0); raw_uv=936999; run(&jack->detect_work);
	assert(jack->h2w.state==HEADPHONE && !pins[34] && reads==11);
	irq_edge(22,1); run(&jack->detect_work);
	irq_edge(22,0); raw_uv=937000; run(&jack->detect_work);
	assert(jack->h2w.state==HEADSET_MIC && pins[34]);
	irq_edge(76,1); raw_uv=325000; run(&jack->button_work); assert(!down);
	irq_edge(76,0); run(&jack->button_work); jiffies+=1000;
	irq_edge(76,1); run(&jack->button_work);
	assert(jack->pressed==KEY_VOLUMEUP && jack->send_end.state && down==1);
	irq_edge(22,1); run(&jack->detect_work);
	assert(!jack->pressed && !jack->send_end.state && !pins[34] && up==1);
	irq_edge(76,0); run(&jack->button_work);
	irq_edge(22,0); raw_error=-EIO; count=reads; run(&jack->detect_work);
	assert(reads-count==3 && !jack->h2w.state && !pins[34]);
	raw_error=0; missing_sample=true; count=reads;
	irq_edge(22,0); run(&jack->detect_work);
	assert(reads-count==3 && !jack->h2w.state && !pins[34]);
	missing_sample=false; raw_uv=1200000; change_after=reads+11; change_pin=22;
	irq_edge(22,0); run(&jack->detect_work);
	assert(!jack->h2w.state && !pins[34]); run(&jack->detect_work);
	irq_edge(22,0); run(&jack->detect_work); jiffies+=1000;
	assert(jack->h2w.state==HEADSET_MIC); raw_uv=100000;
	irq_edge(76,1); change_after=reads+1; change_pin=76; run(&jack->button_work);
	assert(!jack->pressed && !jack->send_end.state); run(&jack->button_work);
	wake_fail=76; assert(e470s_headset_suspend(&p.dev)==-EIO && !wakes[22]);
	wake_fail=0; assert(!e470s_headset_suspend(&p.dev) && wakes[22] && wakes[76]);
	p.dev.wake=false; /* Roll back the IRQs armed at suspend even if policy changed. */
	assert(!e470s_headset_resume(&p.dev) && !wakes[22] && !wakes[76]);
	p.dev.wake=true;
	count=reads; run(&jack->detect_work); run(&jack->button_work);
	assert(reads==count && jack->h2w.state==HEADSET_MIC);
	irq_edge(76,1); run(&jack->button_work); assert(jack->pressed==KEY_MEDIA);
	unwind();
	assert(!pins[23] && !pins[34] && !inputs && !switches && !queues && !irqs && down==up);
	probe_failure_paths(probe_steps);
	printf("PASS r03: 10000 jack levels, four detection zones, button boundaries, insert/remove, ADC error and edge races, wake rollback, resume/unbind, %d probe failure steps\n",probe_steps);
	return 0;
}
