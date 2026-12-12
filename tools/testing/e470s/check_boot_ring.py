#!/usr/bin/env python3
"""Replay linked E470S ARM recorder guards and the actual recovery copy loop.

Supply a built kernel tree, the packed boot.img and its rollback, both TWRP
images and two original, checksum-paired log directories. No device I/O.
"""
import argparse
from pathlib import Path
import zlib, re, hashlib, struct, tarfile
from collections import Counter
from check_driver_image import parts, Tree, cells
from check_diag_images import reservations, recovery_trees
from check_framebuffer import release_dtbs
from check_recovery_diag import recovered, extract_recovery
from unicorn import Uc, UC_ARCH_ARM, UC_MODE_ARM, UC_HOOK_CODE
from unicorn.arm_const import (UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0,
                               UC_ARM_REG_R1, UC_ARM_REG_SP)


def sha(b):
    return hashlib.sha256(b).hexdigest()
def receive(path,digest):
    p=Path(path)/'E470S-logs.tar'
    assert sha(p.read_bytes())==digest and p.with_suffix('.sha256').read_text().split()==[digest,p.name]
    with tarfile.open(p,'r:') as t:
        data=t.extractfile('./last_kmsg.txt').read()
        assert b'/proc/last_kmsg\tOK\t'+str(len(data)).encode()+b'\n' in t.extractfile('./status.tsv').read()
        return data

parser = argparse.ArgumentParser(description=__doc__)
for key in ('build', 'boot', 'rollback', 'recovery', 'logkit', 'previous', 'recent'):
    parser.add_argument(key, type=Path)
parser.add_argument('--normal-log', type=Path,
                    help='directory with the checksum-paired 170534-byte capture')
parser.add_argument('--boot4-log', type=Path, help='checksum-paired 16408-byte capture')
parser.add_argument('--boot5-log', type=Path, help='checksum-paired 31274-byte capture')
parser.add_argument('--slot-table', type=Path, help='output for BOOT6 link-order TSV')
parser.add_argument('--leeg-build', type=Path, help='matching 5cc10ab0 build for --boot4-log')
parser.add_argument('--expect-page-gap', action='store_true',
                    help='only for the unaligned local 90885109 control')
if not __debug__:
    raise RuntimeError('assertions required')
opt = parser.parse_args()
out = opt.build
release = (out/'include/config/kernel.release').read_bytes().strip()
assert release in (b'3.10.84-e470s-dsi-boot2', b'3.10.84-e470s-dsi-boot3', b'3.10.84-e470s-dsi-boot4',
                   b'3.10.84-e470s-dsi-boot5', b'3.10.84-e470s-dsi-boot6')
slots=release.endswith(b'boot6')
gap=not release.endswith((b'boot5',b'boot6')) or opt.expect_page_gap
envelope=0x101000 if gap else 0x200000
recent=receive(opt.recent,'a413986e022b6e0456f24d9d89e2ec7dab471b8ccfc3711533f8d54a1f8d8446')
prior=receive(opt.previous,'2ba67044a4d068573a79e7eb702fd967dc4e9441b9161560d6c451de63054b71')
assert len(recent)==7586 and len(prior)==524288 and len(recent.splitlines())==193
assert b'E470D1' not in recent+prior
boot=opt.boot.read_bytes()
rollback=opt.rollback.read_bytes()
if release.endswith(b'boot2'):
    assert sha(boot)=='f82a2977dec7eba83499b43bcca2bfecb1f22678b7f745e8de6c4c2c3e114b8d'
assert sha(rollback)=='c033d6cfdcf75597ec8f4be83e49949d3116012af12fd7aacd200c175821115f'
kit=opt.logkit.read_bytes()
assert sha(kit)=='1c4a54d36711c26627521834a23ae8a0f8f5ef574c49e3a34a8b2d8aee6617c3'
original=opt.recovery
def recovery_z(blob):
    return blob[2048:2048+struct.unpack_from('<I',blob,8)[0]]
assert sha(original.read_bytes())=='38b1a2cb86ead00b307fe8a364ce0dd6e91a7ba0a39a031cff4d363fc9585f4a'
assert recovery_z(kit)==recovery_z(original.read_bytes())
recovery=extract_recovery(original)
zimage,rd,second,qcdt=parts(boot)
assert zimage==(out/'arch/arm/boot/zImage').read_bytes()
for match in re.finditer(b'\x1f\x8b\x08', zimage):
    try:
        decoded=zlib.decompress(zimage[match.start():],31)
    except zlib.error:
        continue
    if b'Linux version '+release+b' ' in decoded:
        image=decoded
        break
else:
    raise ValueError('kernel with expected release not found')
assert image==(out/'arch/arm/boot/Image').read_bytes()
assert zlib.decompress(image.split(b'IKCFG_ST',1)[1],31)==(out/'.config').read_bytes()
print('PASS packaged ARM kernel == final ARM Image',sha(image),flush=True)
print('PASS attached recent/previous, rollback, LogKit and embedded config checks')
def cmdline(blob):
    return blob[64:576].split(b'\0')[0]
