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
