/*
 * MAX77803 charger telemetry for Samsung JACTIVE.
 * Status decoding follows Samsung's max77803_charger.c.
 * Released under the GNU General Public License version 2.
 */
#include <linux/i2c.h>
#include <linux/module.h>
#include <linux/of.h>
#include <linux/power_supply.h>
#include <linux/slab.h>

#define MAX77803_ID2		0x21
#define MAX77803_INT_OK		0xb2
#define MAX77803_DETAILS_01	0xb4
#define MAX77803_CHGIN_OK	BIT(6)

struct max77803_monitor {
	struct power_supply supply;
	struct i2c_client *client;
};

static enum power_supply_property max77803_props[] = {
	POWER_SUPPLY_PROP_ONLINE,
	POWER_SUPPLY_PROP_STATUS,
};

static int max77803_charge_state(int details)
{
	switch (details & 0x0f) {
	case 0: case 1: case 2:
		return POWER_SUPPLY_STATUS_CHARGING;
	case 3: case 4:
		return POWER_SUPPLY_STATUS_FULL;
	case 5: case 6: case 7:
		return POWER_SUPPLY_STATUS_NOT_CHARGING;
	case 8: case 10: case 11:
		return POWER_SUPPLY_STATUS_DISCHARGING;
	default:
		return POWER_SUPPLY_STATUS_UNKNOWN;
	}
}

static int max77803_monitor_get(struct power_supply *supply,
		enum power_supply_property prop, union power_supply_propval *val)
{
	struct max77803_monitor *mon = container_of(supply,
						   struct max77803_monitor, supply);
	int raw;

	switch (prop) {
	case POWER_SUPPLY_PROP_ONLINE:
		raw = i2c_smbus_read_byte_data(mon->client, MAX77803_INT_OK);
		if (raw < 0)
			return raw;
		val->intval = !!(raw & MAX77803_CHGIN_OK);
		return 0;
	case POWER_SUPPLY_PROP_STATUS:
		raw = i2c_smbus_read_byte_data(mon->client, MAX77803_DETAILS_01);
		if (raw < 0)
			return raw;
		val->intval = max77803_charge_state(raw);
		return 0;
	default:
		return -EINVAL;
	}
}

static int max77803_monitor_probe(struct i2c_client *client,
				  const struct i2c_device_id *id)
{
	struct max77803_monitor *mon;
	int version;

	if (!i2c_check_functionality(client->adapter, I2C_FUNC_SMBUS_READ_BYTE_DATA))
		return -EOPNOTSUPP;
	version = i2c_smbus_read_byte_data(client, MAX77803_ID2);
	if (version < 0)
		return version;
	mon = devm_kzalloc(&client->dev, sizeof(*mon), GFP_KERNEL);
	if (!mon)
		return -ENOMEM;
	mon->client = client;
	mon->supply.name = "max77803-input";
	mon->supply.type = POWER_SUPPLY_TYPE_MAINS;
	mon->supply.properties = max77803_props;
	mon->supply.num_properties = ARRAY_SIZE(max77803_props);
	mon->supply.get_property = max77803_monitor_get;
	i2c_set_clientdata(client, mon);
	dev_info(&client->dev, "MAX77803 revision %d version %d\n",
		 version & 7, version >> 3);
	return power_supply_register(&client->dev, &mon->supply);
}

static int max77803_monitor_remove(struct i2c_client *client)
{
	struct max77803_monitor *mon = i2c_get_clientdata(client);

	power_supply_unregister(&mon->supply);
	return 0;
}

static const struct of_device_id max77803_monitor_match[] = {
	{ .compatible = "samsung,e470s-max77803" }, {}
};
MODULE_DEVICE_TABLE(of, max77803_monitor_match);
static const struct i2c_device_id max77803_monitor_ids[] = {
	{ "e470s-max77803", 0 }, {}
};
MODULE_DEVICE_TABLE(i2c, max77803_monitor_ids);
static struct i2c_driver max77803_monitor_driver = {
	.driver = {
		.name = "e470s-max77803",
		.of_match_table = max77803_monitor_match,
	},
	.probe = max77803_monitor_probe,
	.remove = max77803_monitor_remove,
	.id_table = max77803_monitor_ids,
};
module_i2c_driver(max77803_monitor_driver);
MODULE_LICENSE("GPL v2");
