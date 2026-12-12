#!/usr/bin/env python3
"""Compile the driver's actual C functions with deterministic host-side bus stubs."""
import os
from pathlib import Path
import re
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[3]


def function(path, name):
    src = (ROOT / path).read_text()
    start = re.search(r"^[a-zA-Z_][^;\n]*\b" + name + r"\([^;{}]*\)\s*\{", src, re.M).start()
    return src[start:src.index("\n}", start) + 2]


def check(label, prelude, functions, test, arm_display=False):
    with tempfile.TemporaryDirectory() as directory:
        c = Path(directory, "test.c")
        exe = Path(directory, "test")
        body = prelude + "\n" + "\n".join(function(*args) for args in functions) + "\n" + test
        c.write_text("#include <assert.h>\n#include <stdbool.h>\n#include <errno.h>\n"
                     "#include <stddef.h>\n#include <string.h>\n" + body)
        subprocess.run([os.getenv("CC", "cc"), "-std=gnu99", "-Wall", "-Werror",
                        str(c), "-o", str(exe)], check=True)
        subprocess.run([str(exe)], check=True)
        print("PASS", label)
        if arm_display and os.getenv("E470S_ARM_DISPLAY") == "1":
            from arm_display_test import run
            run(directory, body)
            print("PASS ARMv7", label)


panel = "drivers/video/msm/mdss/mdss_dsi_panel.c"
check("panel cold start, handoff, power-down and every GPIO failure", """
#define CTRL_STATE_PANEL_INIT 1
struct mdss_dsi_ctrl_pdata {
    int disp_en_gpio, bklt_en_gpio, rst_gpio, mode_gpio, ctrl_state;
    bool jactive_gpios_owned;
    struct { struct { bool cont_splash_enabled; } panel_info; } panel_data;
};
static int fail, events[20], n;
static int mdss_dsi_request_gpios(void *p) { events[n++] = 90; return fail == 90 ? -5 : 0; }
static void msleep(int t) { assert(t == 20); events[n++] = 20; }
static int gpio_direction_output(int id, int v) { assert(v == 1); events[n++] = id; return fail == id ? -5 : 0; }
static void gpio_set_value_cansleep(int id, int v) { assert(v == 0); events[n++] = -id; }
static void gpio_free(int id) { events[n++] = 100 + id; }
static bool gpio_is_valid(int id) { return id >= 0; }
""", [(panel, "jactive_panel_reset")], """
int main(void) {
    struct mdss_dsi_ctrl_pdata c = { .disp_en_gpio=1, .bklt_en_gpio=2, .rst_gpio=3, .mode_gpio=-1, .ctrl_state=1 };
    const int cold[] = {90,20,1,2,20,3,20}, off[] = {-3,20,-2,-1,103,102,101};
    assert(jactive_panel_reset(&c, 1)==0 && n==7 && !memcmp(events,cold,sizeof(cold)) && !c.ctrl_state);
    n=0; assert(jactive_panel_reset(&c,0)==0 && n==7 && !memcmp(events,off,sizeof(off)));
    n=0; c.panel_data.panel_info.cont_splash_enabled=true;
    assert(jactive_panel_reset(&c,1)==0 && n==1 && events[0]==90);
    assert(!jactive_panel_reset(&c,1) && n==1);
    assert(!jactive_panel_reset(&c,0));
    c.panel_data.panel_info.cont_splash_enabled=false;
    for (fail=1;fail<=3;fail++) {
        n=0; assert(jactive_panel_reset(&c,1)==-5);
        assert(events[n-3]==103 && events[n-2]==102 && events[n-1]==101);
        if(fail==3) assert(events[n-5]==-2 && events[n-4]==-1);
        n=0; assert(!jactive_panel_reset(&c,0) && !n);
    }
    n=0; fail=90; assert(jactive_panel_reset(&c,1)==-5 && n==1);
    return 0;
}
""")

power = "drivers/power/"
check("MAX17048 SDI conversion, generic voltage-only mode, MAX77803 state map and I2C errors", """
enum power_supply_property {POWER_SUPPLY_PROP_VOLTAGE_NOW,POWER_SUPPLY_PROP_CAPACITY,POWER_SUPPLY_PROP_ONLINE,POWER_SUPPLY_PROP_STATUS};
enum {POWER_SUPPLY_STATUS_UNKNOWN,POWER_SUPPLY_STATUS_CHARGING,POWER_SUPPLY_STATUS_DISCHARGING,POWER_SUPPLY_STATUS_NOT_CHARGING,POWER_SUPPLY_STATUS_FULL};
struct power_supply {int num_properties;};
union power_supply_propval {int intval;};
struct max17048_chip {void *client; struct power_supply supply;};
struct max77803_monitor {struct power_supply supply; void *client;};
static int max17048_properties[2], raw, reg_seen;
#define ARRAY_SIZE(x) (sizeof(x)/sizeof((x)[0]))
#define container_of(p,t,m) ((t*)((char*)(p)-offsetof(t,m)))
#define min(a,b) ((a)<(b)?(a):(b))
#define MAX17048_SOC 0x04
#define MAX17048_VCELL 0x02
#define MAX77803_INT_OK 0xb2
#define MAX77803_DETAILS_01 0xb4
#define MAX77803_CHGIN_OK 64
static int mock_read(void *client, int reg){reg_seen=reg;return raw;}
#define i2c_smbus_read_word_swapped mock_read
#define i2c_smbus_read_byte_data mock_read
""", [(power + "max17048_battery.c", "max17048_get_property"),
      (power + "max77803_monitor.c", "max77803_charge_state"),
      (power + "max77803_monitor.c", "max77803_monitor_get")], """
int main(void){
    struct max17048_chip g={.supply={2}}; struct max77803_monitor c={0};
    union power_supply_propval p={-1};
    int cases[]={1,1,1,4,4,3,3,3,2,0,2,2,0,0,0,0};
    for(int i=0;i<=65535;i++){
        raw=i; assert(!max17048_get_property(&g.supply,POWER_SUPPLY_PROP_CAPACITY,&p));
        assert(p.intval==(i>51200?100:i/512) && reg_seen==4);
    }
    raw=0xbb80; assert(!max17048_get_property(&g.supply,POWER_SUPPLY_PROP_VOLTAGE_NOW,&p) && p.intval==3750000 && reg_seen==2);
    raw=-EIO; assert(max17048_get_property(&g.supply,POWER_SUPPLY_PROP_CAPACITY,&p)==-EIO);
    g.supply.num_properties=1; assert(max17048_get_property(&g.supply,POWER_SUPPLY_PROP_CAPACITY,&p)==-EINVAL);
    for(raw=0;raw<=255;raw++){
        assert(!max77803_monitor_get(&c.supply,POWER_SUPPLY_PROP_STATUS,&p) && p.intval==cases[raw%16] && reg_seen==0xb4);
        assert(!max77803_monitor_get(&c.supply,POWER_SUPPLY_PROP_ONLINE,&p) && p.intval==!!(raw&64) && reg_seen==0xb2);
    }
    raw=-EREMOTEIO; assert(max77803_monitor_get(&c.supply,POWER_SUPPLY_PROP_STATUS,&p)==raw);
    assert(max77803_monitor_get(&c.supply,POWER_SUPPLY_PROP_ONLINE,&p)==raw);
    return 0;
}
""")

usb = "drivers/usb/gadget/android.c"
check("Magma ACM allocation failures, first bind, failed USB add and reconnect", """
struct usb_function_instance {int unused;}; struct usb_function {int unused;};
struct usb_configuration {int unused;};
struct acm_function_config { int instances_on; struct usb_function *f_acm[1]; struct usb_function_instance *f_acm_inst[1]; };
static int fail, lines, instances, funcs, adds;
static struct usb_function_instance inst; static struct usb_function fn;
#define IS_ERR(p) ((void*)(p)==(void*)-12L)
#define PTR_ERR(p) ((long)(p))
static int acm_jactive_tty_setup(void){ if(fail==1)return -ENOMEM; lines++; return 0;}
static void acm_jactive_tty_cleanup(void){ lines--; }
static struct usb_function_instance *usb_get_function_instance(const char *s){if(fail==2)return(void*)-12L; instances++; return &inst;}
static struct usb_function *usb_get_function(struct usb_function_instance *i){if(fail==3)return(void*)-12L; funcs++; return &fn;}
static void usb_put_function_instance(struct usb_function_instance *i){instances--;}
static int usb_add_function(struct usb_configuration *c,struct usb_function *f){assert(f==&fn); adds++; return fail==4?-EIO:0;}
""", [(usb, "jactive_acm_bind")], """
int main(void){
    struct acm_function_config c={0}; struct usb_configuration cfg={0};
    for(fail=1;fail<=3;fail++) {
        assert(jactive_acm_bind(&c,&cfg)==-ENOMEM && !c.instances_on && !lines && !instances && !funcs);
    }
    fail=4; assert(jactive_acm_bind(&c,&cfg)==-EIO && c.instances_on==1);
    fail=0; assert(!jactive_acm_bind(&c,&cfg)); assert(!jactive_acm_bind(&c,&cfg));
    assert(lines==1 && instances==1 && funcs==1 && adds==3);
    return 0;
}
""")

nfc = "drivers/misc/bcm2079x-i2c.c"
check("NFC NCI/HCI frames, short transfers, buffer limits and device removal", """
#include <sys/types.h>
#include <stdint.h>
typedef uint8_t u8;
#define __user
struct bcm2079x {void *client; int lock,pending;};
struct file { void *private_data;};
static u8 header[4]; static int step,err,tail;
static int i2c_master_recv(void *client,u8 *buf,int size){
    if(++step==err)return -EREMOTEIO;
    if(step==1){memcpy(buf,header,4);return 4;}
    memset(buf,0xaa,size);tail=size;return size;
}
#define atomic_add_unless(p,i,e) do {if(*(p)!=(e))*(p)+=(i);}while(0)
#define copy_to_user(d,s,n) (memcpy(d,s,n),0)
#define mutex_lock(p) ((void)0)
#define mutex_unlock(p) ((void)0)
""", [(nfc, "bcm2079x_read")], """
int main(void){
    struct bcm2079x n={.client=&n,.pending=1};struct file f={&n};char b[259];
    header[0]=0x10;header[3]=255;
    assert(bcm2079x_read(&f,b,sizeof(b),NULL)==259 && tail==255 && !n.pending);
    step=0;assert(bcm2079x_read(&f,b,4,NULL)==-EMSGSIZE && step==2);
    step=0;err=2;assert(bcm2079x_read(&f,b,sizeof(b),NULL)==-EREMOTEIO);
    step=0;err=0;header[0]=4;header[2]=0;assert(bcm2079x_read(&f,b,sizeof(b),NULL)==3);
    step=0;header[2]=255;assert(bcm2079x_read(&f,b,sizeof(b),NULL)==258 && tail==254);
    n.client=NULL;assert(bcm2079x_read(&f,b,9,NULL)==-ENODEV);
    return 0;
}
""")
dsi = "drivers/video/msm/mdss/mdss_dsi.c"
check("E470S panel providers defer before resources are acquired", """
#define ARRAY_SIZE(a) (sizeof(a) / sizeof((a)[0]))
struct device_node { int gpio[3]; };
static const char *names[] = {"qcom,platform-enable-gpio", "qcom,platform-reset-gpio",
                              "qcom,platform-bklight-en-gpio"};
static int count;
static int of_get_named_gpio(struct device_node *n, const char *name, int index)
{
    assert(index == 0 && count < 3 && !strcmp(name, names[count]));
    return n->gpio[count++];
}
""", [(dsi, "jactive_check_panel_gpios")], """
int main(void)
{
    struct device_node n = {{120, 19, 26}};
    for (int pin = 0; pin < 3; pin++) {
        int saved = n.gpio[pin];
        for (int i = 0; i < 2; i++) {
            count = 0;
            n.gpio[pin] = i ? -ENOENT : -517;
            assert(jactive_check_panel_gpios(&n) == n.gpio[pin] && count == pin + 1);
        }
        n.gpio[pin] = saved;
    }
    count = 0;
    assert(jactive_check_panel_gpios(&n) == 0 && count == 3);
    return 0;
}
""")

