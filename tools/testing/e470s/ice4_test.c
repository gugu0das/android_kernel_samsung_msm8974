/* Production functions are inserted by check_ice4.py. */
typedef unsigned char u8;
typedef unsigned int u32;
#define BIT(n) (1U << (n))
#define ARRAY_SIZE(a) (sizeof(a)/sizeof((a)[0]))
#define min(a,b) ((a)<(b)?(a):(b))
#define ERR_PTR(n) ((void *)(long)(n))
#define PTR_ERR(p) ((long)(p))
#define IS_ERR(p) ((unsigned long)(p) >= (unsigned long)-4095)
#define EPROBE_DEFER 517
#ifdef ICE4_ARM_TEST
#define ENOENT 2
#define ERANGE 34
#define ETIMEDOUT 110
#define EOPNOTSUPP 95
#endif
#define clk_mmss_gp0_clk_src 0x081d3661
#define clk_camss_gp0_clk 0xcee7e51d
#define ICE4_RATE 24000000
#define ICE4_OUTPUT_ADDR 0x6c
#define ICE4_OUTPUT_BANK 0xfc
#define ICE4_WLAN_EN BIT(3)
#define I2C_FUNC_SMBUS_BYTE_DATA 1
#define GPIOF_IN 1
#define GPIOF_OUT_INIT_LOW 2
#define REGULATOR_VOLTAGE 1
#define GFP_KERNEL 0
#define THIS_MODULE NULL
#define dev_err(...) ((void)0)
#define dev_info(...) ((void)0)
struct device_node { int id; };
struct device { struct device_node *of_node; };
struct clk { int id; };
struct gpio { int gpio, flags; const char *label; };
struct of_phandle_args { int args_count; u32 args[1]; struct device_node *np; };
struct pinctrl {};
struct pinctrl_state { int id; };
struct i2c_client { struct device dev; int addr; void *adapter, *priv; };
struct i2c_device_id {};
struct regulator_dev { void *priv; };
struct regulator_config { int ena_gpio; struct device *dev; struct device_node *of_node; void *driver_data, *init_data; };
struct regulator_ops { int (*enable)(struct regulator_dev *); int (*disable)(struct regulator_dev *); int (*is_enabled)(struct regulator_dev *); };
struct regulator_desc { const char *name; int type; struct regulator_ops *ops; void *owner; };
static struct device_node root={0}, child={1}, provider={2}, sdcc2={3};
static bool virtual_binding, bad_slot;
static struct device adapter={&root};
static struct i2c_client client={{&child},0x19,&adapter}, dummy;
static struct clk clocks[2]={{0},{1}};
static struct pinctrl mux;
static struct pinctrl_state states[2]={{0},{1}};
static struct regulator_dev reg;
static int lookup_error, invalid_id, clock_error, bad_rate, enable_error;
static int refs, gated, shifted_bits, trailing, download_count, input, shift_level;
static int requested_pins;
static int mode, settle, pin_busy, remux_error, cd_stuck, cd_low, reads, writes;
static int read_failures, write_failures, write_land, corrupt_ack, bank, observed_change;
static bool pins_owned;
static int registered, dummy_owned, publish_error, awake, hw_done, fail_after, other_board;
static int is(const char *a, const char *b) { while (*a && *a == *b) { ++a; ++b; } return *a == *b; }
#define for_each_available_child_of_node(parent,n) for ((n)=&child;(n);(n)=NULL)
static int of_machine_is_compatible(const char *s) { return !other_board && is(s,"samsung,jactivelteskt"); }
static int of_device_is_compatible(struct device_node *n,const char *s) { return (n==&sdcc2 && is(s,"qcom,sdhci-msm")) || (n==&provider && is(s,"qcom,mmsscc-8974v2")) || (n==&child && is(s,"samsung,e470s-ice4")); }
static int of_device_is_available(struct device_node *n) { return n==&provider || n==&sdcc2; }
static void *of_find_property(struct device_node *n,const char *k,void *len) { return n==&child && virtual_binding && is(k,"samsung,sdio-host") ? n : NULL; }
static struct device_node *of_parse_phandle(struct device_node *n,const char *k,int idx) { return &sdcc2; }
static int of_alias_get_id(struct device_node *n,const char *name) { return n==&sdcc2 && !bad_slot ? 2 : -1; }
static bool of_property_read_bool(struct device_node *n,const char *name) { return n==&sdcc2 && is(name,"samsung,virtual-card-detect"); }
static void of_node_put(struct device_node *n) { (void)n; }
static int of_property_match_string(struct device_node *n,const char *key,const char *name) { return is(name,"source")?0:1; }
static int of_parse_phandle_with_args(struct device_node *n,const char *p,const char *cells,int i,struct of_phandle_args *a) { a->args_count=1; a->np=&provider; a->args[0]=invalid_id?0:(i?clk_camss_gp0_clk:clk_mmss_gp0_clk_src); return 0; }
static struct clk *of_clk_get_by_name(struct device_node *n,const char *name) { int i=!is(name,"source"); if(lookup_error==i+1) return ERR_PTR(-ENOENT); ++refs; return &clocks[i]; }
static void clk_put(struct clk *c) { assert(!IS_ERR(c) && refs>0); --refs; }
static int clk_set_rate(struct clk *c,int rate) { assert(c==clocks && rate==ICE4_RATE); return clock_error; }
static int clk_get_rate(struct clk *c) { return bad_rate==c->id+1?19200000:ICE4_RATE; }
static int clk_prepare_enable(struct clk *c) { assert(c==&clocks[1] && !gated); if(enable_error) return enable_error; gated=1; return 0; }
static void clk_disable_unprepare(struct clk *c) { assert(c==&clocks[1] && gated==1); gated=0; }
static int of_get_named_gpio(struct device_node *n,const char *s,int index) {
	if(is(s,"samsung,reset-gpios")) return 58;
	if(is(s,"samsung,creset-gpios")) return 57;
	if(is(s,"samsung,cdone-gpios")) return 53;
	if(is(s,"samsung,irda-wake-gpios")) return 4;
	return is(s,"qcom,sda-gpio")?29:30;
}
static struct pinctrl *devm_pinctrl_get(struct device *d) { return &mux; }
static struct pinctrl_state *pinctrl_lookup_state(struct pinctrl *p,const char *s) { return &states[!is(s,"ice4-program")]; }
static int pinctrl_select_state(struct pinctrl *p,struct pinctrl_state *s) { mode=s->id; if(mode) { assert(!gated); return remux_error; } return 0; }
static int devm_gpio_request_one(struct device *d,int gpio,int flags,const char *s) { ++requested_pins; return 0; }
static int gpio_request_array(struct gpio *list,int n) { assert(n==2); return pin_busy; }
static void gpio_free_array(struct gpio *list,int n) { (void)list; }
static void cond_resched(void) {}
static void usleep_range(int a,int b) { if(a==10000) { assert(mode==1 && !gated); ++settle; } }
static void udelay(int us) { assert(us==5); }
static void gpio_set_value_cansleep(int gpio,int v);
static int gpio_get_value_cansleep(int gpio) { assert(gpio==53); return cd_stuck || (!cd_low && hw_done); }
static void *devm_kzalloc(struct device *d,size_t size,int flags) { static unsigned long storage[64]; assert(size<=sizeof(storage)); memset(storage,0,sizeof(storage)); return storage; }
static int i2c_check_functionality(void *a,int flags) { return 1; }
static struct i2c_client *i2c_new_dummy(void *a,int addr) { assert(addr==0x6c && !dummy_owned); dummy_owned=1; return &dummy; }
static void i2c_unregister_device(struct i2c_client *c) { assert(c==&dummy && dummy_owned); dummy_owned=0; }
static int i2c_smbus_read_byte_data(struct i2c_client *c,int cmd) { assert(c==&dummy && cmd==0xfc && mode==1 && settle && gated && awake); ++reads; if(read_failures) { --read_failures; return -EIO; } if(observed_change && writes) { bank|=0x40; observed_change=0; } return bank; }
static int i2c_smbus_write_byte_data(struct i2c_client *c,int cmd,int val) { assert(c==&dummy && cmd==0xfc && mode==1 && gated && awake); assert(((bank ^ val) & ~8) == 0); ++writes; if(write_failures) { --write_failures; if(write_land) bank=val; return -EIO; } if(!corrupt_ack) bank=val; return 0; }
static void *rdev_get_drvdata(struct regulator_dev *d) { return d->priv; }
static void *of_get_regulator_init_data(struct device *d,struct device_node *n) { return d; }
static struct regulator_dev *regulator_register(const struct regulator_desc *r,struct regulator_config *c) { assert(reads && c->ena_gpio<0); if(publish_error) return ERR_PTR(-EIO); reg.priv=c->driver_data; ++registered; return &reg; }
static void regulator_unregister(struct regulator_dev *d) { assert(registered && d==&reg); --registered; }
static void i2c_set_clientdata(struct i2c_client *c,void *p) { c->priv=p; }
static void *i2c_get_clientdata(struct i2c_client *c) { return c->priv; }

