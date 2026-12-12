#!/usr/bin/env python3
"""Replay the ARM vmlinux UART probe with the packed board binding and stub suppliers."""
import argparse
from pathlib import Path
import os
import shlex
import struct
import subprocess
import tempfile

from unicorn import Uc, UC_ARCH_ARM, UC_HOOK_CODE, UC_MODE_ARM
from unicorn.arm_const import (UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_SP,
                               UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3)
from check_driver_image import Tree, cells

FIELDS = [('platform_device','id'), ('platform_device','dev.of_node'),
          ('uart_driver','dev_name'), ('uart_port','line'), ('sps_connect','src_pipe_index'),
          ('sps_connect','dest_pipe_index'), ('sps_bam_props','phys_addr'),
          ('sps_bam_props','virt_size'), ('sps_bam_props','irq'), ('uart_port','state'),
          ('uart_state','port.tty'), ('uart_state','xmit.buf'), ('uart_port','ops'),
          ('uart_ops','startup'), ('uart_ops','shutdown'), ('uart_ops','release_port'),
          ('of_phandle_args','args'), ('clk','dbg_name')]
REGS = (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3)
RETURN = 0x110000
UART = '/soc/uart@f995e000'


def layout(build):
    # Compile offsetof values with the driver's exact ABI and final .config.
    command = (build/'drivers/tty/serial/.msm_serial_hs.o.cmd').read_text().splitlines()[0]
    args = shlex.split(command.split(' := ', 1)[1])
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        src, obj, raw = (base/name for name in ('offset.c','offset.o','offset.bin'))
        src.write_text('#include <linux/platform_device.h>\n#include <linux/serial_core.h>\n'
                       '#include <linux/msm-sps.h>\n#include <linux/clkdev.h>\n'
                       '#include <linux/clk/msm-clk-provider.h>\n'
                       'const unsigned int fields[] __attribute__((section(".fields"))) = {\n'
                       + ',\n'.join(f'offsetof(struct {t}, {k})' for t,k in FIELDS) + ', sizeof(struct clk_lookup)\n};\n')
        args = [a for a in args if not a.startswith('-Wp,-MD,')]
        args[args.index('-o')+1] = str(obj)
        args[-1] = str(src)
        subprocess.run(args, check=True, cwd=build)
        subprocess.run([os.getenv('CROSS_COMPILE','arm-eabi-')+'objcopy',
                        '-O','binary','--only-section=.fields',obj,raw], check=True)
        names = [k for _, k in FIELDS] + ['clk_lookup_size']
        return dict(zip(names, struct.unpack('<' + 'I'*len(names), raw.read_bytes())))