check("first scanout command waits for a valid frame and runs once", """
struct mdss_mdp_video_ctx { bool first_frame_pending; int wait_pending; };
struct mdss_panel_data { int (*first_video_frame)(struct mdss_panel_data *); };
static int secure, calls, result;
#define e470s_diag_mark(stage, rc) ((void)0)
static int mdss_get_sd_client_cnt(void) { return secure; }
static int send(struct mdss_panel_data *p) { calls++; return -EIO; }
#define pr_info(format, rc) (result = rc)
""", [("drivers/video/msm/mdss/mdss_mdp_intf_video.c", "mdss_mdp_video_first_frame")], """
int main(void)
{
    struct mdss_mdp_video_ctx ctx = {true, 0};
    struct mdss_panel_data panel = {send};
    mdss_mdp_video_first_frame(&ctx, &panel, 0);
    ctx.wait_pending = 1;
    mdss_mdp_video_first_frame(&ctx, &panel, -ETIMEDOUT);
    secure = 1;
    mdss_mdp_video_first_frame(&ctx, &panel, 0);
    assert(!calls && ctx.first_frame_pending);
    secure = 0;
    mdss_mdp_video_first_frame(&ctx, &panel, 0);
    mdss_mdp_video_first_frame(&ctx, &panel, 0);
    assert(calls == 1 && result == -EIO && !ctx.first_frame_pending);
    ctx.first_frame_pending = true;
    mdss_mdp_video_first_frame(&ctx, &panel, 0);
    assert(calls == 2);
    return 0;
}
""")

check("MUIC readout preserves sample order and I2C errors", """
#include <stdio.h>
#include <sys/types.h>
struct device {int unused;}; struct device_attribute {int unused;};
struct i2c_client {int unused;};
#define MAX77803_MUIC_STATUS1 4
#define MAX77803_MUIC_CTRL1 12
#define PAGE_SIZE 4096
#define scnprintf snprintf
#define to_i2c_client(d) ((struct i2c_client *)(d))
static int status, ctrl, reads;
static int i2c_smbus_read_word_data(struct i2c_client *c, int reg)
{ assert(reg == 4); return status; }
static int i2c_smbus_read_byte_data(struct i2c_client *c, int reg)
{ assert(reg == 12); reads++; return ctrl; }
""", [("drivers/power/max77803_muic_monitor.c", "muic_registers_show")], """
int main(void)
{
    char buf[PAGE_SIZE];
    status = -ENXIO;
    assert(muic_registers_show(NULL, NULL, buf) == -ENXIO && !reads);
    status = 0x411f;
    ctrl = -EIO;
    assert(muic_registers_show(NULL, NULL, buf) == -EIO);
    ctrl = 0x09;
    assert(muic_registers_show(NULL, NULL, buf) == 9 && !strcmp(buf, "1f 41 09\\n"));
    return 0;
}
""")

host = "drivers/video/msm/mdss/mdss_dsi_host.c"
mdp = "drivers/video/msm/mdss/mdss_mdp.c"
check("DSI attach failure, bus votes and command mutex ownership", """
#define MDSS_XLOG(...) ((void)0)
#define pr_debug(...) ((void)0)
#define pr_err(...) ((void)0)
#define CMD_REQ_HS_MODE 1
#define CMD_REQ_DMA_TPG 2
#define CMD_REQ_RX 4
#define MDSS_DSI_HW_REV_103 0x103
#define DSI_CMD_MODE 1
#define MDSS_DSI_RT 0
#define SZ_1M 1048576
#define DSI_ALL_CLKS 1
#define IS_ERR_VALUE(rc) ((rc) < 0)
struct mdss_rect {int w,h;};
struct mdss_panel_info {bool partial_update_enabled; struct mdss_rect roi;};
struct dcs_cmd_req {int flags;};
struct util {void (*bus_bandwidth_ctrl)(int); void (*bus_scale_set_quota)(int,int,int);
             int (*iommu_ctrl)(int);};
struct mdss_dsi_ctrl_pdata {
    int cmd_mutex, ndx, mdp_busy, hw_rev, panel_mode, cmd_clk_ln_recovery_en;
    struct {struct mdss_panel_info panel_info;} panel_data;
    struct util *mdss_util;
};
static int fail, refs, bw, quota, starts, transfers, clock_refs;
static int clocks(int en) {
    if (en && fail == 3) return -EIO;
    clock_refs += en ? 1 : -1;
    assert(clock_refs == en);
    return 0;
}
static struct dcs_cmd_req queued_req;
static void bandwidth(int en) { bw += en ? 1 : -1; }
static void vote(int client, int ab, int ib) { quota = ib; }
static int mdss_iommu_ctrl(int en) { refs += en ? 1 : -1; return en && fail == 1 ? -EIO : refs; }
static void mutex_lock(int *lock) {assert(!*lock); *lock=1;}
static void mutex_unlock(int *lock) {assert(*lock); *lock=0;}
#define mdss_get_sd_client_cnt() 0
#define mdss_dsi_cmdlist_get(c) (&queued_req)
#define mdss_dsi_cmd_mdp_busy(c) (fail == 4 ? -EIO : 0)
#define mdss_dsi_get_hw_revision(c) (fail == 2 ? -EIO : 0)
#define mdss_dsi_start_hs_clk_lane(c) ((void)0)
#define mdss_dsi_cmd_start_hs_clk_lane(c) ((void)0)
#define mdss_dsi_cmd_stop_hs_clk_lane(c) ((void)0)
#define mdss_dsi_clk_ctrl(c,which,on) clocks(on)
#define mdss_dsi_set_tx_power_mode(mode,p) ((void)0)
#define mdss_dsi_cmdlist_rx(c,r) (++transfers)
#define mdss_dsi_cmdlist_tx(c,r) (++transfers)
#define mdss_dsi_cmd_mdp_start(c) (starts++)
""", [(mdp, "mdss_iommu_ctrl_balanced"), (host, "mdss_dsi_release_bus_vote"),
      (host, "mdss_dsi_cmdlist_commit")], """
int main(void)
{
    struct util ops = { bandwidth, vote, mdss_iommu_ctrl_balanced };
    struct mdss_dsi_ctrl_pdata ctrl = { .mdss_util = &ops };
    for (int mdp_caller = 0; mdp_caller <= 1; mdp_caller++) {
        ctrl.cmd_mutex = !mdp_caller;
        transfers = starts = 0;
        for (fail = 1; fail <= 4; fail++) {
            assert(mdss_dsi_cmdlist_commit(&ctrl, mdp_caller) == -EIO);
            assert(ctrl.cmd_mutex == !mdp_caller && !refs && !bw && !quota && !clock_refs);
            assert(!starts && !transfers);
        }
        fail = 0;
        assert(mdss_dsi_cmdlist_commit(&ctrl, mdp_caller) == 1);
        assert(ctrl.cmd_mutex == !mdp_caller && !refs && !bw && !quota);
        assert(starts == mdp_caller && transfers == 1);
    }
    return 0;
}
""")

check("MDP rolls back the matching domain for each attached context", """
#define MDSS_XLOG(...) ((void)0)
#define pr_debug(...) ((void)0)
#define WARN(...) ((void)0)
#define MDSS_IOMMU_MAX_DOMAIN 3
struct iommu_domain {int id;};
struct mdss_iommu_map_type {int domain_idx, ctx;};
struct mdss_data_type { bool iommu_attached; struct mdss_iommu_map_type iommu_map[3]; };
static int mdp_iommu_lock, fail_index, attached[3];
static struct iommu_domain domains[3] = {{0},{1},{2}};
static void mutex_lock(int *l) { assert(!*l); *l=1; }
static void mutex_unlock(int *l) { assert(*l); *l=0; }
static struct iommu_domain *msm_get_iommu_domain(int i) { return &domains[i]; }
static int iommu_attach_device(struct iommu_domain *d, int ctx) {
    assert(ctx==d->id && !attached[ctx]);
    if (ctx == fail_index) return -EIO;
    attached[ctx]=1; return 0;
}
static void iommu_detach_device(struct iommu_domain *d, int ctx) {
    assert(ctx==d->id && attached[ctx]); attached[ctx]=0;
}
""", [(mdp, "mdss_iommu_attach")], """
int main(void) {
    struct mdss_data_type m={.iommu_map={{0,0},{1,1},{2,2}}};
    for(fail_index=0; fail_index<3; fail_index++) {
        assert(mdss_iommu_attach(&m)==-EIO && !m.iommu_attached);
        assert(!attached[0] && !attached[1] && !attached[2] && !mdp_iommu_lock);
    }
    assert(mdss_iommu_attach(&m)==0 && m.iommu_attached);
    assert(attached[0] && attached[1] && attached[2]);
    return 0;
}
""")

check("panel selection without boot arguments uses DT; explicit none stays off", """
#define MDSS_MAX_PANEL_LEN 80
#define NONE_PANEL "none"
#define OVERRIDE_CFG "cfg"
#define strnchr(s,n,c) strchr(s,c)
#define strnstr(s,needle,n) strstr(s,needle)
#define strlcpy(d,s,n) snprintf(d,n,"%s",s)
#include <stdio.h>
#define pr_debug(...) ((void)0)
#define pr_err(...) ((void)0)
struct device_node {int index;};
struct platform_device { int id; struct {struct device_node *of_node;} dev; };
struct mdss_panel_info {int sim_panel_mode;};
struct mdss_dsi_ctrl_pdata {struct {struct mdss_panel_info panel_info;} panel_data;};
static struct mdss_dsi_ctrl_pdata ctrl;
static struct device_node fallback, selected;
#define platform_get_drvdata(p) (&ctrl)
#define mdss_dsi_set_override_cfg(a,b,c) 0
#define of_parse_phandle(...) (&fallback)
static struct device_node *of_find_node_by_name(struct device_node *n, char *s)
{ return strcmp(s,"named") ? NULL : &selected; }
#define mdss_dsi_pref_prim_panel(p) (&fallback)
""", [(dsi, "mdss_dsi_find_panel_of_node")], """
int main(void) {
    struct platform_device p={.id=1};
    char empty[]="", other[]="1:named", named[]="0:named", missing[]="0:missing", none[]="0:none";
    assert(mdss_dsi_find_panel_of_node(&p,empty)==&fallback);
    assert(mdss_dsi_find_panel_of_node(&p,other)==&fallback);
    assert(mdss_dsi_find_panel_of_node(&p,named)==&selected);
    assert(mdss_dsi_find_panel_of_node(&p,missing)==&fallback);
    assert(!mdss_dsi_find_panel_of_node(&p,none));
    return 0;
}
""")

check("DWC3 probe unwind only unregisters direct DT platform children", """
struct node { struct node *parent; };
struct device { void *bus; struct node *of_node; };
static int platform_bus_type, other_bus, removals;
#define to_platform_device(d) (d)
static void platform_device_unregister(struct device *d) { removals++; }
""", [("drivers/usb/dwc3/dwc3-msm.c", "dwc3_msm_remove_dt_child")], """
int main(void) {
    struct node parent={}, other={}, child={&parent};
    struct device dev={&platform_bus_type, &child};
    dwc3_msm_remove_dt_child(&dev,&other);
    dev.bus=&other_bus; dwc3_msm_remove_dt_child(&dev,&parent);
    dev.bus=&platform_bus_type; dev.of_node=NULL; dwc3_msm_remove_dt_child(&dev,&parent);
    assert(!removals);
    dev.of_node=&child; dwc3_msm_remove_dt_child(&dev,&parent);
    assert(removals==1);
    return 0;
}
""")

