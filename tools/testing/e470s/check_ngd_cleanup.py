#!/usr/bin/env python3
"""Check SPS command queue teardown after a setup failure on E470S ARM.

Run linked NGD and SLIMbus code. Follow the failed pipe through the
SPS disconnect state machine, including client release and retry.
Model DMA, event results, BAM and unrelated queues. This does not model
IRQ timing or establish whether either error occurred on the phone.
"""
import argparse
from pathlib import Path

from check_ngd_sps import (BAM, BASE, BOOT10, CTRL, DISABLED, ENABLED, IO, NOTICE,
                           NPORT, RESET, RX, TX, Paths, Tree, sha256, trees)
from check_ngd_watch import WR


PENDING, SENT, RM = 4, BASE+0xc1000, BASE+0xc2000
PROVIDER, SLOTS = BASE+0xc0000, BASE+0xd0000
CONNECTED, ACTIVE = 0x02535053, 0x03535053  # sps_core.h


class Cleanup(Paths):
    def stubs(self):
        super().stubs()
        self.hook('___ratelimit', lambda *_: 0)
        self.hook('sps_debugfs_record', lambda *_: 0)
        self.hook('sps_bam_pipe_disable', self.disable)
        self.hook('sps_bam_pipe_disconnect', self.bam_disconnect)

    def begin(self, props, dt):
        super().begin(props, dt)
        self.target = self.stage = self.retained = None
        self.attempts = self.block = self.guards = self.successes = 0
        self.early = []
        self.rejects = self.sent = 0
        self.u.mem_write(PROVIDER, bytes(1024))
        assert self.call('sps_rm_init', RM) == 0

    def empty_event(self, props, dt):
        self.begin(props, dt)
        h, reg = SLOTS, PROVIDER+512
        self.u.mem_write(h, bytes(368))
        self.put(PROVIDER+212, h)  # sps_bam.pipes[0]
        self.put(reg, 32, 0, NOTICE, 0, CTRL)  # EOT completion
        assert self.call('sps_bam_pipe_reg_event', PROVIDER, 0, reg) == 0
        armed = bytes(self.u.mem_read(h, 368))
        assert NOTICE.to_bytes(4, 'little') in armed
        self.put(reg, 0, 0, 0, 0, 0)
        assert self.call('sps_bam_pipe_reg_event', PROVIDER, 0, reg) == 0
        assert self.u.mem_read(h, 368) == armed

    def new_ep(self, *_):
        self.allocated += 1
        h = SLOTS+self.allocated*1024
        assert self.allocated < 32
        self.u.mem_write(h, bytes(1024))
        self.live[h] = None
        return h

    def disable(self, bam, index, *_):
        assert bam == PROVIDER and index == int(self.target == TX)
        return 0

    def bam_disconnect(self, bam, index, *_):
        assert bam == PROVIDER and index == int(self.target == TX)
        assert PROVIDER+120 in self.mutexes and not self.spins
        assert self.word(self.retained+8) == CONNECTED
        if self.block:
            self.block -= 1
            self.rejects += 1
            return -1  # SPS_ERROR at the hardware boundary
        return 0

    def free(self, ptr, *_):
        h = self.retained
        if h and ptr == h+512:
            # The linked resource manager removed the final map reference.
            assert RM+8 in self.mutexes and PROVIDER+120 in self.mutexes
            assert not self.word(h+8) and not self.word(h+96)
            assert not self.word(ptr+100) and self.word(RM) == RM
            assert not self.word(ptr+92) and not self.word(ptr+96)
            self.successes += 1
            self.retained = None
            del self.bound_events[h]
            del self.posts[h]
            return 0
        return super().free(ptr)

    def connect_ep(self, handle, config, *_):
        rc = super().connect_ep(handle, config)
        if not rc:
            # ARM32 sps_pipe followed by its sps_connection in the slot.
            direction = int(self.live[handle] == TX)
            mapping = handle+512
            self.put(handle+8, ACTIVE, PROVIDER)
            self.put(handle+32, direction)
            self.put(handle+96, mapping)
            self.put(handle+104, direction)
            self.put(mapping+(40 if direction else 16), direction)
            self.put(mapping+92+4*direction, handle)
        return rc

    def free_ep(self, handle, *_):
        if handle in self.bound_events:
            self.guards += 1
            # Let the linked sps_free_endpoint -> sps_client_de_init reject it.
            assert self.word(handle+8) == CONNECTED
            return None
        return super().free_ep(handle)

    def free_dma(self, ctrl, addr, *_):
        if (self.retained in self.bound_events and
                addr in (self.target+32, self.target+104)):
            self.early.append(addr-self.target)
        return super().free_dma(ctrl, addr)

    def disconnect_ep(self, handle, *_):
        if handle == self.retained:
            self.attempts += 1
            if self.attempts == 1:
                # One client with externally supplied FIFO memory.
                mapping = handle+512
                self.put(RM, mapping, mapping)
                self.put(mapping, RM, RM)
                self.put(mapping+100, 1, 0xffffffff, 0xffffffff, 0, 0)
            # Execute linked sps_disconnect and sps_rm_state_change.
            return None
        self.put(handle+8, 0)
        return super().disconnect_ep(handle)

    def event(self, handle, event, *_):
        kind = self.word(event)
        if self.target == self.live[handle] and self.stage == kind:
            self.retained, self.stage = handle, None
            return -11
        return super().event(handle, event)

    def post(self, handle, phys, length, base):
        if self.stage == 'post' and self.posts[handle] == 15:
            self.retained, self.stage = handle, None
            return -5
        return super().post(handle, phys, length, base)

    def complete(self, addr, *_):
        if addr == SENT:
            self.sent += 1
            return 0
        return super().complete(addr)

    def direct_tx(self):
        assert not self.word(IO+0x800) & 4
        before = self.sent
        msg = self.call('msm_get_msg_buf', CTRL, 4, SENT) & 0xffffffff
        assert msg == CTRL+1856 and self.word(WR) == SENT
        self.put(msg, 0x123404)
        self.put(IO+0x830, 0)
        assert self.call('msm_send_msg_buf', CTRL, msg, 4, 0x830) == 0
        assert self.word(IO+0x830) == 0x123404
        self.put(IO+0x814, 1 << 31, 0)
        assert self.call('ngd_slim_interrupt', 1, CTRL) == 1
        assert self.word(IO+0x818) == 1 << 31
        assert self.sent == before+1 and not self.word(WR)

    def setup_failure(self, props, dt, endpoint, stage, sleep, failures):
        self.begin(props, dt)
        if sleep:
            self.resume_path()
            self.online()
            self.sleep_path()
        self.target, self.stage, self.block = endpoint, stage, failures
        self.resume_path()
        assert self.stage is None and self.attempts == 1
        assert self.bam and self.word(BAM) == 0x7654 and self.word(NPORT) == 2
        if endpoint == RX:
            self.direct_rx()
        else:
            self.direct_tx()
        assert self.modes()[int(endpoint == RX)] == ENABLED

    def control(self, props, dt, ep, stage, sleep):
        self.setup_failure(props, dt, ep, stage, sleep, 0)
        assert self.modes()[int(ep == TX)] == (RESET if sleep else DISABLED)
        assert self.successes == 1 and not self.rejects
        assert not self.guards and not self.early and not self.faults
        if sleep:
            self.sleep_path()
            self.resume_path()
            self.online()
        else:
            assert not self.word(ep) and len(self.live) == 1
            assert {ep+32, ep+104}.isdisjoint(self.dma)

    def retained_queue(self, h, count, stage):
        assert self.retained == self.word(self.target) == h
        assert self.attempts == self.rejects == count
        assert not self.guards and not self.early and not self.faults
        assert not self.successes and len(self.live) == 2
        assert self.word(h+8) == CONNECTED
        assert self.modes()[int(self.target == TX)] == PENDING
        assert self.modes()[int(self.target == RX)] == ENABLED
        assert set(self.dma) == {RX+32, RX+104, TX+32, TX+104}
        assert self.posts[h] == (15 if stage == 'post' else 0)
        expected = {16, 32} if stage == 'post' else (
            {32} if self.target == RX and stage == 16 else set())
        assert set(self.bound_events[h]) == expected
        assert self.word(IO+0x800) == (5 if self.target == RX else 3)
        if self.target == RX:
            self.direct_rx()
        else:
            self.direct_tx()
        self.balanced()

    def compound(self, props, dt, ep, stage, sleep, old, restart):
        self.setup_failure(props, dt, ep, stage, sleep, 2)
        h = self.retained
        assert self.rejects == 1 and self.word(h+8) == CONNECTED
        if old:
            if sleep:
                assert self.modes()[int(ep == TX)] == RESET
                self.sleep_path()
                self.resume_path()
                assert self.attempts == 1 and not self.early
                assert self.faults == ['reconnect before disconnect']
            else:
                assert self.modes()[int(ep == TX)] == DISABLED
                assert self.early == [104, 32] and self.guards == 1
                assert not self.word(ep) and self.live[h] == ep
            return
        self.retained_queue(h, 1, stage)
        if restart:
            # A repeated shutdown must not retire the pending pipe.
            for _ in range(2):
                assert self.shutdown() == 0
                self.run_jobs()
                assert self.word(ep) == h and not self.early
                assert {ep+32, ep+104}.issubset(self.dma)
            self.powerup()
        else:
            self.sleep_path()
        self.resume_path()
        self.retained_queue(h, 2, stage)
        if restart:
            self.restart_path()
            assert h not in self.live and self.word(ep) != h
        else:
            self.sleep_path()
            self.resume_path()
            assert self.word(ep) == h and self.allocated == 2
        assert self.attempts == 3 and self.successes == 1
        assert not self.early and not self.guards
        self.online()
        self.restart_path()
        self.online()

    def check_cleanup(self, props, dt, old):
        self.empty_event(props, dt)
        for ep, stage in ((RX, 32), (RX, 16), (RX, 'post'), (TX, 16)):
            for sleep in (False, True):
                self.control(props, dt, ep, stage, sleep)
                self.compound(props, dt, ep, stage, sleep, old, False)
                if not old:
                    self.compound(props, dt, ep, stage, sleep, False, True)


