#ifndef _I2C_E470S_ICE4_H
#define _I2C_E470S_ICE4_H
struct device;
#ifdef CONFIG_E470S_ICE4
int e470s_ice4_prepare_bus(struct device *adapter, bool *pins_owned);
#else
static inline int e470s_ice4_prepare_bus(struct device *adapter, bool *pins_owned)
{
	*pins_owned = false;
	return 0;
}
#endif
#endif
