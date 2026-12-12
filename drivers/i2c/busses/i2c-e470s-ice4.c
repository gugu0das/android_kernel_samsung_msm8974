// SPDX-License-Identifier: GPL-2.0
/* Samsung JACTIVE ICE4 configuration port and BCM4335 enable output. */
#include <linux/clk.h>
#include <linux/delay.h>
#include <linux/gpio.h>
#include <linux/i2c.h>
#include <linux/mmc/e470s-sdio.h>
#include <linux/module.h>
#include <linux/of_gpio.h>
#include <linux/pinctrl/consumer.h>
#include <linux/regulator/driver.h>
#include <linux/regulator/of_regulator.h>
#include <linux/slab.h>
#include <dt-bindings/clock/msm-clocks-8974.h>
#include "i2c-e470s-ice4.h"

#define ICE4_RATE 24000000
#define ICE4_OUTPUT_ADDR 0x6c
#define ICE4_OUTPUT_BANK 0xfc
#define ICE4_WLAN_EN BIT(3)

static const u8 ice4_24m[] = {
#include "e470s-ice4-24m.inc"
};

struct ice4 {
	struct e470s_wlan_power power;
	struct clk *source;
	struct clk *gate;
	int reset;
	int done;
	struct i2c_client *output;
	struct regulator_dev *wlan;
};

static struct clk *ice4_clock(struct device_node *node, const char *name, u32 id)
{
	struct of_phandle_args args;
	struct clk *clk;
	int index, ret;

	index = of_property_match_string(node, "clock-names", name);
	if (index < 0)
		return ERR_PTR(index);
	ret = of_parse_phandle_with_args(node, "clocks", "#clock-cells", index, &args);
	if (ret)
		return ERR_PTR(ret);
	ret = args.args_count == 1 && args.args[0] == id &&
		of_device_is_available(args.np) &&
		of_device_is_compatible(args.np, "qcom,mmsscc-8974v2");
	of_node_put(args.np);
	if (!ret)
		return ERR_PTR(-EINVAL);

	/* This clock core uses ENOENT both before provider registration and
	 * for an unknown ID. Only defer after checking the board binding. */
	clk = of_clk_get_by_name(node, name);
	if (IS_ERR(clk) && PTR_ERR(clk) == -ENOENT)
		return ERR_PTR(-EPROBE_DEFER);
	return clk;
}

static int ice4_resources(struct ice4 *ice, struct device_node *node)
{
	ice->reset = of_get_named_gpio(node, "samsung,reset-gpios", 0);
	if (ice->reset < 0)
		return ice->reset;
	ice->done = of_get_named_gpio(node, "samsung,cdone-gpios", 0);
	if (ice->done < 0)
		return ice->done;
	ice->source = ice4_clock(node, "source", clk_mmss_gp0_clk_src);
	if (IS_ERR(ice->source))
		return PTR_ERR(ice->source);
	ice->gate = ice4_clock(node, "gate", clk_camss_gp0_clk);
	if (IS_ERR(ice->gate)) {
		clk_put(ice->source);
		return PTR_ERR(ice->gate);
	}
	return 0;
}

static void ice4_put_clocks(struct ice4 *ice)
{
	clk_put(ice->gate);
	clk_put(ice->source);
}

static int ice4_gate_on(struct ice4 *ice)
{
	int ret = clk_set_rate(ice->source, ICE4_RATE);

	if (ret)
		return ret;
	if (clk_get_rate(ice->source) != ICE4_RATE)
		return -ERANGE;
	ret = clk_prepare_enable(ice->gate);
	if (ret)
		return ret;
	if (clk_get_rate(ice->gate) != ICE4_RATE) {
		clk_disable_unprepare(ice->gate);
		return -ERANGE;
	}
	return 0;
}

static void ice4_wake(struct ice4 *ice)
{
	gpio_set_value_cansleep(ice->reset, 1);
	usleep_range(1000, 2000);
}

