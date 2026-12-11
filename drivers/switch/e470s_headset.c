/* Samsung SHV-E470S revision 03 external headset, GPL-2.0-only. */
#include <linux/delay.h>
#include <linux/gpio.h>
#include <linux/input.h>
#include <linux/interrupt.h>
#include <linux/module.h>
#include <linux/of_gpio.h>
#include <linux/platform_device.h>
#include <linux/pm_wakeup.h>
#include <linux/qpnp/qpnp-adc.h>
#include <linux/slab.h>
#include <linux/switch.h>
#include <linux/workqueue.h>

enum { UNPLUGGED, HEADSET_MIC, HEADPHONE };
enum { DETECT_DEBOUNCE_MS = 50, BUTTON_DEBOUNCE_MS = 30, BUTTON_SETTLE_MS = 1000 };
/* The vendor driver accepts the eleventh sample in any one of four zones. */
enum { ZONE_SAMPLES = 11, ZONE_COUNT = 4, MAX_SETTLE_SAMPLES = 1 + ZONE_COUNT * (ZONE_SAMPLES - 1) };

struct jack_pin {
	int gpio;
	bool active_low;
};

struct e470s_headset {
	struct device *dev;
	struct qpnp_vadc_chip *vadc;
	struct input_dev *input;
	struct switch_dev h2w, send_end;
	struct jack_pin detect, button, bias, enable;
	int detect_irq, button_irq, pressed;
	bool detect_wake, button_wake;
	struct workqueue_struct *queue;
	struct delayed_work detect_work, button_work;
	atomic_t detect_seq, button_seq;
	int classified_seq;
	unsigned long buttons_after;
};

static int request_pin(struct device *dev, struct jack_pin *pin,
		       const char *name, bool output)
{
	enum of_gpio_flags flags;
	unsigned long init = GPIOF_IN;

	pin->gpio = of_get_named_gpio_flags(dev->of_node, name, 0, &flags);
	if (pin->gpio < 0)
		return pin->gpio;
	pin->active_low = !!(flags & OF_GPIO_ACTIVE_LOW);
	if (output)
		init = pin->active_low ? GPIOF_OUT_INIT_HIGH : GPIOF_OUT_INIT_LOW;
	return devm_gpio_request_one(dev, pin->gpio, init, name);
}

static int pin_active(struct jack_pin *pin)
{
	int value = gpio_get_value_cansleep(pin->gpio);

	return value < 0 ? value : (!!value ^ pin->active_low);
}

static void set_pin(struct jack_pin *pin, bool active)
{
	gpio_set_value_cansleep(pin->gpio, active ^ pin->active_low);
}

static int voltage_mv(struct e470s_headset *jack)
{
	/* Some legacy scale callbacks can return without filling physical. */
	struct qpnp_vadc_result sample = { .physical = -1 };
	int err = qpnp_vadc_read(jack->vadc, P_MUX4_1_3, &sample);

	if (err)
		return err;
	if (sample.physical < 0 || sample.physical >= 10000000)
		return -ERANGE;
	return (int)sample.physical / 1000;
}

static int record_sample(int mv, unsigned int hits[ZONE_COUNT])
{
	static const int upper_mv[ZONE_COUNT] = { 3, 936, 2400, 9999 };
	int i;

	if (mv >= 0) {
		for (i = 0; i < ZONE_COUNT; i++) {
			if (mv > upper_mv[i])
				continue;
			if (++hits[i] == ZONE_SAMPLES)
				return i < 2 ? HEADPHONE : HEADSET_MIC;
			break;
		}
	}
	return UNPLUGGED;
}

static int button_code(int mv)
{
	if (mv < 0 || mv > 645)
		return 0;
	if (mv <= 162)
		return KEY_MEDIA;
	if (mv <= 325)
		return KEY_VOLUMEUP;
	return KEY_VOLUMEDOWN;
}

static void release_button(struct e470s_headset *jack)
{
	if (jack->pressed) {
		input_report_key(jack->input, jack->pressed, 0);
		input_sync(jack->input);
		jack->pressed = 0;
		switch_set_state(&jack->send_end, 0);
	}
}

