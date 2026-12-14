#!/usr/bin/env python3
"""JACTIVE EEPROM identification in the linked ARM SPI probe.

Run the driver and its SPI command, ID and calibration logic in Unicorn.
The SPI controller, power, V4L2, and DT property lookup are local fixtures.
No access to hardware or writes to device storage.
"""
import argparse
from hashlib import sha256
from pathlib import Path
from struct import pack, unpack

from check_driver_image import Tree
from check_spi_cal import (BUS, NODE, REGIONS, ROLLBACK, Calibration, boards,
                           parts, translate)

IDS = (b'\xf8\x14', b'\xef\x14')
NAME = NODE+0x6000


def view(props, choice=None):
    """Translate only read commands and the calibration map, in memory."""
    out = {k: props[k] for k in ('cell-index', 'qcom,eeprom-name')}
    out.update(translate(props))
    for cmd in ('read', 'queryid'):
        out['qcom,spiop,'+cmd] = props['qcom,spiop-'+cmd][:12]
    if choice is not None:
        out['qcom,eeprom-id'] = props['qcom,eeprom-id%d' % choice]
    return out


class SpiProbe(Calibration):
    def __init__(self, build):
        self.old = 'CONFIG_MACH_JACTIVESKT=y' in (build/'.config').read_text().splitlines()
        super().__init__(build)

    def stubs(self):
        super().stubs()
        self.live = {}
        self.hook('spi_setup', self.controller)
        self.hook('kmem_cache_alloc_trace', lambda cache, flags, n, _: self.allocate(n))
        self.hook('of_find_property', self.find)
        if not self.old:
            self.hook('of_machine_is_compatible', self.machine)
        self.hook('dev_err', lambda *_: 0)
        self.hook('msm_eeprom_get_dt_data', self.board_data)
        if not self.old:
            self.hook('msm_eeprom_cmm_dts', lambda *_: -22)
        self.hook('msm_camera_power_up', lambda *_: self.event('up'))
        self.hook('msm_camera_power_down', lambda *_: self.event('down'))
        self.hook('msm_camera_spi_query_id', self.query)
        self.hook('v4l2_spi_subdev_init', self.bind)
        self.hook('media_entity_init', lambda *_: 0)
        self.hook('msm_sd_register', lambda *_: self.event('register'))
        self.hook('dev_get_drvdata', lambda *_: self.sd)
        # In the static 3.4 ELF, boot has not populated the kmalloc caches.
        # Only their non-NULL test runs, allocation itself is a mock.
        for slot in range(5, 10):
            self.put(self.sym['kmalloc_caches']+4*slot, NAME+256+slot*32)

    def event(self, name):
        self.events.append(name)
        return 0

    def controller(self, dev, *_):
        assert dev == BUS
        assert self.u.mem_read(dev+(409 if self.old else 457), 2) == b'\x00\x08'
        self.event('setup')
        return self.setup_rc

    def prop(self, *_):
        # Keep the actual ARM OF length, cell and byte-order logic.
        return None

    def find(self, node, name, length, *_):
        assert node == NODE
        key = self.string(name)
        self.lookups.append(key)
        if key not in self.props:
            return 0
        raw = self.props[key]
        if length:
            self.put(length, len(raw))
        # struct property starts with name, length, value on both kernels.
        slot = NAME+512+64*list(self.props).index(key)
        assert len(raw) <= 48 and slot+64 < NODE+0x10000
        self.put(slot, name, len(raw), slot+16)
        self.u.mem_write(slot+16, raw)
        return slot

    def machine(self, compat, *_):
        assert self.string(compat) == 'samsung,jactivelteskt'
        return int(self.jactive)

    def board_data(self, *_):
        self.board_reads += 1
        return self.board_rc

    def query(self, client, addr, data, length):
        assert (addr, length) == (0, 2)
        assert self.events == ['setup', 'up']
        self.event('query')
        # Continue into the real msm_camera_spi_query_id.

    def sync(self, bus, msg, *_):
        if self.events[-1] == 'query':
            assert bus == BUS
            link = self.word(msg)
            assert self.word(msg+4) == link and self.word(link) == self.word(link+4) == msg
            tx, rx, size = unpack('<III', self.u.mem_read(link-28, 12))
            assert tx != rx and self.live[tx] == self.live[rx] == size == 6
            assert self.u.mem_read(tx, 6) == b'\x90\x00\x00\x00\x00\x00'
            self.event('id')
            if self.id_rc:
                return self.id_rc
            self.u.mem_write(rx+4, self.reply)
            return 0
        assert self.events[-1] in ('id', 'cal')
        self.event('cal')
        return super().sync(bus, msg)

    def bind(self, sd, dev, *_):
        assert dev == BUS and self.events[-1] == 'down'
        self.sd = sd
        return self.event('bind')

    def run(self, props, reply, id_rc=0, fail_at=None, oom=0, setup_rc=0,
            jactive=True, board_rc=0):
        self.board_reads, self.board_rc = 0, board_rc
        assert not self.live and len(reply) == 2
        self.supported, self.jactive = None, jactive
        self.lookups, self.events, self.transfers = [], [], []
        self.attempts, self.oom, self.sd = 0, oom, 0
        self.props, self.reply, self.id_rc = props, reply, id_rc
        self.fail_at, self.setup_rc = fail_at, setup_rc
        self.u.mem_write(BUS, bytes(512))
        self.put(BUS+(340 if self.old else 376), NODE)
        rc = self.call('msm_eeprom_spi_probe', BUS)
        if self.sd:
            assert self.events[-1] == 'register'
            ctrl = self.word(self.sd+148)
            assert self.live[ctrl] == 400
            self.supported = self.u.mem_read(ctrl+388, 1)[0]
            if self.transfers:
                payload = b''.join(self.chunks)
                assert self.word(ctrl+384) == len(payload)
                assert self.u.mem_read(self.word(ctrl+380), len(payload)) == payload
            else:
                assert self.word(ctrl+384) == 0
            assert self.call('msm_eeprom_spi_remove', BUS) == 0
        return rc