pil = "drivers/soc/qcom/peripheral-loader.c"
check("PIL proxy votes balance after IRQ, rejection, retry, delayed work and shutdown", """
struct pil_desc;
struct pil_priv { struct pil_desc *desc; int proxy_vote_held, wlock, proxy; };
struct pil_ops {
    int (*proxy_vote)(struct pil_desc *); void (*proxy_unvote)(struct pil_desc *);
};
struct pil_desc {
    struct pil_priv *priv; struct pil_ops *ops; int owner, dev, proxy_unvote_irq, proxy_timeout;
};
static struct pil_priv priv;
static int refs, releases, irqs, voted, get_ok=1, vote_rc, proxy_timeout_ms=-1;
typedef int irqreturn_t;
#define IRQ_HANDLED 1
#define msecs_to_jiffies(x) (x)
#define pil_info(...) ((void)0)
#define notify_proxy_vote(...) ((void)0)
#define notify_proxy_unvote(...) ((void)0)
static void atomic_set(int *v, int value) { *v=value; }
static int atomic_xchg(int *v, int value) { int old=*v; *v=value; return old; }
static int try_module_get(int owner) { if (get_ok) refs++; return get_ok; }
static void module_put(int owner) { assert(refs==1); refs--; }
static void wake_lock(int *v) { assert((*v)++==0); }
static void wake_unlock(int *v) { assert((*v)--==1); }
static void enable_irq(int irq) { assert(irq && irqs++==0); }
static void disable_irq(int irq) { assert(irq && irqs--==1); }
static void schedule_delayed_work(int *pending, unsigned long timeout) {
    assert((*pending)++==0 && timeout>0);
}
static void __pil_proxy_unvote(struct pil_priv *);
static void flush_delayed_work(int *pending) {
    if (*pending) { *pending=0; __pil_proxy_unvote(&priv); }
}
static int get_vote(struct pil_desc *d) {
    if (!vote_rc) { assert(!voted); voted=1; } return vote_rc;
}
static void put_vote(struct pil_desc *d) { assert(voted==1); voted=0; releases++; }
""", [(pil, name) for name in ("__pil_proxy_unvote", "pil_proxy_vote", "pil_proxy_unvote",
                              "pil_finish_proxy_vote", "proxy_unvote_intr_handler")], """
static void idle(void) { assert(!refs && !voted && !irqs && !priv.proxy && !priv.wlock); }
int main(void) {
    struct pil_ops ops={get_vote,put_vote};
    struct pil_desc d={.priv=&priv,.ops=&ops,.proxy_unvote_irq=5,.proxy_timeout=100};
    priv.desc=&d;
    assert(!pil_proxy_vote(&d) && refs==1 && priv.wlock==1);
    assert(proxy_unvote_intr_handler(5,&d)==IRQ_HANDLED);
    proxy_unvote_intr_handler(5,&d); pil_finish_proxy_vote(&d);
    idle(); assert(releases==1);
    assert(!pil_proxy_vote(&d)); pil_finish_proxy_vote(&d); idle(); assert(releases==2);
    assert(!pil_proxy_vote(&d)); pil_proxy_unvote(&d); assert(irqs && !priv.proxy);
    proxy_unvote_intr_handler(5,&d); pil_finish_proxy_vote(&d); idle(); assert(releases==3);
    get_ok=0; assert(pil_proxy_vote(&d)==-ENODEV); idle(); get_ok=1;
    vote_rc=-EIO; assert(pil_proxy_vote(&d)==-EIO); idle(); vote_rc=0;
    d.proxy_unvote_irq=0;
    assert(!pil_proxy_vote(&d)); pil_proxy_unvote(&d); assert(priv.proxy);
    pil_finish_proxy_vote(&d); idle(); assert(releases==4);
    assert(!pil_proxy_vote(&d)); pil_proxy_unvote(&d); flush_delayed_work(&priv.proxy);
    pil_finish_proxy_vote(&d); idle(); assert(releases==5);
    proxy_timeout_ms=0;
    assert(!pil_proxy_vote(&d)); pil_proxy_unvote(&d); assert(!priv.proxy && refs==1);
    pil_finish_proxy_vote(&d); idle(); assert(releases==6);
    return 0;
}
""")

check("PAS firmware rejection, transport error, resource rollback and retry on both SCM ABIs", """
typedef unsigned int u32;
struct pil_desc { void *dev; };
struct pil_tz_data { struct {int no_auth;} subsys_desc; int pas_id, reg_count, clk_count, regs, clks; };
struct scm_desc {unsigned args[1], arginfo, ret[1];};
static struct pil_tz_data tz={.pas_id=7};
static int reg, clk, bw, fail, abi, transport, calls;
static u32 secure;
#define desc_to_data(p) (&tz)
#define SCM_ARGS(x) (x)
#define SCM_SIP_FNID(s,c) 3
#define SCM_SVC_PIL 0
#define PAS_AUTH_AND_RESET_CMD 1
#define dev_err(...) ((void)0)
static int is_scm_armv8(void) {return abi;}
static int enable_regulators(void *d,int r,int n) {if(fail==1)return -EAGAIN;assert(!reg++);return 0;}
static int prepare_enable_clocks(void *d,int c,int n) {if(fail==2)return -EAGAIN;assert(!clk++);return 0;}
static int scm_pas_enable_bw(void) {if(fail==3)return -EAGAIN;assert(!bw++);return 0;}
static void scm_pas_disable_bw(void) {assert(bw--==1);}
static void disable_unprepare_clocks(int c,int n) {assert(clk--==1);}
static void disable_regulators(int r,int n) {assert(reg--==1);}
static int scm_call(int svc,int cmd,u32 *p,size_t len,u32 *out,size_t outlen) {
   assert(*p==7 && len==4 && outlen==4 && reg && clk && bw); *out=secure; calls++;return transport;
}
static int scm_call2(int id,struct scm_desc *d) {
   assert(id==3 && d->args[0]==7 && d->arginfo==1 && reg && clk && bw);
   d->ret[0]=secure; calls++;return transport;
}
""", [("drivers/soc/qcom/subsys-pil-tz.c", "pil_auth_and_reset")], """
int main(void) {
    struct pil_desc d={0};
    for(abi=0;abi<2;abi++) {
        int initial=calls;
        for(fail=1;fail<=3;fail++) {
            assert(pil_auth_and_reset(&d)==-EAGAIN && !clk && !reg && !bw && calls==initial);
        }
        fail=0; secure=2;
        assert(pil_auth_and_reset(&d)==-EIO && !clk && !reg && !bw);
        transport=-ETIMEDOUT;
        assert(pil_auth_and_reset(&d)==-ETIMEDOUT && !clk && !reg && !bw);
        secure=0; transport=0;
        assert(!pil_auth_and_reset(&d) && clk && reg && !bw && calls==initial+3);
        disable_unprepare_clocks(0,0); disable_regulators(0,0);
    }
    return 0;
}
""")

check("E470S cold PIL boot returns the firmware error, releases resources and permits a retry", """
#include <stdio.h>
typedef unsigned char u8;
struct elf32_hdr {char e_ident[16]; unsigned short e_phnum;};
struct elf32_phdr {unsigned field;};
struct pil_mdt {struct elf32_hdr hdr; struct elf32_phdr ph;};
struct firmware {const u8 *data; size_t size;};
struct pil_seg {int n;};
struct pil_desc;
struct pil_ops {
    int (*init_image)(struct pil_desc *,const u8 *,size_t);
    int (*mem_setup)(struct pil_desc *,unsigned,unsigned);
    int (*auth_and_reset)(struct pil_desc *);
    int (*deinit_image)(struct pil_desc *);
};
struct pil_priv {unsigned region_start, region_end,region_size; void *region; int segs;};
struct pil_desc {
    int shutdown_fail,attrs; void *dev;
    const char *fw_name; struct pil_priv *priv; const struct pil_ops *ops;
};
static int raw_status, unvote, finish, deinit, auth, release, region_frees, sem, voted, mapped;
static struct pil_mdt mdt_image={{"ELF!",1},{0}};
static struct firmware fw_image={(const u8 *)&mdt_image,sizeof(mdt_image)};
static struct pil_seg segment;
#define ELFMAG "ELF!"
#define SELFMAG 4
#define pil_err(...) ((void)0)
#define pil_info(...) ((void)0)
#define panic(...) assert(0)
#define init_dma_attrs(p) ((void)0)
#define pil_pm_rwsem sem
#define list_for_each_entry(s,h,m) for ((s)=&segment;(s);(s)=NULL)
static int of_machine_is_compatible(const char *s) { return !strcmp(s,"samsung,jactivelteskt"); }
static void down_read(int *value) {assert((*value)++==0);}
static void up_read(int *value) {assert((*value)--==1);}
static int request_firmware(const struct firmware **f,const char *name,void *dev) {
    assert(!strcmp(name,"modem.mdt")); *f=&fw_image; return 0;
}
static void release_firmware(const struct firmware *f) {assert(f==&fw_image);release++;}
static int pil_init_mmap(struct pil_desc *d,const struct pil_mdt *m) {
    mapped=1;d->priv->region=&segment;return 0;
}
static void pil_release_mmap(struct pil_desc *d) {mapped=0;}
static void dma_free_attrs(void *dev,unsigned size,void *p,unsigned start,void *attrs) {
    assert(p==&segment);region_frees++;
}
static int pil_proxy_vote(struct pil_desc *d) {assert(!voted);voted=1;return 0;}
static void pil_finish_proxy_vote(struct pil_desc *d) {assert(voted);voted=0;finish++;}
static void pil_proxy_unvote(struct pil_desc *d) {assert(voted);voted=0;unvote++;}
static int pil_load_seg(struct pil_desc *d,struct pil_seg *s) {assert(s==&segment);return 0;}
static int accepted_header(struct pil_desc *d,const u8 *data,size_t n) {return 0;}
static int auth_result(struct pil_desc *d) {assert(voted && mapped);auth++;return raw_status;}
static int deinit_image(struct pil_desc *d) {assert(voted && mapped);deinit++;return 0;}
""", [(pil,"pil_boot")], """
int main(void) {
    struct pil_priv p={0};
    struct pil_ops ops={.init_image=accepted_header,.auth_and_reset=auth_result,.deinit_image=deinit_image};
    struct pil_desc d={.fw_name="modem",.priv=&p,.ops=&ops};
    raw_status=-ETIMEDOUT;assert(pil_boot(&d)==-ETIMEDOUT);
    assert(!p.region && !mapped && !sem && !voted && region_frees==1);
    raw_status=7;assert(pil_boot(&d)==-EIO);
    assert(!p.region && !mapped && !sem && !voted && region_frees==2);
    raw_status=0;assert(!pil_boot(&d));
    assert(p.region && mapped && !sem && !voted && region_frees==2);
    assert(finish==2 && deinit==2 && unvote==1 && auth==3 && release==3);
    return 0;
}
""")

msa = "drivers/soc/qcom/pil-msa.c"
check("MBA handshake precedes DMA release on rejection or timeout; normal completion and retry", """
typedef int s32;
struct pil_desc;
struct pil_ops {int (*deinit_image)(struct pil_desc *);};
struct pil_desc {void *dev; struct pil_ops *ops;};
struct q6v5_data {struct pil_desc desc; int ahb_clk_vote,ahb_clk,mba_size,mba_phys; void *mba_virt;};
struct modem_data {int rmb_base,mba_mem_dev,attrs_dma;struct q6v5_data *q6;};
static struct modem_data modem;
static int clk,handled,auth_return,auth_status,shutdowns,frees,system_state,auth_logs;
#define container_of(p,t,m) ((t*)((char*)(p)-offsetof(t,m)))
#define dev_get_drvdata(d) (&modem)
#define dev_err(...) ((void)0)
#define pr_err(...) ((void)0)
#define SYSTEM_RESTART 1
#define SYSTEM_POWER_OFF 2
#define RMB_MBA_STATUS 1
#define RMB_MBA_COMMAND 2
#define STATUS_MBA_UNLOCKED 6
#define CMD_PILFAIL_NFY_MBA 9
#define STATUS_AUTH_COMPLETE 4
#define readl_poll_timeout(addr,s,cond,interval,timeout) \
    ((s)=handled ? STATUS_MBA_UNLOCKED : auth_status, (cond) ? 0 : auth_return)
static void writel_relaxed(int v,int addr) {
    assert(v==CMD_PILFAIL_NFY_MBA && clk==1 && modem.q6->mba_virt);handled=1;
}
static int pil_mss_shutdown(struct pil_desc *p) {assert(handled && clk);shutdowns++;return 0;}
static void clk_disable_unprepare(int c) {assert(clk--==1);}
static void dma_free_attrs(int *dev,int size,void *addr,int phys,int *attrs) {
    assert(addr==modem.q6->mba_virt && addr);frees++;
}
static void modem_log_rmb_regs(int r) {auth_logs++;}
static int can_deinit(struct pil_desc *p) {return 0;}
""", [(msa,"pil_msa_mba_auth"),(msa,"__pil_mss_deinit_image")], """
int main(void) {
    struct pil_ops ops={can_deinit}; struct q6v5_data q={.desc={.ops=&ops},.ahb_clk_vote=1};
    modem.q6=&q;
    int status[]={-3,0,STATUS_AUTH_COMPLETE},rc[]={-EINVAL,-ETIMEDOUT,0};
    for (int i=0;i<3;i++) {
        q.mba_virt=&modem;clk=1;handled=0;auth_status=status[i];auth_return=-ETIMEDOUT;
        assert(pil_msa_mba_auth(&q.desc)==rc[i]);
        if (i<2) {
            assert(q.mba_virt && clk && !handled && frees==i);
            assert(!__pil_mss_deinit_image(&q.desc,true) && handled);
        }
        assert(!q.mba_virt && !clk && frees==i+1);
    }
    ops.deinit_image=NULL;q.mba_virt=&modem;clk=1;handled=0;auth_status=-4;
    assert(pil_msa_mba_auth(&q.desc)==-EINVAL && !q.mba_virt && !clk);
    assert(shutdowns==2 && frees==4 && auth_logs==3);
    return 0;
}
""")

