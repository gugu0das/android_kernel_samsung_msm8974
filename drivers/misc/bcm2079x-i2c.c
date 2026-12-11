/*
 * Broadcom BCM2079x I2C userspace interface for Samsung JACTIVE.
 * Packet framing and legacy ABI from Broadcom's 2012 BCM2079x driver.
 * Released under the GNU General Public License version 2.
 */
#include <linux/module.h>
#include <linux/i2c.h>
#include <linux/interrupt.h>
#include <linux/miscdevice.h>
#include <linux/of_gpio.h>
#include <linux/kref.h>
#include <linux/poll.h>
#include <linux/slab.h>
#include <linux/uaccess.h>
#include <linux/wakelock.h>
#include <linux/nfc/bcm2079x.h>

struct bcm2079x {
	struct miscdevice misc;
	struct i2c_client *client;
	struct mutex lock;
	struct kref refs;
	wait_queue_head_t wait;
	struct wake_lock wake;
	atomic_t pending;
	int enable_gpio;
	int wake_gpio;
	bool wake_enabled;
};

static void bcm2079x_free(struct kref *ref)
{
	struct bcm2079x *nfc = container_of(ref, struct bcm2079x, refs);

	kfree(nfc);
}

static irqreturn_t bcm2079x_irq(int irq, void *data)
{
	struct bcm2079x *nfc = data;

	atomic_inc(&nfc->pending);
	wake_lock_timeout(&nfc->wake, 2 * HZ);
	wake_up_interruptible(&nfc->wait);
	return IRQ_HANDLED;
}

static int bcm2079x_open(struct inode *inode, struct file *file)
{
	struct bcm2079x *nfc = container_of(file->private_data,
					     struct bcm2079x, misc);

	kref_get(&nfc->refs);
	file->private_data = nfc;
	return nonseekable_open(inode, file);
}

static int bcm2079x_release(struct inode *inode, struct file *file)
{
	struct bcm2079x *nfc = file->private_data;

	kref_put(&nfc->refs, bcm2079x_free);
	return 0;
}

static unsigned int bcm2079x_poll(struct file *file, poll_table *wait)
{
	struct bcm2079x *nfc = file->private_data;

	poll_wait(file, &nfc->wait, wait);
	if (!ACCESS_ONCE(nfc->client))
		return POLLERR | POLLHUP;
	return atomic_read(&nfc->pending) ? POLLIN | POLLRDNORM : 0;
}

static ssize_t bcm2079x_read(struct file *file, char __user *buf,
			     size_t count, loff_t *off)
{
	struct bcm2079x *nfc = file->private_data;
	u8 pkt[4 + 255];
	int ret, len = 4, remaining = 0;

	if (!count)
		return 0;
	mutex_lock(&nfc->lock);
	if (!nfc->client) {
		ret = -ENODEV;
		goto out;
	}
	ret = i2c_master_recv(nfc->client, pkt, 4);
	if (ret != 4)
		goto short_read;
	atomic_add_unless(&nfc->pending, -1, 0);
	if (pkt[0] == 0x10) {
		remaining = pkt[3];
	} else if (pkt[0] == 0x04) {
		if (pkt[2])
			remaining = pkt[2] - 1;
		else
			len = 3;
	}
	if (remaining) {
		ret = i2c_master_recv(nfc->client, pkt + len, remaining);
		if (ret != remaining)
			goto short_read;
		len += remaining;
	}
	if (len > count)
		ret = -EMSGSIZE;
	else
		ret = copy_to_user(buf, pkt, len) ? -EFAULT : len;
	goto out;
short_read:
	if (ret >= 0)
		ret = -EIO;
out:
	mutex_unlock(&nfc->lock);
	return ret;
}

static ssize_t bcm2079x_write(struct file *file, const char __user *buf,
			      size_t count, loff_t *off)
{
	struct bcm2079x *nfc = file->private_data;
	u8 data[780];
	int ret;

	if (count > sizeof(data))
		return -EMSGSIZE;
	if (copy_from_user(data, buf, count))
		return -EFAULT;
	mutex_lock(&nfc->lock);
	ret = nfc->client ? i2c_master_send(nfc->client, data, count) : -ENODEV;
	mutex_unlock(&nfc->lock);
	return ret >= 0 && ret != count ? -EIO : ret;
}

static int bcm2079x_address(struct i2c_client *client, unsigned long addr)
{
	u8 cmd[] = { 0xfa, 0xf2, 0, 0, 0, 0, 0, 0, 0, 0 };
	struct i2c_msg msg = { .addr = client->addr, .buf = cmd + 1,
			       .len = sizeof(cmd) - 1 };
	int i, ret;

	if (addr < 0x08 || addr > 0x77)
		return -EINVAL;
	cmd[5] = addr;
	for (i = 1; i < sizeof(cmd) - 1; i++)
		cmd[sizeof(cmd) - 1] += cmd[i];
	ret = i2c_transfer(client->adapter, &msg, 1);
	if (ret != 1) {
		msg.addr = 0x79; /* controller alias for the address command */
		msg.buf = cmd;
		msg.len = sizeof(cmd);
		ret = i2c_transfer(client->adapter, &msg, 1);
	}
	if (ret != 1)
		return ret < 0 ? ret : -EIO;
	client->addr = addr;
	return 0;
}

