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
opt = parser.parse_args()
out = opt.build
release = (out/'include/config/kernel.release').read_bytes().strip()
assert release in (b'3.10.84-e470s-dsi-boot2', b'3.10.84-e470s-dsi-boot3', b'3.10.84-e470s-dsi-boot4')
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
def with_args(raw,args):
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
    result=bytearray(data[:loc]+prop+data[loc:strings+h[8]]+b'bootargs\0')
    h[1]=len(result)
    h[3]+=len(prop)
    h[8]+=9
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
    def __init__(self,dt,args,fail=None):
        self.calls=Counter()
        self.arm=u=Uc(UC_ARCH_ARM, UC_MODE_ARM)
        u.mem_map(0xc0000000,0x2000000)
        u.mem_map(RING,0x102000)
        u.mem_map(STOP,0x100000)
        u.mem_write(symbols['_text'],image)
        if dt is not None:
            u.mem_write(DT,with_args(dt,args))
            self.put('initial_boot_params',DT)
        self.fail=fail
        self.hooks={}
        for name in ('__arm_ioremap','__arm_iounmap','uncached_logk','_raw_spin_lock_irqsave',
                     '_raw_spin_unlock_irqrestore','atomic_notifier_chain_register','printk','panic','__stack_chk_fail'):
            self.hooks[symbols[name]]=name
        if fail in ('memblock_reserve','memblock_remove'):
            self.hooks[symbols[fail]]=fail
        for pc in self.hooks:
            u.hook_add(UC_HOOK_CODE,self.hook,begin=pc,end=pc)
    def hook(self,u,pc,size,userdata):
        name=self.hooks[pc]
        self.calls[name]+=1
        ret=0
        if name=='__arm_ioremap':
            assert u.reg_read(UC_ARM_REG_R0)==ADDR and u.reg_read(UC_ARM_REG_R1)==SIZE+8
            ret=0 if self.fail=='map' else RING
        if name in ('panic','__stack_chk_fail'):
            raise RuntimeError(name)
        if name in ('memblock_reserve','memblock_remove'):
            ret=0xfffffff4
        u.reg_write(UC_ARM_REG_R0,ret)
        u.reg_write(UC_ARM_REG_PC,u.reg_read(UC_ARM_REG_LR))
    def put(self,key,value):
        self.arm.mem_write(symbols[key],struct.pack('<I',value))
    def call(self,name,*args):
        u=self.arm
        u.reg_write(UC_ARM_REG_SP,STACK-32)
        u.reg_write(UC_ARM_REG_LR,STOP)
        for i,val in enumerate(args):
            u.reg_write(UC_ARM_REG_R0+i,val)
        try:
            u.emu_start(symbols[name],STOP,count=18000000)
            assert u.reg_read(UC_ARM_REG_PC)==STOP
        except Exception:
            pc=u.reg_read(UC_ARM_REG_PC)
            closest=max((v,k) for k,v in symbols.items() if v<=pc)
            print('failure',name,hex(pc),closest,hex(u.reg_read(UC_ARM_REG_LR)),self.calls,flush=True)
            raise
        return u.reg_read(UC_ARM_REG_R0)
    def ingest(self):
        self.call('of_scan_flat_dt',symbols['early_init_dt_scan_chosen'],symbols['boot_command_line'])
        self.call('parse_early_param')
        return bytes(self.arm.mem_read(symbols['boot_command_line'],1024)).split(b'\0')[0]
    def flags(self):
        return tuple(self.arm.mem_read(symbols[key],1)[0]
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
        assert not a.call('memblock_is_region_reserved',ADDR,0x101000)
    if flags[3]:
        assert not a.call('memblock_is_region_memory',ADDR,0x101000)
        assert a.call('memblock_is_region_reserved',ADDR,0x101000)
        assert not a.call('pfn_valid',ADDR>>12)
    before=a.arm.mem_read(RING,8)
    assert bytes(before)==bytes(8)
    # The last page includes the start of sec_dbg. Do not touch those bytes.
    sentinel=b'guard'*256
    a.arm.mem_write(RING+8+SIZE,sentinel)
    raw=a.start(magic,start)
    assert bytes(a.arm.mem_read(RING+8+SIZE,len(sentinel)))==sentinel
    cursor=struct.unpack_from('<I',raw,4)[0]
    expected=b'\nE470D1 %s id=%08x BEGIN rc=0\n'%(release,start)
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
run('reserved just past envelope',conflict=(0x10101000,4096),success=True)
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
assert marker.endswith(b'BEGIN rc=0\n')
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
