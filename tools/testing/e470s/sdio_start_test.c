/* Simulate the SDIO core and board callbacks around the production functions. */
#define BCMLXSDMMC 1
#define BCM_REFERENCE(x) ((void)(x))
#define DHD_ERROR(args) ((void)0)
#define TRUE 1
#define FALSE 0
#define POWERUP_MAX_RETRY 2
#define WIFI_TURNON_DELAY 0
#define WIFI_TURNOFF_DELAY 100
#define POWERUP_WAIT_MS 80
#define DHD_REGISTRATION_TIMEOUT 120
#define EPROBE_DEFER 517
#define msecs_to_jiffies(x) (x)
#define OSL_SLEEP(ms) assert((ms) == 15)
struct semaphore { int count; };
struct sdio_func { int num; };
struct sdio_device_id { int device; };
struct wifi_platform_data { int cookie; };
struct platform_device { struct { void *platform_data; } dev; };
struct resource { int start, flags; };
typedef struct { int id, irq_num, intr_flags; struct wifi_platform_data *wifi_plat_data; } wifi_adapter_info_t;
static struct resource irq = {54, 4};
#define ASSERT assert
#define IORESOURCE_IRQ 0x400
#define IRQF_TRIGGER_MASK 0xf
static struct resource *platform_get_resource_byname(struct platform_device *dev, int type, const char *name)
{
    assert(dev && type == IORESOURCE_IRQ && name);
    return &irq;
}
static struct { int num_adapters; wifi_adapter_info_t adapters[3]; } board, *dhd_wifi_platdata = &board;
static struct semaphore dhd_registration_sem, *notify_semaphore;
static int notify_lock, dummy_sdmmc_driver, dhd_dpc_prio = -1, dhd_watchdog_prio = -1, dhd_deferred_tx;
static int wifi_plat_dev_probe_ret, post_init_count, exit_count;
static void wl_android_init(void) {}
static void wl_android_exit(void) { exit_count++; }
static void wl_android_post_init(void) { post_init_count++; }
static int dhd_wifi_platform_load_pcie(void) { return 0; }
static int dhd_wifi_platform_load_usb(void) { return 0; }
static int dummy_probe(struct sdio_func *, const struct sdio_device_id *);
enum failure { OK, REGISTER, POWER, DETECT, CHIP_TIMEOUT, DEFER_POWER, DEFER_DETECT,
               POWER_OFF, CARD_OUT, BUS, ATTACH };
static struct {
    enum failure fault;
    int target, remaining, registrations, unregistrations, waits, attach_waits, bus_unregs;
    int power[3], card[3], on[3], off[3], insert[3], eject[3], synchronous;
    int rollback_order[16], rollbacks;
} sim;

static void mutex_lock(int *lock) { assert(!*lock); *lock = 1; }
static void mutex_unlock(int *lock) { assert(*lock); *lock = 0; }
static void sema_init(struct semaphore *s, int n) { s->count = n; }
static void up(struct semaphore *s) { s->count++; }
static void signal_function(int num)
{
    struct sdio_func f = { num };
    dummy_probe(&f, NULL);
}
static int sdio_register_driver(int *driver)
{
    assert(notify_lock && notify_semaphore && driver == &dummy_sdmmc_driver);
    assert(sim.registrations == sim.unregistrations);
    if (sim.fault == REGISTER) return -EIO;
    sim.registrations++;
    if (sim.synchronous) signal_function(2);
    return 0;
}
static void sdio_unregister_driver(int *driver)
{
    assert(driver == &dummy_sdmmc_driver && notify_lock && notify_semaphore);
    assert(sim.registrations == ++sim.unregistrations);
}
static int wifi_platform_set_power(wifi_adapter_info_t *adapter, bool on, int delay)
{
    int id = adapter->id;
    assert(delay == (on ? WIFI_TURNON_DELAY : WIFI_TURNOFF_DELAY));
    if (on) {
        assert(notify_semaphore);
        sim.on[id]++;
        if (id == sim.target && sim.remaining && (sim.fault == POWER || sim.fault == DEFER_POWER || sim.fault == POWER_OFF)) {
            sim.remaining--;
            return sim.fault == DEFER_POWER ? -EPROBE_DEFER : -EIO;
        }
    } else {
        assert(!notify_semaphore);
        sim.off[id]++;
        sim.rollback_order[sim.rollbacks++] = id;
        if (id == sim.target && sim.fault == POWER_OFF) return -EBUSY;
    }
    sim.power[id] = on;
    return 0;
}
static int wifi_platform_bus_enumerate(wifi_adapter_info_t *adapter, bool present)
{
    int id = adapter->id;
    if (present) {
        assert(notify_semaphore && sim.power[id]);
        sim.insert[id]++;
        if (id == sim.target && sim.remaining && (sim.fault == DETECT || sim.fault == DEFER_DETECT || sim.fault == CARD_OUT)) {
            sim.remaining--;
            return sim.fault == DEFER_DETECT ? -EPROBE_DEFER : -EIO;
        }
        signal_function(1);
        if (id != sim.target || sim.fault != CHIP_TIMEOUT) signal_function(2);
    } else {
        assert(!notify_semaphore && !sim.power[id]);
        sim.eject[id]++;
        if (id == sim.target && sim.fault == CARD_OUT) return -EBUSY;
    }
    sim.card[id] = present;
    return 0;
}
static int down_timeout(struct semaphore *s, int timeout)
{
    if (s == &dhd_registration_sem) {
        assert(timeout == DHD_REGISTRATION_TIMEOUT && !notify_semaphore);
        sim.attach_waits++;
    } else {
        assert(timeout == POWERUP_WAIT_MS && s == notify_semaphore);
        sim.waits++;
    }
    if (!s->count) return -62;
    s->count--;
    return 0;
}
static int dhd_bus_register(void)
{
    assert(!notify_semaphore);
    if (sim.fault == BUS) return -EIO;
    if (sim.fault != ATTACH) up(&dhd_registration_sem);
    return 0;
}
static void dhd_bus_unregister(void) { sim.bus_unregs++; }

