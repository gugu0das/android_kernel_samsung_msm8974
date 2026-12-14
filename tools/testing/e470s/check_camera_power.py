#!/usr/bin/env python3
"""JACTIVE camera power ownership at the linked ARM entry points.

No handset I/O. The GPIO and regulator providers, pinctrl, delays, and clock
are models. Test tokens do not encode hardware pins or electrical values.
"""
import argparse
from hashlib import sha256
from pathlib import Path
from struct import pack

from unicorn.arm_const import UC_ARM_REG_SP

from check_jactive_leds import Probe
from check_spi_board import Board, wiring, OK, REQUEST, STOP
from check_spi_cal import LENS, EEPROM, Tree, cells, ROLLBACK, release_dtbs
from check_ssr_probe import BASE, Driver

CTRL, DEV, CONF, REQ, NUM, RAIL, UP, DOWN, CLIENT, LABEL, PIN, ACTIVE, SLEEP, CLK = [
    BASE+i*4096 for i in range(14)]
TOKENS = tuple(range(601, 606))
NAMES = (b'cam_vdig', b'cam_vio', b'cam_vaf', b'cam_vana')
GPIO, REG, CLOCK = 1, 2, 0
NO_RAIL = -517
IO = -5
BUSY = -16


def board_check(image):
    raw = image.read_bytes()
    assert sha256(raw).hexdigest() == ROLLBACK
    for blob in release_dtbs(raw).values():
        tree = Tree(blob)
        node, eep = tree.nodes[LENS], tree.nodes[EEPROM]
        front = tree.nodes[LENS.rpartition('/')[0]+'/qcom,camera@6a']
        assert node['gpios'][:4] == front['gpios'][:4]
        assert cells(node['gpios'][4:12]) == (15, 0)
        assert cells(front['gpios'][4:12]) == (17, 0)
        assert cells(node['qcom,gpio-req-tbl-num']) == tuple(range(5))
        assert cells(node['qcom,gpio-req-tbl-flags']) == (1, 0, 0, 0, 0)
        assert tuple(node['qcom,cam-vreg-name'].rstrip(b'\0').split(b'\0')) == NAMES
        assert node['qcom,cam-power-seq-val'].split(b'\0')[2:5] == [NAMES[i] for i in (0, 2, 1)]
        assert cells(node['qcom,cam-vreg-type']) == (0, 1, 0, 0)
        assert cells(eep['qcom,cam-vreg-type']) == (1,)
        assert 'qcom,cam-custom-vreg-name' not in eep
        assert 'gpios' not in eep and eep['qcom,cam-vreg-name'] == b'cam_vio\0'
        assert eep['qcom,cam-power-seq-type'] == b'sensor_vreg\0'
    print('Samsung 4 selectors: rear 5 requests and 3 rail steps; SPI cam_vio, no GPIO')