static void ice4_clock_off(struct ice4 *ice)
{
	usleep_range(20000, 25000);
	gpio_set_value_cansleep(ice->reset, 0);
	clk_disable_unprepare(ice->gate);
}

static void ice4_shift(int data, int clock)
{
	size_t i;
	int bit;

	for (i = 0; i < sizeof(ice4_24m); i++) {
		for (bit = 7; bit >= 0; bit--) {
			gpio_set_value_cansleep(clock, 0);
			gpio_set_value_cansleep(data, !!(ice4_24m[i] & BIT(bit)));
			gpio_set_value_cansleep(clock, 1);
		}
		cond_resched();
	}
	for (i = 0; i < 200; i++) {
		gpio_set_value_cansleep(clock, 0);
		gpio_set_value_cansleep(clock, 1);
	}
}

static int ice4_download(struct ice4 *ice, int creset, int data, int clock)
{
	int ret, attempt;

	ice4_wake(ice);
	ret = -ETIMEDOUT;
	for (attempt = 0; attempt < 2; attempt++) {
		gpio_set_value_cansleep(ice->reset, 0);
		gpio_set_value_cansleep(creset, 0);
		usleep_range(30, 50);
		gpio_set_value_cansleep(creset, 1);
		usleep_range(1000, 1300);
		if (gpio_get_value_cansleep(ice->done) != 0)
			continue;
		ice4_shift(data, clock);
		usleep_range(50, 70);
		if (gpio_get_value_cansleep(ice->done) == 1) {
			udelay(5);
			ret = 0;
			break;
		}
	}
	return ret;
}

/* No adapter exists yet. Return the shared data/clock pads to QUP on every
 * exit after mux selection, including a partial pinctrl-select failure. */
static int ice4_program(struct device *dev, struct device_node *node)
{
	struct pinctrl *mux;
	struct pinctrl_state *serial, *i2c;
	struct gpio pins[2];
	struct ice4 ice;
	int creset, wake, data, clock, ret, restore;

	data = of_get_named_gpio(dev->of_node, "qcom,sda-gpio", 0);
	clock = of_get_named_gpio(dev->of_node, "qcom,scl-gpio", 0);
	creset = of_get_named_gpio(node, "samsung,creset-gpios", 0);
	wake = of_get_named_gpio(node, "samsung,irda-wake-gpios", 0);
	if (data < 0 || clock < 0 || creset < 0 || wake < 0)
		return min(min(data, clock), min(creset, wake));
	mux = devm_pinctrl_get(dev);
	if (IS_ERR(mux))
		return PTR_ERR(mux);
	serial = pinctrl_lookup_state(mux, "ice4-program");
	if (IS_ERR(serial))
		return PTR_ERR(serial);
	i2c = pinctrl_lookup_state(mux, "ice4-i2c");
	if (IS_ERR(i2c))
		return PTR_ERR(i2c);
	ret = ice4_resources(&ice, node);
	if (ret)
		return ret;
	/* Verify both clock rates before driving configuration or reset pins. */
	ret = ice4_gate_on(&ice);
	if (ret)
		goto out;
	ret = devm_gpio_request_one(dev, wake, GPIOF_OUT_INIT_LOW, "ice4-ir-idle");
	if (ret)
		goto ungate;
	ret = devm_gpio_request_one(dev, creset, GPIOF_OUT_INIT_LOW, "ice4-config-reset");
	if (ret)
		goto ungate;
	/* The adapter owns both shared pins during configuration and in I2C
	 * mode. QUP must not request or free this pair again during PM. */
	ret = devm_gpio_request_one(dev, data, GPIOF_OUT_INIT_LOW, "ice4-data");
	if (ret)
		goto ungate;
	ret = devm_gpio_request_one(dev, clock, GPIOF_OUT_INIT_LOW, "ice4-clock");
	if (ret)
		goto ungate;
	pins[0] = (struct gpio){ ice.done, GPIOF_IN, "ice4-done" };
	pins[1] = (struct gpio){ ice.reset, GPIOF_OUT_INIT_LOW, "ice4-reset" };
	ret = gpio_request_array(pins, ARRAY_SIZE(pins));
	if (ret)
		goto ungate;
	ret = pinctrl_select_state(mux, serial);
	if (!ret) {
		ret = ice4_download(&ice, creset, data, clock);
		ice4_clock_off(&ice);
	} else {
		clk_disable_unprepare(ice.gate);
	}
	gpio_free_array(pins, ARRAY_SIZE(pins));
	restore = pinctrl_select_state(mux, i2c);
	if (!ret)
		ret = restore;
	if (!ret)
		usleep_range(10000, 12000);
	goto out;
ungate:
	clk_disable_unprepare(ice.gate);
out:
	ice4_put_clocks(&ice);
	return ret;
}

