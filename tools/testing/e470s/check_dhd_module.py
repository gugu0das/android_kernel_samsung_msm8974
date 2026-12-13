#!/usr/bin/env python3
"""Run the local JACTIVE ARM board object and optional DHD module on a fake bus.

Never insmod anything. Model the platform bus, clocked ICE4 output bank, MMC
enumeration and DHD bus attach. Use the module's actual adapter lookup, probe,
notifier, dummy SDIO filter, waits and cleanup. Register offsets come from the
same kernel build. No firmware, radio or physical suspend is exercised here.
"""
import argparse
from pathlib import Path
import shlex
import struct
import subprocess
import tempfile

from unicorn import Uc, UC_ARCH_ARM, UC_MODE_ARM, UC_HOOK_CODE
from unicorn.arm_const import (UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0,
                               UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_SP)


def tool(cmd, *args):
    return subprocess.check_output(['arm-eabi-' + cmd, *args], text=True)


def layout(out, tmp):
    fields = ['device.of_node', 'device.parent', 'device.platform_data', 'platform_device.dev',
              'platform_device_info.res', 'platform_device_info.data', 'platform_device_info.name',
              'resource.start', 'resource.flags', 'sdhci_host.mmc', 'sdhci_host.virtual_cd',
              'mmc_host.parent', 'mmc_card.host', 'sdio_func.card', 'sdio_func.num',
              'sdio_func.dev', 'sdio_func.vendor', 'e470s_wlan_power.host_node', 'e470s_wlan_power.bank']
    header = ''.join('#include <linux/' + name + '.h>\n' for name in
                     ('module', 'netdevice', 'platform_device', 'mmc/host', 'mmc/card', 'mmc/sdhci',
                      'mmc/sdio_func', 'mmc/e470s-sdio', 'suspend'))
    expr = ['offsetof(struct %s, %s)' % tuple(k.split('.')) for k in fields]
    params = ['PM_SUSPEND_PREPARE', 'PM_POST_SUSPEND', 'ALIGN(sizeof(struct net_device), NETDEV_ALIGN)']
    src = tmp/'offset.c'
    src.write_text(header + 'const unsigned int layout[] __attribute__((section(".layout"))) = {' +
                   ','.join(expr + params) + '};\n')
    cmd = (out/'drivers/mmc/host/.e470s-sdio.o.cmd').read_text().splitlines()[0]
    argv = shlex.split(cmd.split(':=', 1)[1])
    opts = [x for x in argv[:argv.index('-c')] if not x.startswith('-Wp,-MD')]
    subprocess.run(opts + ['-c', str(src), '-o', str(tmp/'offset.o')], cwd=out, check=True)
    tool('objcopy', '-j', '.layout', '-O', 'binary', tmp/'offset.o', tmp/'layout')
    return dict(zip(fields + params, struct.unpack('<%dI' % (len(fields)+len(params)), (tmp/'layout').read_bytes())))


def link(out, tmp, module):
    board = out/'drivers/mmc/host/e470s-sdio.o'
    obj, elf, raw = tmp/'pair.o', tmp/'pair.elf', tmp/'pair.bin'
    tool('ld', '-r', '-S', '-o', obj, board, module)
    ext = {l.split()[-1]: 0x700000+256*i for i, l in enumerate(tool('nm','-u',obj).splitlines())}
    tool('ld', '-Ttext=0x10000', '-e', 'init_module', '-o', elf, obj,
         *['--defsym='+k+'='+hex(v) for k,v in ext.items()])
    tool('objcopy', '-O', 'binary', elf, raw)
    symbols = {l.split()[2]: int(l.split()[0],16) for l in tool('nm',elf).splitlines() if len(l.split()) == 3}
    lines = tool('objdump','-h',elf).splitlines()
    base = min(int(l.split()[4],16) for i,l in enumerate(lines) if l.strip() and
               l.split()[0].isdigit() and 'LOAD' in lines[i+1] and int(l.split()[2],16))
    return base, raw.read_bytes(), symbols, ext


