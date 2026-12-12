"""Execute BOOT6 and BOOT7 ARM driver paths with synthetic OF and driver-model state.

Offsets describe only the linked 3.10.84-e470s-dsi-boot6 image. Model the
GPIO lookup result and the registered provider list, never PMIC hardware.
"""
import struct
from unicorn import Uc, UC_ARCH_ARM, UC_MODE_ARM, UC_HOOK_CODE
from unicorn.arm_const import (UC_ARM_REG_R0, UC_ARM_REG_PC, UC_ARM_REG_LR,
                               UC_ARM_REG_SP)
from check_arm_entry import sha
from check_driver_image import cells


class Arm:
    def __init__(self, image, syms):
        assert sha(image) in {
            'ce7d54cbc3d2ec387096901a42266a3abba28eaa4cc8cbe8087c469172cd3788',
            'ba7faee14b7dfea9ad273754f3199586a0d4b924aa6d80c2652c91d8d57958c4',
            'bf18f578163f1b7c9aa7251c7a47ae41c35ca104eef34cf28d1e455ba425e537',
            '18626a12070e05daa2de56341919e4c551f9d3c06d389d665cabab3339d190c1',
            '4e0eb33d8cf7bafc22677e6ec57e072e024b3c2dc3fb0f7ea0c99da6fae1ac1d',
        }
        self.s = syms
        self.u = u = Uc(UC_ARCH_ARM, UC_MODE_ARM)
        u.mem_map(0xc0000000, 0x2000000)
        u.mem_write(syms['_text'], image)
        u.mem_map(0x100000, 0x20000)
        self.stub('dev_get_drvdata', lambda *a: 0x104000)
        self.stub('printk', lambda *a: 0)
        self.stub('devm_kmalloc', lambda a, b, c: self.alloc(b))
        self.stub('of_get_regulator_init_data', lambda *a: 0x102000)
        self.stub('of_get_named_gpio_flags', self.gpio)
        for name in ('of_find_property', 'of_get_property'):
            self.stub(name, self.prop)
        self.stub('kstrdup', lambda a, b, c: a)
        self.stub('regulator_register', self.register)
        self.stub('dev_set_drvdata', lambda *a: 0)
        self.stub('of_parse_phandle', self.parse)

    def write(self, addr, *numbers):
        self.u.mem_write(addr, struct.pack('<'+'I'*len(numbers), *numbers))

    def word(self, addr):
        return struct.unpack('<I', self.u.mem_read(addr, 4))[0]

    def string(self, addr):
        return bytes(self.u.mem_read(addr, 64)).split(b'\0', 1)[0].decode()

    def stub(self, name, fn):
        def invoke(u, pc, length, data):
            result = fn(*(u.reg_read(UC_ARM_REG_R0+i) for i in range(3)))
            u.reg_write(UC_ARM_REG_R0, result & 0xffffffff)
            u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))
        self.u.hook_add(UC_HOOK_CODE, invoke, None, self.s[name], self.s[name])

    def call(self, name, *args):
        stop = 0x11f000
        self.u.reg_write(UC_ARM_REG_LR, stop)
        self.u.reg_write(UC_ARM_REG_SP, stop-256)
        for i, arg in enumerate(args):
            self.u.reg_write(UC_ARM_REG_R0+i, arg)
        self.u.emu_start(self.s[name], stop, count=20000)
        assert self.u.reg_read(UC_ARM_REG_PC) == stop, name
        return self.u.reg_read(UC_ARM_REG_R0)

    def alloc(self, size):
        assert 0 < size < 1024
        self.heap += 1024
        self.u.mem_write(self.heap, bytes(size))
        return self.heap

    def prop(self, node, key, length):
        assert node == 0x101000
        name = self.string(key)
        assert name in ('startup-delay-us', 'enable-active-high',
                        'gpio-open-drain', 'vin-supply')
        return 0x109000 if name in self.eth else 0

    def gpio(self, node, key, index):
        assert node == 0x101000 and self.string(key) == 'gpio' and index == 0
        self.lookups += 1
        return self.result if 'gpio' in self.eth else -2  # -ENOENT

    def register(self, desc, cfg, unused):
        self.calls.append((self.word(cfg+20), self.word(cfg+28)))
        return 0x108000

    def fixed(self, tree, result):
        self.eth = tree.unique('spi_eth_phy_vreg')
        assert 'regulator-boot-on' not in self.eth
        self.write(0x100000+392, 0x101000)  # pdev.dev.of_node
        self.write(0x102000+4, 0x103000)   # constraints.name
        self.u.mem_write(0x103000, self.eth['regulator-name'])
        self.calls, self.heap, self.lookups, self.result = [], 0x10a000, 0, result
        rc = self.call('reg_fixed_voltage_probe', 0x100000)
        assert self.lookups == 1
        return rc, self.calls

    def translate(self, tree, label, pin):
        root, = [p for p,v in tree.nodes.items() if v.get('label') == label+b'\0']
        pins = [cells(v['qcom,pin-num'])[0] for p,v in tree.nodes.items()
                if p.rpartition('/')[0] == root and v.get('status', b'okay\0') == b'okay\0']
        self.write(0x103000+84, 2)
        self.write(0x104000+104, 0x105000)
        self.write(0x104000+112, min(pins), max(pins))
        for i, n in enumerate(pins):
            self.write(0x105000+4*(n-min(pins)), 0x106000+16*i)
            self.write(0x106004+16*i, i)
        self.write(0x107000, 0, 2, pin, 0)
        return self.call('qpnp_pin_of_gpio_xlate', 0x103000, 0x107000, 0)

    def parse(self, node, key, index):
        assert node == 0x111000 and index == 0
        assert self.string(key) == self.key + '-supply'
        self.parsed += 1
        return self.node_ids[self.tree.handles[self.tree.nodes[self.device][self.string(key)]]]

    def lookup(self, tree, device, key, available):
        # Present just the specified providers. The empty case exercises
        # the lookup before those regulators have registered.
        self.tree, self.device, self.key, self.parsed = tree, device, key, 0
        self.node_ids = {p: 0x114000+4*i for i,p in enumerate(tree.nodes)}
        head = self.s['regulator_list']
        entries = [0x112000+1024*i for i in range(len(available))]
        self.write(head, entries[0]+20 if entries else head)
        for i,(p,reg) in enumerate(zip(available, entries)):
            tree.active(p)
            self.write(reg+20, entries[i+1]+20 if i+1 < len(entries) else head)
            self.write(reg+112, 0x110000)
            self.write(reg+488, self.node_ids[p])
        self.write(0x110000+376, 0x111000)
        self.write(0x110800, 0)
        self.u.mem_write(0x110400, key.encode()+b'\0')
        result = self.call('regulator_dev_lookup', 0x110000, 0x110400, 0x110800)
        assert self.parsed == 1 and self.word(0x110800) == 0
        return result


def replay(arm, before, after, combined):
    # Synthetic GPIO base. The PMIC pin stays MPP5 although MPP1 is skipped.
    offset = arm.translate(before, b'pm8941-mpp', 5)
    assert offset == arm.translate(after, b'pm8941-mpp', 5) == 3
    assert arm.translate(after, b'pm8941-mpp', 1) == 0xffffffea
    assert arm.translate(after, b'pm8941-gpio', 15) == 14
    for error in (-517, -19):
        assert arm.fixed(before, error) == (0xfffffdfb, [])
        assert arm.fixed(after, error) == (0, [(0, 0)])
    assert arm.fixed(before, 256+offset) == (0, [(256+offset, 0)])
    assert arm.fixed(after, 256+offset) == (0, [(0, 0)])
    if combined:
        usb = '/soc/ssusb@f9200000'
        mvs = after.handles[after.nodes[usb]['vbus_dwc3-supply']]
        boost = after.handles[after.nodes[mvs]['parent-supply']]
        for dev, key, provider in ((mvs, 'parent', boost), (usb, 'vbus_dwc3', mvs)):
            assert not arm.lookup(after, dev, key, [])
            assert arm.lookup(after, dev, key, [provider]) == 0x112000
