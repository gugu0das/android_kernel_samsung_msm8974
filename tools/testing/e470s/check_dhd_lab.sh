#!/bin/bash
# Build only the BCMDHD module, related objects and DTBs in a new output directory.
set -euo pipefail
if [[ $# != 3 ]]; then
    echo "Usage: $0 new-output-directory BOOT10.img reference-Module.symvers" >&2
    exit 2
fi
boot=$(realpath -e "$2")
symbols=$(realpath -e "$3")
mkdir -- "$1"
out=$(realpath -e "$1")
cd "$(dirname "$0")/../../.."
export ARCH=arm CROSS_COMPILE=arm-eabi- LOCALVERSION=
export KBUILD_BUILD_USER=e470s KBUILD_BUILD_HOST=local
export PYTHONDONTWRITEBYTECODE=1
build() {
    make O="$out" -j3 HOSTCFLAGS="-O2 -fcommon" "$@"
}
build jactivelteskt_defconfig
grep -Fx '# CONFIG_BCMDHD is not set' "$out/.config"
scripts/config --file "$out/.config" \
    --set-str LOCALVERSION -e470s-wifi-lab --disable LOCALVERSION_AUTO \
    --module BCMDHD --enable BCMDHD_SDIO --enable BCM4335 \
    --disable LGE_BCM433X_PATCH --enable BCMDHD_HOSTWAKEUP_USE_GPIO \
    --set-val BCMDHD_GPIO_WL_HOSTWAKEUP 54 --enable BCMDHD_HW_OOB \
    --set-str BCMDHD_FW_PATH /system/etc/wifi/bcmdhd_sta.bin \
    --set-str BCMDHD_NVRAM_PATH /system/etc/wifi/nvram_net.txt \
    --enable E470S_BCMDHD
build olddefconfig
grep -Fx CONFIG_E470S_BCMDHD=y "$out/.config"
build KBUILD_EXTRA_SYMBOLS="$symbols" drivers/mmc/host/e470s-sdio.o \
    drivers/i2c/busses/i2c-e470s-ice4.o drivers/mmc/host/sdhci-msm.o \
    drivers/mmc/host/sdhci.o drivers/mmc/core/sdio.o \
    qcom/msm8974-sec-jactive-r00.dtb qcom/msm8974-sec-jactive-r03.dtb \
    drivers/net/wireless/bcmdhd/bcmdhd.ko
python3 -B tools/testing/e470s/check_ice4.py --arm
python3 -B tools/testing/e470s/check_dhd_dt.py "$out" "$boot" "$symbols"
python3 -B tools/testing/e470s/check_dhd_module.py "$out"
python3 -B tools/testing/e470s/check_dhd_start.py "$out"
