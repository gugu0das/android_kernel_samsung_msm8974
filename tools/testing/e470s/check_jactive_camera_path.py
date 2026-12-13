#!/usr/bin/env python3
"""Audit the Samsung flash consumer path in the booted 3.4 kernel.

Use the matching linked callback, a mock GPIO API and synthetic GPIO tokens.
The ready flag is a controlled input. No PMIC registers or GPIOs are touched.
This test documents the missing path in FIX23. Update its gap expectations
when the camera and the MAX77803 provider are ported.
"""
import argparse
from hashlib import sha256
from pathlib import Path
import os
from subprocess import check_output

from check_c8_inventory import enabled
from check_driver_image import Tree, cells, parts, release_dtbs
from check_jactive_leds import Probe
from check_ssr_probe import BASE, Driver

CCI = '/soc/qcom,cci@fda0C000'
PINS = '/soc/qcom,spmi@fc4c0000/qcom,pm8941@0/gpios'
TORCH, FLASH = 0x5101, 0x5102
ROLLBACK = 'c033d6cfdcf75597ec8f4be83e49949d3116012af12fd7aacd200c175821115f'


class Samsung(Driver):
    call = Probe.call

    def stubs(self):
        self.hook('printk', lambda *_: 0)
        self.hook('gpio_direction_output', self.output)
        self.hook('gpio_request', lambda *_: 0)
        self.hook('gpio_free', lambda *_: 0)

    def output(self, gpio, state, *_):
        assert gpio in (TORCH, FLASH)
        self.events.append((gpio, state))
        return 0

    def check(self):
        self.put(self.sym['led_flash_en'], FLASH)
        self.put(self.sym['led_torch_en'], TORCH)
        # The Samsung ARM object checks the function table at fctrl+192.
        self.put(BASE+192, BASE+512)
        for ready in (0, 1):
            self.put(self.sym['flash_torch_en'], ready)
            for mode, events in ((3, []), (1, [(TORCH, 1)]), (2, [(FLASH, 1)]),
                                 (0, [(TORCH, 0), (FLASH, 0)])):
                self.events = []
                self.put(BASE+1024, mode)
                rc = self.call('msm_led_trigger_config', BASE, BASE+1024)
                assert rc == 0 and self.events == (events if ready else []), (rc, self.events)


def wiring(t):
    flash = '/soc/qcom,camera-led-flash'
    t.active(flash)
    for slot in ('34', '0'):
        path = CCI+'/qcom,camera@'+slot
        t.active(path)
        n = t.nodes[path]
        assert t.handles[n['qcom,led-flash-src']] == flash
        for use, index, line in [('torch', 3, 29), ('flash', 4, 30)]:
            assert cells(n['qcom,gpio-ext-'+use+'-en']) == (index,)
            spec = n['gpios'][12*index:12*(index+1)]
            assert t.handles[spec[:4]] == PINS and cells(spec[4:]) == (line, 0)
            assert cells(t.nodes[PINS]['#gpio-cells']) == (2,)
    t.active('/soc/i2c@13/max77803@66')
    t.active(CCI+'/qcom,camera@6a')


def missing(t):
    t.active(CCI)
    assert not any(enabled(t, p) and 'compatible' in n and p.startswith(CCI+'/')
                   for p,n in t.nodes.items())
    assert not any(enabled(t, p) and b'qcom,camera-led-flash' in n.get(
        'compatible', b'').split(b'\0') for p,n in t.nodes.items())
    charger = '/soc/i2c-charger/charger@66'
    t.active(charger)
    assert t.nodes[charger]['compatible'] == b'samsung,e470s-max77803\0'
    assert not enabled(t, '/soc/qcom,spmi@fc4c0000/qcom,pm8941@1/qcom,leds@d300')
    pins = {cells(n['qcom,pin-num'])[0] for p,n in t.nodes.items()
            if p.startswith(PINS+'/') and enabled(t,p) and 'qcom,pin-num' in n}
    assert {29, 30} <= pins


def main():
    if not __debug__:
        raise RuntimeError('assertions required')
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('samsung', 'rollback', 'build'):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    image = args.rollback.read_bytes()
    assert sha256(image).hexdigest() == ROLLBACK
    assert parts(image)[0] == (args.samsung/'arch/arm/boot/zImage').read_bytes()
    config = (args.samsung/'.config').read_text().splitlines()
    assert all('CONFIG_'+x+'=y' in config for x in ('MACH_JACTIVESKT','LEDS_MAX77803'))
    assert not any('CONFIG_'+x+'=y' in config for x in ('SEC_AFYON_PROJECT',
                   'SEC_ATLANTIC_PROJECT','SEC_VASTA_PROJECT','MACH_MEGA2LTE_KTT'))
    sym = (args.build/'System.map').read_text().splitlines()
    assert not any(s.endswith(' max77803_led_en') for s in sym)
    assert 'CONFIG_MAX77803_JACTIVE_MONITOR=y' in (args.build/'.config').read_text()
    nm = os.getenv('CROSS_COMPILE', 'arm-eabi-')+'nm'
    for root, cam, want, absent in ((args.samsung,'camera','max77803_led_en','led_trigger_event'),
                                    (args.build,'camera_v2','led_trigger_event','max77803_led_en')):
        obj = root/'drivers/media/platform/msm'/cam/'sensor/flash/msm_led_trigger.o'
        calls = check_output([nm, '-u', obj], text=True).split()
        assert want in calls and absent not in calls
    arm = Samsung(args.samsung)
    for (chip, rev), raw in sorted(release_dtbs(image).items()):
        wiring(Tree(raw))
        arm.check()
        missing(Tree((args.build/('arch/arm/boot/dts/qcom/msm8974-sec-jactive-r%02d.dtb'
                                  % rev)).read_bytes()))
        print('PASS %08x/r%02d Samsung MAX77803 callbacks, ready and unavailable. '
              '3.10 sensor and flash provider still absent.' % (chip, rev))


if __name__ == '__main__':
    main()