class Replay:
    def __init__(self, kernel, symbols, offsets, dt):
        self.arm = Uc(UC_ARCH_ARM,UC_MODE_ARM)
        self.arm.mem_map(0xc0000000,0x02000000)
        # ARM ELF32 PT_LOAD segments including initialized kernel data.
        phoff, = struct.unpack_from('<I',kernel,28)
        step, count = struct.unpack_from('<HH',kernel,42)
        for i in range(count):
            typ, off, addr, _, size = struct.unpack_from('<5I',kernel,phoff+i*step)
            if typ==1 and 0xc0000000 <= addr < 0xc2000000 and size:
                self.arm.mem_write(addr,kernel[off:off+size])
        self.arm.mem_map(0x100000,0x700000)
        self.free = 0x200000
        self.symbols, self.off, self.dt = symbols, offsets, dt
        self.pdev = self.alloc(4096)
        self.node = self.alloc(64)
        self.put(self.pdev+offsets['dev.of_node'], self.node)
        self.actions = []
        self.dma = {}
        self.workers = set()
        self.pipes = set()
        self.bam = 0
        self.configs = []
        self.calls = {}
        self.registered = False
        self.irqs = set()
        self.mapped = False
        self.uport = None
        self.fault = None
        self.clocks = {key:self.alloc(16) for key in ('core_clk','iface_clk')}
        self.hooks()

    def alloc(self, count):
        addr = self.free
        self.free += (count+31) & ~31
        assert self.free < 0x700000
        return addr

    def get(self, addr):
        return struct.unpack('<I',self.arm.mem_read(addr,4))[0]

    def put(self, addr, value):
        self.arm.mem_write(addr,struct.pack('<I',value & 0xffffffff))

    def string(self, addr):
        return bytes(self.arm.mem_read(addr,128)).split(b'\0',1)[0].decode()

    def hooks(self):
        noops = '''
        mutex_lock mutex_unlock mutex_destroy __mutex_init __dynamic_dev_dbg dev_err printk
        ipc_log_string uncached_logk __init_waitqueue_head __init_kthread_worker init_timer_key
        destroy_workqueue msm_bus_scale_unregister_client clk_put clk_disable clk_unprepare
        __arm_iounmap sysfs_remove_file debugfs_remove snprintf wake_up_process
        __pm_runtime_set_status pm_runtime_enable pm_runtime_set_autosuspend_delay
        __pm_runtime_use_autosuspend _raw_spin_lock_irqsave _raw_spin_unlock_irqrestore
        flush_workqueue cancel_delayed_work_sync flush_kthread_worker msm_hs_start_rx_locked
        msm_hs_disable_flow_control wakeup_source_prepare wakeup_source_add wakeup_source_remove
        wakeup_source_drop msm_hs_resource_vote msm_hs_resource_unvote sps_tx_disconnect sps_disconnect
        '''
        mocks = '''
        devm_kmalloc of_alias_get_id of_get_named_gpio_flags of_find_property of_property_read_u32_array
        devm_add_action devm_pinctrl_get pinctrl_lookup_state platform_get_resource_byname
        platform_get_irq_byname __arm_ioremap msm_bus_cl_get_pdata msm_bus_scale_register_client
        clk_get of_property_match_string __alloc_workqueue_key clk_set_rate
        msm_bus_scale_client_update_request clk_prepare clk_enable sps_phy2h sps_register_bam_device
        sps_alloc_endpoint sps_get_config arm_dma_alloc arm_dma_free sps_free_endpoint kthread_stop
        kthread_create_on_node sysfs_create_file debugfs_create_file uart_add_one_port
        pinctrl_select_state arm_dma_map_page arm_dma_unmap_page msm_hs_spsconnect_tx
        msm_hs_spsconnect_rx request_threaded_irq free_irq disable_irq irq_set_irq_wake gpio_free
        '''
        for name in (noops+mocks).split():
            if name not in self.symbols:
                continue
            def callback(arm, pc, size, _, name=name):
                regs = [arm.reg_read(r) for r in REGS]
                self.calls[name] = self.calls.get(name,0)+1
                value = self.stub(name,*regs)
                arm.reg_write(REGS[0],value & 0xffffffff)
                arm.reg_write(UC_ARM_REG_PC,arm.reg_read(UC_ARM_REG_LR))
            addr = self.symbols[name]
            self.arm.hook_add(UC_HOOK_CODE,callback,begin=addr,end=addr)

    def stub(self, name, a, b, c, d):
        n = self.calls[name]
        fail = self.fault == (name,n)
        if name == 'devm_kmalloc':
            return self.alloc(b)
        if name == 'of_alias_get_id':
            assert a == self.node and self.string(b)=='uart'
            assert self.dt.nodes['/aliases']['uart0'] == UART.encode()+b'\0'
            return 0
        if name == 'of_get_named_gpio_flags':
            assert self.string(b) not in self.dt.nodes[UART]
            return -2
        if name == 'of_find_property':
            return self.node if self.string(b) in self.dt.nodes[UART] else 0
        if name == 'of_property_read_u32_array':
            value = self.dt.nodes[UART][self.string(b)]
            assert d==1
            self.put(c,cells(value)[0])
        if name == 'devm_add_action':
            if fail:
                return -12
            self.actions.append((b,c))
        if name in ('devm_pinctrl_get','pinctrl_lookup_state'):
            return -517 if fail else self.alloc(16)
        if name == 'platform_get_resource_byname':
            i = self.dt.nodes[UART]['reg-names'].split(b'\0').index(self.string(c).encode())
            start, size = cells(self.dt.nodes[UART]['reg'])[2*i:2*i+2]
            r = self.alloc(128)
            self.put(r,start)
            self.put(r+4,start+size-1)
            return r
        if name == 'platform_get_irq_byname':
            names = self.dt.nodes[UART]['interrupt-names'].split(b'\0')
            key = self.string(b).encode()
            return cells(self.dt.nodes[UART]['interrupts'])[names.index(key)*3+1]+32 if key in names else -6
        if name == '__arm_ioremap':
            assert a == 0xf995e000 and b==4096
            return self.alloc(b)
        if name in ('msm_bus_cl_get_pdata','__alloc_workqueue_key','debugfs_create_file'):
            return self.alloc(64)
        if name == 'msm_bus_scale_register_client':
            return 0 if fail else 1
        if name == 'clk_get':
            return -2 if fail else self.clocks[self.string(b)]
        if name == 'of_property_match_string':
            return self.dt.nodes[UART][self.string(b)].split(b'\0').index(self.string(c).encode())
        if name in ('clk_set_rate','clk_prepare','clk_enable'):
            assert a in self.clocks.values()
            if name=='clk_set_rate':
                assert b == 7372800
            return -5 if fail else 0
        if name == 'sps_phy2h':
            assert a == 0xf9944000
            self.put(b,self.bam)
            return 0
        if name == 'sps_register_bam_device':
            assert self.get(a+self.off['phys_addr']) == 0xf9944000
            assert self.get(a+self.off['virt_size']) == 0x19000
            assert self.get(a+self.off['irq']) == 239+32
            if fail:
                return -11
            self.bam = self.alloc(64)
            self.put(b,self.bam)
        if name == 'sps_alloc_endpoint':
            if fail:
                return 0
            pipe = self.alloc(64)
            self.pipes.add(pipe)
            return pipe
        if name == 'sps_get_config':
            assert a in self.pipes
            self.configs.append(b)
        if name == 'sps_free_endpoint':
            self.pipes.remove(a)
        if name == 'arm_dma_alloc':
            if fail:
                return 0
            base = self.alloc(b)
            self.dma[base] = (b,base+0x40000000)
            self.put(c,self.dma[base][1])
            return base
        if name == 'arm_dma_free':
            assert self.dma.pop(c) == (b,d)
        if name == 'kthread_create_on_node':
            if fail:
                return -12
            task = self.alloc(128)
            self.workers.add(task)
            return task
        if name == 'kthread_stop':
            self.workers.remove(a)
        if name == 'pinctrl_select_state':
            return -5 if fail else 0
        if name in ('msm_hs_spsconnect_tx','msm_hs_spsconnect_rx'):
            return -5 if fail else 0
        if name == 'arm_dma_map_page':
            assert not self.mapped and d == 4096
            self.mapped = not fail
            return -1 if fail else 0x40800000
        if name == 'arm_dma_unmap_page':
            assert self.mapped and b == 0x40800000 and c == 4096
            self.mapped = False
        if name == 'request_threaded_irq':
            assert a == 146 and a not in self.irqs
            if fail:
                return -16
            self.irqs.add(a)
        if name == 'free_irq':
            self.irqs.remove(a)
        if name == 'disable_irq':
            assert a == 146 and a in self.irqs
        if name in ('irq_set_irq_wake','gpio_free'):
            raise AssertionError(f'unowned {name}({a})')
        if name == 'uart_add_one_port':
            self.uport = b
            assert self.get(b+self.off['line']) == 0
            assert self.string(self.get(a+self.off['dev_name'])) == 'ttyHS'
            rx, tx = self.configs[-2:]
            assert (self.get(rx+self.off['src_pipe_index']),self.get(tx+self.off['dest_pipe_index']))==(3,2)
            self.registered = not fail
        if name in ('uart_add_one_port','sysfs_create_file') and fail:
            return -5
        return 0

    def run(self, addr, *args):
        self.arm.reg_write(UC_ARM_REG_SP,0x7fff00)
        self.arm.reg_write(UC_ARM_REG_LR,RETURN)
        for reg, value in zip(REGS, args):
            self.arm.reg_write(reg, value)
        try:
            self.arm.emu_start(addr,RETURN,count=80000)
        except Exception as e:
            raise RuntimeError(f'ARM PC {self.arm.reg_read(UC_ARM_REG_PC):#x}, calls {self.calls}') from e
        assert self.arm.reg_read(UC_ARM_REG_PC)==RETURN, self.calls
        return struct.unpack('<i',struct.pack('<I',self.arm.reg_read(REGS[0])))[0]


    def test_clock_provider(self, table_size):
        # Invoke Qualcomm's OF provider against its linked GCC registration table.
        desc, spec = self.alloc(8), self.alloc(96)
        self.put(desc, self.symbols['msm_clocks_gcc_8974'])
        self.put(desc+4, table_size // self.off['clk_lookup_size'])
        ids = cells(self.dt.nodes[UART]['clocks'])[1::2]
        expected = ('gcc_blsp2_uart2_apps_clk', 'gcc_blsp2_ahb_clk')
        for clock_id, name in zip(ids, expected):
            self.put(spec+self.off['args'], clock_id)
            clk = self.run(self.symbols['of_clk_src_get'], spec, desc) & 0xffffffff
            assert self.string(self.get(clk+self.off['dbg_name'])) == name
        self.put(spec+self.off['args'], 0xffffffff)
        assert self.run(self.symbols['of_clk_src_get'], spec, desc) == -2

    def test_open_close(self):
        state = self.alloc(4096)
        self.put(self.uport+self.off['state'],state)
        self.put(state+self.off['port.tty'],self.alloc(2048))
        self.put(state+self.off['xmit.buf'],0xc1f00000)
        ops = self.get(self.uport+self.off['ops'])
        def operation(key):
            return self.run(self.get(ops+self.off[key]),self.uport)
        for fault, rc in [('arm_dma_map_page',-5), ('pinctrl_select_state',-5),
                          ('msm_hs_spsconnect_tx',-5), ('msm_hs_spsconnect_rx',-5),
                          ('request_threaded_irq',-16)]:
            self.calls.clear()
            self.fault = (fault,1)
            assert operation('startup') == rc, fault
            assert not self.mapped and not self.irqs, fault
        self.calls.clear()
        self.fault = None
        for _ in range(2):
            assert operation('startup') == 0 and self.irqs == {146} and self.mapped
            operation('shutdown')
            assert not self.irqs and not self.mapped
        operation('release_port')


def main(build):
    kernel=(build/'vmlinux').read_bytes()
    symbols={r.split()[2]:int(r.split()[0],16) for r in (build/'System.map').read_text().splitlines() if len(r.split())==3}
    offsets=layout(build)
    sizes = subprocess.check_output([os.getenv('CROSS_COMPILE','arm-eabi-')+'nm',
                                     '-S',build/'vmlinux'],text=True)
    table_size = next(int(row.split()[1],16) for row in sizes.splitlines()
                      if row.endswith(' msm_clocks_gcc_8974'))
    # As in the driver core, run managed release actions before retrying the same port.
    for rev in ('r00','r03'):
        dt=Tree((build/f'arch/arm/boot/dts/qcom/msm8974-sec-jactive-{rev}.dtb').read_bytes())
        faults = [('devm_add_action',1,-12),('devm_pinctrl_get',1,-517),
                  ('pinctrl_lookup_state',2,-517),('msm_bus_scale_register_client',1,-517),
                  ('clk_get',1,-517),('clk_get',2,-517),('clk_set_rate',1,-5),
                  ('clk_enable',1,-5),('clk_enable',2,-5),('sps_register_bam_device',1,-517),
                  ('sps_alloc_endpoint',2,-12),('arm_dma_alloc',2,-12),('arm_dma_alloc',3,-12),
                  ('kthread_create_on_node',1,-12),('kthread_create_on_node',2,-12),
                  ('sysfs_create_file',1,-5),('uart_add_one_port',1,-5)]
        for name,n,rc in faults:
            port=Replay(kernel,symbols,offsets,dt)
            port.fault=(name,n)
            got=port.run(symbols['msm_hs_probe'],port.pdev)
            assert got==rc, (name,n,got,rc,port.calls)
            assert not (port.registered or port.dma or port.workers or port.pipes),name
            for action, data in reversed(port.actions):
                port.run(action,data)
            port.calls.clear()
            port.fault=None
            assert port.run(symbols['msm_hs_probe'],port.pdev)==0 and port.registered
            assert len(port.dma)==3 and len(port.workers)==2 and len(port.pipes)==2
        port.test_clock_provider(table_size)
        print(f'PASS {rev}: ARM OF clock provider resolved both DT IDs in the linked MSM8974 GCC table')
        port.test_open_close()
        print(f'PASS {rev}: tty ops startup/shutdown, 5 open failure paths, two open/close cycles and core IRQ ownership')
        print(f'PASS {rev}: ARM msm_hs_probe, {len(faults)} supplier/allocation/registration failures, unwind and retry to ttyHS0, RX3/TX2')


if __name__ == '__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('build',type=Path)
    main(parser.parse_args().build.resolve())
