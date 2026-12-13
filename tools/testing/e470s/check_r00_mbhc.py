#!/usr/bin/env python3
"""Replay the *linked* LeeG and BOOT10 Taiko button paths, without hardware.

Pinned PCs are slices of msm_audrx_init and wcd9xxx_mbhc_init. The caller
has completed unrelated AFE setup. Model OF, allocation, input registration
and the input-event sink. Never drive an ADC or assume a live calibration.
"""
import argparse
from hashlib import sha256
from pathlib import Path
import re
import struct
from subprocess import check_output
from os import getenv

from unicorn import UcError, Uc, UC_ARCH_ARM, UC_MODE_ARM, UC_HOOK_CODE
from unicorn.arm_const import (UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0,
                               UC_ARM_REG_SP)
from check_driver_image import Tree, parts
from check_framebuffer import release_dtbs

if not __debug__:
    raise RuntimeError('Run without -O for ARM assertions')

ELFS = ('14852da838bc5f1ab579f93018686d84c7a6cc96946cf41d1984af0fa8ad7caf',
        '03ad9c512bd3b6dd61f81e23cca5bae58038690c4314b6d8412f5bb4d260853a')
IMAGES = ('c033d6cfdcf75597ec8f4be83e49949d3116012af12fd7aacd200c175821115f',
          'e439aa58438c693e81fb5a45d9485c62852b11a5bf87c6b5e46cd7c02eb51f18')
KL = '25d48a940da1f5c62fe5c9276427860b94619a642fdcd38adbb3c245abd177b4'
STATE, JACK, INPUT, CAL, DEV = (0xd0000000 + x*4096 for x in range(5))
END = 0xd00f0000
MASK = 1 << 26


def verified(path, digest):
    data = path.read_bytes()
    if sha256(data).hexdigest() != digest:
        raise ValueError(f'Unexpected {path}. Recheck the ELF and offsets before replay.')
    return data


def acdb_mbhc(path):
    """Reassemble the five WCD9320 blocks selected by MagMa send_mbhc_data."""
    data = verified(path, 'e7c862623330d78df129aa76fc079379d9dc1e7db2a3808110e0f075aa1ae15d')
    assert data[:8] == b'QCMSNDDB' and data[16:20] == b'GCDB'
    sections = {}
    pos = 32
    while pos < len(data):
        name, size = struct.unpack_from('<8sI', data, pos)
        pos += 12
        sections[name] = data[pos:pos+size]
        pos += size
    assert pos == len(data)
    lut, pool = sections[b'GLBLLUT '], sections[b'DATAPOOL']
    assert sections[b'CDCNAME '].decode('utf-16le') == 'WCD9320'
    blocks = {}
    for mid, pid, off in struct.iter_unpack('<III', lut[4:]):
        if mid == 0x112e5:
            size, = struct.unpack_from('<I', pool, off)
            blocks[pid] = pool[off+4:off+4+size]
    cal = b''.join(blocks[i] for i in range(0x112e6, 0x112eb))
    assert len(cal) == 154 and cal[65] == 8
    return cal


