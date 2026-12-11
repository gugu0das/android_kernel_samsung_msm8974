#!/usr/bin/env python3
"""Check a packed r03 headset candidate against the vendor and r00-only builds."""
import argparse
from pathlib import Path
from check_driver_image import Tree, cells, parts
from check_framebuffer import release_dtbs


def pin_path(tree, gpio):
    return tree.handles[gpio[:4]] + "/gpio@%x" % (0xc000 + (cells(gpio)[1] - 1) * 0x100)


def check(vendor_img, previous_img, candidate_img):
    vendor, previous, candidate = [release_dtbs(i) for i in (vendor_img, previous_img, candidate_img)]
    assert parts(vendor_img)[1:3] == parts(previous_img)[1:3] == parts(candidate_img)[1:3]
    for (chip, rev), blob in candidate.items():
        if rev == 0:
            assert blob == previous[chip, rev]
            print(f"PASS {chip:#x} r00 DTB byte-for-byte, original FSA8038/MBHC selection")
            continue
        old, before, new = (Tree(d) for d in (vendor[chip, rev], previous[chip, rev], blob))
        assert "/soc/earjack" not in before.nodes
        old_jack = old.unique("earjack")
        jack = new.unique("earjack")
        assert jack["compatible"] == b"samsung,e470s-r03-headset\0"
        for path in ("/soc/sound", "/soc/earjack"):
            new.active(path)
        assert new.ref(new.unique("sound")["samsung,headset-detector"]) is jack
        assert "qcom,fsa8038_enable" not in new.unique("sound")
        for name, original, pin, active_low in (
                ("detect", "detect", 22, 1), ("micbias", "micbias", 34, 0),
                ("enable", "fsa_en", 23, 0), ("button", "sendend", 76, 0)):
            src = old_jack[f"qcom,earjack-{original}-gpio"]
            dst = jack[name + "-gpios"]
            assert new.handles[dst[:4]] == old.handles[src[:4]]
            assert new.gpio(dst)[1] == (pin, active_low)
            assert old.gpio(src)[1][0] == pin
            if name == "button":
                assert "qcom,send-end-active-high" in old_jack
                continue
            op, np = old.nodes[pin_path(old, src)].copy(), new.nodes[pin_path(new, dst)]
            if name == "detect":
                # Both drivers read the hyphenated spelling. Samsung's
                # underscore spelling left the register at the firmware value.
                op["qcom,master-en"] = op.pop("qcom,master_en")
            assert np == op
        adc = new.handles[jack["qcom,earjack-vadc"]]
        new.active(adc)
        channel = adc + "/chan@23"
        mpp = adc.rsplit("/", 1)[0] + "/mpps/mpp@a300"
        for path in (channel, mpp):
            assert new.nodes[path] == old.nodes[path]
            new.active(path)
        assert channel not in before.nodes
        assert new.nodes[channel]["label"] == b"mpp4_div3\0"
        assert cells(new.nodes[mpp]["qcom,ain-route"]) == (3,)
        pinctrl = new.handles[jack["pinctrl-0"]]
        group = new.nodes[pinctrl.rsplit("/", 1)[0]]
        assert cells(group["qcom,pins"])[1:] == (76,) and cells(group["qcom,pin-func"]) == (0,)
        assert cells(new.nodes[pinctrl]["drive-strength"]) == (2,)
        assert "bias-pull-down" in new.nodes[pinctrl] and "input-enable" in new.nodes[pinctrl]
        detect = cells(old_jack["det-zones-list"])
        assert [detect[i+1:i+5] for i in range(0, len(detect), 5)] == [
            (3,10000,10,0), (936,10000,10,0), (2400,10000,10,1), (9999,10000,10,1)]
        buttons = cells(old_jack["but-zones-list"])
        assert [buttons[i+1:i+4] for i in range(0, len(buttons), 4)] == [
            (0,0,162), (1,163,325), (2,326,645)]
        print(f"PASS {chip:#x} r03 four GPIOs, VADC provider/MPP4/channel, button pinctrl and external owner")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("booted_34", "r00_only_310", "candidate_310"):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    check(args.booted_34.read_bytes(), args.r00_only_310.read_bytes(), args.candidate_310.read_bytes())
