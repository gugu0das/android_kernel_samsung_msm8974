#!/usr/bin/env python3
"""Run the r03 driver with simulated GPIO, ADC, time, IRQ and probe resources."""
from pathlib import Path
import os
import subprocess
import tempfile

here = Path(__file__).resolve().parent
source = here.parents[2] / "drivers/switch/e470s_headset.c"
with tempfile.TemporaryDirectory() as tmp:
    generated = Path(tmp, "r03_driver.c")
    generated.write_text("".join(line for line in source.read_text().splitlines(True)
                                 if not line.startswith("#include")))
    exe = Path(tmp, "r03")
    subprocess.run([os.environ.get("CC", "cc"), "-std=gnu99", "-Wall", "-Werror",
                    "-I", tmp, str(here / "r03_headset_test.c"), "-o", str(exe)], check=True)
    subprocess.run([str(exe)], check=True)

if os.environ.get("E470S_ARM_HEADSET") == "1":
    from arm_display_test import run
    driver = source.read_text()
    # Use the production enum values and both ADC classification functions.
    enums = driver[driver.index("enum { UNPLUGGED"):driver.index("struct jack_pin")]
    functions = driver[driver.index("static int record_sample"):driver.index("static void release_button")]
    body = enums + """
#define KEY_MEDIA 226
#define KEY_VOLUMEUP 115
#define KEY_VOLUMEDOWN 114
""" + functions + """
int main(void)
{
    const int mv[] = {0, 3, 4, 936, 937, 2400, 2401, 9999};
    const int keys[] = {-1,0,162,163,325,326,645,646};
    const int expected[] = {0,KEY_MEDIA,KEY_MEDIA,KEY_VOLUMEUP,KEY_VOLUMEUP,
                            KEY_VOLUMEDOWN,KEY_VOLUMEDOWN,0};
    unsigned int hits[ZONE_COUNT];
    int i, j;

    for (i = 0; i < 8; i++) {
        memset(hits, 0, sizeof(hits));
        for (j = 0; j < 10; j++)
            assert(record_sample(mv[i], hits) == UNPLUGGED);
        assert(record_sample(mv[i], hits) == (i < 4 ? HEADPHONE : HEADSET_MIC));
        assert(button_code(keys[i]) == expected[i]);
    }
    return 0;
}
"""
    with tempfile.TemporaryDirectory() as tmp:
        run(tmp, body)
    print("PASS ARMv7 r03 headset type and inline key ADC boundaries")