int e470s_ice4_prepare_bus(struct device *adapter, bool *pins_owned)
{
	struct device_node *node;
	int ret;

	*pins_owned = false;
	if (!of_machine_is_compatible("samsung,jactivelteskt"))
		return 0;
	for_each_available_child_of_node(adapter->of_node, node) {
		if (!of_device_is_compatible(node, "samsung,e470s-ice4"))
			continue;
		ret = ice4_program(adapter, node);
		of_node_put(node);
		if (!ret)
			*pins_owned = true;
		else if (ret != -EPROBE_DEFER)
			dev_err(adapter, "ICE4 configuration failed: %d\n", ret);
		return ret;
	}
	return 0;
}

/* The output bank also contains BT and MHL signals. Always read the hardware
 * bank before changing WLAN_EN. A failed write may still have reached the
 * device; retry with a fresh read instead of retaining a speculative shadow. */
static int ice4_bank(struct ice4 *ice, int requested)
{
	int attempt, ret, value;

	for (attempt = 0; attempt < 2; attempt++) {
		if (gpio_get_value_cansleep(ice->done) != 1)
			return -EIO;
		ret = ice4_gate_on(ice);
		if (ret)
			return ret;
		ice4_wake(ice);
		ret = i2c_smbus_read_byte_data(ice->output, ICE4_OUTPUT_BANK);
		if (ret >= 0 && requested >= 0) {
			value = requested ? ret | ICE4_WLAN_EN : ret & ~ICE4_WLAN_EN;
			if (value != ret) {
				ret = i2c_smbus_write_byte_data(ice->output,
							ICE4_OUTPUT_BANK, value);
				if (!ret) {
					ret = i2c_smbus_read_byte_data(ice->output,
								ICE4_OUTPUT_BANK);
					if (ret >= 0)
						ret = ret == value ? 0 : -EIO;
				}
			} else {
				ret = 0;
			}
		} else if (ret >= 0) {
			ret = !!(ret & ICE4_WLAN_EN);
		}
		ice4_clock_off(ice);
		if (ret >= 0)
			return ret;
	}
	return ret;
}

static int ice4_sdio_bank(struct e470s_wlan_power *power, int requested)
{
	return ice4_bank(container_of(power, struct ice4, power), requested);
}

static int ice4_wlan_enable(struct regulator_dev *rdev)
{
	return ice4_bank(rdev_get_drvdata(rdev), 1);
}

static int ice4_wlan_disable(struct regulator_dev *rdev)
{
	return ice4_bank(rdev_get_drvdata(rdev), 0);
}

static int ice4_wlan_enabled(struct regulator_dev *rdev)
{
	return ice4_bank(rdev_get_drvdata(rdev), -1);
}

static struct regulator_ops ice4_wlan_ops = {
	.enable = ice4_wlan_enable,
	.disable = ice4_wlan_disable,
	.is_enabled = ice4_wlan_enabled,
};

static const struct regulator_desc ice4_wlan_desc = {
	.name = "e470s-wlan-en",
	.type = REGULATOR_VOLTAGE,
	.ops = &ice4_wlan_ops,
	.owner = THIS_MODULE,
};