class Replay:
    max_instructions = 20000

    def __init__(self, build, image, new, overlay=None):
        self.fixed = overlay is not None
        self.new = new
        self.cal = CAL
        raw = verified(build/'vmlinux', ELFS[new])
        boot = verified(image, IMAGES[new])
        assert parts(boot)[0] == (build/'arch/arm/boot/zImage').read_bytes()
        self.trees = release_dtbs(boot)
        nm = check_output([getenv('CROSS_COMPILE', 'arm-eabi-') + 'nm',
                           str(build/'vmlinux')], text=True)
        self.sym = {s: int(a, 16) for a, s in re.findall(
            r'^([0-9a-f]{8}) [Tt] (\S+)$', nm, re.M)}
        u = self.u = Uc(UC_ARCH_ARM, UC_MODE_ARM)
        u.mem_map(0xc0000000, 0x2000000)
        u.mem_map(STATE, 0x100000)
        self.load(raw)
        if overlay:
            # Overlay only the two rebuilt objects at unused emulator addresses.
            meta = check_output([getenv('CROSS_COMPILE', 'arm-eabi-') + 'nm',
                                 str(overlay)], text=True)
            linked = {s: int(a, 16) for a, s in re.findall(
                r'^([0-9a-f]{8}) [Ttd] (\S+)$', meta, re.M)}
            # Verified BOOT10 overlay layouts, through 10, including optional ADSP code.
            layout = (linked['msm_audrx_init'], linked['wcd9xxx_mbhc_init'])
            self.selector = {(0xc1802e44, 0xc180453c): 0x448,
                             (0xc1802e44, 0xc1804568): 0x454,
                             (0xc1802ea0, 0xc18045e0): 0x488,
                             (0xc1802004, 0xc1804584): 0x4a4,
                             (0xc1801f70, 0xc1804614): 0x4a4,
                             (0xc1801cfc, 0xc18043c0): 0x4a4}[layout]
            if self.selector == 0x4a4:
                addr, = re.findall(r'^([0-9a-f]{8}) b taiko_cal\.\d+$', meta, re.M)
                self.cal = int(addr, 16)
                self.cal_offset = 72 if layout[0] == 0xc1801cfc else 80
                base = 0xc1907068 if self.cal_offset == 72 else 0xc19070d0
                assert self.cal == base + (128 if 'subsystem_list' in linked else 0)
                assert linked['mbhc_cfg'] == 0xc1900098
            else:
                assert linked['mbhc_cfg'] == 0xc190027c
            self.sym.update(linked)
            self.load(overlay.read_bytes())
            self.stub('of_machine_is_compatible', lambda addr, *_:
                      int(self.string(addr) in self.compat))
            self.stub('of_find_property', self.find_prop)
        self.inputs()

    def load(self, raw):
        u = self.u
        assert raw[:5] == b'\x7fELF\x01' and struct.unpack_from('<H', raw, 18)[0] == 40
        for i in range(struct.unpack_from('<H', raw, 44)[0]):
            off = struct.unpack_from('<I', raw, 28)[0] + 32*i
            typ, start, addr, phys, size = struct.unpack_from('<5I', raw, off)
            if typ == 1:
                assert 0xc0000000 <= phys <= 0xc2000000-size
                u.mem_write(phys, raw[start:start+size])

    def inputs(self):
        new = self.new
        self.caps, self.events, self.warnings = [], [], []
        if new:
            self.stub('warn_slowpath_null', lambda file, line, *_:
                      self.warnings.append((self.string(file), line)))
        if not new:
            # Emulate the initialized kmalloc cache checked by 3.4 kzalloc.
            self.put(self.word(0xc087f05c) + 8, DEV+0x900)
        self.stub('kmem_cache_alloc_trace', self.alloc_cal)
        self.stub('snprintf', lambda *_: 0)
        self.stub('input_set_capability', lambda dev, t, k, v: self.caps.append((t, k)))
        self.stub('input_register_device', lambda *_: 0)
        self.stub('input_event', lambda dev, t, k, v: self.events.append((t, k, v)))
        self.stub('snd_soc_jack_new', self.new_button)
        if new:
            self.stub('of_parse_phandle', self.phandle)
            self.stub('of_device_is_compatible', self.compatible)
            self.stub('of_device_is_available', lambda *_: int(
                self.external.get('status', b'okay\0') in (b'ok\0', b'okay\0')))

    def alloc_cal(self, cache, flags, size, *_):
        assert size == (158 if self.new else 138)
        return CAL

    def stub(self, name, fn):
        def cb(u, pc, size, data):
            result = fn(*(u.reg_read(UC_ARM_REG_R0+i) for i in range(4)))
            u.reg_write(UC_ARM_REG_R0, result or 0)
            u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))
        a = self.sym[name]
        self.u.hook_add(UC_HOOK_CODE, cb, begin=a, end=a)

    def run(self, start, stop=END, *args):
        u = self.u
        for i, v in enumerate(args):
            u.reg_write(UC_ARM_REG_R0+i, v & 0xffffffff)
        u.reg_write(UC_ARM_REG_SP, END-0x1000)
        u.reg_write(UC_ARM_REG_LR, stop)
        try:
            u.emu_start(start, stop, count=self.max_instructions)
        except UcError:
            print('ARM stop:', hex(u.reg_read(UC_ARM_REG_PC)),
                  [hex(u.reg_read(UC_ARM_REG_R0+i)) for i in range(12)])
            raise
        assert u.reg_read(UC_ARM_REG_PC) == stop
        return u.reg_read(UC_ARM_REG_R0)

    def put(self, addr, *values):
        self.u.mem_write(addr, struct.pack('<'+'I'*len(values), *values))

    def word(self, addr):
        return struct.unpack('<I', self.u.mem_read(addr, 4))[0]

    def string(self, addr):
        return bytes(self.u.mem_read(addr, 80)).split(b'\0')[0]

    def find_prop(self, node, name, *_):
        assert node == DEV+0x400
        key = self.string(name).decode()
        if key not in self.props:
            return 0
        self.put(DEV+0x204, len(self.props[key]))
        return DEV+0x200

    def phandle(self, node, prop, idx, unused):
        assert self.string(prop) == b'samsung,headset-detector' and idx == 0
        return DEV+0x800 if self.external else 0

    def compatible(self, node, value, *_):
        return int(self.string(value) + b'\0' == self.external['compatible'])

    def new_button(self, codec, name, mask, dest):
        assert self.string(name) == b'Button Jack'
        assert mask == sum(MASK >> n for n in range(8))
        self.put(STATE + (560 if self.new else 484), JACK)
        self.put(JACK, INPUT, 0, mask)

    def board(self, chip, rev, control=None):
        tree = Tree(self.trees[chip, rev])
        snd = tree.unique('sound')
        assert snd['qcom,model'] == b'msm8974-taiko-cdp-snd-card\0'
        assert ('qcom,fsa8038_enable' in snd) == (rev == 0)
        if rev == 0:
            assert tree.gpio(snd['qcom,fsa8038_enable'])[1][0] == 23
        u = self.u
        u.mem_write(STATE, bytes(0x6000))
        if self.new:
            self.compat = tree.nodes['/']['compatible'].split(b'\0')
            self.props = snd.copy()
            if control == 'other':
                self.compat = [b'qcom,msm8974']
            if control == 'missing':
                del self.props['qcom,fsa8038_enable']
            if control == 'conflict':
                self.props['samsung,headset-detector'] = b'bad phandle'
            self.external = (tree.ref(snd['samsung,headset-detector'])
                             if 'samsung,headset-detector' in snd else None)
            if rev:
                assert self.external is tree.unique('earjack')
            self.put(DEV+4, DEV)
            self.put(DEV+12, DEV)
            self.put(DEV+376, DEV+0x400)
            entry = self.sym['msm_audrx_init'] if self.fixed else 0xc08c9744
            self.run(entry, entry+0x50, DEV)
            reg = 6 if self.cal == CAL else 7
            assert u.reg_read(UC_ARM_REG_R0+reg) == bool(rev)
            select = entry+(self.selector if self.fixed else 0x448)
            assert self.word(select) == 0xe3500000 | (reg << 16)
            if self.cal != CAL:
                # Selector-only slice skips the section base load and mov r4,r8.
                # check_taiko_calibration also runs the complete board function.
                insn = self.word(entry+0xe8)
                assert insn in (0xe59f8678, 0xe59f8694)
                literal = entry + 0xe8 + 8 + (insn & 0xfff)
                assert self.word(entry+0x114) == 0xe1a04008
                assert self.word(literal) == self.cal-self.cal_offset
                u.reg_write(UC_ARM_REG_R0+4, self.word(literal))
            self.run(select, select+8 if rev else self.sym['taiko_hs_detect'])
            assert not self.warnings
        else:
            # Supply the revision as system_rev, not a measurement of the handset.
            u.reg_write(UC_ARM_REG_R0+9, DEV)
            u.reg_write(UC_ARM_REG_R0+11, 0xc11c79a8+4-628)
            self.put(DEV, rev)
            self.run(0xc087f484, 0xc087f4b8 if rev else self.sym['taiko_hs_detect'])
        if rev:
            assert not any(u.mem_read(CAL, 128))
            return
        self.cfg = u.reg_read(UC_ARM_REG_R0+1)
        if self.fixed:
            assert self.cfg == self.sym['mbhc_cfg']
            keys = struct.unpack('<8I', self.u.mem_read(self.cfg+60, 32))
            assert keys == ((0,)*8 if control else (0, 115, 114, 0, 0, 0, 0, 0))
        else:
            assert self.cfg == (0xc1251808 if self.new else 0xc11c79a8)
        assert self.word(self.cfg+4) == self.cal
        assert u.mem_read(self.cfg, 1)[0] == int(not self.new)
        self.put(STATE+(88 if self.new else 80), self.cfg)

    def register(self, keys_only=False):
        # Actual jack creation call, key assignment, fallback and capabilities.
        self.caps.clear()
        self.u.reg_write(UC_ARM_REG_R0+4, STATE)
        if self.new:
            jack_init = self.sym['wcd9xxx_mbhc_init']+0x110
            self.run(jack_init, jack_init+0x50)
            if not self.fixed:
                assert not any(self.u.mem_read(self.cfg+60, 32))
            if keys_only:
                self.put(self.cfg+64, 115, 114)
            assert self.run(self.sym['wcd9xxx_mbhc_set_keycode'], END, STATE) == 0
        else:
            self.run(0xc0847664, 0xc08476bc)
        self.put(DEV+20, JACK)
        assert self.run(self.sym['snd_jack_dev_register'], END, DEV) == 0
        assert self.word(JACK+4) == 1
        self.keys = [self.word(JACK+116+4*i) for i in range(8)]
        assert all((1, k) in self.caps for k in self.keys)
        if self.new:
            # A repeat keycode call after registration, as on codec restart.
            assert not self.warnings
            assert self.run(self.sym['wcd9xxx_mbhc_set_keycode'], END, STATE) == 0
            assert len(self.warnings) == (2 if keys_only else 0)
            assert all(f.endswith(b'sound/core/jack.c') and n == 204
                       for f, n in self.warnings)
            self.warnings.clear()
            if keys_only:
                self.put(self.cfg+64, 0, 0)
        assert self.keys == [self.word(JACK+116+4*i) for i in range(8)]
        for i, k in enumerate(self.keys):
            self.events.clear()
            self.run(self.sym['snd_jack_report'], END, JACK, MASK >> i)
            assert [(t, code) for t, code, v in self.events if t == 1 and v] == [(1, k)]
            self.events.clear()
            self.run(self.sym['snd_jack_report'], END, JACK, 0)
            assert (1, k, 0) in self.events and not any(v for t, _, v in self.events if t == 1)

    def acdb_scan(self, blob, layout):
        assert not self.new
        addr = DEV+0x1000
        self.u.mem_write(addr, blob)
        # Inlined firmware validation from wcd9xxx_mbhc_fw_read. The last
        # byte of the final impedance record is required by this ABI.
        for size, end in [(len(blob)-1, 0xc0846544), (len(blob), 0xc0846570)]:
            self.run(0xc08464f4, end, 0, 0, addr, size)
        self.put(self.cfg+4, addr)
        result = self.scan(layout)
        self.put(self.cfg+4, CAL)
        return result

    def scan(self, layout):
        fn = self.sym['wcd9xxx_determine_button' + ('.isra.2' if self.new else '')]
        values = {}
        for mv in range(-51, 732):
            slot = self.run(fn, END, self.cfg if self.new else STATE, mv)
            values[mv] = None if slot == 0xffffffff else layout[self.keys[slot]]
        return values


