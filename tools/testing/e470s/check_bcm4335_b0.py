#!/usr/bin/env python3
"""Replay the BCM4335 board callbacks in the boot-confirmed Samsung ARM image.

Input is the original CD1 ZIP. GPIO, ICE4 writes, locks, delays, SDIO host power, logging and pad setup
are stubbed. The Wi-Fi wrapper, board callback, rfkill
callback and their global data run at the addresses in 5cc10ab0's System.map.
"""
import argparse
import hashlib
import lzma
import re
from pathlib import Path
import struct
import zipfile

from unicorn import Uc, UC_ARCH_ARM, UC_HOOK_CODE, UC_MODE_ARM
from unicorn.arm_const import (UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0,
                               UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_SP)

from check_driver_image import Tree, cells, parts
from check_framebuffer import release_dtbs


STOCK = 'c033d6cfdcf75597ec8f4be83e49949d3116012af12fd7aacd200c175821115f'
CD1 = 'b9e20ac97ff4b97f6da8bf5401d6a11f1755fa2b35a587ce4d99709e567e693e'
TEXT = 0xc0008000
RUNNING = 0xc125cafc
WIFI = 0xc05c3e34
BOARD_POWER = 0xc0178d50
RFKILL = 0xc0193e4c
SCRATCH = 0x200000
RETURN = SCRATCH + 0x100
CALLS = {
    0xc0a07924: 'printk', 0xc0427c3c: 'gpio_read', 0xc04277f0: 'gpio_output',
    0xc04fca34: 'ice_write', 0xc07697b8: 'sdio_power', 0xc01a764c: 'msleep',
    0xc0429534: 'tlmm_config', 0xc01790e4: 'bt_lock', 0xc017915c: 'bt_unlock',
    0xc0595f88: 'osl_sleep',
}


def unpack_kernel(stock):
    zimage = parts(stock)[0]
    header = b'\xfd7zXZ\x00'
    # The decompressor stub itself also contains an XZ magic string.
    for match in re.finditer(re.escape(header), zimage):
        try:
            stream = lzma.LZMADecompressor()
            image = stream.decompress(zimage[match.start():])
        except lzma.LZMAError:
            continue
        if stream.eof:
            return image
    raise ValueError('missing complete ARM kernel payload')


class Board:
    def __init__(self, image, *, gpio4=0, bank=0, running=0, fail_bit=None, lock_error=0):
        self.arm = Uc(UC_ARCH_ARM, UC_MODE_ARM)
        self.arm.mem_map(TEXT, 0x01900000)
        self.arm.mem_write(TEXT, image)
        self.arm.mem_map(SCRATCH, 0x2000)
        # wifi_adapter_info_t.wifi_plat_data and wifi_platform_data.set_power
        self.arm.mem_write(SCRATCH+20, struct.pack('<I', SCRATCH+64))
        self.arm.mem_write(SCRATCH+64, struct.pack('<I', BOARD_POWER))
        self.arm.mem_write(RUNNING, struct.pack('<I', running))
        self.gpio4 = gpio4
        self.bank = bank
        self.fail_bit = fail_bit
        self.lock_error = lock_error
        self.events = []
        for address in (*CALLS, BOARD_POWER):
            self.arm.hook_add(UC_HOOK_CODE, self.external, begin=address, end=address)

    def external(self, arm, address, size, data):
        a = arm.reg_read(UC_ARM_REG_R0)
        b = arm.reg_read(UC_ARM_REG_R1)
        if address == BOARD_POWER:
            self.events.append(('board', a, b))
            return
        fn = CALLS[address]
        result = 0
        if fn == 'gpio_read':
            assert a in (4, 44)
            result = self.gpio4 if a == 4 else 0
            self.events.append((fn, a))
        elif fn == 'gpio_output':
            assert a == 4 and b in (0, 1)
            self.gpio4 = b
            self.events.append((fn, a, b))
        elif fn == 'ice_write':
            assert a in (3, 4, 5) and b in (0, 1)
            if a == self.fail_bit:
                result = -5
            else:
                self.bank = self.bank | (1 << a) if b else self.bank & ~(1 << a)
            self.events.append((fn, a, b))
        elif fn == 'sdio_power':
            self.events.append((fn, b))
        elif fn in ('msleep', 'osl_sleep'):
            self.events.append((fn, a))
        elif fn in ('bt_lock', 'bt_unlock'):
            self.events.append((fn,))
            if fn == 'bt_lock':
                result = self.lock_error
        arm.reg_write(UC_ARM_REG_R0, result & 0xffffffff)
        arm.reg_write(UC_ARM_REG_PC, arm.reg_read(UC_ARM_REG_LR))

    def call(self, function, first, second, third=0):
        self.events.clear()
        for reg, value in ((UC_ARM_REG_SP, SCRATCH+0x1ff0), (UC_ARM_REG_LR, RETURN),
                           (UC_ARM_REG_R0, first), (UC_ARM_REG_R1, second), (UC_ARM_REG_R2, third)):
            self.arm.reg_write(reg, value)
        self.arm.emu_start(function, RETURN, count=5000)
        assert self.arm.reg_read(UC_ARM_REG_PC) == RETURN, 'callback did not return'
        return self.arm.reg_read(UC_ARM_REG_R0)


