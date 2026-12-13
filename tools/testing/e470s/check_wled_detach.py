#!/usr/bin/env python3
"""Trace ARM WLED remove through real LED core unregister and LED_OFF.

Class registration and device model, locks, scheduling and SPMI are mocked.
Flush dispatches a pending driver job to the linked ARM work function.
"""
from unicorn.arm_const import UC_ARM_REG_PC
from check_jactive_leds import DEVICE, WLED
from check_qpnp_io import targets, trees
from check_wled_off import Brightness


class Removal(Brightness):
    def hook(self, name, fn):
        if name == 'led_classdev_unregister':
            return
        overrides = {'queue_work_on': self.queue, 'mutex_destroy': self.destroy}
        super().hook(name, overrides.get(name, fn))

    def stubs(self):
        super().stubs()
        for name in ('down_write', 'up_write', 'led_stop_software_blink', 'list_del'):
            self.hook(name, lambda *_: 0)
        self.hook('device_unregister', self.unreg)
        self.hook('flush_work', self.flush)

    def destroy(self, *_):
        self.events.append('destroy')
        return 0

    def unreg(self, *_):
        self.events.append('unregister')
        del self.leds[self.drvdata[DEVICE]]
        return 0

    def queue(self, cpu, wq, job, *_):
        self.events.append('queue')
        pending = job in self.jobs
        self.jobs.add(job)
        return int(not pending)

    def cancel(self, job, *_):
        self.events.append('cancel')
        pending = job in self.jobs
        self.jobs.discard(job)
        return int(pending)

    def flush(self, job, *_):
        assert self.jobs == {job} and 'destroy' not in self.events
        self.events.append('flush')
        self.jobs.remove(job)
        # r0 already contains the work pointer. Preserve LR.
        self.u.reg_write(UC_ARM_REG_PC, self.sym['qpnp_led_work'])
        return None

    def cycle(self, dt, mode, fixed):
        self.events = []
        assert self.run(dt, WLED) == 0
        if mode != 'idle':
            self.call('qpnp_led_set', self.drvdata[DEVICE], 80)
            assert len(self.jobs) == 1
            if mode == 'lit':
                self.call('qpnp_led_work', self.jobs.pop())
                assert self.registers[0xd846]
        self.trace = []
        self.events = []
        assert self.call('qpnp_leds_remove', DEVICE) == 0
        assert not self.leds
        if not fixed:
            assert self.events == ['cancel', 'destroy', 'cancel', 'queue', 'unregister']
            assert len(self.jobs) == 1
        else:
            assert self.events == ['cancel', 'queue', 'unregister', 'flush', 'destroy']
            assert not self.jobs and ('W', 0xd846, 0) in self.trace
            assert self.run(dt, WLED, retry=True) == 0


def main():
    args = targets()
    before, after = Removal(args.before), Removal(args.build)
    for key, dt in trees(args):
        for mode in ('idle', 'pending', 'lit'):
            before.cycle(dt, mode, False)
            after.cycle(dt, mode, True)
        for err in ({2: -5}, {27: -110}):
            after.events = []
            assert after.run(dt, WLED, err) == next(iter(err.values()))
            assert after.events == ['destroy'] and not after.jobs
        print('PASS', key, 'idle, pending, lit, detach/reprobe and two partial init failures')


if __name__ == '__main__':
    main()
