#!/usr/bin/env python3
"""Run the linked ARM CCI reader directly and through read_eeprom_memory.

The EEPROM map is a fixture, not a statement about the board's population.
The controller, IRQ handler and V4L2 dispatch are real ARM paths unless the
two return channels are explicitly modeled in the separate reply tests.
"""
import argparse
from hashlib import sha256
from pathlib import Path

from check_cci_recovery import (Bus, BASE, MAP, CLIENT, INFO, RESULT, HALT,
                                RD, ERR, RESET_ACK, MASTER_RESET)
from check_driver_image import Tree, cells, release_dtbs
from check_jactive_camera_path import CCI, ROLLBACK, enabled

BUFFER, EEPROM, BLOCK, ENTRY = [BASE+i*4096 for i in (96, 97, 98, 99)]
SENTINEL = 0xa5


def pattern(addr, size):
    return bytes((addr + i + 17) % 251 for i in range(size))


class Sequential(Bus):
    def stubs(self):
        super().stubs()
        self.hook('msm_cci_subdev_ioctl', self.model_reply)

    def model_reply(self, sd, cmd, ctrl, *_):
        if not self.transfer or self.reply is None:
            return None
        assert sd == self.sd and self.word(ctrl+8) == 5  # MSM_CCI_I2C_READ
        rc, status = self.reply
        self.put(ctrl, status & 0xffffffff)
        self.reply = None
        return rc

    def alloc(self, size):
        if not self.transfer:
            return super().alloc(size)
        assert not self.live_buffer and size == self.length
        if self.fail_alloc:
            return 0
        self.live_buffer = True
        self.u.mem_write(BUFFER, bytes(size))
        return BUFFER

    def free(self, ptr, *_):
        if ptr != BUFFER:
            return super().free(ptr)
        assert self.live_buffer
        self.live_buffer = False
        self.frees += 1
        return 0

    def write(self, value, ptr, *_):
        reg = ptr-MAP
        if self.transfer and reg == 0x410+0x200*self.master:
            self.commands.append(value)
        if self.transfer and reg == 8:
            assert value == 2 << (2*self.master)
            assert [w & 15 for w in self.commands] == [1, 6, 11, 10, 7]
            address, count = self.commands[2:4]
            width = (address >> 4) & 15
            assert width == self.width
            start = int.from_bytes(address.to_bytes(4, 'little')[1:1+width], 'big')
            size = count >> 4
            self.chunks.append((start, size))
            self.commands.clear()
            raw = b'\x00' + pattern(start, size) + bytes(3)
            self.fifo = [int.from_bytes(raw[i:i+4], 'little') for i in range(0, size+1, 4)]
        return super().write(value, ptr)

    def read(self, ptr, *_):
        reg = ptr-MAP
        if reg == 0x11c + self.master*256:
            return len(self.fifo)
        if reg == 0x118 + self.master*256:
            return self.fifo.pop(0)
        return super().read(ptr)

    def seq(self, address, n, *script, width=2, fail_alloc=False,
            eeprom=False, reply=None):
        self.put(INFO, self.sd, 0, 0, self.master)
        self.reply = reply
        self.put(CLIENT+16, width)
        self.u.mem_write(RESULT, bytes([SENTINEL])*n)
        self.width, self.length = width, n
        self.commands, self.chunks, self.waited = [], [], []
        self.preexisting = self.frees = 0
        self.script = list(script)
        self.fail_alloc = fail_alloc
        self.live_buffer = False
        self.transfer = True
        if eeprom:
            # ARM32 msm_eeprom_ctrl_t.i2c_client, memory block and one
            # read-only map entry. No page writes, delay or polling.
            table = self.sym['msm_eeprom_cci_func_tbl']
            assert self.word(table+4) == self.sym['msm_camera_cci_i2c_read_seq']
            self.u.mem_write(EEPROM, bytes(512))
            self.put(EEPROM+352, table, 0, INFO)
            self.put(BLOCK, ENTRY, 1, RESULT, n)
            self.u.mem_write(ENTRY, bytes(100))
            self.put(ENTRY+72, n, address, width)
            rc = self.call('read_eeprom_memory', EEPROM, BLOCK)
        else:
            rc = self.call('msm_camera_cci_i2c_read_seq', CLIENT, address, RESULT, n)
        assert self.reply is None
        self.transfer = False
        self.session(1)
        assert not self.live_buffer and self.frees == int(not fail_alloc)
        assert not self.preexisting and not self.commands
        return rc, bytes(self.u.mem_read(RESULT, n))

    def verify(self, dt, master, baseline):
        self.start_bus(dt, master)
        # The actual SPI table is separate from this synthetic CCI client.
        table = self.sym['msm_eeprom_spi_func_tbl']
        assert self.word(table+4) == self.sym['msm_camera_spi_read_seq']
        ack = (RD[master],)
        reset = (HALT[master], RESET_ACK)
        n = 25
        original = bytes([SENTINEL])*n
        for width, addr in ((1, 0x24), (2, 0x12fc)):
            # The word address crosses a low-byte boundary in chunk two.
            for length in (1, 3, 4, 11, 12, 13, 23, 24, 25, 37):
                expected = [(addr+i, min(12, length-i)) for i in range(0, length, 12)]
                rc, data = self.seq(addr, length, *([ack]*len(expected)), width=width)
                assert rc == 0 and data == pattern(addr, length)
                assert self.chunks == expected and not self.fifo and not self.script

            expected = [(addr, 12), (addr+12, 12), (addr+24, 1)]
            for eeprom in (False, True):
                opts = dict(width=width, eeprom=eeprom)
                for index in (0, 1, 2):
                    for error, events in ((-110, [(), reset]),
                                          (-22, [(ERR[master], *reset)])):
                        count = len(self.resets)
                        rc, data = self.seq(addr, n, *([ack]*index+events), **opts)
                        assert rc == error and self.chunks == expected[:index+1]
                        assert self.resets[count:] == [MASTER_RESET[master]]
                        partial = pattern(addr, 12*index)+bytes(n-12*index)
                        assert data == (partial if baseline else original)
                        assert not self.script
                        rc, data = self.seq(addr, n, ack, ack, ack, **opts)
                        assert rc == 0 and data == pattern(addr, n)
                        assert self.chunks == expected and not self.fifo and not self.script

        assert self.seq(addr, n, fail_alloc=True) == (-12, original)
        assert not self.chunks
        # Simulate transport failure with a neutral status, and vice versa.
        # The usual driver returns the same error through both channels.
        for reply in ((-5, 0), (0, -22)):
            rc, data = self.seq(addr, n, reply=reply)
            assert rc == (reply[1] if baseline else (reply[0] or reply[1]))
            assert data == (bytes(n) if baseline else original)
            assert not self.chunks

        # A retry while reset is outstanding must not start a queue,
        # and a delayed reset alone must not satisfy a new read.
        assert self.seq(addr, n, ack, (), (HALT[master],), ())[0] == -110
        rc, data = self.seq(addr, n)
        assert rc == -11 and not self.chunks
        assert data == (bytes(n) if baseline else original)
        self.irq(RESET_ACK)
        rc, data = self.seq(addr, n, (), reset)
        assert rc == -110 and self.chunks == expected[:1]
        assert data == (bytes(n) if baseline else original)
        assert self.seq(addr, n, ack, ack, ack) == (0, pattern(addr, n))
        assert self.chunks == expected
        assert self.close() == 0
        self.session(0)