def main():
    if not __debug__:
        raise RuntimeError('assertions required')
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('build', type=Path)
    parser.add_argument('boot10', type=Path)
    parser.add_argument('--before', type=Path, help='INT19 build for comparison')
    args = parser.parse_args()
    base = args.boot10.read_bytes()
    assert sha256(base).hexdigest() == BOOT10
    for old, out in ((True, args.before), (False, args.build)):
        if not out:
            continue
        cfg = (out/'.config').read_text().splitlines()
        assert all('CONFIG_'+key+'=y' in cfg for key in
                   ('SPS', 'SLIMBUS_MSM_NGD', 'SMP', 'PM_RUNTIME'))
        m = Cleanup(out)
        for chip, rev, devices in trees(out, base):
            board = f'msm8974-sec-jactive-r{rev:02d}.dtb'
            tree = Tree((out/'arch/arm/boot/dts/qcom'/board).read_bytes())
            node = '/soc/slim@fe12f000'
            tree.active(node)
            dt = tree.nodes[node]
            assert dt['compatible'] == b'qcom,slim-ngd\0'
            assert 'qcom,rxreg-access' not in dt
            m.check_cleanup(devices['adsp'], dt, old)
            print('BASELINE' if old else 'PASS', hex(chip), f'r{rev:02d}',
                  '8 controls, 4 early releases and 4 premature reconnects' if old
                  else '8 controls, 8 sleep and 8 ADSP restart recovery cases')


if __name__ == '__main__':
    main()
