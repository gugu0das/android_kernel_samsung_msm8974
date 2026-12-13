#!/usr/bin/env python3
"""Replay E470S NGD capability, sleep, and ADSP restart on linked ARM code.

Probe, runtime resume, before-shutdown, setup, register interrupts and
queue management execute in vmlinux. Model the remote replies, hardware
events, physical allocations and scheduler in isolated memory.
"""
import argparse
from pathlib import Path

from check_ngd_watch import (BASE, BOOT10, CTRL, PACKET, PM, RECONF, STATE, Startup,
                             Tree, sha256, trees)

BAM, PIPES, NPORT = CTRL+2276, CTRL+2272, CTRL+2676
TX, RX, NOTICE, RXMODE, TXMODE = (CTRL+i for i in (2288, 2416, 2544, 2668, 2672))
IO, PORTS, POOL, HANDLES = (BASE+i for i in (0x80000, 0x90000, 0xa0000, 0xb0000))
DISABLED, RESET, ENABLED, DOWN = range(4)
ASLEEP = 2


class Paths(Startup):
    def hook(self, name, fn):
        if name in ('msm_slim_sps_init', 'msm_slim_connect_endp', 'msm_slim_sps_exit'):
            return
        if name == '__arm_ioremap':
            fn = lambda *_: IO
        super().hook(name, fn)

    def stubs(self):
        super().stubs()
        for name, handler in {
            'sps_register_bam_device': self.register_bam,
            'sps_deregister_bam_device': self.deregister_bam,
            'sps_alloc_endpoint': self.new_ep,
            'sps_free_endpoint': self.free_ep,
            'sps_get_config': self.config_ep,
            'sps_connect': self.connect_ep,
            'sps_disconnect': self.disconnect_ep,
            'sps_register_event': self.event,
            'sps_transfer_one': self.post,
            'msm_slim_sps_mem_alloc': self.alloc_dma,
            'msm_slim_sps_mem_free': self.free_dma,
            'msm_slim_qmi_power_request': lambda *_: 0,
            'complete_all': lambda *_: 0,
            '_raw_spin_lock': self.spin,
            '_raw_spin_unlock': lambda p, *_: self.unspin(p, 0x80)
        }.items():
            self.hook(name, handler)

    def begin(self, props, dt):
        self.probe(props, dt)
        assert self.word(CTRL+2968) == 0x60000000
        assert self.word(CTRL+1836) == IO and self.word(STATE) == 3
        assert self.modes() == (RESET, RESET)
        self.u.mem_write(IO, bytes(0x7000))
        self.u.mem_write(PORTS, bytes(256))
        self.bam = self.pause_resume = False
        self.error = None
        self.live, self.dma, self.bound_events, self.posts = {}, {}, {}, {}
        self.allocated = self.freed_ep = self.hits = 0
        self.faults = []
        self.irqs = 0

    def modes(self):
        return self.word(RXMODE), self.word(TXMODE)

    def fail_at(self, name):
        if self.error == name:
            self.hits += 1
            return True
        return False

    def array(self, size, *_):
        assert size == 256 and self.bam
        return 0 if self.fail_at('ports') else PORTS

    def register_bam(self, props, handle, *_):
        assert not self.bam
        self.put(handle, 0x7654)
        self.bam = True
        return 0

    def deregister_bam(self, handle, *_):
        assert self.bam and handle == 0x7654
        self.bam = False
        return 0

    def new_ep(self, *_):
        self.allocated += 1
        p = HANDLES+self.allocated*128
        self.live[p] = None
        return p

    def config_ep(self, handle, config, *_):
        ep = config-4
        assert ep in (RX, TX) and self.live[handle] is None
        self.live[handle] = ep
        self.u.mem_write(config, bytes(80))
        return 0

    def free_ep(self, handle, *_):
        assert handle not in self.bound_events
        assert self.live.pop(handle) in (RX, TX)
        self.freed_ep += 1
        return 0

    def alloc_dma(self, ctrl, addr, length, *_):
        assert ctrl == CTRL
        ep = RX if addr >= RX else TX
        assert addr-ep in (32, 104)
        if addr in self.dma:
            self.faults.append('replaced buffer')
        if ep == RX and self.fail_at('desc' if addr == RX+32 else 'buf'):
            return -12
        base = POOL+(addr-TX)*64
        self.put(addr, base, base+0x10000, length, 0)
        self.dma[addr] = length
        return 0

    def free_dma(self, ctrl, addr, *_):
        assert ctrl == CTRL
        if addr not in self.dma:
            self.faults.append('repeated free')
            return 0
        assert self.word(addr+8) == self.dma.pop(addr)
        self.put(addr, 0, 0, 0, 0)
        return 0

    def connect_ep(self, handle, config, *_):
        ep = self.live[handle]
        assert config == ep+4
        if handle in self.bound_events:
            self.faults.append('reconnect before disconnect')
            return -16
        assert ep+32 in self.dma and ep+104 in self.dma
        if ep == RX and self.fail_at('connect'):
            return -5
        self.bound_events[handle] = {}
        self.posts[handle] = 0
        return 0

    def disconnect_ep(self, handle, *_):
        assert self.live[handle] in (RX, TX)
        if self.live[handle] == RX and self.fail_at('disconnect'):
            return -5
        del self.bound_events[handle]
        del self.posts[handle]
        return 0

    def event(self, handle, event, *_):
        kind = self.word(event)
        if not kind:
            # sps_bam_pipe_reg_event updates only selected options.
            return 0
        assert kind in (16, 32) and self.word(event+16) == CTRL
        if self.live[handle] == RX and self.fail_at('error' if kind == 16 else 'eot'):
            return -5
        assert kind not in self.bound_events[handle]
        token = self.word(event+(8 if kind == 32 else 12))
        assert token == (NOTICE if kind == 32 else self.sym['msm_slim_rx_msgq_cb'])
        self.bound_events[handle][kind] = token
        return 0

    def post(self, handle, phys, length, base):
        assert self.live[handle] == RX and length == 4
        count = self.posts[handle]
        assert base == self.word(RX+104)+4*count and phys == base+0x10000
        if self.fail_at('post'+str(count)):
            return -5
        self.posts[handle] += 1
        return 0

    def complete(self, addr, *_):
        if addr == NOTICE:
            self.irqs += 1
            return 0
        return super().complete(addr)

    def direct_rx(self):
        assert self.word(RXMODE) != ENABLED
        assert not self.word(IO+0x800) & 2
        before = self.irqs
        self.put(IO+0x814, 1 << 30, 0)
        self.put(IO+0x870, 0x123404)
        assert self.call('ngd_slim_interrupt', 1, CTRL) == 1
        assert self.irqs == before+1 and self.word(IO+0x818) == 1 << 30
        assert self.call('msm_slim_rx_dequeue', CTRL, PACKET) == 0
        assert self.word(PACKET) == 0x123404
        assert self.call('msm_slim_rx_dequeue', CTRL, PACKET) == -61

    def wait(self, addr, *_):
        if addr == CTRL+2864:
            return 1  # QMI setup complete
        assert addr == RECONF
        if not self.pause_resume:
            self.pause_resume = True
            return self.stop('capability')
        self.pause_resume = False
        return 1

    def resume_path(self, error=None):
        state = self.word(STATE)
        assert state in (ASLEEP, 3)
        self.error = error
        assert self.step('resume', 'ngd_slim_runtime_resume', PM) == 'capability'
        self.packet(state)
        assert self.step('resume') == 0
        assert self.word(STATE) == 0
        self.error = None
        self.balanced()

    def sleep_path(self):
        assert self.step('sleep', 'ngd_slim_runtime_suspend', PM) == 0
        assert self.word(STATE) == ASLEEP

    def restart_path(self):
        assert self.shutdown() == 0
        self.run_jobs()
        assert self.word(STATE) == 3
        self.powerup()
        self.resume_path()

    def online(self):
        assert self.modes() == (ENABLED, ENABLED) and self.bam
        assert self.word(BAM) == 0x7654 and self.word(PIPES) == PORTS
        assert self.word(NPORT) == 2 and self.word(IO+0x800) == 7
        assert not self.faults, self.faults
        rx, tx = self.word(RX), self.word(TX)
        assert self.live == {rx: RX, tx: TX}
        assert self.allocated-self.freed_ep == 2
        assert self.posts == {rx: 31, tx: 0}
        assert set(self.bound_events[rx]) == {16, 32}
        assert self.bound_events[rx][32] == NOTICE
        assert set(self.bound_events[tx]) == {16}
        assert set(self.dma) == {RX+32, RX+104, TX+32, TX+104}
        self.balanced()

    def restart(self, props, dt, old, failed):
        self.begin(props, dt)
        self.resume_path()
        self.online()
        if failed:
            self.sleep_path()
            self.resume_path('connect')
            assert self.modes() == (RESET, ENABLED) and self.hits == 1
            self.direct_rx()
        self.restart_path()
        if old:
            assert len(self.live) == 4 and not self.freed_ep
            assert self.faults == ['replaced buffer']*(2 if failed else 0)
            return
        self.online()
        for _ in range(2):
            self.restart_path()
            self.online()

    def duplicate(self, props, dt, old, shutdown):
        self.begin(props, dt)
        self.packet(3)
        self.online()
        if shutdown:
            for _ in range(2):
                assert self.shutdown() == 0
                self.run_jobs()
            if old:
                assert self.faults == ['repeated free']*4
                return
            assert not self.dma and not self.faults
            self.powerup()
            self.resume_path()
        else:
            self.packet(3)
            if old:
                assert len(self.live) == 4 and self.faults == ['replaced buffer']*4
                return
            assert self.allocated == 2
        self.online()

    def disconnect_error(self, props, dt, old, shutdown):
        self.begin(props, dt)
        self.resume_path()
        if shutdown:
            assert self.shutdown() == 0
            self.run_jobs()
            self.powerup()
        else:
            self.sleep_path()
        self.resume_path('disconnect')
        assert self.hits == 1
        if old:
            if shutdown:
                assert len(self.live) == 4 and len(self.bound_events) == 3
            else:
                assert self.faults == ['reconnect before disconnect']
            return
        assert self.modes() == (DOWN, ENABLED)
        assert len(self.live) == 2 and not self.faults
        self.direct_rx()
        if shutdown:
            self.restart_path()
        else:
            self.sleep_path()
            self.resume_path()
        self.online()

    def ports_failure(self, props, dt, old):
        self.begin(props, dt)
        self.error = 'ports'
        # Inspect the return value hidden by the capability handler.
        rc = self.call('msm_slim_sps_init', CTRL, self.word(CTRL+1844), 0x804, 1)
        assert self.hits == 1 and not self.bam and not self.word(PIPES)
        if old:
            assert rc == 0 and self.word(BAM) == 0x7654 and self.word(NPORT) == 2
            return
        assert rc == -12 and not self.word(BAM) and not self.word(NPORT)
        self.resume_path('ports')
        self.direct_rx()
        self.sleep_path()
        self.resume_path()
        assert not self.live and not self.bam
        self.direct_rx()
        self.restart_path()
        self.online()

    def reconnect(self, props, dt, error):
        self.begin(props, dt)
        self.resume_path()
        self.online()
        rx = self.word(RX)
        self.sleep_path()
        self.resume_path(error)
        assert self.hits == 1 and self.modes() == (RESET, ENABLED)
        assert self.bam and rx not in self.bound_events
        assert len(self.live) == 2 and len(self.dma) == 4
        self.direct_rx()
        self.sleep_path()
        self.resume_path()
        self.online()
        assert self.word(RX) == rx and self.allocated == 2

    def fallback(self, props, dt, error):
        self.begin(props, dt)
        self.resume_path(error)
        assert self.modes() == (DISABLED, ENABLED) and self.hits == 1
        assert self.bam and self.word(NPORT) == 2 and self.word(BAM) == 0x7654
        assert set(self.dma) == {TX+32, TX+104}
        assert not self.word(RX) and len(self.live) == len(self.bound_events) == 1
        self.direct_rx()
        self.sleep_path()
        self.resume_path()
        assert self.modes() == (DISABLED, ENABLED) and not self.faults
        self.direct_rx()

    def check(self, props, dt, old):
        for flag in (False, True):
            self.restart(props, dt, old, flag)
            self.duplicate(props, dt, old, flag)
            self.disconnect_error(props, dt, old, flag)
        self.ports_failure(props, dt, old)
        for fault in ('connect', 'eot', 'error', 'post0', 'post15', 'post30'):
            self.reconnect(props, dt, fault)
            self.fallback(props, dt, fault)
        for fault in ('desc', 'buf'):
            self.fallback(props, dt, fault)