check("RT budget throttles and dequeues once; budget below limit, unlimited and zero-runtime cases", """
typedef unsigned long long u64;
#define RUNTIME_INF (~(u64)0)
#define likely(x) (x)
struct rt_bandwidth {u64 rt_runtime;};
struct rt_rq {int rt_throttled; u64 rt_time,runtime,period;struct rt_bandwidth bw;};
static int reports, dequeues;
static u64 sched_rt_runtime(struct rt_rq *q) {return q->runtime;}
static u64 sched_rt_period(struct rt_rq *q) {return q->period;}
static int rt_rq_throttled(struct rt_rq *q) {return q->rt_throttled;}
static void balance_runtime(struct rt_rq *q) {}
static struct rt_bandwidth *sched_rt_bandwidth(struct rt_rq *q) {return &q->bw;}
static void dump_throttled_rt_tasks(struct rt_rq *q) {assert(q->rt_throttled);reports++;}
static void sched_rt_rq_dequeue(struct rt_rq *q) {assert(q->rt_throttled);dequeues++;}
""", [("kernel/sched/rt.c","sched_rt_runtime_exceeded")], """
int main(void) {
    struct rt_rq q={.rt_time=9,.runtime=10,.period=20,.bw={10}};
    assert(!sched_rt_runtime_exceeded(&q) && !q.rt_throttled);
    q.rt_time=10;assert(!sched_rt_runtime_exceeded(&q));
    q.rt_time=11;assert(sched_rt_runtime_exceeded(&q) && q.rt_throttled);
    assert(sched_rt_runtime_exceeded(&q) && reports==1 && dequeues==1);
    q.rt_throttled=0;q.bw.rt_runtime=0;
    assert(!sched_rt_runtime_exceeded(&q) && !q.rt_time);
    q.rt_time=100;q.runtime=RUNTIME_INF;assert(!sched_rt_runtime_exceeded(&q));
    assert(reports==1 && dequeues==1);
    return 0;
}
""")

video = "drivers/video/msm/mdss/mdss_mdp_intf_video.c"
check("JACTIVE inherited scanout, first normal kickoff, failed map and retry, other panels", """
#define BIT(n) (1U<<(n))
#define MASTER_CTX 0
#define MDSS_MDP_REG_INTF_TIMING_ENGINE_EN 1
#define MDSS_EVENT_LINK_READY 1
#define MDSS_EVENT_UNBLANK 2
#define MDSS_EVENT_PANEL_ON 3
#define INIT_COMPLETION(c) ((c)=0)
#define IS_ERR_VALUE(rc) ((rc)<0)
#define pr_debug(...) ((void)0)
#define pr_err(...) ((void)0)
#define pr_warn(...) ((void)0)
#define WARN(...) ((void)0)
#define MDSS_XLOG(...) ((void)0)
#define e470s_diag_mark(...) ((void)0)
#define wmb() ((void)0)
#define MDP_BLOCK_POWER_ON 1
#define MDSS_MDP_IRQ_INTF_UNDER_RUN 1
#define VSYNC_TIMEOUT_US 1
#define usecs_to_jiffies(v) (v)
struct mdss_panel_data {bool defer_splash_kickoff;struct {bool cont_splash_enabled;} panel_info;int first_video_frame;};
struct mdss_mdp_video_ctx {int vsync_comp,wait_pending,timegen_en,first_frame_pending,panel_on_pending,panel_off_pending;};
struct mdss_overlay_private {int handoff;};
struct fb {struct mdss_overlay_private *overlay;struct {bool splash_logo_enabled;} splash_info;};
#define mfd_to_mdp5_data(m) ((m)->overlay)
struct mdata {bool handoff_pending;};
struct mdss_mdp_ctl {struct mdss_panel_data *panel_data;void *intf_ctx[1];struct mdata *mdata;struct fb *mfd;int intf_num;};
static int timing,irq,link,unblank,panel_on,maps,map_rc,writes,votes,failed_event;
static void video_vsync_irq_enable(struct mdss_mdp_ctl *c,bool on){assert(irq++==0);}
static void video_vsync_irq_disable(struct mdss_mdp_ctl *c){assert(irq--==1);}
static int mdp_video_read(struct mdss_mdp_video_ctx *c,int reg){return timing;}
static void mdp_video_write(struct mdss_mdp_video_ctx *c,int reg,int v){timing=v;writes++;}
static int mdss_mdp_ctl_intf_event(void *p,int e,void *data){
    if(e==1)link++; else if(e==2)unblank++;else if(e==3)panel_on++;return e==failed_event ? -EIO : 0;
}
static int mdss_iommu_ctrl(int on){if(on){maps++;votes++;return map_rc;} assert(votes--==1);return 0;}
static int wait_for_completion_timeout(int *c,int t){return 1;}
static void mdss_mdp_clk_ctrl(int v){}
static void mdss_mdp_irq_enable(int irq,int intf){}
static struct mdss_mdp_ctl *mdss_mdp_get_split_ctl(struct mdss_mdp_ctl *ctl){return NULL;}
static void mdss_bus_bandwidth_ctrl(bool v){}
""", [(video,"mdss_jactive_wait_for_splash"),(video,"mdss_mdp_video_display")], """
int main(void){
    struct mdss_panel_data p={.defer_splash_kickoff=1,.panel_info={1},.first_video_frame=1};
    struct mdss_mdp_video_ctx ctx={0};
    struct mdss_overlay_private overlay={1};
    struct fb fb={.overlay=&overlay};struct mdata m={1};
    struct mdss_mdp_ctl c={.panel_data=&p,.intf_ctx={&ctx},.mdata=&m,.mfd=&fb};
    timing=1;
    assert(mdss_jactive_wait_for_splash(&c,&ctx));
    for(int i=0;i<7;i++){
        switch(i){case 0:p.defer_splash_kickoff=0;break;case 1:p.panel_info.cont_splash_enabled=0;break;
        case 2:m.handoff_pending=0;break;case 3:ctx.timegen_en=1;break;case 4:fb.overlay=NULL;break;
        case 5:overlay.handoff=0;break;case 6:timing=0;break;}
        assert(!mdss_jactive_wait_for_splash(&c,&ctx));
        p.defer_splash_kickoff=true;p.panel_info.cont_splash_enabled=true;m.handoff_pending=true;
        overlay.handoff=1;timing=1;
        ctx.timegen_en=0;fb.overlay=&overlay;
    }
    assert(!mdss_mdp_video_display(&c,NULL));
    assert(ctx.wait_pending && irq==1 && !maps && !writes && !link && !panel_on && !ctx.first_frame_pending);
    video_vsync_irq_disable(&c);ctx.wait_pending=0;
    p.panel_info.cont_splash_enabled=0;
    for (failed_event=1; failed_event<=2; failed_event++) {
        assert(mdss_mdp_video_display(&c,NULL)==-EIO);
        assert(!ctx.wait_pending && !irq && !maps && !writes && !panel_on && !ctx.first_frame_pending);
    }
    failed_event=0; link=0; unblank=0; map_rc=-EIO;
    assert(mdss_mdp_video_display(&c,NULL)==-EIO && !ctx.wait_pending && !ctx.timegen_en && !irq && !writes && !votes);
    map_rc=0; failed_event=3;
    assert(mdss_mdp_video_display(&c,NULL)==-EIO);
    assert(ctx.timegen_en && ctx.panel_on_pending && !ctx.first_frame_pending && !irq && !ctx.wait_pending);
    assert(votes==1 && writes==1 && panel_on==1);
    failed_event=0; assert(!mdss_mdp_video_display(&c,NULL) && !ctx.panel_on_pending);
    assert(maps==2 && link==2 && unblank==2 && writes==1 && panel_on==2 && ctx.first_frame_pending && votes==1);
    return 0;
}
""", arm_display=True)

check("handoff buffer ownership on commit/wait failure, stop failure and successful retry", """
struct mdss_panel_data {bool defer_splash_kickoff;};
struct mdss_mdp_ctl {struct mdss_panel_data *panel_data;bool is_video_mode;};
struct mdss_overlay_private {struct mdss_mdp_ctl *ctl;bool handoff;unsigned splash_mem_addr,splash_mem_size;};
struct msm_fb_data_type {
   struct {bool iommu_dynamic_attached;} splash_info;
   struct panel_info {bool cont_splash_enabled;} *panel_info;
   struct mdss_overlay_private *overlay;
};
#define mfd_to_mdp5_data(m) ((m)->overlay)
#define IS_ERR_VALUE(r) ((r)<0)
#define pr_err(...) ((void)0)
#define MDSS_MDP_PIPE_TYPE_RGB 1
#define MDSS_MDP_PIPE_TYPE_VIG 2
#define MDSS_MDP_PIPE_TYPE_DMA 3
static struct panel_info pi;
static int commit_rc,wait_rc,stop_rc,commits,waits,hand,finished,freed,footswitch;
static int mdss_mdp_display_commit(void *c,void *a,void *b){commits++;return commit_rc;}
static int mdss_mdp_display_wait4comp(void *c){waits++;return wait_rc;}
static void mdss_mdp_handoff_cleanup_pipes(void *f,int t){}
static int mdss_mdp_ctl_splash_finish(void *c,bool h){hand=h;finished++;pi.cont_splash_enabled=0;return stop_rc;}
static void memblock_free(unsigned a,unsigned n){assert(a==0x3200000 && n==0x1f00000 && !stop_rc);freed++;}
static void mdss_free_bootmem(unsigned a,unsigned n){assert(freed==1);}
static void mdss_mdp_footswitch_ctrl_splash(int on){footswitch++;}
""", [("drivers/video/msm/mdss/mdss_mdp_splash_logo.c","mdss_mdp_splash_cleanup")], """
int main(void){
    struct mdss_panel_data p={1};struct mdss_mdp_ctl ctl={&p,1};
    struct mdss_overlay_private o={.ctl=&ctl};struct msm_fb_data_type f={.panel_info=&pi,.overlay=&o};
    for(int trial=0;trial<4;trial++){
        pi.cont_splash_enabled=1;o.handoff=1;o.splash_mem_addr=0x3200000;o.splash_mem_size=0x1f00000;
        freed=footswitch=waits=finished=0;commit_rc=trial==1?-EIO:0;
        wait_rc=trial>=2?-ETIMEDOUT:0;stop_rc=trial==3?-EBUSY:0;
        int rc=mdss_mdp_splash_cleanup(&f,true);
        if(trial==3){
            assert(rc==-EBUSY && pi.cont_splash_enabled && o.splash_mem_addr && !freed && !footswitch);
            stop_rc=0;assert(!mdss_mdp_splash_cleanup(&f,true));assert(!hand);
        } else assert(rc==(trial==1?-EIO:wait_rc) && hand==(trial==0));
        assert(freed==1 && footswitch==1 && !o.splash_mem_addr && !o.splash_mem_size);
        assert(!mdss_mdp_splash_cleanup(&f,true) && freed==1);
    }
    return 0;
}
""")

pipes="drivers/video/msm/mdss/mdss_mdp_pipe.c"
check("actual boot pipe import accepts supported RGB storage widths and rejects unrecognized formats", """
typedef unsigned u32;
struct mdss_mdp_pipe {struct {int w,h;} src,dst;struct fmt {unsigned bpp;} *src_fmt;int is_handed_off,play_cnt;};
static unsigned fmt_bits;
static int missing;
static struct fmt f;
#define MDSS_MDP_REG_SSPP_SRC_SIZE 1
#define MDSS_MDP_REG_SSPP_OUT_SIZE 2
#define MDSS_MDP_REG_SSPP_SRC_FORMAT 3
#define MDP_RGBA_8888 4
#define MDP_RGB_888 3
#define MDP_RGB_565 2
#define pr_err(...) ((void)0)
#define pr_debug(...) ((void)0)
static u32 mdss_mdp_pipe_read(struct mdss_mdp_pipe *p,int r){return r==3?fmt_bits:(1920U<<16)|1080;}
static struct fmt *mdss_mdp_get_format_params(u32 n){f.bpp=n;return missing?NULL:&f;}
static void mdss_mdp_init_pipe_params(struct mdss_mdp_pipe *p){}
""",[(pipes,"mdss_mdp_pipe_handoff")],"""
int main(void){
    for(int n=1;n<=4;n++) {
        struct mdss_mdp_pipe p={0};fmt_bits=(n-1)<<9;
        int r=mdss_mdp_pipe_handoff(&p);
        if(n==1){assert(r==-EINVAL && !p.is_handed_off);continue;}
        assert(!r && p.is_handed_off && p.src_fmt->bpp==n && p.src.w==1080 && p.dst.h==1920);
    }
    struct mdss_mdp_pipe p={0};missing=1;
    assert(mdss_mdp_pipe_handoff(&p)==-EINVAL && !p.is_handed_off);
    return 0;
}
""")