/* production functions */

static void setup(enum failure fault, int target, int remaining, int adapters)
{
    int i;
    assert(!notify_lock && !notify_semaphore && sim.registrations == sim.unregistrations);
    memset(&sim, 0, sizeof(sim));
    sim.fault = fault;
    sim.target = target;
    sim.remaining = remaining;
    board.num_adapters = adapters;
    for (i = 0; i < adapters; i++) board.adapters[i].id = i;
}
int main(void)
{
    struct semaphore first = {0}, second = {0};
    struct wifi_platform_data callbacks = {1};
    struct platform_device device = { .dev = { .platform_data = &callbacks } };
    setup(OK, 0, 0, 1);
    assert(sdio_func_reg_notify(NULL) == -EINVAL);
    sim.synchronous = 1;
    assert(!sdio_func_reg_notify(&first) && first.count == 1);
    assert(sdio_func_reg_notify(&second) == -EBUSY && notify_semaphore == &first);
    signal_function(1);
    assert(first.count == 1);
    signal_function(2);
    assert(first.count == 2 && !second.count);
    sdio_func_unreg_notify();
    sdio_func_unreg_notify();

    setup(REGISTER, 0, 1, 1);
    assert(dhd_wifi_platform_load_sdio() == -EIO && !sim.on[0] && !sim.off[0]);
    setup(POWER, 0, 1, 1);
    assert(!dhd_wifi_platform_load_sdio());
    assert(sim.on[0] == 2 && sim.off[0] == 1 && sim.waits == 1 && sim.insert[0] == 1 && !sim.eject[0]);
    setup(DETECT, 0, 1, 1);
    assert(!dhd_wifi_platform_load_sdio());
    assert(sim.on[0] == 2 && sim.waits == 1 && sim.insert[0] == 2 && sim.eject[0] == 1);
    setup(CHIP_TIMEOUT, 0, 1, 1);
    assert(dhd_wifi_platform_load_sdio() == -62 && sim.waits == POWERUP_MAX_RETRY + 1);
    assert(sim.waits == sim.eject[0] && !sim.attach_waits);
    setup(DEFER_POWER, 0, 2, 1);
    assert(dhd_wifi_platform_load_sdio() == -EPROBE_DEFER && sim.on[0] == 1 && !sim.insert[0]);
    setup(DEFER_DETECT, 0, 2, 1);
    assert(dhd_wifi_platform_load_sdio() == -EPROBE_DEFER && sim.on[0] == 1 && sim.eject[0] == 1 && !sim.waits);
    setup(POWER_OFF, 0, 2, 1);
    assert(dhd_wifi_platform_load_sdio() == -EBUSY && sim.on[0] == 1 && !sim.waits);
    setup(CARD_OUT, 0, 2, 1);
    assert(dhd_wifi_platform_load_sdio() == -EBUSY && sim.eject[0] == 1 && !sim.waits);
    setup(DEFER_DETECT, 1, 2, 3);
    assert(dhd_wifi_platform_load_sdio() == -EPROBE_DEFER);
    assert(!sim.card[0] && !sim.power[0] && !sim.on[2] && !sim.off[2] && !sim.eject[2]);
    setup(BUS, 0, 1, 2);
    assert(dhd_wifi_platform_load_sdio() == -EIO && !sim.bus_unregs && !sim.attach_waits);
    assert(sim.rollbacks == 2 && sim.rollback_order[0] == 1 && sim.rollback_order[1] == 0);
    setup(ATTACH, 0, 1, 1);
    assert(dhd_wifi_platform_load_sdio() == -62 && sim.bus_unregs == 1 && !sim.card[0]);
    setup(OK, 0, 0, 1);
    assert(!wifi_plat_dev_drv_probe(&device) && sim.waits == 1 && sim.attach_waits == 1);
    assert(board.adapters[0].wifi_plat_data == &callbacks && board.adapters[0].irq_num == 54);
    assert(board.adapters[0].intr_flags == 4 && post_init_count == 1 && !exit_count);
    assert(sim.card[0] && sim.power[0] && !sim.off[0] && !notify_semaphore && !notify_lock);
    setup(DEFER_POWER, 0, 1, 1);
    assert(wifi_plat_dev_drv_probe(&device) == -EPROBE_DEFER && wifi_plat_dev_probe_ret == -EPROBE_DEFER);
    assert(post_init_count == 1 && exit_count == 1 && !sim.card[0] && !notify_semaphore);
    return 0;
}
