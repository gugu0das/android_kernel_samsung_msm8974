#!/usr/bin/env python3
"""Run CCI INIT / RELEASE and the IRQ handler in the linked ARM kernel.

The platform model supplies the board DT. Clock, pin, wait, IRQ delivery and
MMIO effects are synthetic. The sensor utility, V4L2 dispatch, CCI controller,
IRQ status decoding and reference accounting run as ARM code.
"""
import argparse
from hashlib import sha256
from pathlib import Path

from unicorn import UC_HOOK_CODE
from unicorn.arm_const import UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_LR
from check_ssr_probe import END, UC_ARM_REG_SP
from check_cci_probe import Platform, BASE, CTRL, MAP, TABLE, NODE, Tree, cells, CCI
from check_driver_image import release_dtbs
from check_jactive_camera_path import ROLLBACK

CLIENT, INFO, RESUME = [BASE + i*4096 for i in (65, 66, 67)]
RESET_ACK, READ_ACK = 0x1000000, 0x1000
RESET_CMD = 4
MASTER_RESET = (0x3f1, 0x3f001)


class Users(Platform):
    def stubs(self):
        super().stubs()
        for name, fn in {
                'devm_pinctrl_get': lambda *_: -19,
                'regulator_get': lambda *_: -19,
                'msm_camera_request_gpio_table': self.pins,
                'msm_cam_clk_enable': self.clock,
                'of_property_match_string': self.match,
                'enable_irq': self.enable,
                'msm_camera_io_w_mb': self.write,
                'msm_camera_io_r_mb': self.read,
                'complete': self.complete,
                'wait_for_completion_timeout': self.wait,
                'try_wait_for_completion': self.consume,
                '_raw_spin_lock_irqsave': self.spin_lock,
                '_raw_spin_unlock_irqrestore': self.spin_unlock,
                'mutex_lock': self.lock,
                'mutex_unlock': self.unlock,
        }.items():
            self.hook(name, fn)
        self.u.hook_add(UC_HOOK_CODE, self.resume, begin=RESUME, end=RESUME)

    def spin_lock(self, addr, *_):
        assert not self.irq_held and addr == CTRL+828
        self.irq_held = True
        return 0x80

    def spin_unlock(self, addr, flags, *_):
        assert self.irq_held and addr == CTRL+828 and flags == 0x80
        self.irq_held = False
        return 0

    def lock(self, addr, *_):
        if self.contending:
            # The parallel RELEASE has reached the held first mutex. Save
            # this task here and resume the other stack at the emulated wait.
            assert addr == self.locks[0] == CTRL+508
            self.blocked = self.u.context_save()
            self.contending = False
            self.u.context_restore(self.waiter)
            self.u.reg_write(UC_ARM_REG_PC, self.sym['wait_for_completion_timeout'])
            return None
        assert addr not in self.locks
        self.locks.append(addr)
        return 0

    def unlock(self, addr, *_):
        assert addr == self.locks.pop()
        return 0

    def start(self, dt):
        self.irq_held = False
        self.strict = True
        self.init(dt)
        self.locks, self.live, self.resets, self.signals = [], [], [], []
        self.resource_error = None
        self.boundary = False
        self.contending = self.race_close = False
        self.blocked = None
        self.probing = True
        self.success()
        self.probing = False
        self.put(CLIENT, 0, 0, INFO)
        self.sd = self.drvdata

    def switch(self, what, on):
        if on:
            if what == self.resource_error:
                return -5
            assert what not in self.live
            self.live.append(what)
        else:
            assert self.live.pop() == what
        return 0

    def pins(self, tbl, count, on, *_):
        assert tbl == TABLE and count == 4
        return self.switch('gpio', on)

    def clock(self, dev, table, handles, count):
        assert count == 4
        return self.switch('clk', self.word(self.u.reg_read(UC_ARM_REG_SP)))

    def enable(self, n, *_):
        assert n == 100
        return self.switch('irq', True)

    def disable(self, n, *_):
        super().disable(n)
        return 0 if self.probing else self.switch('irq', False)

    def match(self, ptr, name, val, *_):
        assert ptr == NODE
        strings = self.nodes[ptr][self.string(name)].split(b'\0')
        return strings.index(self.string(val).encode())

    def read(self, addr, *_):
        assert self.live == ['gpio', 'clk', 'irq']
        return {MAP: 0x10020000, MAP+0xc0c: self.cause}[addr]

    def write(self, value, addr, *_):
        assert self.live == ['gpio', 'clk', 'irq']
        if addr == MAP+RESET_CMD:
            self.resets.append(value)
        return 0

    def complete(self, ptr, *_):
        if self.ctrl_size == 844:
            assert self.irq_held
        self.signals.append(ptr)
        self.put(ptr, self.word(ptr)+1)
        return 0

    def consume(self, ptr, *_):
        done = self.word(ptr)
        if done:
            self.put(ptr, done-1)
        return int(bool(done))

    def wait(self, ptr, ticks, *_):
        assert ticks > 0 and not self.irq_held
        if self.ctrl_size >= 828:
            assert self.locks[-2:] == [CTRL+508, CTRL+584], self.locks
            assert ptr == CTRL+792
        if self.race_close:
            # Switch at the wait entry, before injecting the reset event.
            # The second task gets its own ARM stack, sharing device memory.
            self.race_close = False
            self.contending = True
            self.waiter = self.u.context_save()
            self.u.reg_write(UC_ARM_REG_SP, END-0x10000)
            self.u.reg_write(UC_ARM_REG_LR, END)
            self.u.reg_write(UC_ARM_REG_R0, CLIENT)
            self.u.reg_write(UC_ARM_REG_R1, 1)  # MSM_CCI_RELEASE
            self.u.reg_write(UC_ARM_REG_PC, self.sym['msm_sensor_cci_i2c_util'])
            return None
        self.waited.append(ptr)
        if self.word(ptr) or not self.cause:
            return self.consume(ptr)
        # Return from the real IRQ routine to the emulated waiter, retaining
        # memory but restoring the process registers. No recursive emu_start.
        self.saved = self.u.context_save()
        self.u.reg_write(UC_ARM_REG_R0, 100)
        self.u.reg_write(UC_ARM_REG_R1, CTRL)
        self.u.reg_write(UC_ARM_REG_LR, RESUME)
        self.u.reg_write(UC_ARM_REG_PC, self.sym['msm_cci_irq'])

    def resume(self, uc, pc, length, data):
        assert uc.reg_read(UC_ARM_REG_R0) == 1
        uc.context_restore(self.saved)
        # Boundary case: an ACK arrives after the wait has selected timeout
        # but before its caller has processed that return value.
        result = 0 if self.boundary else self.consume(self.waited[-1])
        uc.reg_write(UC_ARM_REG_R0, result)
        uc.reg_write(UC_ARM_REG_PC, uc.reg_read(UC_ARM_REG_LR))

    def irq(self, cause):
        self.cause = cause
        assert self.call('msm_cci_irq', 100, CTRL) == 1

    def refs(self):
        # ARM32 cci_device.ref_count, after the hw_version word.
        return self.word(CTRL+356) & 255

    def op(self, master, cause=RESET_ACK, release=False, freq=0):
        self.cause, self.waited = cause, []
        self.put(INFO, self.sd, 0, freq, master)
        rc = self.call('msm_sensor_cci_i2c_util', CLIENT, int(release))
        assert not self.locks
        return rc

    def close(self):
        return self.op(0, release=True)

    def session(self, count):
        assert not self.irq_held
        assert self.refs() == count, (self.refs(), count)
        assert self.word(CTRL+360) == int(count == 0)  # enum msm_cci_state_t
        assert self.live == (['gpio', 'clk', 'irq'] if count else [])
        assert not self.locks

    def interleaved_close(self, dt, cause):
        self.start(dt)
        assert self.op(0) == 0
        self.race_close = True
        assert self.op(1, cause) == (0 if cause else -110)
        self.session(2 if cause else 1)
        assert self.blocked is not None and not self.contending
        self.u.context_restore(self.blocked)
        self.u.emu_start(self.u.reg_read(UC_ARM_REG_PC), END, count=100000)
        assert self.u.reg_read(UC_ARM_REG_PC) == END
        assert self.u.reg_read(UC_ARM_REG_R0) == 0
        self.session(1 if cause else 0)
        if cause:
            assert self.close() == 0
        self.session(0)

    def core(self, dt, baseline):
        # Independent failure before any IRQ is enabled.
        for resource in ('gpio', 'clk'):
            self.start(dt)
            self.resource_error = resource
            assert self.op(0) == -5 and not self.resets
            self.session(0)
            self.resource_error = None
            assert self.op(0) == 0
            self.session(1)
            assert self.close() == 0
            self.session(0)

        # The first full reset must unwind on expiry, then permit a clean open.
        self.start(dt)
        assert self.op(0, 0) == -110
        self.session(0)
        assert self.close() == -22
        assert self.op(0) == 0
        self.session(1)
        assert self.close() == 0
        self.session(0)

        for first, extra in ((0, 0), (0, 1), (1, 0), (1, 1)):
            self.start(dt)
            assert self.op(first) == self.op(extra) == 0
            assert self.resets == [0xf73f3f7, 1, MASTER_RESET[extra]]
            self.session(2)
            assert self.close() == 0
            self.session(1)
            assert self.close() == 0
            self.session(0)
            assert self.close() == -22
            self.session(0)

            self.start(dt)
            assert self.op(first) == 0
            rc = self.op(extra, 0)
            if baseline:
                assert rc == 0
                self.session(2)
                self.irq(RESET_ACK)
                # No response to this new reset. The previous ACK suffices.
                assert self.op(extra, 0) == 0
                self.session(3)
                assert len(self.signals) == 2
                continue
            assert rc == -110
            self.session(1)
            assert self.u.mem_read(CTRL+753+extra, 1)[0] == int(first == extra)
            # Retry on either master while the old ACK is still outstanding.
            n = len(self.resets)
            for bus in (0, 1):
                assert self.op(bus) == -11 and not self.waited
                self.session(1)
            assert len(self.resets) == n
            self.irq(RESET_ACK)
            # A late IRQ and a duplicate before the retry cannot satisfy it.
            self.irq(RESET_ACK)
            assert len(self.signals) == 2
            assert self.op(extra, 0) == -110
            self.session(1)
            self.irq(RESET_ACK)
            assert self.op(extra) == 0
            assert len(self.signals) == 4 and len(self.resets) == n+2
            self.session(2)
            assert self.close() == self.close() == 0
            self.session(0)

        if not baseline:
            self.interleaved_close(dt, RESET_ACK)
            self.interleaved_close(dt, 0)
            self.start(dt)
            assert self.op(0) == 0
            self.boundary = True
            assert self.op(1) == -110
            self.session(1)
            self.boundary = False
            assert self.op(1, 0) == -110
            self.session(1)
            self.irq(RESET_ACK)
            assert self.op(0) == 0
            self.session(2)
            assert self.close() == self.close() == 0
            self.session(0)

        # A transfer report is not a reset acknowledgment.
        self.start(dt)
        assert self.op(0) == 0
        assert self.op(1, READ_ACK) == (0 if baseline else -110)
        self.session(2 if baseline else 1)
        if not baseline:
            # A last close is allowed even if the ACK never comes.
            assert self.close() == 0
            self.session(0)
            assert self.op(1, 0) == -110
            self.session(0)
            assert self.op(1) == self.close() == 0
            self.session(0)

    def client(self, dt, spec, baseline, bus):
        # ARM32 msm_cam_sensor.h ioctl numbers and object layout from the
        # linked actuator and OIS subdevices. Exercise the kernel entry points.
        state, mutex, ioctl, init, kind = spec
        obj, sd, funcs, arg = [BASE+i*4096 for i in range(73, 77)]
        self.start(dt)
        assert self.op(0) == 0
        self.u.mem_write(obj, bytes(2048))
        self.put(obj+12, funcs, 0, INFO+256)
        self.put(funcs+28, self.sym['msm_sensor_cci_i2c_util'])
        self.put(obj+32, 1)  # MSM_CAMERA_PLATFORM_DEVICE
        self.put(obj+state, 3)  # DISABLE_STATE
        self.put(obj+mutex, obj+1024)
        self.put(sd+148, obj)
        self.put(arg, init)
        self.put(INFO+256, self.sd, 0, 0, bus)

        def setup(ack):
            self.cause = ack
            self.waited = []
            return self.call('msm_'+kind+'_subdev_ioctl', sd, ioctl, arg)

        def close():
            return self.call('msm_'+kind+'_close', sd, 0)

        self.calls = []
        # FIX24 masked the timeout in CCI. For its caller-only replay inject
        # the missing errno. FIX25 runs end to end with just the IRQ withheld.
        self.inject = baseline
        assert setup(0) == -110
        self.inject = False
        self.session(1)
        assert self.word(obj+state) == (1 if baseline else 3)
        assert close() == 0
        if baseline:
            assert self.calls == [0, 1]
            self.session(0)
            # Repeating a successful client INIT used to leak one reference.
            self.cause = RESET_ACK
            assert setup(RESET_ACK) == setup(RESET_ACK) == 0
            self.session(2)
            assert close() == 0
            self.session(1)
            assert self.close() == 0
            self.session(0)
            return
        assert self.calls == [0]
        self.session(1)
        assert setup(RESET_ACK) == -11
        self.session(1)
        self.irq(RESET_ACK)
        assert setup(RESET_ACK) == 0
        assert self.word(obj+state) == 1
        self.session(2)
        n = len(self.resets)
        assert setup(0) == 0 and len(self.resets) == n
        self.session(2)
        # Dispatch real power-down (empty resource table) and shutdown.
        self.put(arg, 5 if kind == 'actuator' else 1)
        assert self.call('msm_'+kind+'_subdev_ioctl', sd, ioctl, arg) == 0
        assert self.word(obj+state) == 2
        self.session(2)
        self.put(arg, init)
        assert self.call('msm_'+kind+'_subdev_ioctl', sd, 0xc00856dd, 0) == 0
        assert close() == 0
        assert self.calls == [0, 0, 0, 1]
        self.session(1)
        assert self.close() == 0
        self.session(0)
        # Direct close of a live client, without power-down.
        assert setup(RESET_ACK) == 0
        self.session(1)
        assert close() == 0
        self.session(0)
        assert self.calls == [0, 0, 0, 1, 0, 1]
        self.calls = []
        # The non-platform client must not acquire or release CCI.
        self.put(obj+32, 0)
        assert setup(0) == close() == 0
        assert self.calls == []
        self.session(0)

    def trace_util(self, client, cmd, *_):
        if client != CLIENT:
            self.calls.append(cmd)
            if self.inject and cmd == 0:
                return -110
        return None