static int ice4_probe(struct i2c_client *client, const struct i2c_device_id *id)
{
	struct regulator_config config = { .ena_gpio = -EINVAL };
	struct device *dev = &client->dev;
	struct ice4 *ice;
	int ret;

	if (!of_machine_is_compatible("samsung,jactivelteskt") || !dev->of_node ||
	    !of_device_is_compatible(dev->of_node, "samsung,e470s-ice4") ||
	    client->addr != 0x19)
		return -ENODEV;
	if (!i2c_check_functionality(client->adapter, I2C_FUNC_SMBUS_BYTE_DATA))
		return -EOPNOTSUPP;
	ice = devm_kzalloc(dev, sizeof(*ice), GFP_KERNEL);
	if (!ice)
		return -ENOMEM;
	ret = ice4_resources(ice, dev->of_node);
	if (ret)
		return ret;
	ret = devm_gpio_request_one(dev, ice->done, GPIOF_IN, "ice4-done");
	if (ret)
		goto put;
	ret = devm_gpio_request_one(dev, ice->reset, GPIOF_OUT_INIT_LOW, "ice4-reset");
	if (ret)
		goto put;
	ice->output = i2c_new_dummy(client->adapter, ICE4_OUTPUT_ADDR);
	if (!ice->output) {
		ret = -EBUSY;
		goto put;
	}
	ret = ice4_bank(ice, -1);
	if (ret < 0)
		goto release;
	/* In the enumeration profile SDCC2 owns this output exclusively.
	 * Keep the regulator interface for the original supplier-only DT. */
	if (of_find_property(dev->of_node, "samsung,sdio-host", NULL)) {
		ice->power.host_node = of_parse_phandle(dev->of_node, "samsung,sdio-host", 0);
		if (!ice->power.host_node ||
		    !of_device_is_available(ice->power.host_node) ||
		    of_alias_get_id(ice->power.host_node, "sdhc") != 2 ||
		    !of_device_is_compatible(ice->power.host_node, "qcom,sdhci-msm") ||
		    !of_property_read_bool(ice->power.host_node, "samsung,virtual-card-detect")) {
			ret = -EINVAL;
			goto put_node;
		}
		ice->power.bank = ice4_sdio_bank;
		ret = e470s_wlan_register(&ice->power);
		if (ret)
			goto put_node;
		i2c_set_clientdata(client, ice);
		dev_info(dev, "ICE4 ready for SDCC2 virtual card detection\n");
		return 0;
	}

	config.dev = dev;
	config.of_node = dev->of_node;
	config.driver_data = ice;
	config.init_data = of_get_regulator_init_data(dev, config.of_node);
	if (!config.init_data) {
		ret = -ENOMEM;
		goto release;
	}
	ice->wlan = regulator_register(&ice4_wlan_desc, &config);
	if (IS_ERR(ice->wlan)) {
		ret = PTR_ERR(ice->wlan);
		goto release;
	}
	i2c_set_clientdata(client, ice);
	dev_info(dev, "ICE4 ready, WLAN_EN bank readable\n");
	return 0;
put_node:
	of_node_put(ice->power.host_node);
release:
	i2c_unregister_device(ice->output);
put:
	ice4_put_clocks(ice);
	return ret;
}

static int ice4_remove(struct i2c_client *client)
{
	struct ice4 *ice = i2c_get_clientdata(client);

	if (ice->power.host_node) {
		e470s_wlan_unregister(&ice->power);
		of_node_put(ice->power.host_node);
	} else {
		regulator_unregister(ice->wlan);
	}
	i2c_unregister_device(ice->output);
	ice4_put_clocks(ice);
	return 0;
}

static const struct of_device_id ice4_match[] = {
	{ .compatible = "samsung,e470s-ice4" },
	{ }
};

static const struct i2c_device_id ice4_ids[] = {
	{ "e470s-ice4", 0 },
	{ }
};

static struct i2c_driver ice4_driver = {
	.driver = { .name = "e470s-ice4", .of_match_table = ice4_match },
	.probe = ice4_probe,
	.remove = ice4_remove,
	.id_table = ice4_ids,
};
module_i2c_driver(ice4_driver);
MODULE_LICENSE("GPL v2");