class Model(Driver):
    call = Probe.call

    def stubs(self):
        self.jactive = True
        self.routes = []
        self.hook('gpio_request_array', lambda *_: self.routes.append('array'))
        self.hook('msm_camera_request_gpio_table', lambda *_: self.routes.append('legacy'))
        if 'of_machine_is_compatible' in self.sym:
            self.hook('of_machine_is_compatible', self.machine)
        handlers = {
            'gpio_request_one': self.request, 'gpio_free': self.release,
            'gpio_set_value_cansleep': self.drive, 'devm_pinctrl_get': self.acquire_pins,
            'pinctrl_lookup_state': self.lookup, 'pinctrl_select_state': self.select,
            'devm_pinctrl_put': self.put_pins, 'regulator_get': self.get_reg,
            'regulator_enable': self.enable, 'regulator_disable': self.disable,
            'regulator_put': self.put_reg, 'msm_cam_clk_enable': self.clock,
        }
        for name, fn in handlers.items():
            if name in self.sym:
                self.hook(name, fn)
        for name in ('printk', '__dynamic_pr_debug', 'msleep', 'usleep_range',
                     'regulator_count_voltages'):
            if name in self.sym:
                self.hook(name, lambda *_: 0)

    def machine(self, name, *_):
        assert self.string(name) == 'samsung,jactivelteskt'
        return int(self.jactive)

    def setup(self, spi=False):
        self.u.mem_write(BASE, bytes(0x10000))
        self.spi = spi
        self.routes = []
        self.fail = ''
        self.events, self.foreign = [], []
        self.owned, self.regs, self.enabled = set(), set(), set()
        self.refs = 0
        self.clocks = 0
        self.pin = False
        for i, token in enumerate(TOKENS):
            self.put(REQ+12*i, token, int(i == 0), LABEL+512+i*16)
            self.u.mem_write(LABEL+512+i*16, ('pin%d' % i).encode()+b'\0')
        if not spi:
            self.put(CONF+16, REQ, len(TOKENS))
            self.put(CONF+52, NUM)
            for idx, token in ((0, TOKENS[1]), (4, TOKENS[2])):
                self.u.mem_write(NUM+idx*2, pack('<H', token))
                self.u.mem_write(NUM+24+idx, b'\x01')
        names = [NAMES[1]] if spi else NAMES
        for i, name in enumerate(names):
            self.put(RAIL+i*28, LABEL+i*32)
            self.u.mem_write(LABEL+i*32, name+b'\0')
        # Isolate the GPIO, regulator and clock phases. No mux or CCI simulation.
        up = [(REG, 0, 0)] if spi else [
            (GPIO, 0, 0), (GPIO, 4, 1), (REG, 0, 0), (REG, 2, 0),
            (REG, 1, 0), (CLOCK, 0, 0), (GPIO, 0, 1)]
        down = [(REG, 0, 0)] if spi else [
            (GPIO, 4, 0), (REG, 0, 0), (REG, 1, 0), (GPIO, 0, 0),
            (CLOCK, 0, 0), (REG, 2, 0)]
        for base, steps in ((UP, up), (DOWN, down)):
            for i, step in enumerate(steps):
                self.put(base+56*i, *step)
        self.slots = [UP+56*i+16 for i, step in enumerate(up) if step[0] == REG]
        self.put(CTRL, DEV, UP, len(up), DOWN, len(down), CONF, RAIL, len(names), 0, CLK)
        self.put(CTRL+56, 1 << 16)

    def request(self, token, flags, *_):
        i = TOKENS.index(token)
        assert flags == int(i == 0) and token not in self.owned
        self.events.append('req%d' % i)
        if self.fail == 'req%d' % i:
            return BUSY
        self.owned.add(token)
        return 0

    def release(self, token, *_):
        self.events.append('free%d' % TOKENS.index(token))
        if token not in self.owned:
            self.foreign.append(('free', token))
        self.owned.discard(token)
        return 0

    def drive(self, token, value, *_):
        self.events.append('drive%d' % TOKENS.index(token))
        if token not in self.owned:
            self.foreign.append(('drive', token))
        return 0

    def acquire_pins(self, dev, *_):
        assert dev == DEV
        if self.fail == 'absent':
            return -19
        self.refs += 1
        return PIN

    def lookup(self, ptr, name, *_):
        assert ptr == PIN
        label = self.string(name)
        if self.fail == label:
            return -19
        return {'cam_default': ACTIVE, 'cam_suspend': SLEEP}[label]

    def select(self, ptr, state, *_):
        assert ptr == PIN and state in (ACTIVE, SLEEP)
        self.events.append('active' if state == ACTIVE else 'sleep')
        if state == ACTIVE and self.fail == 'select':
            return IO
        self.pin = state == ACTIVE
        return 0

    def put_pins(self, ptr, *_):
        assert ptr == PIN and self.refs > 0
        self.refs -= 1
        return 0

    def get_reg(self, dev, name, *_):
        assert dev == DEV
        idx = NAMES.index(self.string(name).encode())
        self.events.append('get%d' % idx)
        if self.fail == self.events[-1]:
            return NO_RAIL
        assert idx not in self.regs
        self.regs.add(idx)
        return BASE+0x10000+idx

    def enable(self, ptr, *_):
        idx = ptr-BASE-0x10000
        assert idx in self.regs and idx not in self.enabled
        self.events.append('on%d' % idx)
        if self.fail == self.events[-1]:
            return IO
        self.enabled.add(idx)
        return 0

    def disable(self, ptr, *_):
        idx = ptr-BASE-0x10000
        self.enabled.remove(idx)
        self.events.append('off%d' % idx)
        return 0

    def put_reg(self, ptr, *_):
        idx = ptr-BASE-0x10000
        assert idx not in self.enabled
        self.regs.remove(idx)
        self.events.append('put%d' % idx)
        return 0

    def clock(self, *_):
        on = self.word(self.u.reg_read(UC_ARM_REG_SP))
        assert on in (0, 1) and self.clocks != on
        self.events.append('clock%d' % on)
        if on and self.fail == 'clock':
            return IO
        self.clocks = on
        return 0

    def power(self, up=True):
        return self.call('msm_camera_power_'+('up' if up else 'down'),
                         CTRL, 2 if self.spi else 0, CLIENT)

    def clean(self):
        assert not self.foreign and not self.owned, (self.foreign, self.owned)
        assert not self.regs and not self.enabled and not self.clocks
        assert not self.pin and self.refs == 0, self.refs
        assert not (self.word(CTRL+56) & 255)
        assert not any(self.word(p) for p in self.slots)

    def normal(self):
        self.events = []
        assert self.power() == 0
        assert self.owned == (set() if self.spi else set(TOKENS))
        if not self.spi:
            assert self.events.count('drive1') == 2 and self.events.count('drive2') == 1
            assert [e for e in self.events if e.startswith('on')] == ['on0', 'on2', 'on1']
        assert self.pin == (not self.fail)
        assert self.enabled == self.regs == ({1} if self.spi else {0, 2, 1})
        assert self.clocks == int(not self.spi)
        assert self.power(False) == 0
        self.clean()


