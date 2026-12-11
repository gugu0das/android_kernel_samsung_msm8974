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
    start = re.search(r"^static [^;\n]+\b" + name + r"\(", src, re.M).start()
    return src[start:src.index("\n}", start) + 2]


def check(label, prelude, functions, test):
    with tempfile.TemporaryDirectory() as directory:
        c = Path(directory, "test.c")
        exe = Path(directory, "test")
        c.write_text("#include <assert.h>\n#include <stdbool.h>\n#include <errno.h>\n"
                     "#include <stddef.h>\n#include <string.h>\n" + prelude + "\n" +
                     "\n".join(function(*args) for args in functions) + "\n" + test)
        subprocess.run([os.getenv("CC", "cc"), "-std=gnu99", "-Wall", "-Werror",
                        str(c), "-o", str(exe)], check=True)
        subprocess.run([str(exe)], check=True)
        print("PASS", label)


panel = "drivers/video/msm/mdss/mdss_dsi_panel.c"
check("panel cold start, handoff, power-down and every GPIO failure", """
#define CTRL_STATE_PANEL_INIT 1
struct mdss_dsi_ctrl_pdata {
    int disp_en_gpio, bklt_en_gpio, rst_gpio, mode_gpio, ctrl_state;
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
    c.panel_data.panel_info.cont_splash_enabled=false;
    for (fail=1;fail<=3;fail++) {
        n=0; assert(jactive_panel_reset(&c,1)==-5);
        assert(events[n-3]==103 && events[n-2]==102 && events[n-1]==101);
        if(fail==3) assert(events[n-5]==-2 && events[n-4]==-1);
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