check("video handoff stops scanout before FINISH; running hardware, BEGIN and FINISH errors", """
typedef unsigned u32;
#define MASTER_CTX 0
#define MDSS_EVENT_CONT_SPLASH_BEGIN 1
#define MDSS_EVENT_CONT_SPLASH_FINISH 2
#define MDSS_MDP_REG_CTL_LAYER(i) (i)
#define MDSS_MDP_REG_CTL_FLUSH 3
#define MDSS_MDP_LM_BORDER_COLOR 4
#define MDSS_MDP_REG_INTF_TIMING_ENGINE_EN 5
#define BIT(i) (1U<<(i))
#define pr_err(...) ((void)0)
struct mdss_panel_data {int defer_splash_kickoff;struct {bool cont_splash_enabled;} panel_info;struct mdss_panel_data *next;};
struct mdss_mdp_video_ctx {int live;};
struct mdss_mdp_ctl {void *intf_ctx[1];struct mdss_panel_data *panel_data;void *mfd;};
static int begin_rc,finish_rc,begins,finishes,stops,stuck,waited;
static struct mdss_mdp_ctl *mdss_mdp_get_split_ctl(struct mdss_mdp_ctl *c){return NULL;}
static bool is_pingpong_split(void *m){return false;}
static int mdss_mdp_ctl_intf_event(struct mdss_mdp_ctl *c,int e,void *a){
    if(e==1){begins++;return begin_rc;}finishes++;assert(waited && stops);return finish_rc;
}
static u32 mdss_mdp_ctl_read(struct mdss_mdp_ctl *c,int r){return 1;}
static void mdss_mdp_ctl_write(struct mdss_mdp_ctl *c,int r,u32 v){}
static void mdp_video_write(struct mdss_mdp_video_ctx *c,int r,int n){assert(!n);stops++;c->live=stuck;}
static u32 mdp_video_read(struct mdss_mdp_video_ctx *c,int r){return c->live;}
static void msleep(int ms){assert(ms==20);waited++;}
""",[(video,"mdss_mdp_video_reconfigure_splash_done")],"""
int main(void){
    struct mdss_panel_data p={.defer_splash_kickoff=1};
    struct mdss_mdp_video_ctx ctx={.live=1};
    struct mdss_mdp_ctl ctl={.intf_ctx={&ctx},.panel_data=&p};
    assert(!mdss_mdp_video_reconfigure_splash_done(&ctl,true) && !begins && !stops);
    begin_rc=-EIO;assert(mdss_mdp_video_reconfigure_splash_done(&ctl,false)==-EIO && !stops);
    begin_rc=0;stuck=1;assert(mdss_mdp_video_reconfigure_splash_done(&ctl,false)==-EBUSY && !finishes);
    stuck=0;finish_rc=-EIO;assert(mdss_mdp_video_reconfigure_splash_done(&ctl,false)==-EIO && finishes==1);
    finish_rc=0;assert(!mdss_mdp_video_reconfigure_splash_done(&ctl,false) && finishes==2 && !ctx.live);
    return 0;
}
""")


check("DSI link event preserves the first failure before register access and permits retry", """
struct mdss_panel_data {
    bool defer_splash_kickoff;
    struct { struct { int mode; } mipi; } panel_info;
};
struct mdss_dsi_ctrl_pdata { struct mdss_panel_data panel_data; bool refresh_clk_rate; };
static int clock_result, power_result, clocks, power, registers, bus_fail, bus_votes;
#define DSI_BUS_CLKS 1
static int mdss_dsi_clk_ctrl(struct mdss_dsi_ctrl_pdata *c, int type, int en) {
    if (bus_fail && en) return -EIO;
    bus_votes += en ? 1 : -1;
    return 0;
}
static int mdss_dsi_clk_refresh(struct mdss_panel_data *p) { clocks++; return clock_result; }
static int mdss_dsi_on(struct mdss_panel_data *p) { power++; return power_result; }
static void mdss_dsi_op_mode_config(int mode, struct mdss_panel_data *p) { assert(bus_votes == 1); registers++; }
""", [("drivers/video/msm/mdss/mdss_dsi.c", "mdss_dsi_link_ready")], """
int main(void)
{
    struct mdss_dsi_ctrl_pdata ctrl = { .refresh_clk_rate=true, .panel_data={true} };
    clock_result=-EINVAL;
    assert(mdss_dsi_link_ready(&ctrl)==-EINVAL && clocks==1 && !power && !registers);
    clock_result=0; power_result=-EIO;
    assert(mdss_dsi_link_ready(&ctrl)==-EIO && power==1 && !registers);
    ctrl.refresh_clk_rate=false; power_result=0;
    assert(!mdss_dsi_link_ready(&ctrl) && clocks==2 && power==2 && registers==1);
    ctrl.panel_data.defer_splash_kickoff=false; power_result=-EIO;
    assert(mdss_dsi_link_ready(&ctrl)==-EIO && registers==1);
    power_result=0; bus_fail=1;
    assert(mdss_dsi_link_ready(&ctrl)==-EIO && registers==1 && !bus_votes);
    return 0;
}
""", arm_display=True)

check("fb pan preserves foreign IOMMU votes before attach, after attach failure, and across retry", """
typedef unsigned u32;
#define pr_err(...) ((void)0)
#define IS_ERR_VALUE(v) ((v)<0)
enum { MDP_BLOCK_POWER_OFF, MDP_BLOCK_POWER_ON, DCM_ENTER, MIPI_CMD_PANEL,
       MDSS_MDP_MIXER_MUX_LEFT, MDSS_MDP_MIXER_MUX_RIGHT };
enum { FB_ACTIVATE_VBL=16, FB_ACTIVATE_FORCE=128 };
struct fb_info {
    struct { unsigned smem_start, smem_len, line_length; } fix;
    struct { unsigned xoffset, yoffset, bits_per_pixel, xres, activate; } var;
};
struct mdss_overlay_private { int ov_lock, borderfill_enable, ctl; };
struct mdss_data_type {
    unsigned max_pipe_width;
    struct util { int (*iommu_ctrl)(int); int (*iommu_attached)(void); } *mdss_util;
};
struct msm_fb_data_type {
    struct { void *private1; void (*kickoff_fnc)(struct msm_fb_data_type *, void *); } mdp;
    struct fb_info *fbi;
    struct { int type; } panel;
    int dcm_state; unsigned iova;
};
struct mdss_mdp_data { struct { unsigned addr, len; } p[1]; int num_planes; };
struct mdss_mdp_pipe { int id; };
static int votes, gets, puts, locks, clocks, fail, kicks, frees;
static struct mdss_data_type display_data;
static struct mdss_overlay_private overlay = {.ctl=1};
static struct mdss_mdp_data buf[2];
static struct mdss_mdp_pipe pipes[2]={{0},{1}};
#define mfd_to_mdata(f) (&display_data)
#define mfd_to_mdp5_data(f) (&overlay)
#define mdss_fb_is_power_off(f) 0
#define is_split_lm(f) 0
static int mutex_lock_interruptible(int *l) { assert(!locks++); return 0; }
static void mutex_unlock(int *l) { assert(locks--==1); }
static void mdss_mdp_clk_ctrl(int on) { clocks += on ? 1 : -1; assert(clocks>=0); }
static int mdss_mdp_overlay_start(struct msm_fb_data_type *m) { return fail==1 ? -EIO : 0; }
static int mdss_iommu_ctrl(int on) {
    if (on) { gets++; votes++; return fail==2 ? -EIO : votes; }
    puts++; assert(votes>0); return --votes;
}
static int attached(void) { return 1; }
static int mdss_mdp_overlay_get_fb_pipe(void *f,struct mdss_mdp_pipe **p,int mux) {
    *p=&pipes[mux==MDSS_MDP_MIXER_MUX_RIGHT]; return fail==3 ? -ENOMEM : 0;
}
static int mdss_mdp_pipe_map(struct mdss_mdp_pipe *p) {return fail==4 ? -EBUSY : 0;}
static void mdss_mdp_pipe_unmap(struct mdss_mdp_pipe *p) {}
static struct mdss_mdp_data *mdss_mdp_overlay_buf_alloc(void *f,struct mdss_mdp_pipe *p) {
    return fail==5 ? NULL : &buf[p->id];
}
static void mdss_mdp_overlay_buf_free(void *f,void *b) {frees++;}
static void kickoff(struct msm_fb_data_type *f, void *d) { assert(!locks); kicks++; }
""", [(mdp,"mdss_iommu_ctrl_balanced"),
      ("drivers/video/msm/mdss/mdss_mdp_overlay.c","mdss_mdp_overlay_pan_display")], """
int main(void)
{
    struct util ops={mdss_iommu_ctrl_balanced,attached};
    struct fb_info fb={.fix={100,4096,100},.var={0,0,32,100,FB_ACTIVATE_VBL}};
    struct msm_fb_data_type f={.mdp={&overlay,kickoff},.fbi=&fb,.iova=8192};
    display_data.mdss_util=&ops; display_data.max_pipe_width=200;
    for (int prior=0;prior<=2;prior++) {
        votes=prior; gets=puts=kicks=frees=0;
        fb.var.yoffset=50;
        mdss_mdp_overlay_pan_display(&f);
        assert(votes==prior && !gets && !puts && !locks && !clocks);
        fb.var.yoffset=0;
        for (fail=1;fail<=5;fail++) {
            int before=gets;
            mdss_mdp_overlay_pan_display(&f);
            assert(gets==before+(fail!=1) && gets==puts && votes==prior);
            assert(!locks && !clocks && !kicks);
        }
        fail=0; f.iova=0;
        mdss_mdp_overlay_pan_display(&f);
        assert(frees==1 && !kicks && gets==puts && votes==prior);
        f.iova=8192; fb.var.xres=201;
        mdss_mdp_overlay_pan_display(&f);
        assert(kicks==1 && !locks && !clocks && gets==puts && votes==prior);
        assert(buf[0].p[0].addr==8192 && buf[1].p[0].len==4096);
    }
    return 0;
}
""", arm_display=True)

check("JACTIVE FSA8038: optional board wiring, polarity and probe errors", """
struct device { void *of_node; };
enum of_gpio_flags { OF_GPIO_ACTIVE_LOW = 1 };
enum { GPIOF_OUT_INIT_LOW = 0, GPIOF_OUT_INIT_HIGH = 2 };
static int present, provider_gpio, request_error, active_low, lookups, requests, level;
static const void *of_find_property(void *node, const char *name, void *len)
{
    assert(node && !strcmp(name, "qcom,fsa8038_enable"));
    return present ? node : NULL;
}
static int of_get_named_gpio_flags(void *node, const char *name, int i,
                                   enum of_gpio_flags *flags)
{
    assert(node && i == 0 && !strcmp(name, "qcom,fsa8038_enable"));
    ++lookups;
    *flags = active_low;
    return provider_gpio;
}
static int devm_gpio_request_one(struct device *dev, int gpio, int flags, const char *label)
{
    assert(dev && gpio == provider_gpio && !strcmp(label, "fsa8038 enable"));
    ++requests;
    level = flags;
    return request_error;
}
""", [("sound/soc/msm/msm8974.c", "jactive_enable_fsa8038")], """
int main(void)
{
    struct device dev = { &dev };
    assert(jactive_enable_fsa8038(&dev) == 0 && !lookups && !requests);
    present = 1;
    provider_gpio = -517;
    assert(jactive_enable_fsa8038(&dev) == -517 && lookups == 1 && !requests);
    provider_gpio = -EINVAL;
    assert(jactive_enable_fsa8038(&dev) == -EINVAL && !requests);
    provider_gpio = 23;
    request_error = -EBUSY;
    assert(jactive_enable_fsa8038(&dev) == -EBUSY && requests == 1);
    request_error = 0;
    assert(!jactive_enable_fsa8038(&dev) && level == GPIOF_OUT_INIT_HIGH);
    active_low = 1;
    assert(!jactive_enable_fsa8038(&dev) && level == GPIOF_OUT_INIT_LOW);
    return 0;
}
""")

