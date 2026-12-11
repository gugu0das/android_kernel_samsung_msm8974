/*
 * Read-only connector diagnostics for the JACTIVE MAX77803 MUIC.
 * Register layout from Samsung's MAX77803 MUIC driver.
 * Released under the GNU General Public License version 2.
 */
#include <linux/i2c.h>
#include <linux/module.h>
#include <linux/of.h>

#define MAX77803_MUIC_STATUS1	0x04
#define MAX77803_MUIC_CTRL1	0x0c

static ssize_t muic_registers_show(struct device *dev,
		struct device_attribute *attr, char *buf)
{
	struct i2c_client *client = to_i2c_client(dev);
	int status, ctrl;

	/* STATUS1 and STATUS2 are consecutive; CTRL1 is a separate sample. */
	status = i2c_smbus_read_word_data(client, MAX77803_MUIC_STATUS1);
	if (status < 0)
		return status;

	ctrl = i2c_smbus_read_byte_data(client, MAX77803_MUIC_CTRL1);
	if (ctrl < 0)
		return ctrl;

	return scnprintf(buf, PAGE_SIZE, "%02x %02x %02x\n",
			 status & 0xff, status >> 8, ctrl);
}
static DEVICE_ATTR(muic_registers, 0444, muic_registers_show, NULL);

static int max77803_muic_probe(struct i2c_client *client,
			       const struct i2c_device_id *id)
{
	if (!i2c_check_functionality(client->adapter,
			I2C_FUNC_SMBUS_READ_WORD_DATA | I2C_FUNC_SMBUS_READ_BYTE_DATA))
		return -EOPNOTSUPP;
	return device_create_file(&client->dev, &dev_attr_muic_registers);
}

static int max77803_muic_remove(struct i2c_client *client)
{
	device_remove_file(&client->dev, &dev_attr_muic_registers);
	return 0;
}

static const struct of_device_id max77803_muic_of_match[] = {
	{ .compatible = "samsung,e470s-max77803-muic" }, {}
};
MODULE_DEVICE_TABLE(of, max77803_muic_of_match);

static const struct i2c_device_id max77803_muic_ids[] = {
	{ "e470s-max77803-muic", 0 }, {}
};
MODULE_DEVICE_TABLE(i2c, max77803_muic_ids);

static struct i2c_driver max77803_muic_driver = {
	.driver = {
		.name = "e470s-max77803-muic",
		.of_match_table = max77803_muic_of_match,
	},
	.probe = max77803_muic_probe,
	.remove = max77803_muic_remove,
	.id_table = max77803_muic_ids,
};
module_i2c_driver(max77803_muic_driver);
MODULE_LICENSE("GPL v2");