def old_board(m):
    for point in range(5):
        m.setup()
        m.fail = 'req%d' % point
        assert m.call('msm_camera_request_gpio_table', REQ, 5, 1) == BUSY
        assert not m.foreign and not m.owned
        assert m.events == ['req%d' % i for i in range(point+1)] + [
            'free%d' % i for i in reversed(range(point))]
    print('Samsung 3.4 actual request helper: 5/5 partial allocations undone')


def before(m):
    for fail, spi in [('req1', False), ('req4', False), ('on2', False),
                      ('on1', True), ('get1', True), ('cam_suspend', False), ('select', False)]:
        m.setup(spi)
        m.fail = fail
        rc = m.power()
        assert rc == 0, (rc, m.events)
        enabled = sorted(m.enabled)
        assert m.power(False) == 0
        print('BASE', 'SPI' if spi else 'sensor', fail, 'up', rc, 'enabled', enabled,
              'unowned', m.foreign, 'remaining pinctrl refs', m.refs)
        if fail.startswith('req'):
            assert ('free', TOKENS[int(fail[-1])]) in m.foreign
        elif fail.startswith(('on', 'get')):
            assert int(fail[-1]) not in enabled
        elif fail == 'cam_suspend':
            assert m.refs == 1
        else:
            assert 'active' in m.events and 'clock1' in m.events


    m.setup(True)
    m.put(CTRL+8, 2)
    m.put(UP+56, GPIO, 0, 1)
    assert m.power() == -22 and m.enabled == m.regs == {1} and m.refs == 1
    print('BASE missing GPIO after supply: rc -22, rail and pinctrl still held')


def scope(m, expected):
    m.setup()
    m.jactive = False
    m.normal()
    assert m.routes == [expected], m.routes
    print('Non-JACTIVE normal request route:', m.routes)
    m.jactive = True


