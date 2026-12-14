#!/usr/bin/env python3
"""Exercise the linked EEPROM board parsers without powering a device."""
import argparse
from hashlib import sha256
from pathlib import Path
from struct import pack

from check_spi_id import SpiProbe, IDS, OK, SETUP, STOP, REQUEST, numbered, boards
from check_spi_cal import NODE, EEPROM, Tree, release_dtbs, cells, parts, ROLLBACK


class UnexpectedGpioArray(Exception):
    """Stop the baseline replay at the first unexpected allocation."""


class Board(SpiProbe):
    def board_data(self, *_):
        self.board_reads += 1
        # Let the actual matching ARM kernel parse regulators and GPIOs.

    def stubs(self):
        super().stubs()
        for slot in range(1, 10):
            self.put(self.sym['kmalloc_caches']+4*slot, NODE+0x9000+slot*32)
        self.count_name = 'of_gpio_named_count' if self.old else 'of_count_phandle_with_args'
        self.hook(self.count_name, self.count)
        self.hook('of_get_named_gpio_flags', self.gpio)

    def count(self, node, key, *_):
        assert node == NODE and self.string(key) == 'gpios'
        if self.gpio_count is not None:
            return self.gpio_count
        # Use the linked OF code for the real EEPROM, which has no gpios.

    def gpio(self, node, key, i, _):
        assert self.gpio_count == 1 and node == NODE and i == 0
        self.gpio_calls += 1
        return self.gpio_result

    def allocate(self, size, *_):
        self.sizes.append(size)
        self.attempts += 1
        if size >= 8192:
            raise UnexpectedGpioArray(size)
        if self.attempts == self.oom:
            return 0
        assert size > 0 and self.attempts < 80
        addr = NODE+0x10000+self.attempts*8192
        self.live[addr] = size
        self.u.mem_write(addr, bytes(size))
        return addr

    def event(self, name):
        super().event(name)
        return self.power_error.get(name, 0)

    def native_count(self, data):
        self.props, self.lookups, self.gpio_count = data, [], None
        key = NODE+0x7000
        self.u.mem_write(key, b'gpios\x00')
        self.u.mem_write(key+32, b'#gpio-cells\x00')
        return self.call(self.count_name, NODE, key, key+32)

    def probe(self, data, gpio_count=None, gpio_result=71, reply=IDS[0],
              power_error=None, **kw):
        self.power_error = power_error or {}
        self.gpio_count, self.gpio_result = gpio_count, gpio_result
        self.gpio_calls, self.sizes = 0, []
        return self.run(data, reply, **kw)


def wiring(image, build):
    props = boards(image, build)
    for raw in release_dtbs(image).values():
        tree = Tree(raw)
        node = tree.nodes[EEPROM]
        assert 'gpios' not in node and not any('gpio-' in key for key in node)
        rail = tree.handles[node['cam_vio-supply']]
        assert rail == '/soc/qcom,rpm-smd/rpm-regulator-vsa2/regulator-lvs2'
        tree.active(rail)
        assert node['qcom,cam-vreg-name'] == node['qcom,cam-power-seq-val'] == b'cam_vio\0'
        assert node['qcom,cam-power-seq-type'] == b'sensor_vreg\0'
        for key in ('qcom,cam-power-seq-delay', 'qcom,cam-power-seq-cfg-val'):
            assert cells(node[key]) == (1,)
        for key in node:
            if key.startswith('qcom,cam-'):
                assert node[key] == props[key]
    data = numbered(props)
    data.update({k: v for k, v in props.items()
                 if k.startswith('qcom,cam-') or k == 'cam_vio-supply'})
    print('PASS 4 Samsung selectors: same cam_vio supply and sequence, no EEPROM GPIO list')
    return props, data


def legacy(sam, props):
    m = Board(sam)
    assert m.old and m.native_count(props) == 0
    assert m.probe(props) == 0 and m.events == OK
    assert not m.gpio_calls and m.supported == 31
    print('Samsung 3.4: count 0, ID and calibration pass. '
          'Outstanding model allocations after remove:', list(m.live.values()))


