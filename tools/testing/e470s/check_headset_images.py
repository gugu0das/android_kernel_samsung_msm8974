#!/usr/bin/env python3
"""Verify the r00 FSA8038 port against the booted 3.4 and pre-port 3.10 images."""
import argparse
from pathlib import Path

from check_driver_image import Tree, cells, parts
from check_framebuffer import release_dtbs


def verify(vendor_image, previous_image, candidate_image):
    vendor, previous, candidate = map(release_dtbs, (vendor_image, previous_image, candidate_image))
    assert parts(vendor_image)[1:3] == parts(previous_image)[1:3] == parts(candidate_image)[1:3]
    prop = "qcom,fsa8038_enable"
    for (chip, rev), blob in candidate.items():
        old = Tree(vendor[chip, rev])
        before = Tree(previous[chip, rev])
        after = Tree(blob)
        if rev == 0:
            assert prop not in before.unique("sound")
            gpio = after.unique("sound")[prop]
            assert after.gpio(gpio) == old.gpio(old.unique("sound")[prop])
            assert cells(gpio[4:]) == (23, 0)
            pin = after.handles[gpio[:4]] + "/gpio@d600"
            after.active(pin)
            after.active("/soc/sound")
            assert after.nodes[pin] == old.nodes[old.handles[old.unique("sound")[prop][:4]] + "/gpio@d600"]
            # Remove exactly the vendor properties added in this candidate.
            del after.unique("sound")[prop]
            for name in ("qcom,mode", "qcom,pull", "qcom,vin-sel", "qcom,src-sel"):
                del after.nodes[pin][name]
            assert before.nodes == after.nodes
        else:
            assert old.unique("earjack")["compatible"] == b"sec_jack\0"
            assert prop not in old.unique("sound") and prop not in after.unique("sound")
            assert blob == previous[chip, rev]
        print(f"PASS {chip:#x} r{rev:02} FSA8038 wiring, revision isolation and MagMa ramdisk")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("booted_34", "previous_310", "candidate_310"):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    verify(args.booted_34.read_bytes(), args.previous_310.read_bytes(), args.candidate_310.read_bytes())