def after(m):
    for spi in (False, True):
        m.setup(spi)
        m.normal()
        m.normal()
        for missing in ('absent', 'cam_default', 'cam_suspend'):
            m.fail = missing
            m.normal()
            m.fail = ''
            m.normal()
    print('PASS sensor and SPI repeated start/stop; 6 optional pinctrl misses and retries')

    for point in range(5):
        m.setup()
        m.fail = 'req%d' % point
        assert m.power() == BUSY and m.routes == ['array']
        assert m.events == ['req%d' % i for i in range(point+1)] + [
            'free%d' % i for i in reversed(range(point))], m.events
        m.clean()
        m.fail = ''
        m.normal()
    print('PASS 5 busy pins: no drive/free of rejected pins, reverse cleanup and retries')

    for spi, indexes in ((False, (0, 2, 1)), (True, (1,))):
        steps = [('select', IO, 0)]
        for pos, idx in enumerate(indexes):
            steps.extend([('get%d' % idx, NO_RAIL, pos), ('on%d' % idx, IO, pos)])
        if not spi:
            steps.append(('clock', IO, len(indexes)))
        for failure, expected, done in steps:
            m.setup(spi)
            m.fail = failure
            assert m.power() == expected, (failure, m.events)
            assert [s for s in m.events if s.startswith('off')] == [
                'off%d' % i for i in reversed(indexes[:done])], m.events
            assert [s for s in m.events if s.startswith('get')] == [
                'get%d' % i for i in indexes[:done+int(failure.startswith(('get', 'on')))]]
            if failure != 'clock':
                assert 'clock1' not in m.events
            if failure == 'select':
                assert not any(n.startswith('drive') for n in m.events)
            if spi:
                assert not any(n.startswith(('req', 'free', 'drive')) for n in m.events)
            m.clean()
            m.fail = ''
            m.normal()
        print('PASS', 'SPI' if spi else 'sensor', len(steps),
              'failure/clean/retry cases on same control structure')

    # No requested GPIO on a regulator-only model. If a GPIO step is added
    # after the supply, the supply must be unwound on that missing dependency.
    m.setup(True)
    m.put(CTRL+8, 2)
    m.put(UP+56, GPIO, 0, 1)
    assert m.power() == -22
    m.clean()
    m.put(CTRL+8, 1)
    m.normal()
    print('PASS missing GPIO step after an enabled supply, restored no-GPIO case')


class PowerProbe(Board):
    """Use the real linked SPI probe and power helpers instead of an up/down response."""
    def stubs(self):
        super().stubs()
        self.held = self.running = False
        if not self.old:
            self.hook('devm_pinctrl_get', lambda *_: -19)
        self.hook('regulator_get', self.get)
        self.hook('regulator_enable', self.start)
        self.hook('regulator_disable', self.stop)
        self.hook('regulator_put', self.drop_rail)
        for fn in ('regulator_count_voltages', 'usleep_range', 'msleep'):
            self.hook(fn, lambda *_: 0)

    def event(self, name):
        rc = super().event(name)
        if name not in ('up', 'down'):
            return rc
        # None lets Driver.hook execute the ARM power callback.

    def get(self, dev, name, *_):
        assert not self.held and self.string(name) == 'cam_vio'
        assert self.events == ['setup', 'up']
        self.calls.append('get')
        if self.fail == 'get':
            return NO_RAIL
        self.held = True
        return BASE+0x91000

    def start(self, ptr, *_):
        assert self.held and not self.running and ptr == BASE+0x91000
        self.calls.append('enable')
        if self.fail == 'enable':
            return IO
        self.running = True
        return 0

    def stop(self, ptr, *_):
        assert self.running and self.held and ptr == BASE+0x91000
        self.calls.append('disable')
        self.running = False
        return 0

    def drop_rail(self, ptr, *_):
        assert self.held and not self.running and ptr == BASE+0x91000
        self.calls.append('put')
        self.held = False
        return 0

    def sync(self, *args):
        if not self.fail:
            assert self.held and self.running
        else:
            assert not self.running  # Only reachable on the known baseline.
        return super().sync(*args)

    def attempt(self, data, fail, baseline):
        self.fail = fail
        self.calls = []
        rc = self.probe(data)
        expected = {'legacy': [], 'get': ['get'], 'enable': ['get', 'enable', 'put'],
                    '': ['get', 'enable', 'disable', 'put']}
        assert self.calls == expected[fail], (self.calls, fail)
        assert not self.live and not self.held and not self.running
        if fail and not baseline:
            assert rc == {'legacy': -19, 'get': NO_RAIL, 'enable': IO}[fail], (rc, self.events)
            assert self.events == ['setup', 'up'] and not self.transfers and not self.sd
        else:
            assert rc == 0 and self.events == OK and len(self.transfers) == 8, (rc, self.events)
        print('SPI ARM probe', fail or 'normal', self.calls, 'rc', rc, 'ID queries',
              self.events.count('query'), 'cal transfers', len(self.transfers))