def check_board(image):
    for raw in (0, 1):
        for bt in (0, 1):
            for active in (0, 1):
                board = Board(image, gpio4=raw, bank=bt << 4, running=active)
                assert board.call(WIFI, SCRATCH, 1, 200) == 0
                expected = [('bt_lock',), ('board', 1, 1), ('gpio_read', 4)]
                if not raw:
                    expected += [('gpio_output', 4, 1), ('msleep', 50)]
                expected += [('ice_write', 3, 1), ('sdio_power', 1)]
                if not raw and not active:
                    expected += [('msleep', 100), ('gpio_output', 4, 0)]
                assert board.events == expected + [('osl_sleep', 200)]
                assert board.bank == (bt << 4) | 8
                assert board.call(WIFI, SCRATCH, 0) == 0
                assert board.events == [('bt_unlock',), ('board', 0, 1),
                                        ('sdio_power', 0), ('ice_write', 3, 0)]
                assert board.bank == bt << 4
    board = Board(image, fail_bit=3)
    assert board.call(WIFI, SCRATCH, 1, 200) == 0xfffffffb
    assert ('sdio_power', 1) in board.events and ('osl_sleep', 200) not in board.events
    board = Board(image, lock_error=-110)
    assert board.call(WIFI, SCRATCH, 1, 200) == 0 and ('ice_write', 3, 1) in board.events
    board = Board(image, bank=8)
    assert board.call(RFKILL, 0, 0) == 0 and board.bank == 0x38
    assert [ev for ev in board.events if ev[0] == 'ice_write'] == [('ice_write', 5, 1), ('ice_write', 4, 1)]
    assert board.call(RFKILL, 0, 1) == 0 and board.bank == 8
    assert [ev for ev in board.events if ev[0] == 'ice_write'] == [('ice_write', 4, 0), ('ice_write', 5, 0)]
    board = Board(image, bank=0x38, running=1, fail_bit=4)
    assert board.call(RFKILL, 0, 1) == 0 and board.bank == 0x18
    assert board.arm.mem_read(RUNNING, 4) == bytes(4)
    print('PASS packed 3.4 Wi-Fi power wrapper + B0 board callback, 8 independent GPIO/ICE4/BT states')
    print('PASS reproduced original error paths: lock timeout continues; WLAN_EN error reaches host power; failed BT_EN clear can report off')


def check_wiring(stock, candidate):
    old = release_dtbs(stock)
    new = release_dtbs(candidate)
    for key, blob in old.items():
        vendor, cd1 = Tree(blob), Tree(new[key])
        path = '/soc/uart@f995e000'
        vendor.active(path)
        uart = vendor.nodes[path]
        assert uart['compatible'] == b'qcom,msm-hsuart-v14\0'
        assert cells(uart['reg']) == (0xf995e000, 0x1000, 0xf9944000, 0x19000)
        for name, pin in [('tx',45), ('rx',46), ('cts',47), ('rfr',48)]:
            assert vendor.gpio(uart['qcom,'+name+'-gpio']) == (b'qcom,msm-gpio\0', (pin,0))
        assert [cells(uart['qcom,bam-'+way+'-ep-pipe-index'])[0] for way in ('tx','rx')] == [2,3]
        assert path not in cd1.nodes
        assert cd1.nodes['/soc/serial@f995e000']['status'] == b'disabled\0'
        assert cd1.nodes['/aliases']['serial0'] == b'/soc/serial@f991e000\0'
        print(f'PASS {key[0]:#010x} r{key[1]:02}: Samsung UART8 pins 45–48, BAM 2/3; missing CD1 HS node')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('cd1_zip', type=Path)
    args = parser.parse_args()
    with zipfile.ZipFile(args.cd1_zip) as archive:
        stock = archive.read('rollback/3.4-5cc10ab0-boot.img')
        candidate = archive.read('candidate/3.10-a2f3292a-SDCC2-CD1-boot.img')
    if hashlib.sha256(stock).hexdigest() != STOCK or hashlib.sha256(candidate).hexdigest() != CD1:
        raise ValueError('the symbol addresses and DT baseline require the original CD1 and rollback images')
    check_board(unpack_kernel(stock))
    check_wiring(stock, candidate)


if __name__ == '__main__':
    main()