header=cmdline(boot)
print(release.decode(), sha(boot), header.decode())
print('LeeG:',cmdline(rollback).decode())
print('LogKit:',cmdline(kit).decode())
assert cmdline(rollback)==header
assert b'sec_log=' not in header and b'sec_dbg=' not in header
trees=release_dtbs(boot)
assert set(trees)=={(chip,rev) for chip in (0x7e015201,0xb8015201) for rev in (0,3)}
for key,raw in trees.items():
    tr=Tree(raw)
    assert tr.nodes['/chosen']=={} and cells(tr.nodes['/memory']['reg']) in ((0,0),[0,0])
    assert b'sec_log=' not in raw and b'sec_dbg=' not in raw
    assert reservations(tr)=={(0x3200000,0x1f00000),(0x5d00000,0x7d00000),(0xfa00000,0x500000)}
    assert (0x6c00000,0x9600000) in reservations(recovery_trees(kit)[key])
    assert cells(tr.nodes['/']['qcom,msm-id'])[1]==key[1]
print('PASS four QCDT selectors, both DTs empty /chosen and /memory/reg placeholders, fixed ranges')
symbols={}
for line in (out/'System.map').read_text().splitlines():
    addr,typ,name=line.split(maxsplit=2)
    symbols[name]=int(addr,16)
def word(addr):
    return struct.unpack_from('<I',image,addr-symbols['_text'])[0]
for s in ('log_setup','dbg_setup'):
    addr=symbols['__setup_'+s]
    assert symbols['__setup_start']<=addr<symbols['__setup_end']
    assert word(addr+4)==symbols[s] and word(addr+8)==1