def spi_entry(build, image, baseline, samsung):
    props, data = wiring(image.read_bytes(), build)
    original = PowerProbe(samsung)
    original.fail, original.calls = '', []
    assert original.probe(props) == 0 and original.events == OK
    assert original.calls == ['get', 'enable', 'disable', 'put']
    assert not original.held and not original.running
    print('Samsung 3.4 REG_VS: cam_vio get/enable/disable/put; model allocations',
          list(original.live.values()))
    del original
    for rev in (0, 3):
        dt = build/('arch/arm/boot/dts/qcom/msm8974-sec-jactive-r%02d.dtb' % rev)
        assert b'samsung,jactivelteskt' in Tree(dt.read_bytes()).nodes['/']['compatible'].split(b'\x00')
    p = PowerProbe(build)
    # Samsung 1 = REG_VS. CAF 1 = VREG_TYPE_CUSTOM, which requires a
    # custom name. Treat the unchanged property as a negative control.
    p.attempt(data, 'legacy', baseline)
    data = data.copy()
    del data['qcom,cam-vreg-type']  # in-memory 3.10 default-name fixture only
    p.attempt(data, '', baseline)
    for point in ('get', 'enable'):
        p.attempt(data, point, baseline)
        p.attempt(data, '', baseline)
    cases = [({'reply': b'\x01\x14'}, -19, STOP), ({'id_rc': -110}, -110, STOP)]
    for i in range(8):
        cases.append(({'fail_at': i}, IO, REQUEST+['cal']*(i+1)+['down']))
    for opts, want, events in cases:
        p.calls = []
        assert p.probe(data, **opts) == want and p.events == events
        assert p.calls == ['get', 'enable', 'disable', 'put']
        assert not p.live and not p.sd and not p.running and not p.held
        p.calls = []
        assert p.probe(data) == 0 and p.events == OK
        assert p.calls == ['get', 'enable', 'disable', 'put']
        assert not p.live and not p.running and not p.held
    print('PASS 10 post-enable SPI ID/transfer failures, actual power-down, retries')


if __name__ == '__main__':
    if not __debug__:
        raise SystemExit('Assertions must be enabled')
    ap = argparse.ArgumentParser(description=__doc__)
    for key in ['samsung', 'rollback', 'build']:
        ap.add_argument(key, type=Path)
    ap.add_argument('--baseline', action='store_true')
    ap.add_argument('--before-scope', action='store_true')
    args = ap.parse_args()
    board_check(args.rollback)
    assert 'CONFIG_MACH_JACTIVESKT=y' in (args.samsung/'.config').read_text()
    assert 'CONFIG_MSM_EEPROM=y' in (args.build/'.config').read_text()
    old_board(Model(args.samsung))
    m = Model(args.build)
    if args.baseline:
        before(m)
    else:
        after(m)
        scope(m, 'array' if args.before_scope else 'legacy')
    spi_entry(args.build, args.rollback, args.baseline, args.samsung)