static long bcm2079x_ioctl(struct file *file, unsigned int cmd,
			   unsigned long arg)
{
	struct bcm2079x *nfc = file->private_data;
	int ret = 0;

	mutex_lock(&nfc->lock);
	if (!nfc->client) {
		ret = -ENODEV;
		goto out;
	}
	switch (cmd) {
	case BCMNFC_POWER_CTL:
	case BCMNFC_WAKE_CTL:
		if (arg > 1) {
			ret = -EINVAL;
			break;
		}
		gpio_set_value_cansleep(cmd == BCMNFC_POWER_CTL ?
			nfc->enable_gpio : nfc->wake_gpio, arg);
		break;
	case BCMNFC_CHANGE_ADDR:
		ret = bcm2079x_address(nfc->client, arg);
		break;
	case BCMNFC_SET_WAKE_ACTIVE_STATE:
	case BCMNFC_READ_FULL_PACKET:
	case BCMNFC_READ_MULTI_PACKETS:
		break;
	default:
		ret = -ENOTTY;
	}
out:
	mutex_unlock(&nfc->lock);
	return ret;
}

static const struct file_operations bcm2079x_fops = {
	.owner = THIS_MODULE,
	.open = bcm2079x_open,
	.release = bcm2079x_release,
	.poll = bcm2079x_poll,
	.read = bcm2079x_read,
	.write = bcm2079x_write,
	.unlocked_ioctl = bcm2079x_ioctl,
	.llseek = no_llseek,
};

static int bcm2079x_gpio(struct device *dev, const char *name, int flags)
{
	int pin = of_get_named_gpio(dev->of_node, name, 0);
	int ret;

	if (pin < 0)
		return pin;
	ret = devm_gpio_request_one(dev, pin, flags, name);
	return ret ? ret : pin;
}

static int bcm2079x_probe(struct i2c_client *client, const struct i2c_device_id *id)
{
	struct device *dev = &client->dev;
	struct bcm2079x *nfc;
	int enable, wake, irq_gpio, ret;

	if (!i2c_check_functionality(client->adapter, I2C_FUNC_I2C))
		return -EOPNOTSUPP;
	irq_gpio = bcm2079x_gpio(dev, "bcm2079x-i2c,irq-gpio", GPIOF_IN);
	if (irq_gpio < 0)
		return irq_gpio;
	enable = bcm2079x_gpio(dev, "bcm2079x-i2c,en-gpio", GPIOF_OUT_INIT_LOW);
	if (enable < 0)
		return enable;
	wake = bcm2079x_gpio(dev, "bcm2079x-i2c,wake-gpio", GPIOF_OUT_INIT_HIGH);
	if (wake < 0)
		return wake;
	if (gpio_to_irq(irq_gpio) != client->irq || !client->irq)
		return -EINVAL;
	nfc = kzalloc(sizeof(*nfc), GFP_KERNEL);
	if (!nfc)
		return -ENOMEM;
	nfc->client = client;
	nfc->enable_gpio = enable;
	nfc->wake_gpio = wake;
	mutex_init(&nfc->lock);
	kref_init(&nfc->refs);
	init_waitqueue_head(&nfc->wait);
	wake_lock_init(&nfc->wake, WAKE_LOCK_SUSPEND, "bcm2079x");
	ret = request_irq(client->irq, bcm2079x_irq, IRQF_TRIGGER_RISING |
			  IRQF_NO_SUSPEND, dev_name(dev), nfc);
	if (ret)
		goto destroy;
	nfc->misc.minor = MISC_DYNAMIC_MINOR;
	nfc->misc.name = "bcm2079x";
	nfc->misc.fops = &bcm2079x_fops;
	nfc->misc.parent = dev;
	ret = misc_register(&nfc->misc);
	if (ret) {
		free_irq(client->irq, nfc);
		goto destroy;
	}
	nfc->wake_enabled = !enable_irq_wake(client->irq);
	i2c_set_clientdata(client, nfc);
	return 0;
destroy:
	wake_lock_destroy(&nfc->wake);
	kref_put(&nfc->refs, bcm2079x_free);
	return ret;
}

static int bcm2079x_remove(struct i2c_client *client)
{
	struct bcm2079x *nfc = i2c_get_clientdata(client);

	misc_deregister(&nfc->misc);
	mutex_lock(&nfc->lock);
	nfc->client = NULL;
	gpio_set_value_cansleep(nfc->enable_gpio, 0);
	mutex_unlock(&nfc->lock);
	if (nfc->wake_enabled)
		disable_irq_wake(client->irq);
	free_irq(client->irq, nfc);
	wake_up_interruptible(&nfc->wait);
	wake_lock_destroy(&nfc->wake);
	kref_put(&nfc->refs, bcm2079x_free);
	return 0;
}

static const struct of_device_id bcm2079x_match[] = {
	{ .compatible = "brcm,bcm2079x-jactive" }, {}
};
MODULE_DEVICE_TABLE(of, bcm2079x_match);
static const struct i2c_device_id bcm2079x_ids[] = {
	{ "bcm2079x-jactive", 0 }, {}
};
MODULE_DEVICE_TABLE(i2c, bcm2079x_ids);
static struct i2c_driver bcm2079x_driver = {
	.driver = { .name = "bcm2079x-jactive", .of_match_table = bcm2079x_match },
	.probe = bcm2079x_probe,
	.remove = bcm2079x_remove,
	.id_table = bcm2079x_ids,
};
module_i2c_driver(bcm2079x_driver);
MODULE_LICENSE("GPL v2");