def test(pair, o, fault):
    base, code, sym, ext = pair
    a = Uc(UC_ARCH_ARM, UC_MODE_ARM)
    a.mem_map(0x1000, 0x800000)
    a.mem_write(base,code)
    r0, r1, r2 = UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2
    read, write = a.reg_read, a.reg_write
    def get(addr): return struct.unpack('<I',a.mem_read(addr,4))[0]
    def put(addr,x): a.mem_write(addr,struct.pack('<I',x))
    def string(addr): return bytes(a.mem_read(addr,100)).split(b'\0')[0].decode()
    def flag(addr): return a.mem_read(addr,1)[0]
    host, mmc, parent, node = 0x300000, 0x310000, 0x320000, 0x330000
    power, gate, pdev, child = 0x340000, 0x350000, 0x360000, 0x370000
    irq, func, card, board_node = 0x380000, 0x390000, 0x3a0000, 0x3b0000
    bank_call, finish = 0x780000, 0x7ff000
    put(host+o['sdhci_host.mmc'],mmc)
    put(host+o['sdhci_host.virtual_cd'],gate)
    put(mmc+o['mmc_host.parent'],parent)
    put(parent+o['device.of_node'],node)
    put(power+o['e470s_wlan_power.host_node'],node)
    put(power+o['e470s_wlan_power.bank'],bank_call)
    dev = pdev+o['platform_device.dev']
    cdev = child+o['platform_device.dev']
    put(dev+o['device.of_node'],board_node)
    put(cdev+o['device.parent'],dev)
    put(func+o['sdio_func.card'],card)
    put(card+o['mmc_card.host'],mmc)
    put(func+o['sdio_func.num'],2)
    a.mem_write(func+o['sdio_func.vendor'],struct.pack('<H',0x02d0))
    stubs = {v:k for k,v in ext.items()}
    stubs[bank_call] = 'bank'
    for name in ('wl_android_init','wl_android_exit','wl_android_post_init','osl_sleep',
                 'bcmsdh_suspend','dhd_bus_register','dhd_bus_unregister'):
        stubs[sym[name]] = name
    events, locks = [], set()
    bank = 0
    tries = 0
    def hook(uc, pc, size, unused):
        nonlocal bank, tries
        name = stubs.get(pc)
        if not name:
            return
        x,y,z = read(r0),read(r1),read(r2)
        ret = 0
        if name == 'of_machine_is_compatible': ret = int(fault != 'board' and string(x)=='samsung,jactivelteskt')
        elif name == 'of_parse_phandle': ret = node
        elif name == 'of_device_is_available': ret = int(x==node)
        elif name == 'of_alias_get_id': ret = 2 if x==node else 3
        elif name == 'of_find_property': ret = node if x==node and string(y)=='samsung,virtual-card-detect' else 0
        elif name == 'of_device_is_compatible': ret = int(x==board_node and string(y)=='samsung,e470s-bcm4335')
        elif name == 'of_get_named_gpio_flags': ret = -517 if fault=='gpio' else 54
        elif name == 'devm_gpio_request_one':
            assert y==54 and z==1
            ret = -16 if fault=='owned' else 0
        elif name == '__gpio_to_irq':
            assert x==54
            ret = -22 if fault=='irq' else 412
        elif name == 'platform_device_register_full':
            assert string(get(x+o['platform_device_info.name']))=='bcmdhd_wlan'
            a.mem_write(irq,bytes(a.mem_read(get(x+o['platform_device_info.res']),32)))
            assert get(irq+o['resource.start'])==412 and get(irq+o['resource.flags']) & 15 == 4
            put(cdev+o['device.platform_data'],get(x+o['platform_device_info.data']))
            if fault=='callbacks': put(cdev+o['device.platform_data'],0)
            if fault=='trigger': put(irq+o['resource.flags'],0x401)
            if fault=='parent': put(dev+o['device.of_node'],0)
            ret = child
        elif name == 'platform_driver_probe':
            events.append('probe')
            if fault=='missing': ret = -19
            else:
                assert y==sym['wifi_plat_dev_drv_probe']
                write(r0,child)
                write(UC_ARM_REG_PC,y)
                return
        elif name == 'platform_driver_unregister':
            write(r0,child)
            write(UC_ARM_REG_PC,sym['wifi_plat_dev_drv_remove'])
            return
        elif name == 'platform_get_resource_byname': ret = 0 if fault=='resource' else irq
        elif name == 'strncpy':
            data=bytes(a.mem_read(y,z)).split(b'\0')[0]
            a.mem_write(x,data.ljust(z,b'\0'))
            ret=x
        elif name in ('__memzero','memset'):
            a.mem_write(x,bytes(y if name=='__memzero' else z))
            ret=x
        elif name == 'mutex_lock':
            assert x not in locks
            locks.add(x)
        elif name == 'mutex_unlock': locks.remove(x)
        elif name == 'dev_get_drvdata':
            assert x==func+o['sdio_func.dev']
            ret=0x3d0000
        elif name == 'bcmsdh_suspend': ret=-16 if fault=='busy' else 0
        elif name == 'sdio_get_host_pm_caps':
            assert x==func
            ret=0 if fault=='caps' else 1
        elif name == 'sdio_set_host_pm_flags':
            assert x==func and y==1
            ret=-22 if fault=='flags' else 0
        elif name == 'bank':
            assert x==power and sym['slot_lock'] in locks
            if y==0xffffffff: ret=bank
            else:
                assert y in (0,1) and not get(gate)
                events.append('on' if y else 'off')
                bank=y
                if fault=='write' and y: ret=-5
        elif name == 'msleep':
            assert x in (100,200)
            events.append('settle' if x==200 else 'retry')
        elif name == 'mmc_detect_change':
            assert x==mmc and bank
            events.append('insert' if get(gate) else 'remove')
        elif name == 'flush_delayed_work':
            assert not get(gate) and bank
            events.append('drain')
        elif name == 'sdio_register_driver':
            assert x==sym['dummy_sdmmc_driver'] and not get(gate)
            events.append('listen')
        elif name == 'sdio_unregister_driver': events.append('unlisten')
        elif name == 'msecs_to_jiffies': ret=x
        elif name == 'down_timeout':
            if x==sym['dhd_registration_sem']:
                ret=-62 if fault=='attach' else 0
            else:
                assert bank and get(gate) and get(sym['notify_semaphore'])==x
                tries+=1
                if fault=='timeout' or (fault=='retry' and tries==1): ret=-62
                else:
                    write(r0,func)
                    write(UC_ARM_REG_PC,sym['dummy_probe'])
                    return
        elif name == 'up':
            assert get(sym['notify_semaphore'])==x
            events.append('f2')
        elif name == 'dhd_bus_register':
            assert events[-2:]==['f2','unlisten']
            events.append('bus')
            ret=-5 if fault=='bus' else 0
        elif name == 'dhd_bus_unregister': events.append('unbus')
        elif name not in ('printk','_dev_info','register_pm_notifier','dev_set_drvdata',
                          'register_reboot_notifier','unregister_reboot_notifier',
                          'wl_android_init','wl_android_exit','wl_android_post_init','osl_sleep',
                          '__mmc_claim_host','mmc_release_host','__mutex_init','__init_waitqueue_head'):
            raise AssertionError((name,hex(pc),events))
        write(r0,ret & 0xffffffff)
        write(UC_ARM_REG_PC,read(UC_ARM_REG_LR))
    a.hook_add(UC_HOOK_CODE,hook)
    def call(name,*args):
        for reg,arg in zip((r0,r1,r2),args): write(reg,arg)
        write(UC_ARM_REG_SP,0x7ef000)
        write(UC_ARM_REG_LR,finish)
        try: a.emu_start(sym[name],finish,count=200000)
        except Exception:
            print(name,hex(read(UC_ARM_REG_PC)),hex(read(UC_ARM_REG_LR)),hex(read(r0)),hex(read(r1)),events)
            raise
        assert read(UC_ARM_REG_PC)==finish and not locks, (name,locks)
        return struct.unpack('<i',struct.pack('<I',read(r0)))[0]
    assert not call('e470s_sdio_init')
    rc=call('dhd_board_probe',pdev)
    if fault in ('gpio','owned','irq','board'):
        assert rc=={'board':-19,'gpio':-517,'owned':-16,'irq':-22}[fault] and not events
        return
    assert not rc
    assert not call('e470s_wlan_register',power)
    if fault!='host': call('e470s_sdio_register',host)
    if fault=='supplier': call('e470s_wlan_unregister',power)
    assert not bank and not get(gate)
    events.clear()
    if fault=='filter':
        put(parent+o['device.of_node'],board_node)
        assert call('dummy_probe',func,0)==-19 and call('bcmsdh_sdmmc_probe',func,0)==-19
        put(parent+o['device.of_node'],node)
        a.mem_write(func+o['sdio_func.vendor'],struct.pack('<H',0x1234))
        assert call('dummy_probe',func,0)==-19
        return
    rc=call('init_module')
    expected={'supplier':-517,'callbacks':-22,'trigger':-22,'parent':-22,'missing':-19,'resource':-22,'host':-517,'write':-5,'timeout':-62,'bus':-5,'attach':-62}
    assert rc==expected.get(fault,0), (fault,rc,events)
    if not rc:
        assert events[-5:]==['settle','insert','f2','unlisten','bus'],events
        assert events.count('on')==(2 if fault=='retry' else 1)
        assert events.index('listen') < events.index('on')
        if fault=='retry': assert events[events.index('remove'):][:3]==['remove','drain','off']
        n=len(events)
        adapter=call('dhd_wifi_platform_get_adapter',0,0,0)
        assert adapter and call('dhd_customer_oob_irq_map',adapter,0x3c0000)==412
        assert get(0x3c0000)==4
        assert call('wl_android_wifi_off',0x3f0000)==-95
        call('e470s_sdio_pm',0,o['PM_SUSPEND_PREPARE'],0)
        if fault=='recheck':
            # A START recheck during sleep must not discard ownership of
            # the card that the module will need to withdraw on teardown.
            assert call('wifi_platform_set_power',adapter,1,0)==-16
            assert flag(sym['is_power_on']) and get(gate) and bank
        pm=call('bcmsdh_sdmmc_suspend',func+o['sdio_func.dev'])
        assert pm=={'busy':-16,'caps':-22,'flags':-22}.get(fault,0)
        assert bank and get(gate) and len(events)==n
        if not pm:
            assert flag(sym['dhd_mmc_suspend'])
            assert not call('bcmsdh_sdmmc_resume',func+o['sdio_func.dev'])
        assert not flag(sym['dhd_mmc_suspend'])
        call('e470s_sdio_pm',0,o['PM_POST_SUSPEND'],0)
        assert bank and get(gate) and len(events)==n
        call('cleanup_module')
        assert events[-4:]==['unbus','remove','drain','off'],events
    elif fault in ('missing','resource','host','supplier','callbacks','trigger','parent'):
        assert 'on' not in events
        if fault in ('host','supplier'):
            assert events.count('probe')==1
            if fault=='host': call('e470s_sdio_register',host)
            else: assert call('e470s_wlan_register',power)==0
            assert not get(gate) and not bank
            assert not call('init_module')
            assert get(gate) and bank
            call('cleanup_module')
    elif fault=='write': assert 'insert' not in events
    elif fault=='timeout': assert 'bus' not in events
    elif fault=='attach': assert events.count('unbus')==events.count('bus')>0
    assert not get(gate) and not bank and not get(sym['notify_semaphore'])
    assert not get(sym['dhd_wifi_platdata']) and events.count('listen')==events.count('unlisten')
    assert events.count('insert')==events.count('remove')==events.count('drain')


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('build',type=Path)
    args=parser.parse_args()
    out=args.build.resolve()
    module=out/'drivers/net/wireless/bcmdhd/bcmdhd.ko'
    with tempfile.TemporaryDirectory() as d:
        tmp=Path(d)
        offsets=layout(out,tmp)
        pair=link(out,tmp,module)
        for case in ('ok','board','gpio','owned','irq','filter','missing','resource','host',
                     'write','timeout','retry','bus','attach','busy','caps','flags',
                     'supplier','callbacks','trigger','parent','recheck'):
            test(pair,offsets,case)
            print('PASS ARM module + board',case)


if __name__=='__main__':
    main()