/* QUP PM calls from the real driver are inserted below. Requesting a pin
 * already held by the adapter is busy; a free would lose that ownership. */
static const char *i2c_rsrcs[] = { "i2c_clk", "i2c_sda" };
struct qup_platform { bool clk_ctl_xfer; };
struct qup_i2c_dev {
	struct qup_platform *pdata;
	bool bus_pins_owned;
	int i2c_gpios[2], pwr_state;
};
#define MSM_I2C_PM_ACTIVE 1
static int generic_requests, generic_frees;
static int gpio_request(int pin, const char *label) { ++generic_requests; return pins_owned ? -EBUSY : 0; }
static void gpio_free(int pin) { assert(!pins_owned); ++generic_frees; }
static void i2c_qup_clk_path_postponed_register(struct qup_i2c_dev *q) {}
static void i2c_qup_clk_path_unvote(struct qup_i2c_dev *q) {}
static void i2c_qup_clk_path_vote(struct qup_i2c_dev *q) {}
static void i2c_qup_pm_suspend_clk(struct qup_i2c_dev *q) {}
static void i2c_qup_pm_resume_clk(struct qup_i2c_dev *q) {}

/* driver under test */

static void gpio_set_value_cansleep(int gpio,int v)
{
	if(gpio==58) { awake=v; return; }
	if(gpio==57 && !v) { hw_done=0; shifted_bits=trailing=0; ++download_count; }
	if(gpio==29) { input=v; shift_level=1; }
	if(gpio!=30 || !v) return;
	assert(mode==0 && gated);
	if(shift_level) {
		int bit=(ice4_24m[shifted_bits/8]>>(7-(shifted_bits%8)))&1;
		assert(input==bit);
		++shifted_bits; shift_level=0;
	} else {
		assert(shifted_bits==(int)sizeof(ice4_24m)*8);
		if(++trailing==200 && download_count>fail_after) hw_done=1;
	}
}

