#!/usr/bin/env python3
"""C8 versus JACTIVE LED DT and ARM QPNP LED lifetime.
OF properties come from the final DTB. PWM, SPMI, LED class, sysfs and
workqueue operations are mocks. No physical I/O.
"""
import argparse
from ctypes import c_int32
from pathlib import Path

from check_c8_inventory import enabled, providers
from check_driver_image import Tree, cells, release_dtbs
from check_ssr_probe import Driver, BASE, END
from unicorn.arm_const import UC_ARM_REG_LR, UC_ARM_REG_R0, UC_ARM_REG_SP, UC_ARM_REG_PC

ROOT = '/soc/qcom,spmi@fc4c0000/qcom,pm8941@1/'
LED = ROOT+'qcom,leds@'
RGB, FLASH, WLED = [LED+n for n in ('d000','d300','d800')]
DEVICE, NODE, RESOURCE = BASE, BASE+4096, BASE+8192


def verify(old, new, sam):
    """Every non-LED property must preserve its value and phandle targets."""
    assert set(new.nodes)-set(old.nodes) == {
        RGB+'/qcom,rgb_'+str(i) for i in range(3)} | {WLED+'/qcom,wled_0'}
    assert not set(old.nodes)-set(new.nodes)
    lednodes = [p for p,n in old.nodes.items() if n.get('compatible') == b'qcom,leds-qpnp\0']
    assert len(lednodes) == 19
    for p in lednodes:
        assert p.startswith(LED) and enabled(new,p) == (p in (RGB,WLED))
        assert enabled(sam,p) == (p in (RGB,FLASH,WLED))
        orig = dict(old.nodes[p])
        if p == FLASH:
            assert not enabled(old,old.handles[orig.pop('flash-wa-supply')])
        orig['status'] = b'okay\0' if enabled(new,p) else b'disabled\0'
        assert new.nodes[p] == orig, p
    assert not any('pwms' in n for n in old.nodes.values())
    for p in set(new.nodes)-set(old.nodes):
        n = dict(new.nodes[p])
        if p.startswith(RGB):
            spec = n.pop('pwms')
            provider = new.handles[spec[:4]]
            assert cells(spec[4:]) == (0,0) and enabled(new,provider)
            pwm = new.nodes[provider]
            assert pwm['compatible'] == b'qcom,qpnp-pwm\0' and cells(pwm['#pwm-cells']) == (2,)
            n['qcom,pwm-channel'] = pwm['qcom,channel-id']
        assert n == sam.nodes[p] and n['qcom,default-state']==b'off\0', p
    handles = {'linux,phandle','phandle'}
    for p,n in old.nodes.items():
        if p in lednodes:
            continue
        m = new.nodes[p]
        assert set(n)-handles == set(m)-handles, p
        for k in handles:
            for t in (old,new):
                if k in t.nodes[p]:
                    assert t.handles[t.nodes[p][k]] == p
        for k in set(n)-handles:
            if k.endswith('-supply') or k.startswith('qcom,gpio-') or k in (
                    'samsung,sdio-host','qcom,misc-ref','qcom,usb-dbm','qcom,target-dev',
                    'target-dev','qcom,msm-imem-phandle','interrupt-parent'):
                indices = [0]
            elif k in ('usb-phy','qcom,iommu-contexts') or k.startswith('pinctrl-') and k[8:].isdigit():
                indices = range(len(n[k])//4)
            elif k=='clocks':
                indices = []
                idx = 0
                while idx*4 < len(n[k]):
                    indices.append(idx)
                    idx += 1 + cells(old.ref(n[k][4*idx:4*idx+4])['#clock-cells'])[0]
            elif k=='interrupt-map' and n[k]!=m[k]:
                assert len(n[k]) == 52 and p.endswith('@f9200000'), p
                indices = [2,8]
            else:
                assert n[k]==m[k], (p,k)
                continue
            # Also check equal-valued references, since a label may have moved.
            buf = bytearray(n[k])
            for i in indices:
                h = n[k][4*i:4*i+4]
                if h not in old.handles:
                    assert n[k] == m[k], (p,k)
                    continue
                target = old.handles[h]
                buf[4*i:4*i+4] = new.nodes[target]['phandle']
            assert bytes(buf)==m[k], (p,k)
    links = [(p,k,q) for p,n in new.nodes.items() if enabled(new,p)
             for k,v in n.items() for status,q in providers(new,k,v) if status!='enabled']
    assert not links, links


class Probe(Driver):
    def stubs(self):
        for name in ('dev_err','dev_warn','__mutex_init','mutex_destroy',
                     'qpnp_dump_regs','sysfs_remove_group'):
            self.hook(name,lambda *_: 0)
        self.hook('dev_set_drvdata',self.save)
        self.hook('dev_get_drvdata',lambda dev,*_: self.drvdata[dev])
        self.hook('pwm_disable',self.disable)
        self.hook('cancel_work_sync',self.cancel)
        self.hook('queue_work_on',lambda cpu,wq,work,*_: self.jobs.add(work) or 1)
        self.hook('of_get_next_child',self.child)
        self.hook('of_property_read_u32_array',self.number)
        self.hook('of_property_read_string',self.text)
        self.hook('of_find_property',self.prop)
        self.hook('spmi_get_resource',lambda *_: RESOURCE)
        self.hook('devm_kmalloc',self.alloc_mem)
        self.hook('spmi_ext_register_readl',self.read)
        self.hook('spmi_ext_register_writel',self.write)
        self.hook('of_pwm_get',self.pwm)
        self.hook('pwm_lut_config',self.lut)
        self.hook('pwm_free',self.release)
        self.hook('pwm_put',self.release)
        self.hook('led_classdev_register',self.register)
        self.hook('led_classdev_unregister',self.unregister)
        self.hook('sysfs_create_group',self.group)

    def save(self,dev,ptr,*_):
        self.drvdata[dev] = ptr
        return 0

    def disable(self,pwm,*_):
        assert pwm in self.held
        self.disabled.append(pwm)
        return 0

    def cancel(self,work,*_):
        assert self.shutdown
        self.shutdown -= 1
        self.jobs.discard(work)
        return 0

    def alloc_mem(self,dev,size,*_):
        assert dev==DEVICE and 0<size<4096
        self.heap += 4096
        assert self.heap<BASE+0x90000
        self.u.mem_write(self.heap,bytes(size))
        return self.heap

    def child(self,node,prev,*_):
        assert node==NODE
        return self.order.get(prev,0)

    def read(self,ctrl,sid,reg,out):
        self.u.mem_write(out,b'\0')
        return 0

    def write(self,ctrl,sid,reg,addr):
        assert self.base<=reg<self.base+256,hex(reg)
        self.writes.append(reg)
        return 0

    def prop(self,node,key,length,*_):
        addr = self.props[node].get(self.string(key),0)
        if addr and length:
            self.put(length,self.word(addr+4))
        return addr

    def text(self,node,key,out,*_):
        prop = self.prop(node,key,0)
        if not prop:
            return -22
        self.put(out,self.word(prop+8))
        return 0

    def number(self,node,key,out,count):
        assert count==1
        prop = self.prop(node,key,0)
        if not prop:
            return -22
        self.put(out,int.from_bytes(self.u.mem_read(self.word(prop+8),4),'big'))
        return 0

    def pwm(self,node,con_id,*_):
        assert not con_id
        h = self.dt.nodes[self.paths[node]]['pwms'][:4]
        channel, = cells(self.dt.ref(h)['qcom,channel-id'])
        if self.failure==('defer',channel):
            return -517
        ptr = BASE+0xa0000+channel*256
        if ptr in self.held:
            return -16
        self.held[ptr] = channel
        return ptr

    def lut(self,pwm,period,duty,*_):
        assert period==1000 and (self.word(duty), self.word(duty+4))==(0,100)
        if pwm not in self.held:
            self.lost += 1
            return -5
        self.loaded.append(self.held[pwm])
        return -5 if self.failure==('lut',self.held[pwm]) else 0

    def release(self,pwm,*_):
        if self.fixed:
            assert self.disabled[-1]==pwm and not self.shutdown
        self.held.pop(pwm,None)
        return 0

    def register(self,dev,cdev,*_):
        assert dev==DEVICE
        if self.failure==('class',len(self.leds)):
            return -5
        self.leds[cdev]=self.string(self.word(cdev))
        return 0

    def unregister(self,cdev,*_):
        del self.leds[cdev]
        self.shutdown += 1  # class unregister can queue LED_OFF
        return 0

    def group(self,*_):
        return -5 if self.failure==('group',len(self.leds)-1) else 0

    def run(self,dt,path,failure=None,retry=False):
        self.u.context_restore(self.start_ctx)
        self.fixed = 'qpnp_rgb_release' in self.sym
        self.drvdata, self.disabled, self.jobs = {}, [], set()
        self.shutdown = self.lost = 0
        self.dt, self.failure, self.heap = dt, failure, BASE+0x20000
        if not retry:
            self.held,self.leds = {},{}
        self.writes,self.loaded = [],[]
        self.base = cells(dt.nodes[path]['reg'])[0]
        self.put(RESOURCE,self.base)
        self.put(DEVICE+376,NODE)
        self.paths = {BASE+0x3000+i*0x2000:p for i,p in enumerate(
            p for p in dt.nodes if p.rpartition('/')[0]==path)}
        self.order = dict(zip([0]+list(self.paths),self.paths))
        self.props = {}
        for ptr,p in self.paths.items():
            self.props[ptr] = {}
            for j,(k,v) in enumerate(dt.nodes[p].items()):
                addr=ptr+256+j*192
                self.props[ptr][k]=addr
                self.put(addr,0,len(v),addr+24)
                self.u.mem_write(addr+24,v+b'\0')
        return self.call('qpnp_leds_probe',DEVICE)

    def call(self,name,*args):
        self.u.context_restore(self.start_ctx)
        self.u.reg_write(UC_ARM_REG_SP,END-4096)
        self.u.reg_write(UC_ARM_REG_LR,END)
        for i,val in enumerate(args):
            self.u.reg_write(UC_ARM_REG_R0+i,val)
        self.u.emu_start(self.sym[name],END,count=100000)
        assert self.u.reg_read(UC_ARM_REG_PC)==END
        return c_int32(self.u.reg_read(UC_ARM_REG_R0)).value


    def update(self):
        attrdev, buf = BASE+0xaf000, BASE+0xb0000
        self.drvdata[attrdev] = next(iter(self.leds))
        self.u.mem_write(buf,b'1\n\x00')
        return self.call('pause_lo_store',attrdev,0,buf,2)

    def remove(self):
        assert self.call('qpnp_leds_remove',DEVICE)==0
        assert not (self.held or self.leds or self.jobs or self.shutdown)



def main():
    if not __debug__:
        raise RuntimeError('assertions required')
    ap=argparse.ArgumentParser(description=__doc__)
    for arg in ('build','c8','rollback'):
        ap.add_argument(arg,type=Path)
    ap.add_argument('--before',type=Path)
    args=ap.parse_args()
    old=release_dtbs(args.c8.read_bytes())
    sam=release_dtbs(args.rollback.read_bytes())
    assert len(old)==4 and set(old)==set(sam)
    arm=Probe(args.build)
    before=Probe(args.before) if args.before else None
    for (chip,rev),blob in sorted(old.items()):
        path=args.build/('arch/arm/boot/dts/qcom/msm8974-sec-jactive-r%02d.dtb'%rev)
        dt=Tree(path.read_bytes())
        assert (chip,rev,0) in list(zip(*[iter(cells(dt.nodes['/']['qcom,msm-id']))]*3))
        verify(Tree(blob),dt,Tree(sam[chip,rev]))
        for node,names in ((RGB,['led:rgb_red','led:rgb_green','led:rgb_blue']),
                           (WLED,['wled:backlight'])):
            assert arm.run(dt,node)==0 and list(arm.leds.values())==names
            assert arm.writes and arm.loaded==([6,5,4] if node==RGB else [])
        assert arm.run(dt,RGB)==0
        held = arm.held.copy()
        assert arm.update()==2 and arm.held==held and arm.jobs
        arm.failure = ('lut',6)
        assert arm.update()==-5 and arm.held==held and not arm.lost
        arm.remove()
        assert arm.run(dt,RGB,retry=True)==0
        arm.remove()
        if before:
            assert before.run(dt,RGB)==0
            assert before.update()==-5 and before.lost and len(before.held)==2
        for i in range(3):
            for fail,rc,left in ((('defer',6-i),-517,i), (('lut',6-i),-5,i+1),
                                 (('class',i),-5,i+1), (('group',i),-5,i+1)):
                if before:
                    assert before.run(dt,RGB,fail)==rc
                    assert len(before.held)==left and len(before.leds)==int(fail[0]=='group')
                    assert before.run(dt,RGB,retry=True)==(-16 if left else 0)
                assert arm.run(dt,RGB,fail)==rc
                assert not (arm.held or arm.leds or arm.shutdown or arm.jobs)
                assert arm.run(dt,RGB,retry=True)==0
                assert arm.held==held and arm.loaded==[6,5,4]
                arm.remove()
        print('PASS %08x/r%02d DT, WLED, RGB, LUT update, 12 failures/retries, removal'% (chip,rev))


if __name__=='__main__':
    main()