/* The ordered queue serializes classification, mic bias and input events. */
static void detect_work(struct work_struct *work)
{
	struct e470s_headset *jack = container_of(to_delayed_work(work),
				struct e470s_headset, detect_work);
	unsigned int hits[ZONE_COUNT] = {};
	int seq = atomic_read(&jack->detect_seq);
	int type = UNPLUGGED, samples = 0, errors = 0, mv;
	int present = pin_active(&jack->detect);

	if (present == 1 && seq == jack->classified_seq && jack->h2w.state)
		return;
	release_button(jack);
	switch_set_state(&jack->h2w, UNPLUGGED);
	set_pin(&jack->bias, false);
	if (present != 1)
		return;
	msleep(DETECT_DEBOUNCE_MS);
	if (seq != atomic_read(&jack->detect_seq) || pin_active(&jack->detect) != 1)
		return;
	set_pin(&jack->bias, true);
	while (samples < MAX_SETTLE_SAMPLES) {
		if (seq != atomic_read(&jack->detect_seq) || pin_active(&jack->detect) != 1)
			break;
		mv = voltage_mv(jack);
		if (mv < 0) {
			if (++errors == 3) {
				dev_dbg(jack->dev, "jack ADC unavailable: %d\n", mv);
				break;
			}
		} else {
			++samples;
			type = record_sample(mv, hits);
			if (type)
				break;
		}
		usleep_range(10000, 11000);
	}
	if (seq != atomic_read(&jack->detect_seq) || pin_active(&jack->detect) != 1)
		type = UNPLUGGED;
	if (type != HEADSET_MIC)
		set_pin(&jack->bias, false);
	jack->classified_seq = seq;
	jack->buttons_after = jiffies + msecs_to_jiffies(BUTTON_SETTLE_MS);
	switch_set_state(&jack->h2w, type);
}

static void button_work(struct work_struct *work)
{
	struct e470s_headset *jack = container_of(to_delayed_work(work),
				struct e470s_headset, button_work);
	int seq = atomic_read(&jack->button_seq);
	int code;

	if (jack->h2w.state != HEADSET_MIC ||
	    jack->classified_seq != atomic_read(&jack->detect_seq) ||
	    pin_active(&jack->detect) != 1 || pin_active(&jack->button) != 1) {
		release_button(jack);
		return;
	}
	if (jack->pressed || time_before(jiffies, jack->buttons_after))
		return;
	code = button_code(voltage_mv(jack));
	if (!code || seq != atomic_read(&jack->button_seq) ||
	    jack->classified_seq != atomic_read(&jack->detect_seq) ||
	    pin_active(&jack->detect) != 1 || pin_active(&jack->button) != 1)
		return;
	jack->pressed = code;
	input_report_key(jack->input, code, 1);
	input_sync(jack->input);
	switch_set_state(&jack->send_end, 1);
}

static irqreturn_t jack_irq(int irq, void *data)
{
	struct e470s_headset *jack = data;

	pm_wakeup_event(jack->dev, 5000);
	if (irq == jack->detect_irq) {
		atomic_inc(&jack->detect_seq);
		mod_delayed_work(jack->queue, &jack->detect_work, 0);
	} else {
		atomic_inc(&jack->button_seq);
		mod_delayed_work(jack->queue, &jack->button_work,
				 msecs_to_jiffies(BUTTON_DEBOUNCE_MS));
	}
	return IRQ_HANDLED;
}

/* devres frees and synchronizes both IRQs before removing the queue. */
static void stop_headset(void *data)
{
	struct e470s_headset *jack = data;

	cancel_delayed_work_sync(&jack->detect_work);
	cancel_delayed_work_sync(&jack->button_work);
	destroy_workqueue(jack->queue);
	release_button(jack);
	switch_set_state(&jack->h2w, UNPLUGGED);
	set_pin(&jack->bias, false);
	set_pin(&jack->enable, false);
	device_init_wakeup(jack->dev, false);
	switch_dev_unregister(&jack->send_end);
	switch_dev_unregister(&jack->h2w);
}