def before(build, data):
    m = Board(build)
    assert not m.old and m.native_count(data) == -2
    try:
        m.probe(data)
    except UnexpectedGpioArray as err:
        assert err.args == (131068,) and m.events == SETUP
        print('BASELINE absent gpios: OF returned -2, first unexpected array '
              'request 131068 bytes. Stopped before GPIO lookup or power.')
    else:
        raise AssertionError('baseline did not request a GPIO array')

    # Fresh isolated cases. Force count 0 here to study ownership independently.
    cases = (
        ({'gpio_count': 0}, 0, OK, [28, 56, 56]),
        ({'gpio_count': 0, 'reply': b'\x01\x14'}, -19, STOP, [28, 56, 56, 56]),
        ({'gpio_count': 0, 'oom': 11}, -12, SETUP, [56]),
        ({'gpio_count': 1, 'gpio_result': -517}, 0, OK, [28, 56, 56, 36]),
    )
    for opts, want, events, left in cases:
        m = Board(build)
        assert m.probe(data, **opts) == want and m.events == events
        assert list(m.live.values()) == left
        print('BASELINE', opts, 'rc', want, 'remaining allocations', len(left))


def check(m, data, want, events, **kw):
    rc = m.probe(data, **kw)
    assert rc == want and m.events == events, (rc, m.events, kw)
    assert m.board_reads == 1 and not m.live, (m.live, kw)
    if want == 0:
        assert m.supported == 31 and len(m.transfers) == 8
    else:
        assert not m.sd
    if kw.get('gpio_count') is None:
        assert m.gpio_calls == 0


def after(build, data):
    m = Board(build)
    assert not m.old and m.native_count(data) == -2
    for reply in IDS:
        check(m, data, 0, OK, reply=reply)
        assert m.sizes[:11] == [400, 52, 88, 800, 4304, 28, 4, 56, 4, 56, 56]
        assert m.sizes[11:13] == [6, 6] and 'gpios' in m.lookups
    check(m, data, 0, OK, gpio_count=0)
    print('PASS absent gpios and count 0: no pin lookup, both IDs, calibration, remove')
    for slot in range(6, 12):
        check(m, data, -12, SETUP, oom=slot)
        assert m.attempts == slot
        check(m, data, 0, OK)
    print('PASS 6 board allocation failures before power and fresh retries')
    for err in (-22, -517):
        check(m, data, err, SETUP, gpio_count=err)
        check(m, data, 0, OK)
        check(m, data, err, SETUP, gpio_count=1, gpio_result=err)
        assert m.gpio_calls == 1
        check(m, data, 0, OK)
    print('PASS count/lookup errors -22 and -517 stop before power, 4 retries')
    # Positive single-GPIO case is synthetic, unrelated to the E470S wiring.
    fake = dict(data)
    for name in ('req-tbl-num', 'req-tbl-flags', 'reset'):
        fake['qcom,gpio-'+name] = pack('>I', 0)
    fake['qcom,gpio-req-tbl-label'] = b'test\0'
    check(m, fake, 0, OK, gpio_count=1)
    assert m.gpio_calls == 1 and m.sizes[11:15] == [2, 4, 12, 36]
    for slot in range(12, 16):
        check(m, fake, -12, SETUP, gpio_count=1, oom=slot)
        assert m.attempts == slot
        check(m, fake, 0, OK, gpio_count=1)
    print('PASS synthetic one GPIO: 4 allocation failures, full retries, balanced remove')
    cases = [
        ({'power_error': {'up': -5}}, -5, SETUP+['up']),
        ({'reply': b'\x01\x14'}, -19, STOP),
        ({'id_rc': -110}, -110, STOP),
        ({'power_error': {'down': -5}}, -5, OK[:-2]),
    ]
    for i in range(8):
        cases.append(({'fail_at': i}, -5, REQUEST+['cal']*(i+1)+['down']))
    for opts, want, events in cases:
        check(m, data, want, events, **opts)
        check(m, data, 0, OK)
    print('PASS 12 power callback, ID and data errors with fresh probes, '
          'no outstanding model allocations')


def main():
    if not __debug__:
        raise RuntimeError('assertions required')
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ('samsung', 'rollback', 'build'):
        parser.add_argument(key, type=Path)
    parser.add_argument('--baseline', action='store_true', help='require FIX29 behavior')
    args = parser.parse_args()
    image = args.rollback.read_bytes()
    assert sha256(image).hexdigest() == ROLLBACK
    assert parts(image)[0] == (args.samsung/'arch/arm/boot/zImage').read_bytes()
    props, data = wiring(image, args.build)
    legacy(args.samsung, props)
    if args.baseline:
        before(args.build, data)
    else:
        after(args.build, data)


if __name__ == '__main__':
    main()
