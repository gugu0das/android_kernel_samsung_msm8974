/* Exercise the production host entry point with DMA, IRQ and scheduler stubs. */
typedef unsigned int u32;
typedef int wait_queue_head_t;
typedef int spinlock_t;
struct task_struct { int unused; };
struct device { int unused; };
struct dsi_buf { char *start, *end, *data; unsigned long dmap; int size, len, read_cnt; };
struct mdss_hw { void *ptr; void *irq_info; };
struct mdss_util { int (*register_irq)(struct mdss_hw *); };
struct mdss_dsi_ctrl_pdata {
	int dma_comp, mdp_comp, video_comp, dynamic_comp, bta_comp;
	int irq_lock, mdp_lock, mutex, cmd_mutex, clk_lane_mutex;
	int dsi_irq_line, ndx, panel_mode;
	struct { struct { int pdest; struct { int mode; } mipi; } panel_info; } panel_data;
	struct mdss_hw *dsi_hw;
	struct mdss_util *mdss_util;
	struct dsi_buf tx_buf, rx_buf, status_buf;
	int (*cmdlist_commit)(void);
};

#define DISPLAY_1 0
#define DSI_CTRL_0 0
#define DSI_CTRL_1 1
#define SZ_4K 4096
#define GFP_KERNEL 0
#define pr_err(...) ((void)0)
#define pr_debug(...) ((void)0)
#define DEFINE_MUTEX(n) int n = 1
#define __SPIN_LOCK_UNLOCKED(n) 1
#define __WAIT_QUEUE_HEAD_INITIALIZER(n) 1
#define PTR_ERR(ptr) ((int)(long)(ptr))
#define IS_ERR(ptr) ((unsigned long)(ptr) >= (unsigned long)-4095)
static void init_completion(int *p) { *p = 1; }
static void spin_lock_init(int *p) { *p = 1; }
static void mutex_init(int *p) { *p = 1; }
static void mutex_lock(int *p) { assert((*p)++ == 1); }
static void mutex_unlock(int *p) { assert((*p)-- == 2); }
#define spin_lock mutex_lock
#define spin_unlock mutex_unlock
static int irqs, wakes, starts, fail_dma, fail_thread, fail_irq, requests;
static int count_alloc, count_free, dma_live[6];
static char storage[6][SZ_4K] __attribute__((aligned(8)));
static struct device device;
static struct mdss_hw mdss_dsi0_hw, mdss_dsi1_hw;
static struct mdss_dsi_ctrl_pdata *ctrl_list[2];

static char *dma_alloc_writecombine(struct device *dev, int size, unsigned long *dma, int flags)
{
	int i;
	assert(dev == &device && size == SZ_4K && flags == GFP_KERNEL);
	if (++requests == fail_dma)
		return NULL;
	for (i = 0; i < 6; i++) {
		if (!dma_live[i]) {
			dma_live[i] = 1;
			*dma = 0x8000 + i * SZ_4K;
			count_alloc++;
			return storage[i];
		}
	}
	assert(0);
	return NULL;
}

static void dma_free_writecombine(struct device *dev, int size, char *start, unsigned long dma)
{
	unsigned i = (dma - 0x8000) / SZ_4K;
	assert(dev == &device && i < 6 && start == storage[i] && size == SZ_4K);
	assert(dma == 0x8000 + i * SZ_4K && dma_live[i] == 1);
	dma_live[i] = 0;
	count_free++;
}
static int mdss_dsi_cmdlist_commit(void) { return 0; }
static void *mdss_intr_line(void) { return &irqs; }
static void wake_up(int *queue) { assert(*queue == 1); wakes++; }

/* PRODUCTION FUNCTIONS */

static int dsi_event_thread(void *p) { assert(0); return -1; }
static struct task_struct *kthread_run(int (*fn)(void *), void *p, const char *name)
{
	static struct task_struct worker;
	assert(fn == dsi_event_thread && p == &dsi_event && dsi_mtx == 2);
	starts++;
	return fail_thread ? (struct task_struct *)(long)-ENOMEM : &worker;
}
static int register_irq(struct mdss_hw *hw)
{
	struct mdss_dsi_ctrl_pdata *c = hw->ptr;
	assert(c && c->dsi_hw == hw && c->panel_mode == 8);
	assert(hw->irq_info == mdss_intr_line());
	assert(c->cmdlist_commit == mdss_dsi_cmdlist_commit && dsi_event.started);
	assert(c->dma_comp && c->mdp_comp && c->video_comp && c->dynamic_comp && c->bta_comp);
	assert(c->irq_lock && c->mdp_lock && c->mutex && c->cmd_mutex && c->clk_lane_mutex);
	assert(c->tx_buf.start && c->rx_buf.start && c->status_buf.start);
	irqs++;
	if (fail_irq)
		return -EIO;
	/* A shared interrupt can arrive even if the worker has not run yet. */
	dsi_send_events(c, 1, 7);
	return 0;
}
static struct mdss_util util = { register_irq };

int main(void)
{
	struct mdss_dsi_ctrl_pdata c[2] = { {0}, {0} };
	int i;
	for (i = 0; i < 2; i++) {
		c[i].mdss_util = &util;
		c[i].panel_data.panel_info.pdest = i;
		c[i].panel_data.panel_info.mipi.mode = 8;
	}
	for (i = 1; i <= 3; i++) {
		requests = 0;
		fail_dma = i;
		assert(mdss_dsi_ctrl_init(&device, &c[0]) == -ENOMEM);
		assert(!c[0].tx_buf.start && !c[0].rx_buf.start && !c[0].status_buf.start);
		assert(!starts && !irqs && !ctrl_list[0] && count_free == count_alloc);
	}
	fail_dma = 0;
	fail_thread = 1;
	assert(mdss_dsi_ctrl_init(&device, &c[0]) == -ENOMEM);
	assert(starts == 1 && !irqs && !dsi_event.started && count_free == count_alloc);
	fail_thread = 0;
	fail_irq = 1;
	assert(mdss_dsi_ctrl_init(&device, &c[0]) == -EIO);
	assert(starts == 2 && irqs == 1 && !ctrl_list[0] && !mdss_dsi0_hw.ptr);
	assert(!wakes && count_free == count_alloc);
	fail_irq = 0;
	for (i = 0; i < 2; i++) {
		assert(!mdss_dsi_ctrl_init(&device, &c[i]));
		assert(ctrl_list[i] == &c[i] && c[i].ndx == i);
		assert(dsi_event.todo_list[i].ctrl == &c[i] && dsi_event.todo_list[i].arg == 7);
	}
	assert(starts == 2 && irqs == 3 && wakes == 2 && count_alloc - count_free == 6);
	assert(dsi_event.event_pndx == 2 && dsi_event.event_gndx == 0);
	return 0;
}