vadc = "drivers/hwmon/qpnp-adc-voltage.c"
check("PM8941 VADC: channel lookup, reference fallback and synchronous completion", """
#include <stdint.h>
#define pr_debug(...) ((void)0)
#define pr_err(...) ((void)0)
enum qpnp_vadc_channels { REF_625MV = 9, SPARE1 = 3, MPP4_DIV3 = 35 };
enum { PATH_SCALING_NONE = 1, SCALE_NONE = 1 };
struct channel { int channel_num, chan_path_prescaling, adc_scale_fn; };
struct properties { int offset_gain_numerator, offset_gain_denominator; };
struct mux { int amux_channel; struct properties *chan_prop; };
struct adc { struct channel *adc_channels; struct mux *amux_prop; void *adc_prop; };
struct qpnp_vadc_chip { struct adc *adc; int max_channels_available, vadc_iadc_sync_lock; };
struct qpnp_vadc_result { int adc_code; };
static int reads, scales, unlocks, conversion_error;
static const struct { int num, den; } qpnp_vadc_amux_scaling_ratio[] = { {1,3} };
static int qpnp_vadc_read_conversion_result(struct qpnp_vadc_chip *v, int *code)
{
    ++reads;
    *code = 27;
    return conversion_error;
}
static void scale(struct qpnp_vadc_chip *v, int code, void *p, struct properties *c,
                  struct qpnp_vadc_result *r)
{
    assert(code == 27 && c->offset_gain_denominator == 3);
    ++scales;
}
static const struct {
    void (*chan)(struct qpnp_vadc_chip *, int, void *, struct properties *, struct qpnp_vadc_result *);
} vadc_scale_fn[] = { {scale} };
static void qpnp_vadc_unlock(struct qpnp_vadc_chip *v)
{
    assert(!v->vadc_iadc_sync_lock);
    ++unlocks;
}
""", [(vadc, "qpnp_vadc_channel_index"), (vadc, "qpnp_vadc_625mv_channel_sel"),
      (vadc, "qpnp_vadc_iadc_sync_complete_request")], """
int main(void)
{
    struct channel channels[] = {{REF_625MV, 0, 0}, {SPARE1, 0, 0}};
    struct properties props = {0};
    struct mux mux = {0, &props};
    struct adc adc = {channels, &mux, NULL};
    struct qpnp_vadc_chip v = {&adc, 0, 1};
    struct qpnp_vadc_result result = {0};
    uint32_t ref = 0;
    assert(qpnp_vadc_channel_index(&v, REF_625MV) == -EINVAL);
    qpnp_vadc_625mv_channel_sel(&v, &ref);
    assert(ref == REF_625MV);
    v.max_channels_available = 2;
    assert(qpnp_vadc_channel_index(&v, REF_625MV) == 0);
    assert(qpnp_vadc_channel_index(&v, SPARE1) == 1);
    qpnp_vadc_625mv_channel_sel(&v, &ref);
    assert(ref == SPARE1);
    assert(qpnp_vadc_iadc_sync_complete_request(&v, MPP4_DIV3, &result) == -EINVAL);
    assert(unlocks == 1 && !reads && !scales);
    v.vadc_iadc_sync_lock = 1;
    assert(!qpnp_vadc_iadc_sync_complete_request(&v, SPARE1, &result));
    assert(unlocks == 2 && reads == 1 && scales == 1);
    conversion_error = -EIO;
    v.vadc_iadc_sync_lock = 1;
    assert(qpnp_vadc_iadc_sync_complete_request(&v, SPARE1, &result) == -EIO);
    assert(unlocks == 3 && reads == 2 && scales == 1);
    return 0;
}
""")

bcmdhd = "drivers/net/wireless/bcmdhd/src/"
sdio_shim, sdio_test = Path(__file__).with_name("sdio_start_test.c").read_text().split("/* production functions */")
sdio_functions = [
    ("bcmsdio/sys/bcmsdh_sdmmc_linux.c", ("dummy_probe", "sdio_func_reg_notify", "sdio_func_unreg_notify")),
    ("bcmsdio/sys/bcmsdh_linux.c", ("bcmsdh_reg_sdio_notify", "bcmsdh_unreg_sdio_notify")),
    ("dhd/sys/dhd_sdio.c", ("dhd_bus_reg_sdio_notify", "dhd_bus_unreg_sdio_notify")),
    ("dhd/sys/dhd_linux_platdev.c", ("dhd_sdio_start_adapter", "dhd_wifi_platform_load_sdio",
                                     "dhd_wifi_platform_load", "wifi_plat_dev_drv_probe")),
]
check("BCM SDIO notifier ownership, adapter startup, retries, deferral and rollback",
      sdio_shim, [(bcmdhd + path, fn) for path, names in sdio_functions for fn in names],
      sdio_test, arm_display=True)

# Keep the production queue's static initializers in the executable fixture.
dsi_host = "drivers/video/msm/mdss/mdss_dsi_host.c"
source = (ROOT / dsi_host).read_text()
worker = function(dsi_host, "dsi_event_thread")
assert "init_waitqueue_head" not in worker and "spin_lock_init" not in worker
definitions = source[source.index("#define DSI_EVENT_Q_MAX"):source.index("static int dsi_start_event_thread")]
before, after = Path(__file__).with_name("dsi_host_test.c").read_text().split("/* PRODUCTION FUNCTIONS */")
check("DSI host: three DMA failures, worker and IRQ registration failure, retry, early IRQ and two controllers",
      before + definitions + "\nstatic struct task_struct *kthread_run(int (*)(void *), void *, const char *);",
      [("drivers/video/msm/mdss/mdss_dsi_cmd.c", "mdss_dsi_buf_alloc")] +
      [(dsi_host, f) for f in ("dsi_start_event_thread", "dsi_free_cmd_buf", "mdss_dsi_ctrl_init", "dsi_send_events", "dsi_pop_event", "dsi_cancel_events", "mdss_dsi_ctrl_deinit")],
      after, arm_display=True)

clock = "drivers/video/msm/mdss/msm_mdss_io_8974.c"
check("DSI clock provider preserves both clients' votes on bus/link failure", """
typedef unsigned u32;
typedef unsigned char u8;
#define DSI_BUS_CLKS 1
#define DSI_LINK_CLKS 2
#define pr_debug(...) ((void)0)
#define pr_warn(...) ((void)0)
#define pr_err(...) ((void)0)
struct mdss_dsi_ctrl_pdata { u32 bus_clk_cnt, link_clk_cnt; int ndx; };
static struct mdss_dsi_ctrl_pdata a, b;
static int dsi_clk_lock, peer, fault, bus[2], link[2];
static void mutex_lock(int *p) { assert(!*p); *p=1; }
static void mutex_unlock(int *p) { assert(*p); *p=0; }
#define mdss_dsi_sync_wait_trigger(c) peer
#define mdss_dsi_get_other_ctrl(c) (&b)
#define mdss_dsi_is_ctrl_clk_slave(c) 0
#define mdss_dsi_get_ctrl_clk_master() (&b)
static int mdss_dsi_clk_ctrl_sub(struct mdss_dsi_ctrl_pdata *c,int type,int en) {
    int *state = type==DSI_BUS_CLKS ? bus : link;
    assert(dsi_clk_lock);
    if (fault == 1 + 4*en + 2*c->ndx + (type==DSI_LINK_CLKS)) return -EIO;
    state[c->ndx] += en ? 1 : -1;
    assert(state[c->ndx]==en);
    return 0;
}
""", [(clock,"__mdss_dsi_update_clk_cnt"),(clock,"mdss_dsi_clk_ctrl")], """
int main(void) {
    a.ndx=0; b.ndx=1; peer=1;
    assert(mdss_dsi_clk_ctrl(&a,2,1)==-EINVAL && !a.link_clk_cnt && !b.link_clk_cnt);
    for (fault=5; fault<=8; fault++) {
        assert(mdss_dsi_clk_ctrl(&a,3,1)==-EIO && !a.bus_clk_cnt && !a.link_clk_cnt);
        assert(!b.bus_clk_cnt && !b.link_clk_cnt && !bus[0] && !bus[1] && !link[0] && !link[1]);
    }
    fault=0; assert(!mdss_dsi_clk_ctrl(&a,3,1));
    assert(mdss_dsi_clk_ctrl(&a,1,0)==-EBUSY && a.bus_clk_cnt==1 && b.bus_clk_cnt==1);
    for (fault=1; fault<=4; fault++) {
        assert(mdss_dsi_clk_ctrl(&a,3,0)==-EIO);
        assert(a.bus_clk_cnt==1 && a.link_clk_cnt==1 && b.bus_clk_cnt==1 && b.link_clk_cnt==1);
        assert(bus[0] && bus[1] && link[0] && link[1]);
    }
    fault=0; assert(!mdss_dsi_clk_ctrl(&a,3,0));
    assert(!mdss_dsi_clk_ctrl(&a,1,1));
    fault=6; assert(mdss_dsi_clk_ctrl(&a,3,1)==-EIO);
    assert(a.bus_clk_cnt==1 && b.bus_clk_cnt==1 && !a.link_clk_cnt && !b.link_clk_cnt);
    fault=0; assert(!mdss_dsi_clk_ctrl(&a,1,0));
    assert(!bus[0] && !bus[1] && !link[0] && !link[1] && !dsi_clk_lock);
    return 0;
}
""", arm_display=True)

check("DSI cached revision, clock failure, cold start rollback and splash mask", """
typedef unsigned u32;
struct mipi_panel_info {int lp11_init,init_delay,force_clk_lane_hs;};
struct mdss_panel_info {int panel_power_state,ulps_suspend_enabled,type;struct mipi_panel_info mipi;};
struct mdss_panel_data {struct mdss_panel_info panel_info;};
struct mdss_dsi_ctrl_pdata {int hw_rev,ndx,ulps,off_clocks_released;char *ctrl_base;struct mdss_panel_data panel_data;};
#define container_of(p,t,m) ((t*)((char*)(p)-offsetof(t,m)))
#define DSI_BUS_CLKS 1
#define DSI_LINK_CLKS 2
#define DSI_ALL_CLKS 3
#define MIPI_CMD_PANEL 4
#define MDSS_PANEL_POWER_ON 1
#define MDSS_PANEL_POWER_OFF 0
#define pr_debug(...) ((void)0)
#define pr_err(...) ((void)0)
#define wmb() ((void)0)
static int bus, link, fault, reads, phy, reset, masks;
static int mdss_dsi_clk_ctrl(struct mdss_dsi_ctrl_pdata *c,int t,int en) {
    if (en && fault==t) return -EIO;
    if (t&1) bus+=en?1:-1;
    if (t&2) link+=en?1:-1;
    assert(bus>=0 && link>=0);
    return 0;
}
static int read_hw(void) { assert(bus>0); reads++; return 0x103; }
#define MIPI_INP(addr) read_hw()
#define MIPI_OUTP(addr,v) do {assert(bus && link && (v));} while (0)
#define mdss_dsi_is_panel_on_interactive(p) ((p)->panel_info.panel_power_state==1)
static void mdss_dsi_restore_intr_mask(void *p){assert(bus);masks++;}
static int mdss_dsi_panel_power_ctrl(struct mdss_panel_data *p,int state){p->panel_info.panel_power_state=state;return 0;}
#define mdss_dsi_phy_sw_reset(c) do {assert(bus);phy++;} while(0)
#define mdss_dsi_phy_init(c) assert(bus)
#define mdss_dsi_ctrl_setup(c) assert(bus)
#define mdss_dsi_sw_reset(c,v) do {assert(bus && link);reset++;} while(0)
#define mdss_dsi_pinctrl_set_state(c,v) 0
#define mdss_dsi_panel_reset(c,v) (fault==7?-EIO:0)
#define usleep(t) ((void)0)
""", [(host,"mdss_dsi_get_hw_revision"),("drivers/video/msm/mdss/mdss_dsi.c","mdss_dsi_on")], """
int main(void) {
    struct mdss_dsi_ctrl_pdata c={0};
    fault=1; assert(mdss_dsi_get_hw_revision(&c)==-EIO && !c.hw_rev && !reads);
    fault=0; assert(!mdss_dsi_get_hw_revision(&c) && reads==1 && !bus && c.hw_rev==0x103);
    fault=1; assert(!mdss_dsi_get_hw_revision(&c) && reads==1);
    assert(mdss_dsi_on(&c.panel_data)==-EIO && !phy && !reset && !bus && !c.panel_data.panel_info.panel_power_state);
    fault=2; assert(mdss_dsi_on(&c.panel_data)==-EIO && phy==1 && !reset && !bus && !link && !c.panel_data.panel_info.panel_power_state);
    c.panel_data.panel_info.mipi.lp11_init=1;
    fault=7; assert(mdss_dsi_on(&c.panel_data)==-EIO && !bus && !link && !c.panel_data.panel_info.panel_power_state);
    fault=0; assert(!mdss_dsi_on(&c.panel_data) && bus==1 && link==1);
    fault=1; assert(mdss_dsi_on(&c.panel_data)==-EIO && !masks && bus==1 && link==1);
    fault=0; assert(!mdss_dsi_on(&c.panel_data) && masks==1 && bus==1 && link==1);
    return 0;
}
""", arm_display=True)