static int e470s_headset_probe(struct platform_device *pdev)
{
	struct device *dev = &pdev->dev;
	struct e470s_headset *jack;
	unsigned long edges = IRQF_TRIGGER_RISING | IRQF_TRIGGER_FALLING;
	int ret;

	jack = devm_kzalloc(dev, sizeof(*jack), GFP_KERNEL);
	if (!jack)
		return -ENOMEM;
	jack->dev = dev;
	jack->vadc = qpnp_get_vadc(dev, "earjack");
	if (IS_ERR(jack->vadc))
		return PTR_ERR(jack->vadc);
	ret = request_pin(dev, &jack->detect, "detect-gpios", false);
	if (ret)
		return ret;
	ret = request_pin(dev, &jack->button, "button-gpios", false);
	if (ret)
		return ret;
	ret = request_pin(dev, &jack->bias, "micbias-gpios", true);
	if (ret)
		return ret;
	ret = request_pin(dev, &jack->enable, "enable-gpios", true);
	if (ret)
		return ret;
	jack->detect_irq = gpio_to_irq(jack->detect.gpio);
	if (jack->detect_irq < 0)
		return jack->detect_irq;
	jack->button_irq = gpio_to_irq(jack->button.gpio);
	if (jack->button_irq < 0)
		return jack->button_irq;

	jack->input = devm_input_allocate_device(dev);
	if (!jack->input)
		return -ENOMEM;
	jack->input->name = "sec_jack";
	jack->input->id.bustype = BUS_HOST;
	input_set_capability(jack->input, EV_KEY, KEY_MEDIA);
	input_set_capability(jack->input, EV_KEY, KEY_VOLUMEUP);
	input_set_capability(jack->input, EV_KEY, KEY_VOLUMEDOWN);
	ret = input_register_device(jack->input);
	if (ret)
		return ret;

	jack->h2w.name = "h2w";
	jack->send_end.name = "send_end";
	ret = switch_dev_register(&jack->h2w);
	if (ret)
		return ret;
	ret = switch_dev_register(&jack->send_end);
	if (ret)
		goto unregister_h2w;
	jack->queue = alloc_ordered_workqueue("e470s_headset", WQ_FREEZABLE);
	if (!jack->queue) {
		ret = -ENOMEM;
		goto unregister_send;
	}
	INIT_DELAYED_WORK(&jack->detect_work, detect_work);
	INIT_DELAYED_WORK(&jack->button_work, button_work);
	ret = devm_add_action(dev, stop_headset, jack);
	if (ret) {
		destroy_workqueue(jack->queue);
		goto unregister_send;
	}
	platform_set_drvdata(pdev, jack);
	ret = device_init_wakeup(dev, true);
	if (ret)
		return ret;
	set_pin(&jack->enable, true);
	ret = devm_request_irq(dev, jack->button_irq, jack_irq, edges, "sec-jack-button", jack);
	if (ret)
		return ret;
	ret = devm_request_irq(dev, jack->detect_irq, jack_irq, edges, "sec-jack-detect", jack);
	if (ret)
		return ret;
	queue_delayed_work(jack->queue, &jack->detect_work, 0);
	return 0;

unregister_send:
	switch_dev_unregister(&jack->send_end);
unregister_h2w:
	switch_dev_unregister(&jack->h2w);
	return ret;
}

#ifdef CONFIG_PM_SLEEP
static int e470s_headset_suspend(struct device *dev)
{
	struct e470s_headset *jack = dev_get_drvdata(dev);
	int ret;

	if (!device_may_wakeup(dev))
		return 0;
	ret = enable_irq_wake(jack->detect_irq);
	if (ret)
		return ret;
	if (jack->h2w.state == HEADSET_MIC) {
		ret = enable_irq_wake(jack->button_irq);
		if (ret) {
			disable_irq_wake(jack->detect_irq);
			return ret;
		}
		jack->button_wake = true;
	}
	jack->detect_wake = true;
	return 0;
}

static int e470s_headset_resume(struct device *dev)
{
	struct e470s_headset *jack = dev_get_drvdata(dev);

	if (jack->button_wake) {
		disable_irq_wake(jack->button_irq);
		jack->button_wake = false;
	}
	if (jack->detect_wake) {
		disable_irq_wake(jack->detect_irq);
		jack->detect_wake = false;
	}
	mod_delayed_work(jack->queue, &jack->detect_work, 0);
	mod_delayed_work(jack->queue, &jack->button_work,
			 msecs_to_jiffies(BUTTON_DEBOUNCE_MS));
	return 0;
}
#endif

static SIMPLE_DEV_PM_OPS(e470s_headset_pm, e470s_headset_suspend, e470s_headset_resume);
static const struct of_device_id e470s_headset_match[] = {
	{ .compatible = "samsung,e470s-r03-headset" },
	{}
};
MODULE_DEVICE_TABLE(of, e470s_headset_match);

static struct platform_driver e470s_headset_driver = {
	.probe = e470s_headset_probe,
	.driver = {
		.name = "e470s-headset",
		.owner = THIS_MODULE,
		.of_match_table = e470s_headset_match,
		.pm = &e470s_headset_pm,
	},
};
module_platform_driver(e470s_headset_driver);
MODULE_LICENSE("GPL v2");
