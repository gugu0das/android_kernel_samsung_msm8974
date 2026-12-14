#!/usr/bin/env python3
"""Replay the E470S factory calibration layout on 3.4 and 3.10 ARM kernels.

Only the map parser, read path and CRC routines run. No probe, power or write
operation. DT reads, allocations and the SPI controller are local models.
"""
import argparse
from hashlib import sha256
from pathlib import Path
from struct import pack, unpack
from zlib import crc32

from check_driver_image import Tree, cells, parts, release_dtbs
from check_jactive_camera_path import CCI, ROLLBACK
from check_jactive_leds import Probe
from check_ssr_probe import Driver, BASE

NODE, BLOCK, CTRL, CLIENT, BUS = [BASE+n*4096 for n in range(5)]
SPI = '/soc/spi@f9923000'
EEPROM = SPI+'/qcom,eeprom@0'
LENS = CCI+'/qcom,camera@34'
REGIONS = ((0, 128), (0xffc, 4), (0x1000, 2304), (0x1ffc, 4),
           (0x2000, 64), (0x2ffc, 4), (0x3000, 1792), (0x3ffc, 4))
TOTAL = sum(n for _, n in REGIONS)


def fixture():
    # Synthetic, region-specific data. No factory calibration bytes needed.
    chunks = []
    for address, count in REGIONS[::2]:
        data = bytes((address//4096+13*i+1) % 251 for i in range(count))
        chunks.extend([data, pack('<I', crc32(data))])
    return chunks


class Calibration(Driver):
    call = Probe.call

    def stubs(self):
        self.parser, = [name for name in self.sym if name.startswith('msm_eeprom_parse_memory_map')]
        self.chunks = fixture()
        for name in ('printk', '__dynamic_pr_debug'):
            if name in self.sym:
                self.hook(name, lambda *_: 0)
        self.hook('of_property_read_u32_array', self.prop)
        self.hook('__kmalloc', self.allocate)
        self.hook('kfree', self.release)
        self.hook('spi_sync', self.sync)

    def prop(self, node, name, dest, count):
        assert node == NODE
        key = self.string(name)
        self.lookups.append(key)
        if key not in self.props:
            return -22
        words = cells(self.props[key])
        assert len(words) == count
        self.put(dest, *words)
        return 0

    def allocate(self, size, *_):
        assert 0 < size < 8192
        self.attempts += 1
        if self.attempts == self.oom:
            return 0
        slot = next(i for i in range(8) if BASE+0x10000+i*8192 not in self.live)
        addr = BASE+0x10000+slot*8192
        self.live[addr] = size
        self.u.mem_write(addr, bytes(size))
        return addr

    def release(self, ptr, *_):
        if ptr:
            self.live.pop(ptr)
        return 0

    def sync(self, bus, msg, *_):
        # Both builds use one ARM32 spi_transfer with transfer_list at +28.
        assert bus == BUS
        link = self.word(msg)
        assert self.word(msg+4) == link and self.word(link) == self.word(link+4) == msg
        tx, rx, length = unpack('<III', self.u.mem_read(link-28, 12))
        assert tx != rx and self.live[tx] == self.live[rx] == length
        header = bytes(self.u.mem_read(tx, 4))
        assert header[0] == 3
        addr = int.from_bytes(header[1:4], 'big')
        row = len(self.transfers)
        self.transfers.append((addr, length-4))
        assert self.transfers[-1] == REGIONS[row], self.transfers
        if row == self.fail_at:
            return -5
        self.u.mem_write(rx+4, self.chunks[row])
        return 0

    def parse(self, props, oom=0):
        assert not getattr(self, 'live', {})
        self.live, self.lookups, self.props = {}, [], props
        self.attempts, self.oom = 0, oom
        self.u.mem_write(BLOCK, bytes(16))
        # GCC folded the constant "cal" parameter out of the Samsung call.
        return self.call(self.parser, NODE, BLOCK)

    def setup(self, props, old):
        assert self.parse(props) == 0
        self.mapping, n, self.data, size = unpack('<4I', self.u.mem_read(BLOCK, 16))
        assert (n, size) == (8, TOTAL)
        stride, offset = (72, 48) if old else (100, 72)
        assert self.live == {self.mapping: n*stride, self.data: size}
        for i, (addr, length) in enumerate(REGIONS):
            record = bytes(self.u.mem_read(self.mapping+i*stride, stride))
            assert record[:offset] == bytes(offset)
            assert unpack('<6I', record[offset:offset+24]) == (length, addr, 3, 0, 1, 0)
            assert not any(record[offset+24:])
        table = self.sym['msm_eeprom_spi_func_tbl']
        assert self.word(table+4) == self.sym['msm_camera_spi_read_seq']
        self.u.mem_write(CTRL, bytes(512))
        self.u.mem_write(CLIENT, bytes(128))
        self.put(CTRL+352, table, 0, 0, CLIENT)
        self.put(CLIENT, BUS)
        # Model only the parsed sequential-read descriptor. No device probe.
        desc = cells(props['qcom,spiop-readseq' if old else 'qcom,spiop,readseq'])
        assert desc == ((3, 3, 0, 0, 0) if old else (3, 3, 0))
        self.u.mem_write(CLIENT+9, bytes(desc))

    def read(self, fail_at=None, retry=False):
        self.fail_at, self.transfers = fail_at, []
        if not retry:
            self.u.mem_write(self.data, bytes([0xa5])*TOTAL)
        owned = self.live.copy()
        rc = self.call('read_eeprom_memory', CTRL, BLOCK)
        assert self.live == owned
        count = len(REGIONS) if fail_at is None else fail_at
        assert rc == (0 if fail_at is None else -5)
        sent = len(REGIONS) if fail_at is None else fail_at+1
        assert self.transfers == list(REGIONS[:sent])
        raw = bytes(self.u.mem_read(self.data, TOTAL))
        expected = b''.join(self.chunks[:count])
        assert raw == expected + bytes([0xa5])*(TOTAL-len(expected))
        return raw

    def crc(self):
        return self.call('msm_eeprom_match_crc', BLOCK)


def translate(props):
    # In-memory test fixture only. No applied DT, no choice of chip ID.
    view = {key.replace('qcom,cal-', 'qcom,'): value
            for key, value in props.items() if key.startswith('qcom,cal-')}
    view['qcom,spiop,readseq'] = props['qcom,spiop-readseq'][:12]
    return view


def boards(image, build):
    trees = release_dtbs(image)
    chips = (0x7e015201, 0xb8015201)
    assert set(trees) == {(chip, rev) for chip in chips for rev in (0, 3)}
    common = None
    for (chip, rev), raw in sorted(trees.items()):
        t = Tree(raw)
        t.active(LENS)
        assert t.handles[t.nodes[LENS]['qcom,eeprom-src']] == EEPROM
        t.active(EEPROM)
        props = t.nodes[EEPROM]
        assert props['qcom,eeprom-name'] == b'fidelix\0'
        assert cells(props['qcom,eeprom-id0']) == (0xf8, 0x14)
        assert cells(props['qcom,eeprom-id1']) == (0xef, 0x14)
        assert not set(props).intersection(('qcom,num-blocks', 'qcom,spiop,read',
                                            'qcom,eeprom-id'))
        for cmd, opcode in (('read', 3), ('readseq', 3), ('queryid', 0x90)):
            assert cells(props['qcom,spiop-'+cmd]) == (opcode, 3, 0, 0, 0)
        view = translate(props)
        assert len(view) == 26
        if common is not None:
            assert view == translate(common)
        common = props
        path = build/('arch/arm/boot/dts/qcom/msm8974-sec-jactive-r%02d.dtb' % rev)
        now = Tree(path.read_bytes())
        assert cells(now.nodes['/']['qcom,msm-id']) == (chips[0], rev, 0, chips[1], rev, 0)
        assert b'qcom,spi-qup-v2' in now.nodes[SPI]['compatible'].split(b'\0')
        assert LENS not in now.nodes and EEPROM not in now.nodes
        assert not any(b'qcom,eeprom' in n.get('compatible', b'').split(b'\0')
                       for n in now.nodes.values())
        print('PASS %08x/r%02d Samsung camera@34 -> SPI Fidelix, '
              '3.10 sensor and EEPROM absent' % (chip, rev))
    return common


def exercise(root, props, old):
    m = Calibration(root)
    if not old:
        assert m.parse(props) == -22 and m.lookups == ['qcom,num-blocks']
        print('PASS 3.10 raw Samsung map alone returns -22 at qcom,num-blocks')
        props = translate(props)
    # A required property is absent, or one allocation fails. Then retry.
    key = 'qcom,cal-mem7' if old else 'qcom,mem7'
    partial = dict(props)
    del partial[key]
    assert m.parse(partial) == -22 and m.lookups[-1] == key and not m.live
    for oom in (1, 2):
        assert m.parse(props, oom) == -12 and not m.live
    m.setup(props, old)
    good = m.read()
    assert m.crc() == 15
    offset = 0
    for i, chunk in enumerate(m.chunks):
        # Change either the synthetic payload or its little-endian CRC.
        m.u.mem_write(m.data+offset, bytes([chunk[0] ^ 1]))
        assert m.crc() == (15 ^ (1 << (i//2)))
        m.u.mem_write(m.data+offset, chunk[:1])
        offset += len(chunk)
    assert offset == TOTAL and m.crc() == 15
    for i in range(8):
        m.read(i)
        # Retry in place, with the partial output still in the destination.
        assert m.read(retry=True) == good and m.crc() == 15
    # The prepared map and data are owned by the fixture until teardown.
    m.release(m.data)
    m.release(m.mapping)
    assert not m.live
    print('PASS %s missing mem7, OOM x2, 8 reads, CRC mask 0xf, '
          '8 separate CRC mismatches, 8 EIO/in-place retry pairs' %
          ('3.4 native' if old else '3.10 in-memory adapter'))
    return good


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
    for root in (args.samsung, args.build):
        config = (root/'.config').read_text().splitlines()
        for option in ('MSM_CAMERA_SENSOR', 'MSM_EEPROM', 'SPI_QUP'):
            assert 'CONFIG_'+option+'=y' in config
    props = boards(image, args.build)
    data = exercise(args.samsung, props, True)
    assert data == exercise(args.build, props, False)
    print('PASS identical %d synthetic bytes, SHA256 %s' % (len(data), sha256(data).hexdigest()))
    print('SPI read address/size:', ' '.join('%04x/%d' % x for x in REGIONS))


if __name__ == '__main__':
    main()