SETUP = ['setup']
REQUEST = SETUP + ['up', 'query', 'id']
STOP = REQUEST + ['down']
OK = REQUEST + ['cal']*8 + ['down', 'bind', 'register']
NO_MAP = STOP + ['bind', 'register']
INVALID = (b'\x00\x00', b'\xff\xff', b'\xf8\x15', b'\xef\x15', b'\x01\x14')


def expect(m, props, reply, rc, events, **kw):
    result = m.run(props, reply, **kw)
    assert result == rc and m.events == events, (result, m.events, kw, m.lookups)
    assert not m.live, m.live
    assert m.transfers == list(REGIONS[:events.count('cal')])
    assert m.supported == {tuple(OK): 31, tuple(NO_MAP): 1}.get(tuple(events))


def numbered(props):
    out = view(props)
    for key in ('qcom,eeprom-id0', 'qcom,eeprom-id1'):
        out[key] = props[key]
    return out


def compare(m, props, baseline):
    # Unconverted 3.4 instructions are still unsupported in 3.10.
    if not m.old:
        expect(m, props, IDS[0], -14, SETUP)
        assert m.lookups[-1] == 'qcom,spiop,read'
        expect(m, view(props), IDS[0], -22, SETUP)
        print('PASS 3.10 raw commands -14 and absent IDs -22 before power')
        for index in range(2):
            single = view(props, index)
            combined = dict(numbered(props), **single)
            for jactive in (True, False):
                for data in (single, combined):
                    expect(m, data, IDS[index], 0, OK, jactive=jactive)
                    expect(m, data, IDS[1-index], -19, STOP, jactive=jactive)
                    expect(m, data, b'\0\0', -19, STOP, jactive=jactive)
                    assert 'qcom,eeprom-id1' not in m.lookups
        print('PASS standard single ID takes precedence, JACTIVE and non-JACTIVE control')
        # Numbered properties alone have no effect on other platforms.
        for reply in IDS:
            expect(m, numbered(props), reply, -22, SETUP, jactive=False)
    if baseline:
        for reply in IDS:
            expect(m, numbered(props), reply, -22, SETUP)
        print('BASELINE 3.10 two numbered IDs rejected before query')
        return
    data = props if m.old else numbered(props)
    for reply in IDS:
        expect(m, data, reply, 0, OK)
        assert 'qcom,eeprom-id0' in m.lookups and 'qcom,eeprom-id1' in m.lookups
    for bad in INVALID:
        expect(m, data, bad, -19, STOP)
    # Two distinct device bytes ensure cross-pair matching would fail the test.
    pair = dict(data)
    pair['qcom,eeprom-id1'] = pack('>II', 0xef, 0x15)
    expect(m, pair, b'\xef\x15', 0, OK)
    for reply in (b'\xf8\x15', b'\xef\x14'):
        expect(m, pair, reply, -19, STOP)
    print('PASS F8:14 and EF:14, five mismatches and two cross-pair controls')
    if not m.old:
        for i in range(2):
            key = 'qcom,eeprom-id%d' % i
            for bad in (None, pack('>I', 0xf8), pack('>III', 0xf8, 20, 0),
                        pack('>II', 0x1f8, 20), pack('>II', 0xf8, 0x114)):
                partial = dict(data)
                if bad is None:
                    del partial[key]
                else:
                    partial[key] = bad
                expect(m, partial, IDS[0], -22, SETUP)
        # Do not silently fall back when a supplied single ID is incomplete.
        partial = dict(data)
        partial['qcom,eeprom-id'] = pack('>I', 0xf8)
        expect(m, partial, IDS[0], -75, SETUP)
        print('PASS 10 missing, short, long or out-of-range numbered ID cases, '
              'invalid single ID does not fall back')


