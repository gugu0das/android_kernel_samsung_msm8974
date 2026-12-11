#ifndef _LINUX_E470S_FREQ_H
#define _LINUX_E470S_FREQ_H

/* kHz. The clock driver still validates these against the selected PVS. */
#define E470S_NORMAL_KHZ 2572800U
#ifdef CONFIG_E470S_HEAVY_TRIAL
#define E470S_TABLE_MAX_KHZ 2649600U
#else
#define E470S_TABLE_MAX_KHZ E470S_NORMAL_KHZ
#endif

#endif