int main(void)
{
#ifndef ICE4_ARM_TEST
	other_board=1; assert(e470s_ice4_prepare_bus(&adapter,&pins_owned)==0 && refs==0); other_board=0;
	invalid_id=1; assert(e470s_ice4_prepare_bus(&adapter,&pins_owned)==-EINVAL); invalid_id=0;
	for(lookup_error=1;lookup_error<=2;lookup_error++)
		assert(e470s_ice4_prepare_bus(&adapter,&pins_owned)==-EPROBE_DEFER && !refs && !download_count);
	lookup_error=0;
	pin_busy=-EBUSY; assert(e470s_ice4_prepare_bus(&adapter,&pins_owned)==-EBUSY); pin_busy=0;
	requested_pins=0;
	clock_error=-EIO; assert(e470s_ice4_prepare_bus(&adapter,&pins_owned)==-EIO); clock_error=0;
	for(bad_rate=1;bad_rate<=2;bad_rate++) assert(e470s_ice4_prepare_bus(&adapter,&pins_owned)==-ERANGE && !gated);
	bad_rate=0;
	enable_error=-EIO; assert(e470s_ice4_prepare_bus(&adapter,&pins_owned)==-EIO); enable_error=0;
	assert(!requested_pins && !pins_owned && !gated && !refs);
	cd_stuck=1; assert(e470s_ice4_prepare_bus(&adapter,&pins_owned)==-ETIMEDOUT && !shifted_bits); cd_stuck=0;
	cd_low=1; assert(e470s_ice4_prepare_bus(&adapter,&pins_owned)==-ETIMEDOUT && !settle); cd_low=0;
	remux_error=-EIO; assert(e470s_ice4_prepare_bus(&adapter,&pins_owned)==-EIO && !settle); remux_error=0;
	fail_after=download_count+1;
#endif
	assert(!e470s_ice4_prepare_bus(&adapter,&pins_owned) && mode==1 && settle==1 && !gated && !refs);
	assert(trailing==200 && shifted_bits==8*sizeof(ice4_24m));
	bank=0x32;
#ifndef ICE4_ARM_TEST
	read_failures=2; assert(ice4_probe(&client,NULL)==-EIO && !registered && !dummy_owned && !refs);
	publish_error=1; assert(ice4_probe(&client,NULL)==-EIO && !dummy_owned && !refs); publish_error=0;
#endif
	assert(pins_owned);
	struct qup_platform pdata = { };
	struct qup_i2c_dev qup = { .pdata = &pdata, .i2c_gpios = { 30, 29 },
				   .bus_pins_owned = pins_owned };
	for (int i=0; i<2; i++) {
		i2c_qup_resume(&qup);
		i2c_qup_suspend(&qup);
	}
	assert(mode==1 && generic_requests==0 && generic_frees==0);
	assert(!ice4_probe(&client,NULL) && registered && !writes);
	assert(!ice4_wlan_enable(&reg) && bank==0x3a && ice4_wlan_enabled(&reg)==1);
	assert(!ice4_wlan_disable(&reg) && bank==0x32);
	read_failures=2; writes=0; assert(ice4_wlan_enable(&reg)==-EIO && !writes);
	write_failures=2; assert(ice4_wlan_enable(&reg)==-EIO && bank==0x32);
	writes=0; write_failures=1; write_land=1; observed_change=1;
	assert(!ice4_wlan_enable(&reg) && writes==1 && bank==0x7a);
	corrupt_ack=1; assert(ice4_wlan_disable(&reg)==-EIO && bank==0x7a); corrupt_ack=0;
	cd_low=1; assert(ice4_wlan_enable(&reg)==-EIO && !gated);
	assert(!ice4_remove(&client) && !refs && !registered && !dummy_owned);
	check_slot();
	pins_owned = false;
	qup.bus_pins_owned = false;
	i2c_qup_resume(&qup);
	i2c_qup_suspend(&qup);
	assert(generic_requests==2 && generic_frees==2);
	return 0;
}