def recover(m, props, baseline):
    data = props if m.old else numbered(props)
    if baseline:
        data = view(props, 0)
    # Use a subsequent, explicit probe in the same model after each failure.
    for rc in (-5, -110):
        expect(m, data, IDS[0], rc, STOP, id_rc=rc)
        expect(m, data, IDS[0], 0, OK)
    for i in range(8):
        expect(m, data, IDS[0], -5, REQUEST+['cal']*(i+1)+['down'], fail_at=i)
        expect(m, data, IDS[0], 0, OK)
    print('PASS 2 ID errors and 8 calibration errors, 10 fresh retries and removes')
    for slot in (1, 2):
        expect(m, data, IDS[0], -12, SETUP, oom=slot)
        expect(m, data, IDS[0], 0, OK)
    early = m.old or baseline
    for rc in (-5, -22):
        if early:
            expect(m, data, IDS[0], 0, OK, setup_rc=rc)
        else:
            expect(m, data, IDS[0], rc, SETUP, setup_rc=rc)
            assert not m.lookups and not m.attempts
        expect(m, data, IDS[0], 0, OK)
    expect(m, data, IDS[0], 0 if early else -12, SETUP, oom=3)
    assert m.attempts == 3
    expect(m, data, IDS[0], 0, OK)
    if early:
        print('BASELINE setup errors ignored, third allocation failure returned 0 '
              'without registration')
    else:
        print('PASS setup errors propagated before allocation, all three OOM paths '
              'return -12, resources balanced and retries pass')
    optional = dict(data)
    del optional['qcom,cal-num-blocks' if m.old else 'qcom,num-blocks']
    expect(m, optional, IDS[0], 0, NO_MAP)
    for slot in (4, 5):
        if early:
            expect(m, data, IDS[0], 0, NO_MAP, oom=slot)
        else:
            expect(m, data, IDS[0], -12, SETUP, oom=slot)
            assert m.board_reads == 0
        expect(m, data, IDS[0], 0, OK)
    for slot in (6, 7):
        expect(m, data, IDS[0], -12, REQUEST[:-1]+['down'], oom=slot)
        expect(m, data, IDS[0], 0, OK)
    expect(m, data, IDS[0], -22, SETUP, board_rc=-22)
    assert m.board_reads == 1
    if not early:
        assert m.attempts == 5
    expect(m, data, IDS[0], 0, OK)
    print('BASELINE both map OOM cases registered without data' if early else
          'PASS both map OOM cases return -12 before board resources')
    print('PASS optional map absent, query allocation failures, board error and retries')
    no_index = dict(data)
    del no_index['cell-index']
    if baseline:
        # Do this last so the model cannot silently forget outstanding ownership.
        assert m.run(no_index, IDS[0]) == -22 and m.events == SETUP
        assert sorted(m.live.values()) == [52, 400]
        print('BASELINE missing cell-index returned -22 with two outstanding allocations')
    else:
        expect(m, no_index, IDS[0], -22, SETUP)
        expect(m, data, IDS[0], 0, OK)
        print('PASS missing cell-index returns -22 and releases both allocations, retry OK')


def main():
    if not __debug__:
        raise RuntimeError('assertions required')
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('samsung', 'rollback', 'build'):
        parser.add_argument(name, type=Path)
    parser.add_argument('--baseline', action='store_true', help='require the pre-29 3.10 behavior')
    args = parser.parse_args()
    image = args.rollback.read_bytes()
    assert sha256(image).hexdigest() == ROLLBACK
    assert parts(image)[0] == (args.samsung/'arch/arm/boot/zImage').read_bytes()
    props = boards(image, args.build)
    for rev in (0, 3):
        dt = args.build/('arch/arm/boot/dts/qcom/msm8974-sec-jactive-r%02d.dtb' % rev)
        tree = Tree(dt.read_bytes())
        assert tree.nodes['/']['compatible'].split(b'\0')[0] == b'samsung,jactivelteskt'
    for build in (args.samsung, args.build):
        config = (build/'.config').read_text().splitlines()
        assert all('CONFIG_'+x+'=y' in config for x in ('MSM_EEPROM', 'SPI_QUP'))
        m = SpiProbe(build)
        assert m.old == (build == args.samsung)
        baseline = args.baseline and not m.old
        print('3.4 Samsung' if m.old else '3.10 baseline' if baseline else '3.10 FIX29')
        compare(m, props, baseline)
        recover(m, props, baseline)


if __name__ == '__main__':
    main()