check("video stop unlocks on busy/error and only clears context on success", """
#define MDSS_MDP_INTF0 1
#define MASTER_CTX 0
#define pr_err(...) ((void)0)
#define IS_ERR_VALUE(x) ((x)<0)
#define MDSS_XLOG(...) ((void)0)
struct mdss_mdp_ctl { int offlock,intf_num;void *intf_ctx[1], *panel_data; };
static int stop_rc, resets;
static void mutex_lock(int *l){assert(!*l);*l=1;}
static void mutex_unlock(int *l){assert(*l);*l=0;}
static int mdss_mdp_video_intfs_stop(struct mdss_mdp_ctl *c,void *p,int n){assert(c->offlock && n==0);return stop_rc;}
static void mdss_mdp_ctl_reset(struct mdss_mdp_ctl *c){assert(c->offlock);resets++;}
""", [(video,"mdss_mdp_video_stop")], """
int main(void) {
    struct mdss_mdp_ctl c={.intf_num=1,.intf_ctx={(void*)1}};
    stop_rc=-EBUSY; assert(mdss_mdp_video_stop(&c,0)==-EBUSY && !c.offlock && c.intf_ctx[0]);
    stop_rc=-EIO; assert(mdss_mdp_video_stop(&c,0)==-EIO && !c.offlock && !resets);
    stop_rc=0; assert(!mdss_mdp_video_stop(&c,0) && !c.offlock && !c.intf_ctx[0] && resets==1);
    return 0;
}
""", arm_display=True)

cache = "arch/arm/mach-msm/cache_erp.c"
cache_src = (ROOT/cache).read_text()
cache_defs = "\n".join(line for line in cache_src.splitlines() if line.startswith("#define L2ESR_"))
check("L2 exceptions accept only isolated corrected tag/data status for every CPU mask", """
typedef unsigned u32;
#define BIT(n) (1U<<(n))
""" + cache_defs, [(cache,"l2_isolated_corrected_error")], """
int main(void) {
    for (unsigned cpu=0; cpu<16; cpu++) {
        unsigned m=cpu<<16;
        assert(!l2_isolated_corrected_error(m));
        assert(l2_isolated_corrected_error(m|4) && l2_isolated_corrected_error(m|16));
        assert(l2_isolated_corrected_error(m|20));
        for (unsigned bit=0; bit<32; bit++) {
            if (bit==2 || bit==4 || (bit>=16 && bit<20)) continue;
            assert(!l2_isolated_corrected_error(m|4|BIT(bit)));
        }
    }
    return 0;
}
""", arm_display=True)


check("panel power-down retry retains context and shuts down timing and bandwidth once", """
typedef unsigned u32;
#define MDSS_EVENT_BLANK 1
#define MDSS_EVENT_PANEL_OFF 2
#define MDSS_MDP_IRQ_INTF_VSYNC 3
#define MDSS_MDP_IRQ_INTF_UNDER_RUN 4
#define pr_debug(...) ((void)0)
struct mdss_mdp_ctl {int intf_num;};
struct mdss_panel_info {int fps;};
struct mdss_mdp_video_ctx {int intf_num,ref_cnt;bool timegen_en,panel_off_pending;};
static int fault, blanks, offs, stops, bandwidth, callbacks;
static int mdss_mdp_ctl_intf_event(void *c,int ev,void *p){
    if(ev==1)blanks++;else offs++;
    return ev==fault?-EIO:0;
}
#define mdss_panel_get_framerate(p) ((p)->fps)
static void mdss_mdp_turn_off_time_engine(void *c,struct mdss_mdp_video_ctx *ctx,int t){
    assert(ctx->timegen_en && t==17);ctx->timegen_en=false;stops++;
}
static void mdss_bus_bandwidth_ctrl(bool en){assert(!en);bandwidth++;}
#define mdss_mdp_set_intr_callback(a,b,c,d) ((void)callbacks++)
""", [(video,"mdss_mdp_video_ctx_stop")], """
int main(void){
    struct mdss_mdp_ctl c={0};struct mdss_panel_info p={60};
    struct mdss_mdp_video_ctx ctx={.timegen_en=true,.ref_cnt=1};
    fault=1;assert(mdss_mdp_video_ctx_stop(&c,&p,&ctx)==-EIO && ctx.timegen_en && !stops);
    fault=2;assert(mdss_mdp_video_ctx_stop(&c,&p,&ctx)==-EIO && !ctx.timegen_en);
    assert(ctx.panel_off_pending && ctx.ref_cnt==1 && bandwidth==1 && !callbacks);
    fault=0;assert(!mdss_mdp_video_ctx_stop(&c,&p,&ctx) && !ctx.panel_off_pending && !ctx.ref_cnt);
    assert(blanks==2 && offs==2 && stops==1 && callbacks==2 && bandwidth==1);
    return 0;
}
""",arm_display=True)

check("framebuffer gets panel data at probe; failure balances parent and skips completion", """
#define ENOENT 2
#define EPROBE_DEFER 517
#define pr_err(...) ((void)0)
#define pr_info(...) ((void)0)
struct device_node {struct device_node *parent;};
struct device {struct device_node *of_node;};
struct platform_device {struct device dev;};
struct mdss_panel_data {bool active;};
struct ops {void (*panel_register_done)(struct mdss_panel_data*);};
static struct ops *mdp_instance;
static struct device_node root,node={&root};
static struct platform_device master,fb;
static int fault, existing, put_calls, nodes, ready, probes;
static struct device_node *of_parse_phandle(void *n,const char *name,int arg){return fault==1?NULL:&node;}
static struct platform_device *of_find_device_by_node(struct device_node *n){
    if(n==&root) return fault==2?NULL:&master;
    return existing?&fb:NULL;
}
static void put_device(void *d){put_calls++;}
static void of_node_put(void *n){nodes++;}
static int mdss_fb_register_extra_panel(struct platform_device *d,void *p){return fault==4?-EINVAL:0;}
static struct platform_device *of_platform_device_create_pdata(void *n,void *id,struct mdss_panel_data *p,void *parent){
    assert(parent==&master.dev && p && p->active);probes++;return fault==3?NULL:&fb;
}
static void done(struct mdss_panel_data *p){assert(p->active);ready++;}
""", [("drivers/video/msm/mdss/mdss_fb.c","mdss_register_panel")], """
int main(void){
    struct ops ops={done};struct platform_device dev={{&node}};struct mdss_panel_data p={0};
    assert(mdss_register_panel(&dev,&p)==-EPROBE_DEFER);
    mdp_instance=&ops;
    for(fault=1;fault<=3;fault++)assert(mdss_register_panel(&dev,&p)==-ENODEV && !ready);
    assert(put_calls==1 && nodes==2 && probes==1);
    fault=0;assert(!mdss_register_panel(&dev,&p) && ready==1 && probes==2);
    existing=1;fault=4;assert(mdss_register_panel(&dev,&p)==-EINVAL && ready==1);
    fault=0;assert(!mdss_register_panel(&dev,&p) && ready==1 && put_calls==6 && nodes==5);
    return 0;
}
""", arm_display=True)

platform = "drivers/base/platform.c"
check("OF board-owned panel survives failed registration, replacement and normal release", """
#define GFP_KERNEL 0
#define container_of(p,t,m) ((t*)((char*)(p)-offsetof(t,m)))
struct device {void *platform_data;void (*release)(struct device *);};
struct platform_device {struct device dev;void *mfd_cell,*resource;};
struct platform_object {struct platform_device pdev;void *borrowed_data;};
static int board, owned, replacement, frees, node_puts, objects, fail_copy;
static struct platform_object a;
static void kfree(void *p) {
    assert(p!=&board);
    if (p==&owned || p==&replacement) frees++;
    if (p==&a) objects++;
}
static void *kmemdup(const void *p,size_t n,int gfp){return fail_copy?NULL:&replacement;}
static void of_device_node_put(void *p){node_puts++;}
""", [(platform,f) for f in ("platform_device_release",
      "platform_device_init_borrowed_data","platform_device_add_data")], """
int main(void) {
    a.pdev.dev.release=platform_device_release;
    platform_device_init_borrowed_data(&a.pdev,&board);
    platform_device_release(&a.pdev.dev);
    assert(!frees && node_puts==1 && objects==1);
    fail_copy=1;
    assert(platform_device_add_data(&a.pdev,&owned,4)==-ENOMEM && a.pdev.dev.platform_data==&board);
    fail_copy=0;
    assert(!platform_device_add_data(&a.pdev,&owned,4) && !a.borrowed_data && !frees);
    platform_device_release(&a.pdev.dev);
    assert(frees==1 && node_puts==2 && objects==2);
    a.pdev.dev.platform_data=&owned;
    assert(!platform_device_add_data(&a.pdev,NULL,0) && !a.pdev.dev.platform_data && frees==2);
    a.pdev.dev.release=NULL; a.pdev.dev.platform_data=&owned;
    assert(!platform_device_add_data(&a.pdev,NULL,0) && frees==3);
    return 0;
}
""", arm_display=True)

check("S6D6FA0 command results control panel state across ON and OFF retries", """
typedef unsigned u32;
#define DSI_CTRL_LEFT 0
#define DSI_LP_MODE 1
#define DSI_HS_MODE 2
#define CMD_REQ_COMMIT 1
#define CMD_REQ_HS_MODE 8
#define CMD_REQ_LP_MODE 4
#define DYNAMIC_MODE_SWITCH_IMMEDIATE 5
#define MDSS_PANEL_BLANK_UNBLANK 0
#define MDSS_PANEL_BLANK_BLANK 1
#define pr_err(...) ((void)0)
#define pr_debug(...) ((void)0)
#define container_of(p,t,m) ((t*)((char*)(p)-offsetof(t,m)))
struct dsi_panel_cmds {int cmd_cnt,link_state; void *cmds;};
struct mdss_panel_info {int dcs_cmd_by_left,blank_state;struct {int mode,boot_mode,dms_mode;} mipi;};
struct mdss_panel_data {struct mdss_panel_info panel_info;};
struct dcs_cmd_req {void *cmds,*cb;int cmds_cnt,flags,rlen;};
struct mdss_dsi_ctrl_pdata {int ndx,jactive_pwm;struct mdss_panel_data panel_data;
    struct dsi_panel_cmds on_cmds,post_dms_on_cmds,off_cmds;};
static int result, calls, flags;
static int mdss_dsi_cmdlist_put(void *c,struct dcs_cmd_req *r){calls++; flags=r->flags;return result;}
""", [(panel,fn) for fn in ("mdss_dsi_panel_cmds_send","mdss_dsi_panel_on","mdss_dsi_panel_off")],"""
int main(void){
    struct mdss_dsi_ctrl_pdata c={.jactive_pwm=1,.on_cmds={2,1},.off_cmds={1,2}};
    struct mdss_panel_data *p=&c.panel_data;
    p->panel_info.blank_state=1;
    result=0;assert(mdss_dsi_panel_on(p)==-EIO && p->panel_info.blank_state==1);
    result=-EBUSY;assert(mdss_dsi_panel_on(p)==-EBUSY && p->panel_info.blank_state==1);
    result=32;assert(!mdss_dsi_panel_on(p) && !p->panel_info.blank_state && flags==5);
    result=-EIO;assert(mdss_dsi_panel_off(p)==-EIO && !p->panel_info.blank_state);
    result=4;assert(!mdss_dsi_panel_off(p) && p->panel_info.blank_state && flags==9);
    c.ndx=1;p->panel_info.dcs_cmd_by_left=1;result=-EIO;
    assert(!mdss_dsi_panel_on(p) && calls==5);
    return 0;
}
""", arm_display=True)