ic=symbols['__initcall_e470s_diag_initearly']
assert word(ic)==symbols['e470s_diag_init'] and symbols['__initcall_start']<=ic<symbols['__initcall0_start']
print('PASS early args bound; initcall slot',1+(ic-symbols['__initcall_start'])//4,'of',(symbols['__initcall0_start']-symbols['__initcall_start'])//4)
# Provide a bootloader-style /chosen property on an in-memory test copy only.
def with_args(raw,args,rd_size=None):
    if args is None:
        return raw
    h=list(struct.unpack_from('>10I',raw))
    _,size,structure,strings,reserved=h[:5]
    data=raw[:size]
    stub=struct.pack('>I',1)+b'chosen\0\0'+struct.pack('>I',2)
    assert data.count(stub)==1
    loc=data.index(stub)+12
    value=args+b'\0'
    prop=struct.pack('>III',3,len(value),h[8])+value+bytes(-len(value)%4)
    names=b'bootargs\0'
    if rd_size:
        for key,addr in ((b'linux,initrd-start',0x2000000),
                         (b'linux,initrd-end',0x2000000+rd_size)):
            prop+=struct.pack('>4I',3,4,h[8]+len(names),addr)
            names+=key+b'\0'
    result=bytearray(data[:loc]+prop+data[loc:strings+h[8]]+names)
    h[1]=len(result)
    h[3]+=len(prop)
    h[8]+=len(names)
    h[9]+=len(prop)
    struct.pack_into('>10I',result,0,*h)
    assert Tree(bytes(result)).nodes['/chosen']['bootargs']==value
    return bytes(result)
DT=0xc1e00000
RING=0xf2000000
STOP=0xd0000000
STACK=0xd0100000
MAGIC=0x4d474f4c
ADDR=0x10000000
SIZE=0x100000
TOKEN=b'sec_log=0x100000@0x10000008'
DEBUG=b'sec_dbg=0x80000@0x10100008'
PASSARGS=header+b' '+TOKEN+b' '+DEBUG
class Arm:
    def __init__(self,dt,args,fail=None,*,legacy=None,full_map=False):
        self.legacy=legacy is not None
        self.sym,binary=legacy if self.legacy else (symbols,image)
        self.calls=Counter()
        self.rejected=[]
        self.arm=u=Uc(UC_ARCH_ARM, UC_MODE_ARM)
        from unicorn.arm_const import UC_CPU_ARM_CORTEX_A15
        u.ctl_set_cpu_model(UC_CPU_ARM_CORTEX_A15)
        u.mem_map(0xc0000000,0x2000000)
        u.mem_map(RING,0x102000)
        u.mem_map(STOP,0x100000)
        u.mem_write(self.sym['_text'],binary)
        if dt is not None:
            u.mem_write(DT,with_args(dt,args))
            self.put('initial_boot_params',DT)
        self.fail=fail
        self.hooks={}
        for name in ('__arm_ioremap','__arm_iounmap','uncached_logk','_raw_spin_lock_irqsave',
                     '_raw_spin_unlock_irqrestore','atomic_notifier_chain_register','printk','panic','__stack_chk_fail'):
            self.hooks[self.sym[name]]=name
        if slots and not self.legacy:
            self.hooks[self.sym['_raw_spin_trylock']]='_raw_spin_trylock'
        if self.legacy:
            for name in ('sec_getlog_supply_kloginfo','__kmalloc'):
                self.hooks[self.sym[name]]=name
        if full_map:
            # Run actual ARM ioremap range, static lookup and PFN validation.
            # Mock the allocator and page table installation, not these guards.
            del self.hooks[self.sym['__arm_ioremap']]
            for name in ('get_vm_area_caller','ioremap_page_range','vunmap'):
                self.hooks[self.sym[name]]=name
        if fail in ('memblock_reserve','memblock_remove'):
            self.hooks[self.sym[fail]]=fail
        for pc in self.hooks:
            u.hook_add(UC_HOOK_CODE,self.hook,begin=pc,end=pc)
    def hook(self,u,pc,size,userdata):
        name=self.hooks[pc]
        self.calls[name]+=1
        ret=0
        if name=='_raw_spin_trylock':
            ret=int(self.fail!='busy')
        if name=='printk':
            addr=u.reg_read(UC_ARM_REG_R0)
            fmt=bytes(u.mem_read(addr,112)).split(b'\0')[0]
            if b'can not be mapped using pages' in fmt:
                va=struct.unpack('<I',u.mem_read(u.reg_read(UC_ARM_REG_SP),4))[0]
                self.rejected.append((u.reg_read(UC_ARM_REG_R0+2),va))
        if name=='__arm_ioremap':
            expected=(ADDR-4088,SIZE+8192) if self.legacy else (ADDR,SIZE+8)
            assert (u.reg_read(UC_ARM_REG_R0),u.reg_read(UC_ARM_REG_R1))==expected
            ret=0 if self.fail=='map' else RING
        elif name=='__kmalloc':
            assert u.reg_read(UC_ARM_REG_R0)==16408
            ret=STOP+0x20000
        elif name=='get_vm_area_caller':
            assert u.reg_read(UC_ARM_REG_R0)==SIZE+4096
            if self.fail!='map':
                ret=STOP+0x10000
                u.mem_write(ret,struct.pack('<4I',0,RING,SIZE+4096,1))
        elif name=='ioremap_page_range':
            assert [u.reg_read(UC_ARM_REG_R0+i) for i in range(3)]==[RING,RING+SIZE+4096,ADDR]
            ret=0xfffffff4 if self.fail=='pte' else 0
        elif name in ('vunmap','__arm_iounmap'):
            assert u.reg_read(UC_ARM_REG_R0)==RING
        if name in ('panic','__stack_chk_fail'):
            raise RuntimeError(name)
        if name in ('memblock_reserve','memblock_remove'):
            ret=0xfffffff4
        u.reg_write(UC_ARM_REG_R0,ret)
        u.reg_write(UC_ARM_REG_PC,u.reg_read(UC_ARM_REG_LR))
    def put(self,key,value):
        self.arm.mem_write(self.sym[key],struct.pack('<I',value))
    def call(self,name,*args):
        u=self.arm
        u.reg_write(UC_ARM_REG_SP,STACK-32)
        u.reg_write(UC_ARM_REG_LR,STOP)
        for i,val in enumerate(args):
            u.reg_write(UC_ARM_REG_R0+i,val)
        try:
            if name=='arm_memblock_init':
                u.emu_start(self.sym[name],STOP,timeout=30000000)
            else:
                u.emu_start(self.sym[name],STOP,count=18000000)
            assert u.reg_read(UC_ARM_REG_PC)==STOP
        except Exception:
            pc=u.reg_read(UC_ARM_REG_PC)
            closest=max((v,k) for k,v in self.sym.items() if v<=pc)
            print('failure',name,hex(pc),closest,hex(u.reg_read(UC_ARM_REG_LR)),self.calls,flush=True)
            raise
        return u.reg_read(UC_ARM_REG_R0)
    def ingest(self):
        self.call('of_scan_flat_dt',self.sym['early_init_dt_scan_chosen'],self.sym['boot_command_line'])
        self.call('parse_early_param')
        return bytes(self.arm.mem_read(self.sym['boot_command_line'],1024)).split(b'\0')[0]
    def flags(self):
        return tuple(self.arm.mem_read(self.sym[key],1)[0]
                     for key in ('log_arg','bad_args','dbg_arg','claimed'))
    def reserve(self):
        self.call('e470s_diag_reserve')
        return self.flags()[3]
    def start(self,magic=MAGIC,pos=0):
        self.arm.mem_write(RING,struct.pack('<II',magic,pos))
        self.call('e470s_diag_init')
        return bytes(self.arm.mem_read(RING,SIZE+8))

print('Flags in order: log_arg bad_args dbg_arg claimed')
bootlog=recent.splitlines()[184].split(b'cmdline: ',1)[1].split(b'Updating device tree:',1)[0]
assert TOKEN in bootlog and DEBUG in bootlog
ref=trees[(0x7e015201,3)]
def run(name, args=PASSARGS, dt=ref, start=0, magic=MAGIC, fail=None, conflict=None, hole=None, success=False, reserve=True):
    a=Arm(dt,args,fail)
    if dt is not None:
        parsed=a.ingest()
        assert parsed==(args or b'')[:1023]
    else:
        a.arm.mem_write(symbols['boot_command_line'],args+b'\0')
        a.call('parse_early_param')
    assert a.call('memblock_add',0,0x40000000)==0
    for kind,where in (('memblock_reserve',conflict),('memblock_remove',hole)):
        if where:
            assert a.call(kind,*where)==0
    if reserve:
        a.reserve()
    flags=a.flags()
    if fail=='memblock_remove':
        assert not a.call('memblock_is_region_reserved',ADDR,envelope)
    if flags[3]:
        assert not a.call('memblock_is_region_memory',ADDR,envelope)
        assert a.call('memblock_is_region_reserved',ADDR,envelope)
        assert not a.call('pfn_valid',ADDR>>12)
        assert not a.call('pfn_valid',(ADDR+envelope-1)>>12)
        assert a.call('pfn_valid',(ADDR+envelope)>>12)
    before=a.arm.mem_read(RING,8)
    assert bytes(before)==bytes(8)
    # The last page includes the start of sec_dbg. Do not touch those bytes.
    sentinel=b'guard'*256
    a.arm.mem_write(RING+8+SIZE,sentinel)
    raw=a.start(magic,start)
    assert bytes(a.arm.mem_read(RING+8+SIZE,len(sentinel)))==sentinel
    cursor=struct.unpack_from('<I',raw,4)[0]
    expected=b'\nE470D1 %s id=%08x BEGIN rc=0\n'%(release,start)
    if slots:
        expected+=b'\nE470D1 %s id=%08x PANIC_REG rc=0\n'%(release,start)
    if success:
        assert cursor==start+len(expected)
        assert (raw[8:]*2)[start%SIZE:start%SIZE+len(expected)]==expected
        assert a.calls['atomic_notifier_chain_register']==1
    else:
        assert cursor==start and b'E470D1' not in raw
    assert struct.unpack_from('<I',raw)[0]==magic
    assert a.calls['__arm_ioremap']==int(bool(flags[3]))
    assert a.calls['atomic_notifier_chain_register']==int(bool(flags[3]) and fail!='map' and magic==MAGIC)
    print(name, ''.join(map(str,flags)),cursor-start,'bytes',flush=True)
    return raw
for (chip,rev),dt in trees.items():
    run(f'{chip:x}/r{rev:02d}',dt=dt,success=True)
run('as packed, chosen empty',None)
run('header only',header)
run('recovery args in a synthetic normal /chosen',bootlog,success=True)
run('log only',TOKEN)
run('dbg only',DEBUG)
run('duplicate',PASSARGS+b' '+TOKEN)
run('duplicate dbg',PASSARGS+b' '+DEBUG)
run('log alternative spelling',PASSARGS.replace(b'0x100000@',b'1M@'))
run('dbg wrong address',PASSARGS.replace(b'@0x10100008',b'@0x10100000'))
run('null argument',b'sec_log '+DEBUG)
run('cmdline truncated',b'X'*995+b' '+TOKEN+b' '+DEBUG)
run('ATAG-like parsed args no FDT',dt=None)
run('wrong compatible',dt=ref.replace(b'samsung,jactivelteskt',b'samsung,xactivelteskt'))
run('synthetic DT rev 6',dt=ref.replace(struct.pack('>III',0x7e015201,3,0),struct.pack('>III',0x7e015201,6,0)))
run('memory hole last page',hole=(0x10100000,4096))
run('reserved first page',conflict=(ADDR,4096))
run('reserved next byte after log',conflict=(0x10100008,1))
run('reserved just past envelope',conflict=(ADDR+envelope,4096),success=True)
if not gap:
    run('reserved inside sec_dbg',conflict=(0x10101000,4096))
    run('reserved last padding byte',conflict=(0x101fffff,1))
    run('hole in final padding page',hole=(0x101ff000,4096))
run('reserve failure',fail='memblock_reserve')
run('remove failure and rollback',fail='memblock_remove')
run('no reserve called',reserve=False)
run('mapping failure',fail='map')
run('both addresses valid but BEGIN would overflow cursor', start=0xfffffffe)
run('bad magic',magic=0)
run('cursor saturation',start=0xffffffff)
run('ring wrap',start=SIZE-14,success=True)
raw=run('existing cursor',start=len(recent),success=True)
first=run('fresh cursor',success=True)
def readcase(name,raw,want):
    got=recovered(recovery,bytes(raw))
    assert got==want
    print(name,'bytes',len(got),'marker',b'E470D1' in got,'matches expected',got==want,flush=True)
def make_ring(data,pos=None,tail=b''):
    return struct.pack('<II',MAGIC,len(data) if pos is None else pos)+(data+tail).ljust(SIZE,b'\0')
marker=first[8:8+struct.unpack_from('<I',first,4)[0]]
assert marker.endswith(b'PANIC_REG rc=0\n' if slots else b'BEGIN rc=0\n')
readcase('LK only',make_ring(recent),recent)
readcase('BEGIN before LK',make_ring(marker+recent),marker+recent)
readcase('old marker beyond reset cursor',make_ring(recent,tail=marker),recent)
readcase('LK before BEGIN',raw[:8]+recent+raw[8+len(recent):],recent+raw[8+len(recent):8+len(recent)+len(marker)])
readcase('prior TWRP snapshot + BEGIN + LK',make_ring(prior+marker+recent),(prior+marker+recent)[-524288:])
readcase('cursor = ring size + 7586',make_ring(recent,pos=SIZE+len(recent)),bytes(524288-len(recent))+recent)
assert recovered(recovery,b'BAD!'+make_ring(recent)[4:],True)==b''
print('PASS: invalid magic branches away from copy')

if opt.normal_log:
    # Replay only the visible prefix. LK truncates the log line and we
    # cannot recover its actual in-memory FDT from this capture.
    field = receive(opt.normal_log, 'fb2d0dc61d2438eca31c4b02c89901c8dd8d878b4cffe531933bb2462a6aa151')
    assert len(field) == 170534 and b'E470D1' not in field and b'3.10.84' not in field
    lines = field.splitlines(keepends=True)
    assert len(lines) == 2960 and field.count(b'boot_mode = 0,') == 5
    prefixes = set()
    for i in range(1797, 2767, 194):
        lk = b''.join(lines[i:i+194])
        assert b'boot_mode = 0,' in lk and b'RUSTPROOF : Disable uart.' in lk
        assert b'Updating device tree: done' in lk and lk.endswith(b'Booting Linux\n')
        assert b'Loading boot image (9660416): done' in lk
        assert b'ramdisk @ 0x2000000 (2275852)' in lk
        assert b'sbl1_ddr_init' in lines[i+194]
        assert b'pmic_warmreset_reason :: [0xa0]' in b''.join(lines[i+194:i+349])
        prefix = lk.split(b'cmdline: ', 1)[1].split(b'Updating device tree:', 1)[0]
        assert len(prefix) == 246 and prefix.startswith(header + b' ')
        assert prefix.split().count(TOKEN) == prefix.split().count(DEBUG) == 1
        prefixes.add(prefix)
        print('normal LK lines', i+1, i+194, 'UART disabled, DT update, next SBL')
    assert len(prefixes) == 1
    pos = len(b''.join(lines[:2767]))
    for key, dt in trees.items():
        raw = run(str(key)+' normal LK prefix', prefix, dt=dt, start=pos, success=True)
        cursor = struct.unpack_from('<I', raw, 4)[0]
        injected = raw[8+pos:8+cursor]
        simulated = field[:pos] + injected + field[pos:]
        readcase(str(key)+' simulated insertion', make_ring(simulated), simulated)
    readcase('captured data without insertion', make_ring(field), field)
    print('PASS normal LK visible prefix, simulated BEGIN and recovery snapshot')


def model_tree(dt, args, ramdisk, mb):
    """LK inputs are modeled. The actual in-memory tree was not captured."""
    h=struct.unpack_from('>10I',dt)
    assert Tree(dt).nodes['/memory']['reg']==bytes(8)
    # Locate the empty reg property only within the memory node.
    start=dt.index(b'\0\0\0\1memory\0\0')
    prop=struct.pack('>III',3,8,dt[h[3]:h[3]+h[8]].index(b'reg\0'))+bytes(8)
    pos=dt.index(prop,start,start+128)+12
    reg=struct.pack('>II',0,mb<<20)
    result=with_args(dt[:pos]+reg+dt[pos+8:],args,len(ramdisk))
    assert Tree(result).nodes['/memory']['reg']==reg
    return result


def stored(a,key):
    return struct.unpack('<I',a.arm.mem_read(a.sym[key],4))[0]


def check_paging(a,dt,args,ramdisk,mb,unclaimed=False):
    """Run setup_arch to bootmem_init, inspecting the generated L1 table.

    Unicorn runs on a flat virtual backing here, separate from zImage entry.
    Record the first allocation touch with no section while still supplying
    test RAM so the old path can finish building its table for comparison.
    """
    from unicorn import UC_HOOK_MEM_UNMAPPED
    from unicorn.arm_const import UC_ARM_REG_CPSR
    from check_arm_entry import MIDR
    x,u=a.sym,a.arm
    u.reg_write(UC_ARM_REG_CPSR,0xd3)
    u.mem_write(DT,model_tree(dt,args,ramdisk,mb))
    a.put('__atags_pointer',DT-0xc0000000)
    a.put('processor_id',MIDR)
    a.put('__machine_arch_type',0xffffffff)
    # Keep the synthetic CPU stack away from the lowmem hole under test.
    u.reg_write(UC_ARM_REG_SP,0xc1c00000-32)
    u.reg_write(UC_ARM_REG_R0,0xc1bf8000)
    u.reg_write(UC_ARM_REG_LR,STOP)
    calls=[]
    def visit(cpu,pc,size,name):
        if isinstance(name,int):
            cpu.reg_write(UC_ARM_REG_R0+name,MIDR)
            cpu.reg_write(UC_ARM_REG_PC,pc+4)
        else:
            calls.append(name)
    order=['lookup_processor_type','cpu_init','setup_machine_fdt','parse_early_param',
           'arm_memblock_init','msm_8974_reserve']
    if not a.legacy:
        order.append('early_init_fdt_scan_reserved_mem')
    order.append('dma_contiguous_reserve')
    if not a.legacy:
        order.append('e470s_diag_reserve')
    order+=['paging_init','dma_contiguous_remap','msm8974_map_io']
    for name in order:
        u.hook_add(UC_HOOK_CODE,visit,name,begin=x[name],end=x[name])
    # Replace only MRC p15,0,Rt,c0,c0,0 in the inlined setup_processor.
    for pc in range(x['setup_arch'],x['setup_arch']+0x470,4):
        ins=struct.unpack('<I',u.mem_read(pc,4))[0]
        if (ins & 0xffff0fff)==0xee100f10:
            u.hook_add(UC_HOOK_CODE,visit,(ins>>12)&15,begin=pc,end=pc)
    def desc(va):
        return struct.unpack('<I',u.mem_read(x['swapper_pg_dir']+4*(va>>20),4))[0]
    touches=[]
    def page(cpu,access,va,size,value,unused):
        if not 0xc2000000<=va<0xc0000000+stored(a,'arm_lowmem_limit'):
            return False
        touches.append((va,desc(va),cpu.reg_read(UC_ARM_REG_PC)))
        cpu.mem_map(va&~0xffff,65536)
        return True
    hook=u.hook_add(UC_HOOK_MEM_UNMAPPED,page)
    u.emu_start(x['setup_arch'],x['bootmem_init'],timeout=30000000)
    u.hook_del(hook)
    pc=u.reg_read(UC_ARM_REG_PC)
    assert pc==x['bootmem_init'] and calls==order,(hex(pc),calls)
    assert stored(a,'machine_desc')==x['__mach_desc_MSM8974_DT']
    assert stored(a,'initial_boot_params')==DT
    assert stored(a,'phys_initrd_size')==len(ramdisk)
    assert bytes(u.mem_read(x['boot_command_line'],len(args)+1))==args+b'\0'
    assert touches and x['__memzero']<=touches[0][2]<x['__memzero']+0x80
    if unclaimed:
        assert a.flags()==(0,0,0,0) and not a.rejected
        assert all(desc(v)&0xfff00003==(v-0xc0000000)|2
                   for v in (0xd0000000,0xd0100000,0xd0200000))
        assert all(d&3 for _,d,_ in touches)
        print('PASS same ARM image without LK log arguments, mapping intact, recorder disabled')
        return
    if a.legacy:
        assert stored(a,'sec_log_save_size')==0
    else:
        assert a.flags()==(1,0,1,1)
    assert touches and desc(0xd0000000)==desc(0xd0100000)==0
    bad=not a.legacy and gap
    if bad:
        assert a.rejected==[(0x10101000,0xd0101000)],a.rejected
        assert desc(0xd0200000)==0 and not touches[0][1],touches[0]
    else:
        assert not a.rejected and desc(0xd0200000)&0xfff00003==0x10200002
        assert all(d&3 for _,d,_ in touches),touches
    va,d,pc=touches[0]
    print('PASS', '3.4' if a.legacy else release.decode(),mb,'MiB',
          'rejected=10101000/d0101000' if bad else 'aligned',
          f'D0200000={desc(0xd0200000):08x} first-touch={va:08x} L1={d:08x} PC={pc:08x}')


def prepare_memory(a,dt,args,ramdisk,mb=1024,conflict=False):
    # Let the linked OF scanner discover the test RAM and select the board.
    assert not stored(a,'initial_boot_params')
    a.arm.mem_write(DT,model_tree(dt,args,ramdisk,mb))
    md=a.call('setup_machine_fdt',DT-0xc0000000)
    assert md==a.sym['__mach_desc_MSM8974_DT'] and stored(a,'initial_boot_params')==DT
    assert bytes(a.arm.mem_read(a.sym['boot_command_line'],len(args)+1))==args+b'\0'
    assert (stored(a,'phys_initrd_start'),stored(a,'phys_initrd_size'))==(0x2000000,len(ramdisk))
    a.call('parse_early_param')
    assert a.call('memblock_is_region_memory',ADDR,envelope)==1
    if conflict:
        assert not a.call('memblock_reserve',ADDR+envelope-4096,4096)
    a.call('sanity_check_meminfo')
    a.call('arm_memblock_init',md)
    assert stored(a,'phys_initrd_size')==len(ramdisk)
    assert a.call('memblock_is_region_reserved',0x2000000,len(ramdisk))
    assert a.call('memblock_is_region_reserved',DT-0xc0000000,4096)
    if conflict:
        assert not a.flags()[3] and a.call('memblock_is_memory',ADDR)
    else:
        assert not a.call('memblock_is_memory',ADDR)
        assert not a.call('memblock_is_memory',ADDR+SIZE)
        assert a.flags()==(1,0,1,1)
        assert a.call('memblock_is_region_reserved',ADDR,envelope)
        assert not a.call('pfn_valid',ADDR>>12)
        assert not a.call('pfn_valid',(ADDR+envelope-1)>>12)
        assert a.call('pfn_valid',(ADDR+envelope)>>12)


def check_leeg(args,field):
    from check_arm_entry import inflate
    syms={k:int(v,16) for v,_,k in
          (l.split(maxsplit=2) for l in (opt.leeg_build/'System.map').read_text().splitlines())}
    z,ramdisk,_,_=parts(rollback)
    binary=inflate(z,False)
    assert binary==(opt.leeg_build/'arch/arm/boot/Image').read_bytes()
    slot=syms['__initcall_printk_remap_nocache6']
    assert syms['__initcall6_start']<=slot<syms['__initcall7_start']
    assert struct.unpack_from('<I',binary,slot-syms['_text'])[0]==syms['printk_remap_nocache']
    for key,dt in release_dtbs(rollback).items():
        a=Arm(None,None,legacy=(syms,binary))
        check_paging(a,dt,args,ramdisk,1024)
        # 3.4 uses a normal __setup parameter, followed by a device initcall.
        a.arm.mem_write(STACK-4096,TOKEN.split(b'=')[1]+b'\0')
        assert a.call('sec_log_setup',STACK-4096)==1
        assert stored(a,'sec_log_save_size')==SIZE and stored(a,'sec_log_reserve_base')==ADDR
        a.arm.mem_write(RING+4088,struct.pack('<II',MAGIC,len(field))+field)
        assert not a.call('printk_remap_nocache')
        assert stored(a,'last_kmsg_size')==len(field)
        assert a.arm.mem_read(stored(a,'last_kmsg_buffer'),len(field))==field
        print(f'PASS LeeG {key[0]:x}/r{key[1]:02} memory hole, __setup, device initcall copy',len(field))


def linked_checkpoints(a,check):
    """Execute the linked call sites, substituting IRQ and timer hardware."""
    start=symbols['start_kernel']
    calls=[]
    for pc in range(start,start+0x380,4):
        ins=word(pc)
        if ins>>24==0xeb:
            offset=(ins&0xffffff)
            if offset&0x800000:
                offset-=0x1000000
            calls.append((pc,pc+8+4*offset))
    def where(name):
        return [pc for pc,dst in calls if dst==symbols[name]]
    pre,=where('e470s_diag_pre_irq')
    irq,=where('init_IRQ')
    timer,=where('time_init')
    irq_done,time_done=where('e470s_diag_mark')
    end,=where('sched_clock_postinit')
    assert where('vmalloc_init')[0]<where('early_irq_init')[0]<pre<irq<irq_done<timer<time_done<end
    # Replace only non-recorder calls in this short start_kernel sequence.
    # Real GIC, timer interrupts, scheduling and timekeeping are out of scope.
    u=a.arm
    for pc,dst in calls:
        if pre<=pc<end and pc not in (pre,irq_done,time_done):
            assert dst not in a.hooks
            a.hooks[dst]='peripheral'
            u.hook_add(UC_HOOK_CODE,a.hook,begin=dst,end=dst)
    u.reg_write(UC_ARM_REG_SP,0xc1c00000-32)
    pos=pre
    for stop,label in ((pre+4,b'PRE_IRQ'),(irq_done+4,b'IRQ_DONE'),(time_done+4,b'TIME_DONE')):
        u.emu_start(pos,stop,timeout=3000000)
        assert u.reg_read(UC_ARM_REG_PC)==stop
        check(label)
        pos=stop


def check_trace(args,field,cut):
    trace='e470s_diag_pre_irq' in symbols
    assert trace==release.endswith((b'boot5',b'boot6'))
    # Counterfactual, in memory only. No log arguments means no RAM exclusion.
    check_paging(Arm(None,None),ref,header,rd,1024,unclaimed=True)
    for key,dt in trees.items():
        a=Arm(None,None,full_map=True)
        check_paging(a,dt,args,rd,2048 if key[0]==0xb8015201 else 1024)
        if gap:
            # The old kernel's L1 table was incomplete. Do not simulate
            # initcall reachability by continuing on flat virtual backing.
            continue
        a.arm.mem_write(RING,make_ring(field[:cut]))
        guard=b'untouched'*128
        a.arm.mem_write(RING+8+SIZE,guard)
        seen=b''
        def check(label):
            nonlocal seen
            seen+=b'\nE470D1 %s id=%08x %s rc=0\n'%(release,cut,label)
            if slots and label==b'BEGIN':
                seen+=b'\nE470D1 %s id=%08x PANIC_REG rc=0\n'%(release,cut)
            want=field[:cut]+seen
            assert a.arm.mem_read(RING,8+len(want))==struct.pack('<II',MAGIC,len(want))+want
            assert a.arm.mem_read(RING+8+SIZE,len(guard))==guard
            assert a.calls['get_vm_area_caller']==a.calls['ioremap_page_range']==1
            assert a.calls['atomic_notifier_chain_register']==int(label==b'BEGIN')
            # Simulate an interruption after each separate marker and append
            # the observed LK shutdown and recovery tail to a copied snapshot.
            sample=want+field[cut:]
            assert recovered(recovery,make_ring(sample))==sample
        linked_checkpoints(a,check)
        a.call('e470s_diag_init')
        check(b'BEGIN')
        print(f'PASS {release.decode()} {key[0]:x}/r{key[1]:02} FDT, ARM memblock, ioremap guards, '
              f'{seen.count(b"E470D1")} recovery checkpoints')
    if not trace or gap:
        return
    for failure in ('map','pte','magic','conflict','no-fdt','no-args'):
        a=Arm(None,None,fail=failure,full_map=True)
        if failure=='no-fdt':
            a.arm.mem_write(DT,struct.pack('<II',5,0x54410001))
            assert a.call('setup_machine_fdt',DT-0xc0000000)==0
            assert not stored(a,'initial_boot_params')
            a.reserve()
        elif failure=='no-args':
            a.arm.mem_write(DT,model_tree(ref,header,rd,1024))
            a.call('setup_machine_fdt',DT-0xc0000000)
            a.call('parse_early_param')
            assert not a.reserve()
        else:
            prepare_memory(a,ref,args,rd,conflict=failure=='conflict')
        bad=make_ring(field[:cut])
        if failure=='magic':
            bad=b'BAD!'+bad[4:]
        a.arm.mem_write(RING,bad)
        a.call('e470s_diag_pre_irq')
        a.call('e470s_diag_mark',18,0)
        a.call('e470s_diag_mark',19,0)
        assert a.arm.mem_read(RING,len(bad))==bad and not stored(a,'ring')
        assert a.calls['vunmap']==int(failure=='pte')
        assert a.calls['__arm_iounmap']==int(failure=='magic')
        assert not a.calls['atomic_notifier_chain_register']
        a.fail=None
        a.arm.mem_write(RING,make_ring(field[:cut]))
        a.call('e470s_diag_init')
        raw=bytes(a.arm.mem_read(RING,SIZE+8))
        assert raw[8:8+cut]==field[:cut]
        if failure in ('map','pte','magic'):
            assert a.calls['get_vm_area_caller']==2 and a.calls['atomic_notifier_chain_register']==1
            assert raw[8+cut:].startswith(b'\nE470D1 %s id=%08x BEGIN rc=0\n'%(release,cut))
        else:
            assert not a.calls['get_vm_area_caller'] and not a.calls['atomic_notifier_chain_register']
            assert b'E470D1' not in raw
        print('PASS no early writes and guarded initcall',failure)


if opt.boot4_log:
    capture=receive(opt.boot4_log,'46fa202060750ca7d568943796216968d5c1dc95b48cd3ddcb91a555e1da5b70')
    lines=capture.splitlines(keepends=True)
    assert len(capture)==16408 and len(lines)==425 and b'E470D1' not in capture
    assert lines[192]==b'Booting Linux\n' and b'sbl1_ddr_init' in lines[193]
    assert lines[231]==b'Going down for shutdown.\n' and b'sbl1_ddr_init' in lines[232]
    assert b'boot_mode = 3,' in lines[385] and b'RECOVERY BOOTING' in lines[389]
    assert recovered(recovery,make_ring(capture))==capture
    cmd=capture.split(b'cmdline: ',1)[1].split(b'Updating device tree:',1)[0]
    assert len(cmd)==246 and cmd.split().count(TOKEN)==cmd.split().count(DEBUG)==1
    if opt.leeg_build:
        check_leeg(cmd,capture)
    check_trace(cmd,capture,len(b''.join(lines[:193])))

if opt.boot5_log:
    from check_boot6 import check
    assert slots
    capture=receive(opt.boot5_log,'adb50db02156196e433694d6515e1c6a8f612f57a5bfcdd92ea21fc1fc763bb7')
    check(Arm, trees, symbols, word, out, capture, opt.slot_table, RING, SIZE,
          make_ring, lambda raw: recovered(recovery, raw))