def main():
    if not __debug__:
        raise RuntimeError('Run with assertions enabled')
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('build', type=Path)
    p.add_argument('boot10', type=Path)
    p.add_argument('--before', type=Path, help='check 18 ARM build')
    args = p.parse_args()
    boot = args.boot10.read_bytes()
    assert sha256(boot).hexdigest() == BOOT10
    for old, build in ((True, args.before), (False, args.build)):
        if not build:
            continue
        config = (build/'.config').read_text().splitlines()
        assert all('CONFIG_'+item+'=y' in config for item in
                   ('SPS', 'SLIMBUS_MSM_NGD', 'PM_RUNTIME', 'SMP'))
        m = Paths(build)
        for chip, rev, devices in trees(build, boot):
            dt = build/f'arch/arm/boot/dts/qcom/msm8974-sec-jactive-r{rev:02d}.dtb'
            tree = Tree(dt.read_bytes())
            node = '/soc/slim@fe12f000'
            tree.active(node)
            assert tree.nodes[node]['compatible'] == b'qcom,slim-ngd\0'
            assert 'qcom,rxreg-access' not in tree.nodes[node]
            m.check(devices['adsp'], tree.nodes[node], old)
            print('BASELINE' if old else 'PASS', hex(chip), f'r{rev:02d}',
                  '21 cases, stale ownership reproduced' if old else
                  '21 cases, balanced restart, single RX and register fallback')


if __name__ == '__main__':
    main()
