/*
 * MAX17048 fuel gauge voltage monitor
 *
 * This program is free software; you can redistribute it and/or modify
 * it under the terms of the GNU General Public License version 2.
 */
#include <linux/i2c.h>
#include <linux/module.h>
#include <linux/of.h>
#include <linux/power_supply.h>
#include <linux/slab.h>

#define MAX17048_VCELL		0x02
#define MAX17048_SOC		0x04
#define MAX17048_VERSION	0x08

struct max17048_chip {
	struct i2c_client *client;
	struct power_supply supply;
};

static enum power_supply_property max17048_properties[] = {
	POWER_SUPPLY_PROP_VOLTAGE_NOW,
	POWER_SUPPLY_PROP_CAPACITY,
};

static int max17048_get_property(struct power_supply *supply,
				 enum power_supply_property prop,
				 union power_supply_propval *val)
{
	struct max17048_chip *chip = container_of(supply, struct max17048_chip,
						  supply);
	int raw;

	switch (prop) {
	case POWER_SUPPLY_PROP_VOLTAGE_NOW:
		raw = i2c_smbus_read_word_swapped(chip->client, MAX17048_VCELL);
		if (raw < 0)
			return raw;
		val->intval = (raw >> 4) * 1250;
		break;
	case POWER_SUPPLY_PROP_CAPACITY:
		if (supply->num_properties < ARRAY_SIZE(max17048_properties))
			return -EINVAL;
		raw = i2c_smbus_read_word_swapped(chip->client, MAX17048_SOC);
		if (raw < 0)
			return raw;
		/* Samsung's SDI model encodes one percent as 512 counts. */
		val->intval = min(raw / 512, 100);
		break;
	default:
		return -EINVAL;
	}
	return 0;
}

static int max17048_probe(struct i2c_client *client,
			  const struct i2c_device_id *id)
{
	struct max17048_chip *chip;
	int version;

	if (!i2c_check_functionality(client->adapter, I2C_FUNC_SMBUS_READ_WORD_DATA))
		return -EOPNOTSUPP;

	version = i2c_smbus_read_word_swapped(client, MAX17048_VERSION);
	if (version < 0)
		return version;
	if (version != 0x11 && version != 0x12)
		return -ENODEV;

	chip = devm_kzalloc(&client->dev, sizeof(*chip), GFP_KERNEL);
	if (!chip)
		return -ENOMEM;
	chip->client = client;
	chip->supply.name = dev_name(&client->dev);
	chip->supply.type = POWER_SUPPLY_TYPE_BMS;
	chip->supply.properties = max17048_properties;
	chip->supply.num_properties = 1;
	if (of_device_is_compatible(client->dev.of_node, "samsung,e470s-max17048"))
		chip->supply.num_properties = ARRAY_SIZE(max17048_properties);
	chip->supply.get_property = max17048_get_property;
	i2c_set_clientdata(client, chip);
	return power_supply_register(&client->dev, &chip->supply);
}

static int max17048_remove(struct i2c_client *client)
{
	struct max17048_chip *chip = i2c_get_clientdata(client);

	power_supply_unregister(&chip->supply);
	return 0;
}

static const struct of_device_id max17048_of_match[] = {
	{ .compatible = "maxim,max17048" },
	{ }
};
MODULE_DEVICE_TABLE(of, max17048_of_match);

static const struct i2c_device_id max17048_ids[] = {
	{ "max17048", 0 },
	{ }
};
MODULE_DEVICE_TABLE(i2c, max17048_ids);

static struct i2c_driver max17048_driver = {
	.driver = {
		.name = "max17048",
		.owner = THIS_MODULE,
		.of_match_table = of_match_ptr(max17048_of_match),
	},
	.probe = max17048_probe,
	.remove = max17048_remove,
	.id_table = max17048_ids,
};
module_i2c_driver(max17048_driver);

MODULE_DESCRIPTION("MAX17048 fuel gauge voltage monitor");
MODULE_LICENSE("GPL v2");
