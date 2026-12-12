/* Copyright (c) 2011-2014, The Linux Foundation. All rights reserved.
 *
 * This program is free software; you can redistribute it and/or modify
 * it under the terms of the GNU General Public License version 2 and
 * only version 2 as published by the Free Software Foundation.
 *
 * This program is distributed in the hope that it will be useful,
 * but WITHOUT ANY WARRANTY; without even the implied warranty of
 * MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
 * GNU General Public License for more details.
 */

#include <linux/kernel.h>
#include <linux/e470s_bootdiag.h>
#include <linux/of.h>
#include <linux/of_fdt.h>
#include <soc/qcom/scm.h>
#include <asm/mach/map.h>
#include <mach/msm_iomap.h>

#include "board-dt.h"

void __init board_dt_populate(struct of_dev_auxdata *adata)
{
	int rc;

	e470s_diag_step("DT_ROOT_IN", 0);
	rc = of_platform_populate(NULL, of_default_bus_match_table, NULL, NULL);
	e470s_diag_step("DT_ROOT_RET", rc);

	/* Explicitly parent the /soc devices to the root node to preserve
	 * the kernel ABI (sysfs structure, etc) until userspace is updated
	 */
	e470s_diag_step("DT_SOC_IN", 0);
	rc = of_platform_populate(of_find_node_by_path("/soc"),
				  of_default_bus_match_table, adata, NULL);
	e470s_diag_step("DT_SOC_RET", rc);
}