def wiring(old, dt, rev):
    # Snapshot the known E470S contract without enforcing a missing node
    # in future builds. No commands are sent to the SPI provider.
    flash = '/soc/spi@f9923000/qcom,eeprom@0'
    camera = CCI+'/qcom,camera@34'
    for chip in (0x7e015201, 0xb8015201):
        sam = Tree(old[chip, rev])
        sam.active(camera)
        sam.active(flash)
        props = sam.nodes[flash]
        assert sam.handles[sam.nodes[camera]['qcom,eeprom-src']] == flash
        assert props['qcom,eeprom-name'] == b'fidelix\0'
        assert cells(props['qcom,cal-num-blocks']) == (8,)
        assert len(cells(props['qcom,spiop-readseq'])) == 5
        assert 'qcom,spiop,readseq' not in props and 'qcom,num-blocks' not in props
    active = [path for path, props in dt.nodes.items() if
              b'qcom,eeprom' in props.get('compatible', b'').split(b'\0') and enabled(dt, path)]
    print(f'r{rev:02d} both selectors | Samsung camera@34 -> SPI Fidelix, '
          f'3.10 active EEPROM nodes {active}')


def main():
    if not __debug__:
        raise RuntimeError('assertions required')
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('build', type=Path)
    parser.add_argument('rollback', type=Path)
    parser.add_argument('--baseline', action='store_true', help='require FIX26 behavior')
    args = parser.parse_args()
    raw = args.rollback.read_bytes()
    assert sha256(raw).hexdigest() == ROLLBACK
    old = release_dtbs(raw)
    config = (args.build/'.config').read_text().splitlines()
    assert {'CONFIG_MSM_CCI=y', 'CONFIG_MSM_EEPROM=y'} <= set(config)
    m = Sequential(args.build)
    for rev in (0, 3):
        path = 'arch/arm/boot/dts/qcom/msm8974-sec-jactive-r%02d.dtb' % rev
        dt = Tree((args.build/path).read_bytes())
        ids = cells(dt.nodes['/']['qcom,msm-id'])
        assert set(zip(*[iter(ids)]*3)) == {(c, rev, 0) for c in (0x7e015201, 0xb8015201)}
        dt.active(CCI)
        wiring(old, dt, rev)
        for master in (0, 1):
            m.verify(dt, master, args.baseline)
            result = ('FIX26 partial overwrite reproduced' if args.baseline else
                      'FIX27 errors preserve caller data')
            print(f'r{rev:02d} master {master} | {result}, 20 length/width cases, '
                  '24 failures + retries (CCI and EEPROM), allocation, reply, delayed ACK')


if __name__ == '__main__':
    main()
