#!/usr/bin/env python3
"""Compare the dormant SDC2 settings in four packed DTs with the booted 3.4 image."""
import argparse
from pathlib import Path
from check_driver_image import Tree, cells, parts
from check_framebuffer import release_dtbs


def handles(tree, prop):
    assert len(prop) % 4 == 0
    return [tree.handles[prop[i:i + 4]] for i in range(0, len(prop), 4)]


def compare(vendor, previous, candidate):
    assert parts(vendor)[1:3] == parts(previous)[1:3] == parts(candidate)[1:3]
    images = [release_dtbs(image) for image in (vendor, previous, candidate)]
    for (chip, rev) in images[2]:
        stock, prior, new = (Tree(img[chip, rev]) for img in images)
        legacy = stock.unique("qcom,sdcc@f98a4000")
        stock.active("/soc/qcom,sdcc@f98a4000")
        host = new.unique("sdhci@f98a4900")
        assert host["status"] == b"disabled\0"
        assert cells(legacy["reg"])[:2] == cells(host["reg"])[2:] == (0xf98a4000, 0x800)
        assert cells(legacy["status-cb"]) == (2,)
        for key in ("qcom,bus-width", "qcom,clk-rates", "qcom,bus-bw-vectors-bps"):
            assert host[key] == legacy[key], key
        for rail in ("vdd", "vdd-io"):
            supply = rail + "-supply"
            assert stock.ref(legacy[supply])["regulator-name"] == new.ref(host[supply])["regulator-name"] == b"8941_s3\0"
            new.active(new.handles[host[supply]])
            for name, expected in (("voltage-level", (1800000, 1800000)), ("current-level", (2000, 16000))):
                key = "qcom," + rail + "-" + name
                assert cells(host[key]) == cells(legacy[key]) == expected
            key = "qcom," + rail + "-always-on"
            assert host[key] == legacy[key] == b""
        assert host["pinctrl-names"] == b"active\0sleep\0"
        for index, mode in enumerate(("on", "off")):
            pins = handles(new, host["pinctrl-" + str(index)])
            assert len(pins) == 3
            drives = cells(legacy["qcom,pad-drv-" + mode])
            pulls = cells(legacy["qcom,pad-pull-" + mode])
            for i, name in enumerate(("clk", "cmd", "data")):
                pin = new.nodes[pins[i]]
                group = new.nodes[pins[i].rsplit("/", 1)[0]]
                assert group["label"] == ("sdc2-" + name).encode() + b"\0"
                assert cells(group["qcom,pins"])[1:] == (4 + i,)
                assert cells(pin["drive-strength"]) == (2 * drives[i] + 2,)
                bias = {0: "bias-disable", 3: "bias-pull-up"}[pulls[i]]
                assert {k for k in pin if k.startswith("bias-")} == {bias}

        ice = stock.unique("barcode_emul_ice4@19")
        assert cells(ice["reg"]) == (0x19,)
        for name, gpio in (("cresetb", 57), ("reset_n", 58), ("cdone", 53), ("scl-gpio", 30), ("sda-gpio", 29)):
            assert stock.gpio(ice["barcode," + name])[1] == (gpio, 0)
        assert not any(b"barcode,barcode_emul" in p.get("compatible", b"") for p in new.nodes.values())
        sound = new.unique("sound")
        if rev == 0:
            assert sound["qcom,fsa8038_enable"] == prior.unique("sound")["qcom,fsa8038_enable"]
            assert "/soc/earjack" not in new.nodes and "samsung,headset-detector" not in sound
        else:
            key = "samsung,headset-detector"
            assert handles(new, sound[key]) == handles(prior, prior.unique("sound")[key]) == ["/soc/earjack"]
            jack, prev_jack = new.unique("earjack"), prior.unique("earjack")
            for name in ("detect-gpios", "micbias-gpios", "enable-gpios", "button-gpios"):
                assert new.gpio(jack[name]) == prior.gpio(prev_jack[name])
            for name in ("pinctrl-0", "qcom,earjack-vadc"):
                assert handles(new, jack[name]) == handles(prior, prev_jack[name])
        print(f"PASS {chip:#010x} r{rev:02} vendor SDC2 rail, votes, pad states, ICE4 wiring; "
              "candidate host disabled and headset selection preserved")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("booted_34", "previous_310", "candidate_310"):
        parser.add_argument(arg, type=Path)
    args = parser.parse_args()
    compare(args.booted_34.read_bytes(), args.previous_310.read_bytes(), args.candidate_310.read_bytes())