def main():
    p = argparse.ArgumentParser(description=__doc__)
    for arg in ('build34', 'img34', 'build10', 'img10', 'generic_kl', 'global_acdb', 'overlay'):
        p.add_argument(arg, type=Path)
    args = p.parse_args()
    kl = verified(args.generic_kl, KL).decode()
    layout = {int(k): name for k, name in re.findall(r'^key\s+(\d+)\s+(\w+)', kl, re.M)}
    old = Replay(args.build34, args.img34, False)
    new = Replay(args.build10, args.img10, True)
    fixed = Replay(args.build10, args.img10, True, args.overlay)
    calibration = acdb_mbhc(args.global_acdb)
    for chip in (0x7e015201, 0xb8015201):
        for b in old, new:
            b.board(chip, 3)
            b.board(chip, 0)
            b.register()
        vendor, current = old.scan(layout), new.scan(layout)
        assert old.keys[:3] == [226, 115, 114] and new.keys == [226, *range(257, 264)]
        assert set(vendor.values()) == {None, 'HEADSETHOOK', 'VOLUME_UP', 'VOLUME_DOWN'}
        assert not {'VOLUME_UP', 'VOLUME_DOWN'}.intersection(current.values())
        # Any remap indexed only by the current slot must conflate two
        # Samsung fallback actions in each of these slots.
        for button, pair in [('BUTTON_5', {'HEADSETHOOK', 'VOLUME_UP'}),
                             ('BUTTON_8', {'VOLUME_UP', 'VOLUME_DOWN'})]:
            assert {vendor[v] for v, key in current.items() if key == button} == pair
        new.board(chip, 0)
        new.register(keys_only=True)
        naive = new.scan(layout)
        wrong = [v for v in naive if naive[v] in ('VOLUME_UP', 'VOLUME_DOWN')
                 and vendor[v] == 'HEADSETHOOK']
        assert wrong == list(range(21, 105))
        assert naive[200] == current[200] == 'BUTTON_6' and vendor[200] == 'VOLUME_UP'
        assert naive[400] == current[400] == 'BUTTON_8' and vendor[400] == 'VOLUME_DOWN'
        assert naive[600] is current[600] is None and vendor[600] == 'VOLUME_DOWN'
        acdb = old.acdb_scan(calibration, layout)
        fixed.board(chip, 3)
        fixed.board(chip, 0)
        fixed.register()
        assert fixed.keys == old.keys
        result = fixed.scan(layout)
        new.board(chip, 0)
        assert fixed.u.mem_read(fixed.cal, 158) == new.u.mem_read(CAL, 158)
        assert all(result[v] == naive[v] for v in result)
        # Digital key identity is restored. Different ADC tables are deliberately
        # retained. 62 mV is the one split within the first three ACDB slots.
        assert [v for v in range(-50, 105) if acdb[v] != result[v]] == [62]
        assert acdb[62] == 'VOLUME_UP' and result[62] == 'VOLUME_DOWN'
        assert result[40] == acdb[40] == 'VOLUME_UP'
        assert result[100] == acdb[100] == 'VOLUME_DOWN'
        assert all(result[v] == current[v] for v in result if not 21 <= v <= 104)
        for control in ('other', 'missing', 'conflict'):
            fixed.board(chip, 0, control)
            fixed.register()
            assert fixed.keys == [226, *range(257, 264)]
        print('PASS rebuilt ARM r00 keys 226/115/114, registered replay no warnings, '
              'r03 bypass, negative controls, unchanged calibration bytes')
        print('MagMa ACDB firmware validation 154 bytes accepted, 153 rejected. '
              'First three input ranges agree except 62 mV (unverified on device).')
        print('Key-only repeat after registration reaches WARN twice. '
              'Unchanged BOOT10 and pre-registration control: zero.')
        print(f'{chip:#x} r03 external path, r00 FSA8038. ALSA press/release checked.')
        print('REPRODUCED missing volume keys. Key-only change disagrees with '
              'Samsung default at all 84 integer inputs from 21 to 104 mV.')
        print('mV   LeeG fallback   BOOT10   keys-only model   LeeG+ACDB   rebuilt')
        for mv in (0, 40, 62, 100, 200, 400, 600):
            print(mv, vendor[mv], current[mv], naive[mv], acdb[mv], result[mv])


if __name__ == '__main__':
    main()