# Exercise the caller as well as cleanup. A successful ctl_start transfers
# ownership to the powered overlay even when the border fill later times out.
overlay_start = "drivers/video/msm/mdss/mdss_mdp_overlay.c"
overlay_prelude = """
#ifndef EPERM
#define EPERM 1
#define ETIMEDOUT 110
#endif
typedef unsigned u32;
struct mdss_panel_data {
    struct panel_info { bool cont_splash_enabled; int type; } panel_info;
    bool defer_splash_kickoff;
    struct mdss_panel_data *next;
};
struct mdss_mdp_video_ctx { int running; };
struct mdss_mdp_ctl {
    struct mdss_panel_data *panel_data;
    struct mdss_mdp_video_ctx *intf_ctx[1];
    bool is_video_mode, on;
};
struct mdss_data_type {
    bool batfet, handoff_pending, idle_pc_enabled;
    int active_intf_cnt;
    struct util { bool (*iommu_attached)(void); int (*iommu_ctrl)(int); } *mdss_util;
};
struct mdss_overlay_private {
    struct mdss_mdp_ctl *ctl;
    struct mdss_data_type *mdata;
    bool handoff, pipes_used;
    unsigned splash_mem_addr, splash_mem_size;
};
struct msm_fb_data_type {
    struct panel_info *panel_info;
    struct { bool iommu_dynamic_attached; } splash_info;
    struct mdss_overlay_private *overlay;
    struct { int notifier; } mdp_sync_pt_data;
    struct platform_device { int dev; } *pdev;
};
static int clocks, pm, resumes, idle, active, starts, destroys, notifiers, attaches;
static int resume_rc, iommu_rc, start_rc;
static struct mdss_data_type data;
#define IS_ERR_VALUE(r) ((r)<0)
#define MIPI_CMD_PANEL 2
#define mfd_to_mdp5_data(f) ((f)->overlay)
#define mdss_mdp_get_mdata() (&data)
#define mdss_mdp_ctl_is_power_on(c) ((c)->on)
#define mdss_mdp_batfet_ctrl(d,v) ((d)->batfet=(v))
#define mdss_mdp_release_splash_pipe(f) ((void)0)
#define pr_debug(...) ((void)0)
#define pr_warn(...) ((void)0)
#define pr_err(...) ((void)0)
#define mutex_lock(x) ((void)0)
#define mutex_unlock(x) ((void)0)
#define list_empty(x) (!*(x))
#define MDP_BLOCK_POWER_ON 1
#define MDP_BLOCK_POWER_OFF 0
#define mdss_mdp_clk_ctrl(v) (clocks+=(v)?1:-1)
#define mdss_hw_init(d) ((void)0)
#define atomic_inc(p) (++*(p))
#define atomic_dec(p) (--*(p))
#define mdss_mdp_ctl_notifier_register(c,n) (++notifiers)
#define pm_runtime_get_sync(x) (++pm,++resumes,resume_rc)
#define pm_runtime_put_noidle(x) (--pm)
#define pm_runtime_put(x) (++idle,--pm)
static bool attached(void) { return false; }
static int mdss_iommu_ctrl(int on) {
    if (on && iommu_rc) return iommu_rc;
    attaches += on ? 1 : -1;
    return 0;
}
static struct util ops={attached, mdss_iommu_ctrl};
static int mdss_mdp_ctl_start(struct mdss_mdp_ctl *c,bool h) {
    assert(clocks==1 && !h && data.active_intf_cnt==1);
    starts++;
    c->on=true;
    if (!start_rc) active++;
    return start_rc;
}
static void mdss_mdp_ctl_destroy(struct mdss_mdp_ctl *c) { destroys++; c->on=false; }
"""
check("overlay start PM ownership, idle-PC, failed resume, attach and ctl start", overlay_prelude + """
#define mdss_mdp_splash_cleanup(f,b) 0
""", [(overlay_start, "mdss_mdp_overlay_start")], """
int main(void) {
    struct mdss_panel_data p={.defer_splash_kickoff=true};
    struct mdss_mdp_ctl ctl={.panel_data=&p};
    struct mdss_overlay_private o={.ctl=&ctl,.mdata=&data};
    struct msm_fb_data_type f={.panel_info=&p.panel_info,.overlay=&o};
    data.mdss_util=&ops;
    resume_rc=-EIO;
    assert(mdss_mdp_overlay_start(&f)==-EIO);
    assert(!pm && !clocks && !idle && !starts && !destroys);
    resume_rc=1; iommu_rc=-EBUSY;
    assert(mdss_mdp_overlay_start(&f)==-EBUSY);
    assert(!pm && !clocks && idle==1 && !starts && !attaches && o.ctl==&ctl);
    iommu_rc=0; start_rc=-EIO;
    assert(mdss_mdp_overlay_start(&f)==-EIO && !o.ctl && destroys==1);
    assert(!data.active_intf_cnt && !pm && idle==2 && !clocks && !attaches);
    assert(mdss_mdp_overlay_start(&f)==-ENODEV && resumes==3);
    o.ctl=&ctl; data.idle_pc_enabled=true; p.panel_info.type=MIPI_CMD_PANEL;
    assert(mdss_mdp_overlay_start(&f)==-EIO && !o.ctl && destroys==2);
    assert(!pm && !clocks && resumes==3 && idle==2 && !data.active_intf_cnt);
    o.ctl=&ctl; start_rc=0; p.panel_info.type=1;
    assert(!mdss_mdp_overlay_start(&f) && !mdss_mdp_overlay_start(&f));
    assert(pm==1 && resumes==4 && active==1 && notifiers==1 && !clocks);
    assert(data.active_intf_cnt==1 && !attaches);
    return 0;
}
""", arm_display=True)

check("overlay to video splash handoff, failed stop, retry and single release", overlay_prelude + """
#define MASTER_CTX 0
#define MDSS_EVENT_CONT_SPLASH_BEGIN 1
#define MDSS_EVENT_CONT_SPLASH_FINISH 2
#define MDSS_MDP_PIPE_TYPE_RGB 1
#define MDSS_MDP_PIPE_TYPE_VIG 2
#define MDSS_MDP_PIPE_TYPE_DMA 3
#define MDSS_MDP_REG_CTL_LAYER(i) (i)
#define MDSS_MDP_REG_CTL_FLUSH 2
#define MDSS_MDP_LM_BORDER_COLOR 0
#define BIT(n) (1u<<(n))
#define mdss_mdp_get_split_ctl(c) NULL
#define is_pingpong_split(m) 0
#define mdss_mdp_ctl_read(c,r) 1
#define mdss_mdp_ctl_write(c,r,v) ((void)(v))
#define msleep(t) assert((t)==20)
#define mdss_mdp_ctl_splash_finish mdss_mdp_video_reconfigure_splash_done
#define mdp_video_read(ctx,r) ((ctx)->running)
static int fault, commits, waits, stops, released, pipes, begin, finish, off;
static int mdss_mdp_ctl_intf_event(void *ctl, int ev, void *arg) {
    if (ev==MDSS_EVENT_CONT_SPLASH_BEGIN) begin++;
    else finish++;
    return fault==ev+3 ? -EIO : 0;
}
static void mdp_stop(struct mdss_mdp_video_ctx *ctx) {
    assert(clocks==1 && pm==1 && data.handoff_pending);
    stops++;
    if (fault!=3) ctx->running=0;
}
#define mdp_video_write(ctx,r,v) mdp_stop(ctx)
static int mdss_mdp_display_commit(void *c,void *a,void *b){ commits++; return fault==1?-EIO:0; }
static int mdss_mdp_display_wait4comp(void *c){ waits++; return fault?-ETIMEDOUT:0; }
#define mdss_mdp_handoff_cleanup_pipes(f,t) (++pipes)
static void memblock_free(unsigned addr,unsigned size) {
    assert(addr==0x3200000 && size==0x1f00000 && !released && clocks==1);
}
#define mdss_free_bootmem(a,n) (++released)
static void mdss_mdp_footswitch_ctrl_splash(int x) {
    assert(!x && released==1 && data.handoff_pending);
    data.handoff_pending=false; off++;
}
""", [
    ("drivers/video/msm/mdss/mdss_mdp_intf_video.c","mdss_mdp_video_reconfigure_splash_done"),
    ("drivers/video/msm/mdss/mdss_mdp_splash_logo.c","mdss_mdp_splash_cleanup"),
    (overlay_start,"mdss_mdp_overlay_start")
], """
int main(void) {
    for(int i=0;i<6;i++) {
        struct mdss_panel_data p={.panel_info={true,1},.defer_splash_kickoff=true};
        struct mdss_mdp_video_ctx ctx={1};
        struct mdss_mdp_ctl ctl={.panel_data=&p,.is_video_mode=true,.intf_ctx={&ctx}};
        struct mdss_overlay_private o={.ctl=&ctl,.mdata=&data,.handoff=true,
             .splash_mem_addr=0x3200000,.splash_mem_size=0x1f00000};
        struct msm_fb_data_type f={.panel_info=&p.panel_info,.overlay=&o};
        data=(struct mdss_data_type){.handoff_pending=true,.mdss_util=&ops};
        commits=waits=stops=released=pipes=begin=finish=off=0;
        pm=resumes=starts=active=notifiers=0;
        fault=i;
        assert(!mdss_mdp_overlay_start(&f) && !pm && !starts);
        o.pipes_used=true;
        int ret=mdss_mdp_overlay_start(&f);
        assert(ret==(i==0?0:i==2?-ETIMEDOUT:i==3?-EBUSY:-EIO));
        assert(o.ctl==&ctl && ctl.on && !destroys && data.active_intf_cnt==1);
        assert(!clocks && pm==1 && !attaches && !idle && pipes==3);
        if (i>=3) {
            assert(mdss_mdp_overlay_start(&f)==ret && !o.handoff);
            assert(p.panel_info.cont_splash_enabled && o.splash_mem_addr && !released);
            assert(!clocks && !off && data.handoff_pending && !destroys);
            fault=0;
        }
        assert(!mdss_mdp_overlay_start(&f) && !mdss_mdp_overlay_start(&f));
        assert(!p.panel_info.cont_splash_enabled && !data.handoff_pending);
        assert(!o.splash_mem_addr && !o.splash_mem_size && released==1 && off==1);
        assert(!clocks && pm==1 && resumes==1 && notifiers==1 && starts==1 && active==1);
        assert(commits==1 && waits==(i!=1) && pipes==3 && ctx.running==(i==0));
        assert(begin==(i>=3?3:(i!=0)) && finish==(i==5?3:(i!=0)));
    }
    return 0;
}
""", arm_display=True)

video_source = "drivers/video/msm/mdss/mdss_mdp_intf_video.c"
def macro(path, name):
    text = (ROOT / path).read_text()
    start = text.index("#define " + name + "(")
    return text[start:text.index("\n\n", start)] + "\n"


check("VSYNC polling with an IRQ completion, unrelated status, own status and timeout",
      macro("include/linux/iopoll.h", "readl_poll_timeout") +
      macro(video_source, "MDP_INTR_MASK_INTF_VSYNC") + """
#ifndef ETIMEDOUT
#define ETIMEDOUT 110
#endif
typedef unsigned u32;
typedef int ktime_t;
struct completion { unsigned done; };
struct mdss_mdp_ctl;
struct mdss_mdp_vsync_handler { void (*vsync_handler)(struct mdss_mdp_ctl *, ktime_t); };
struct mdss_mdp_video_ctx {
    bool polling_en;
    int poll_cnt;
    struct mdss_mdp_vsync_handler *vsync_handlers;
    struct completion vsync_comp;
};
struct mdss_mdp_ctl { struct mdss_mdp_video_ctx *intf_ctx[1]; int intf_num,vsync_cnt; };
static int clocks, callbacks, ticks;
static u32 bits;
#define MASTER_CTX 0
#define MDSS_MDP_INTF0 1
#define MDSS_MDP_IRQ_INTF_VSYNC 25
#define MDP_BLOCK_POWER_ON 1
#define MDP_BLOCK_POWER_OFF 0
#define mdss_mdp_clk_ctrl(v) (clocks+=(v)?1:-1)
#define MDSS_XLOG(...) ((void)0)
#define pr_debug(...) ((void)0)
#define pr_err(...) ((void)0)
#define pr_warn(...) ((void)0)
#define spin_lock(x) ((void)0)
#define spin_unlock(x) ((void)0)
#define spin_lock_irqsave(x,f) ((f)=1)
#define spin_unlock_irqrestore(x,f) assert((f)==1)
#define list_for_each_entry(t,h,n) for ((t)=*(h);(t);(t)=NULL)
#define UINT_MAX (~0u)
#define __wake_up_common(...) ((void)0)
#define ktime_get() (++ticks)
#define ktime_compare(a,b) ((a)-(b))
#define ktime_add_us(a,b) ((a)+(b))
#define VSYNC_TIMEOUT_US 3
#define readl(a) (bits)
#define might_sleep_if(x) ((void)0)
#define usleep_range(a,b) ((void)0)
static void count(struct mdss_mdp_ctl *c, ktime_t now) { callbacks++; }
""", [
    ("kernel/sched/core.c","complete_all"),
    ("kernel/sched/core.c","try_wait_for_completion"),
    (video_source, "mdss_mdp_video_vsync_intr_done"),
    (video_source, "mdss_mdp_video_pollwait")
], """
int main(void) {
    struct mdss_mdp_vsync_handler handler={count};
    struct mdss_mdp_video_ctx ctx={.vsync_handlers=&handler};
    struct mdss_mdp_ctl ctl={.intf_ctx={&ctx},.intf_num=MDSS_MDP_INTF0+1};
    const u32 own=1u<<27, other=1u<<25;
    for (int event=0;event<6;event++) {
        callbacks=ctx.poll_cnt=ctx.vsync_comp.done=0;
        bits=event==0||event==5?other:event==1?0:event==2?own:event==3?own|other:0;
        if (event<2) mdss_mdp_video_vsync_intr_done(&ctl);
        int rc=mdss_mdp_video_pollwait(&ctl);
        assert(!clocks && rc==(event<4?0:-ETIMEDOUT));
        assert(callbacks==(event<4) && ctx.poll_cnt==(event<4));
    }
    return 0;
}
""", arm_display=True)
