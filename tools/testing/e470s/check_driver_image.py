#!/usr/bin/env python3
"""Compare packed JACTIVE r00/r03 DTs with the booted Samsung kernel."""
import argparse
import gzip
import hashlib
from pathlib import Path
import struct

from check_framebuffer import release_dtbs


def cells(prop):
    return struct.unpack(">" + "I" * (len(prop) // 4), prop)


def dt_nodes(blob):
    magic, total, cursor, names = struct.unpack_from(">4I", blob)
    assert magic == 0xd00dfeed and total <= len(blob)
    stack, nodes = [], {}
    while cursor < total:
        token, = struct.unpack_from(">I", blob, cursor)
        cursor += 4
        if token == 1:
            end = blob.index(0, cursor)
            stack.append(blob[cursor:end].decode())
            cursor = (end + 4) & ~3
            nodes["/".join(stack) or "/"] = {}
        elif token == 2:
            stack.pop()
        elif token == 3:
            size, name_offset = struct.unpack_from(">2I", blob, cursor)
            cursor += 8
            name = blob[names + name_offset:blob.index(0, names + name_offset)].decode()
            nodes["/".join(stack) or "/"][name] = blob[cursor:cursor + size]
            cursor = (cursor + size + 3) & ~3
        elif token == 9:
            assert not stack
            return nodes
        else:
            assert token == 4
    raise ValueError("unterminated DT")


class Tree:
    def __init__(self, blob):
        self.nodes = dt_nodes(blob)
        self.handles = {v["phandle"]: p for p, v in self.nodes.items() if "phandle" in v}

    def unique(self, suffix):
        path, = [p for p in self.nodes if p.endswith("/" + suffix)]
        return self.nodes[path]

    def ref(self, prop):
        return self.nodes[self.handles[prop]]

    def gpio(self, prop):
        return self.ref(prop[:4])["compatible"], cells(prop[4:])

    def active(self, path):
        while path:
            assert self.nodes[path].get("status", b"okay\0") in (b"okay\0", b"ok\0"), path
            path = path.rpartition("/")[0]


def compare(before, after):
    assert after.nodes["/"]["compatible"].split(b"\0")[0] == b"samsung,jactivelteskt"
    assert after.unique("qcom,wcnss-wlan@fb000000")["status"] == b"disabled\0"
    for service in ("qcom,mss@fc880000", "qcom,pronto@fb21b000", "qcom,smem@fa00000"):
        after.active("/soc/" + service)
    dsi = "qcom,mdss_dsi@fd922800"
    oc, nc = before.unique(dsi), after.unique(dsi)
    op = before.ref(oc["qcom,dsi-pref-prim-pan"])
    np = after.ref(nc["qcom,dsi-pref-prim-pan"])
    after.active(after.handles[nc["qcom,dsi-pref-prim-pan"]])
    assert after.ref(nc["qcom,mdss-mdp"])["qcom,mdss-pref-prim-intf"] == b"dsi\0"
    assert after.ref(np["qcom,mdss-dsi-panel-controller"]) is nc
    after.active(after.handles[np["qcom,mdss-dsi-panel-controller"]])
    for prop in ("qcom,mdss-mdp", "qcom,mdss-fb-map"):
        after.active(after.handles[nc[prop]])
    assert nc["pinctrl-0"] == nc["pinctrl-1"]
    state = after.ref(nc["pinctrl-0"])
    assert cells(state["drive-strength"]) == (2,) and "bias-disable" in state
    assert "output-high" not in state and "output-low" not in state
    mux = after.nodes[after.handles[nc["pinctrl-0"]].rpartition("/")[0]]
    assert cells(mux["qcom,pin-func"]) == (0,) and cells(mux["qcom,pins"])[1] == 120
    assert np["compatible"] == b"samsung,e470s-s6d6fa0\0"
    for a, b in (("qcom,panel-on-cmds", "qcom,mdss-dsi-on-command"),
                 ("qcom,panel-off-cmds", "qcom,mdss-dsi-off-command"),
                 ("qcom,on-cmds-dsi-state", "qcom,mdss-dsi-on-command-state"),
                 ("qcom,off-cmds-dsi-state", "qcom,mdss-dsi-off-command-state"),
                 ("qcom,panel-phy-timingSettings", "qcom,mdss-dsi-panel-timings"),
                 ("qcom,mdss-clk-rate", "qcom,mdss-dsi-panel-clockrate")):
        assert op[a] == np[b], b
    for a, b in (("qcom,panel-phy-regulatorSettings", "qcom,platform-regulator-settings"),
                 ("qcom,panel-phy-strengthCtrl", "qcom,platform-strength-ctrl"),
                 ("qcom,panel-phy-bistCtrl", "qcom,platform-bist-ctrl"),
                 ("qcom,panel-phy-laneConfig", "qcom,platform-lane-config")):
        assert op[a] == nc[b], b
    for a, b in (("qcom,enable-gpio", "qcom,platform-enable-gpio"),
                 ("qcom,rst-gpio", "qcom,platform-reset-gpio"),
                 ("qcom,bl-on-gpio", "qcom,platform-bklight-en-gpio")):
        assert before.gpio(op[a]) == after.gpio(nc[b]), b
    for key in ("vdd-supply", "vddio-supply", "vdda-supply"):
        assert before.ref(oc[key])["regulator-name"] == after.ref(nc[key])["regulator-name"]
    for old, names in (("qcom,mdss-pan-dsi-t-clk", ("t-clk-pre", "t-clk-post")),
                       ("qcom,mdss-pan-res", ("panel-width", "panel-height")),
                       ("qcom,mdss-pan-porch-values", ("h-back-porch", "h-pulse-width",
                        "h-front-porch", "v-back-porch", "v-pulse-width", "v-front-porch"))):
        assert cells(op[old]) == tuple(cells(np["qcom,mdss-dsi-" + n])[0] for n in names)
    pwm = [None] * 256
    raw = cells(op["samsung,panel-candela-mapping-table"])
    for i in range(0, len(raw), 6):
        index, start, stop, candela, value, cabc = raw[i:i + 6]
        pwm[start:stop + 1] = [value] * (stop - start + 1)
    assert bytes(pwm) == np["samsung,brightness-pwm-table"]
    for path in ("touchscreen@20", "nfc@77", "fuel-gauge@36", "charger@66", "sdhci@f9864900"):
        p, = [k for k in after.nodes if k.endswith("/" + path)]
        after.active(p)
    touch = after.unique("touchscreen@20")
    assert after.gpio(touch["synaptics,irq-gpio"]) == before.gpio(
        before.unique("synaptics_rmi4_i2c@20")["synaptics,irq-gpio"])
    assert cells(touch["interrupts"]) == (80, 2)
    rail = after.ref(touch["vdd-supply"])
    assert cells(rail["regulator-min-microvolt"]) == cells(rail["regulator-max-microvolt"]) == (1800000,)
    assert after.gpio(rail["gpio"])[1] == (9, 0) and "enable-active-high" in rail
    assert cells(rail["startup-delay-us"]) == (30000,)
    muic = after.unique("muic@25")
    assert list(cells(muic["reg"])) == [0x25]
    assert muic["compatible"] == b"samsung,e470s-max77803-muic\0"
    for n, old in (("charger@66", "max77803@66"), ("nfc@77", "bcm2079x-i2c@77"),
                   ("fuel-gauge@36", "sec-fuelgauge@36")):
        assert after.unique(n)["reg"] == before.unique(old)["reg"]
        for tree, suffix in ((after, n), (before, old)):
            parent, = [p.rpartition("/")[0] for p in tree.nodes if p.endswith("/" + suffix)]
            raw = tree.nodes[parent]["gpios"]
            pins = [tree.gpio(raw[i:i+12]) for i in range(0, len(raw), 12)]
            if tree is after:
                actual = pins
            else:
                assert actual == pins
    for key in ("irq-gpio", "en-gpio", "wake-gpio"):
        prop = "bcm2079x-i2c," + key
        assert after.gpio(after.unique("nfc@77")[prop]) == before.gpio(before.unique("bcm2079x-i2c@77")[prop])
    sdhc = "sdhci@f9864900"
    for key in ("qcom,vdd-voltage-level", "qcom,vdd-io-voltage-level", "qcom,bus-width", "qcom,clk-rates"):
        assert after.unique(sdhc)[key] == before.unique(sdhc)[key]
    assert after.gpio(after.unique(sdhc)["cd-gpios"]) == before.gpio(before.unique(sdhc)["cd-gpios"])
    assert "wp-gpios" not in after.unique(sdhc)
    assert before.unique("sound")["qcom,audio-routing"] == after.unique("sound")["qcom,audio-routing"]
    assert before.unique("sound")["qcom,model"] == after.unique("sound")["qcom,model"]
    for i in range(1, 4):
        key = f"qcom,cdc-micbias-cfilt{i}-mv"
        assert before.unique("taiko_codec")[key] == after.unique("taiko_codec")[key]


def parts(image):
    assert image[:8] == b"ANDROID!"
    page, = struct.unpack_from("<I", image, 36)
    assert page == 2048
    out, offset = [], page
    for field in (8, 16, 24, 40):
        size, = struct.unpack_from("<I", image, field)
        out.append(image[offset:offset + size])
        offset += (size + page - 1) // page * page
    assert image[offset:] == b"SEANDROIDENFORCE"
    assert image[576:596] == hashlib.sha1(b"".join(x + struct.pack("<I", len(x)) for x in out)).digest()
    return out


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("booted_34", type=Path)
    parser.add_argument("candidate_310", type=Path)
    args = parser.parse_args()
    orig, new = args.booted_34.read_bytes(), args.candidate_310.read_bytes()
    assert len(new) <= 20 * 1024 * 1024
    a, b = parts(orig), parts(new)
    assert a[1:3] == b[1:3] and a[0] != b[0]
    assert gzip.decompress(b[1]).startswith(b"070701")
    assert struct.unpack_from("<I", b[0], 36) == (0x016f2818,)
    for key, dtb in release_dtbs(orig).items():
        compare(Tree(dtb), Tree(release_dtbs(new)[key]))
        print("PASS chip=%#x rev=%d panel/PHY/GPIO/256 PWM, touch, SD, NFC, power, audio, WLAN/PIL" % key)
    print("PASS boot ID, zImage, Magma ramdisk, partition size, footer")