def main():
    if not __debug__:
        raise RuntimeError('assertions required')
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('build', type=Path)
    parser.add_argument('rollback', type=Path)
    parser.add_argument('--baseline', action='store_true', help='require FIX24 signatures')
    args = parser.parse_args()
    raw = args.rollback.read_bytes()
    assert sha256(raw).hexdigest() == ROLLBACK
    old = release_dtbs(raw)
    m = Users(args.build)
    m.hook('msm_sensor_cci_i2c_util', m.trace_util)
    for rev in (0, 3):
        rel = 'arch/arm/boot/dts/qcom/msm8974-sec-jactive-r%02d.dtb' % rev
        dt = Tree((args.build/rel).read_bytes())
        ids = cells(dt.nodes['/']['qcom,msm-id'])
        assert set(zip(*[iter(ids)]*3)) == {(c, rev, 0) for c in (0x7e015201, 0xb8015201)}
        for chip in (0x7e015201, 0xb8015201):
            sam = Tree(old[chip, rev])
            for slot in ('0', '34'):
                desc = sam.nodes[CCI+'/qcom,camera@'+slot]
                lens = sam.handles[desc['qcom,actuator-src']]
                assert lens == '/soc/i2c@f9967000/qcom,actuator@36'
            dt.active('/soc/qcom,ois@48')
            assert cells(dt.nodes['/soc/qcom,ois@48']['qcom,cci-master']) == (0,)
            assert all('qcom,ois-src' not in n and 'qcom,actuator-src' not in n
                       for n in dt.nodes.values())
            m.core(dt, args.baseline)
            for spec in ((684, 212, 0xc0c856c6, 7, 'actuator'),
                         (396, 208, 0xc01856cb, 0, 'ois')):
                for bus in (0, 1):
                    m.client(dt, spec, args.baseline, bus)
            result = 'FIX24 reproduced' if args.baseline else 'FIX25 interleaved close passed'
            print(f'{chip:#x} r{rev:02d} {result} | both masters, reset/late IRQ, refs, actuator/OIS')


if __name__ == '__main__':
    main()
