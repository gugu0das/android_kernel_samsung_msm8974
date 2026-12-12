#!/usr/bin/env python3
"""Run the board recorder on host memory and the supplied recovery reader in ARMv7."""
import argparse
import hashlib
import lzma
from pathlib import Path
import re
import struct
import subprocess
import tempfile

from unicorn import Uc, UC_ARCH_ARM, UC_MODE_ARM
from unicorn.arm_const import UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R3, UC_ARM_REG_R4, UC_ARM_REG_R5

ROOT = Path(__file__).resolve().parents[3]
SIZE = 1 << 20
LIMIT = SIZE // 2
PRELUDE = r'''
#include <assert.h>
#include <stdint.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <limits.h>
typedef uint32_t u32, __be32; typedef uint8_t u8;
#define __init
#define __initdata
#define __iomem
#define SECTION_SIZE (1UL << 20)
#define ALIGN(x,a) (((x)+(a)-1)&~((a)-1))
#define U32_MAX UINT32_MAX
#define BITS_PER_LONG 32
#define BUILD_BUG_ON(x) _Static_assert(!(x), "stage out of range")
#define UTS_RELEASE "3.10.84-e470s-test"
#define DEFINE_RAW_SPINLOCK(n) int n
#define early_param(n,f)
#define early_initcall(f)
#define be32_to_cpu(x) (x)
#define scnprintf snprintf
#define NOTIFY_DONE 0
#define MS_REMOUNT 1
#define MS_BIND 2
#define MS_MOVE 4
#define MS_SHARED 8
#define MS_PRIVATE 16
#define MS_SLAVE 32
#define MS_UNBINDABLE 64
static unsigned char buffer[0x101000+8192];
static void *initial_boot_params=buffer;
static int have_board=1,length=24,memory=1,conflict,resfail,rmfail,nomap,locks,allocs,removed;
static u32 ids[]={0x7e015201,0,0,0xb8015201,0,0};
struct notifier_block {int (*notifier_call)(struct notifier_block *,unsigned long,void *);};
static int panic_notifier_list;
#define atomic_notifier_chain_register(h,n) ((void)(h),(void)(n),0)
static int of_get_flat_dt_root(void){return 0;}
static int of_flat_dt_is_compatible(int r,const char *s){return !r && have_board && !strcmp(s,"samsung,jactivelteskt");}
static void *of_get_flat_dt_prop(int r,const char *s,int *len){*len=length;return ids;}
static void check_range(unsigned long b,unsigned long n){assert(b==0x10000000 && n==0x200000);}
static int memblock_is_region_memory(unsigned long b,unsigned long n){check_range(b,n);return memory;}
static int memblock_is_region_reserved(unsigned long b,unsigned long n){check_range(b,n);return conflict;}
static int memblock_reserve(unsigned long b,unsigned long n){check_range(b,n);assert(!allocs);allocs=!resfail;return resfail;}
static int memblock_remove(unsigned long b,unsigned long n){check_range(b,n);assert(allocs);removed=!rmfail;return rmfail;}
static int memblock_free(unsigned long b,unsigned long n){check_range(b,n);assert(allocs && !removed);allocs=0;return 0;}
static u8 *ioremap_nocache(unsigned long b,unsigned long n){assert(b==0x10000000 && n==0x100008 && removed);return nomap?NULL:buffer+4096;}
static void iounmap(void *p){assert(p==buffer+4096);}
static u32 readl_relaxed(u8 *p){u32 v;memcpy(&v,p,4);return v;}
static void writel_relaxed(u32 v,u8 *p){assert(p==buffer+4100 && locks);memcpy(p,&v,4);}
static void writeb_relaxed(u8 v,u8 *p){assert(p>=buffer+4104 && p<buffer+4104+0x100000 && locks);*p=v;}
#define wmb() ((void)0)
#define mb() ((void)0)
#define raw_spin_lock_irqsave(l,f) ((void)(l),(f)=0,assert(!locks++))
#define raw_spin_trylock_irqsave(l,f) ((void)(l),(f)=0,locks?0:++locks)
#define raw_spin_unlock_irqrestore(l,f) ((void)(l),(void)(f),assert(locks--==1))
static int test_bit(unsigned n,unsigned long *w){return !!(*w & (1UL<<n));}
static void __set_bit(unsigned n,unsigned long *w){*w|=1UL<<n;}
'''

MAIN = r'''
static void reset(void){
    int i;
    have_board=memory=1;initial_boot_params=buffer;
    conflict=resfail=rmfail=nomap=allocs=removed=locks=0;
    claimed=bad_args=log_arg=dbg_arg=false;ring=NULL;
    memset(seen,0,sizeof(seen));length=24;
    ids[0]=0x7e015201;ids[1]=0;ids[2]=0;
    memset(buffer,0x61,sizeof(buffer));
    for(i=0;i<2;i++)assert(!seen[i]);
}
static void setup(void){log_setup("0x100000@0x10000008");dbg_setup("0x80000@0x10100008");}
int main(int argc,char **argv){
    int i;u32 marker=LOG_MAGIC,pos;FILE *file;
    assert(argc==3);pos=(u32)strtoul(argv[1],NULL,0);
    for(i=0;i<14;i++){
        reset();if(i!=0)setup();
        switch(i){
        case 1: have_board=0;break; case 2:length=8;break; case 3:ids[0]=42;break;
        case 4:ids[1]=7;break; case 5:ids[2]=1;break;case 6:memory=0;break;
        case 7:conflict=1;break;case 8:resfail=1;break;case 9:rmfail=1;break;
        case 10:log_setup("0x100000@0x10000008");break;case 11:dbg_setup("wrong");break;
        case 12:initial_boot_params=NULL;break;case 13:log_setup(NULL);break;
        }
        e470s_diag_reserve();e470s_diag_init();assert(!claimed && !ring && !allocs);
    }
    reset();setup();e470s_diag_reserve();e470s_diag_init();assert(claimed && !ring);
    reset();setup();memcpy(buffer+4096,&marker,4);nomap=1;e470s_diag_reserve();
    e470s_diag_init();assert(!ring);
    reset();setup();ids[1]=ids[4]=3;
    memcpy(buffer+4096,&marker,4);memcpy(buffer+4100,&pos,4);
    e470s_diag_reserve();e470s_diag_init();assert(ring && claimed);
    u32 before=readl_relaxed(ring+4);
    locks=1;
    e470s_diag_mark(E470S_PANIC_ENTER,0);
    e470s_diag_step("BUSY",0);
    assert(!e470s_diag_slot(24,false,0));
    locks=0;
    assert(!e470s_diag_slot(0,false,0) && !e470s_diag_slot(1025,false,0));
    assert(readl_relaxed(ring+4)==before);
    for(i=1;i<=1024;i++){
        assert(e470s_diag_slot(i,false,0)==(pos!=UINT32_MAX));
        assert(e470s_diag_slot(i,true,INT_MIN)==(pos!=UINT32_MAX));
    }
    assert(readl_relaxed(ring+4)-before<=25*1024);
    e470s_diag_step("CPU_UP_RET",-110);
    e470s_diag_mark(E470S_MDP_TRY,0);
    e470s_diag_mark(E470S_MDP_DEFER,-517);
    e470s_diag_mark(E470S_MDP_RET,-22);
    e470s_diag_mark(E470S_MDP_RET,0);
    e470s_diag_mark(E470S_PANIC_ENTER,0);
    e470s_diag_mark(E470S_DSI_HOST,-12);e470s_diag_mark(E470S_DSI_HOST,0);
    e470s_diag_mark(E470S_PANEL,1); e470s_diag_mark(E470S_PANEL,1);
    e470s_diag_mark(E470S_SPLASH_WAIT,-110);e470s_diag_mark(E470S_SPLASH_WAIT,0);
    e470s_diag_mark(E470S_INIT_TRY,0);e470s_diag_mark(E470S_INIT_EXEC,0);
    e470s_diag_mount("/data",MS_BIND,0);e470s_diag_mount("/datastore",0,0);
    e470s_diag_mount("/data",0,-22);e470s_diag_mount("/data",0,0);
    locks=1;e470s_diag_panic(NULL,0,NULL);locks=0;
    assert(!test_bit(E470S_PANIC,seen));e470s_diag_panic(NULL,0,NULL);
    assert(readl_relaxed(buffer+4096)==LOG_MAGIC && !locks);
    for(i=0;i<4096;i++)assert(buffer[i]==0x61);
    for(i=4104+RING_SIZE;i<sizeof(buffer);i++)assert(buffer[i]==0x61);
    file=fopen(argv[2],"wb");assert(file);
    assert(fwrite(ring,1,RING_SIZE+8,file)==RING_SIZE+8);fclose(file);
    return 0;
}
'''


def extract_recovery(path):
    image = path.read_bytes()
    assert hashlib.sha256(image).hexdigest() == '38b1a2cb86ead00b307fe8a364ce0dd6e91a7ba0a39a031cff4d363fc9585f4a'
    size, = struct.unpack_from('<I', image, 8)
    page, = struct.unpack_from('<I', image, 36)
    zimage = image[page:page+size]
    for match in re.finditer(b'\xfd7zXZ\x00', zimage):
        try:
            kernel = lzma.LZMADecompressor(memlimit=256 << 20).decompress(
                zimage[match.start():], max_length=32 << 20)
        except lzma.LZMAError:
            continue
        if hashlib.sha256(kernel).hexdigest() == '43c866e182c805b794b9da06cafad5b8d58711aebe155d3a6844023590c03ebd':
            return kernel
    raise ValueError('known recovery kernel not found')


def recovered(kernel, raw, bad_magic=False):
    arm = Uc(UC_ARCH_ARM, UC_MODE_ARM)
    # Execute from the magic check through the actual recovery copy loop.
    for addr, length in [(0x1006000,4096),(0x2400000,4096),(0x3000000,0x102000),(0x4000000,LIMIT)]:
        arm.mem_map(addr,length)
    arm.mem_write(0x1006000,kernel[0x1006000:0x1007000])
    arm.mem_write(0x3000ff8,raw)
    data = 0x3001000
    state = 0x2400000
    for ofs,val in [(24,data),(28,data-4),(32,SIZE)]:
        arm.mem_write(state+ofs,struct.pack('<I',val))
    arm.reg_write(UC_ARM_REG_R4,state)
    arm.reg_write(UC_ARM_REG_R5,0x3000000)
    magic, = struct.unpack_from('<I', kernel, 0x1006830)
    assert magic == 0x4d474f4c
    arm.reg_write(UC_ARM_REG_R3,magic)
    if bad_magic:
        arm.emu_start(0x10066dc,0x1006784,count=20)
        assert arm.reg_read(UC_ARM_REG_PC)==0x1006784
        return b''
    arm.emu_start(0x10066dc,0x1006708,count=20)
    assert arm.reg_read(UC_ARM_REG_PC)==0x1006708
    length=arm.reg_read(UC_ARM_REG_R0)
    # Substitute only the recovery kmalloc call. The cap and all copy
    # instructions, including the ring mask, come from the recovery image.
    arm.reg_write(UC_ARM_REG_R0,0x4000000)
    arm.emu_start(0x100670c,0x1006768,count=length*12+40)
    assert arm.reg_read(UC_ARM_REG_PC)==0x1006768
    return bytes(arm.mem_read(0x4000000,length))


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('recovery',type=Path)
    kernel=extract_recovery(parser.parse_args().recovery)
    with tempfile.TemporaryDirectory() as temp:
        work=Path(temp)
        source=(ROOT/'drivers/soc/qcom/e470s_bootdiag.c').read_text()
        enum=(ROOT/'include/linux/e470s_bootdiag.h').read_text().split('enum e470s_stage {',1)[1].split('};',1)[0]
        (work/'test.c').write_text(PRELUDE+'\nenum e470s_stage {'+enum+'};\n'+
                                  re.sub(r'^#include.*$', '',source,flags=re.M)+MAIN)
        subprocess.run(['cc','-std=gnu99','-O2','-Wall','-Werror',str(work/'test.c'),'-o',str(work/'test')],check=True)
        for pos in (0,79,SIZE-36,SIZE+5,0xffffffff):
            subprocess.run([str(work/'test'),str(pos),str(work/'ring')],check=True)
            raw=(work/'ring').read_bytes()
            newpos,=struct.unpack_from('<I',raw,4)
            snap=recovered(kernel,raw)
            assert len(snap)==min(newpos,LIMIT)
            ring=raw[8:]
            assert snap==(ring+ring)[(newpos-len(snap))%SIZE:(newpos-len(snap))%SIZE+len(snap)]
            if pos==0xffffffff:
                assert newpos==pos and b'E470D1' not in snap
            else:
                assert snap.count(b'PANEL_REGISTER')==1 and snap.count(b'MOUNT_DATA')==2
                assert snap.count(b'PANIC_NOTIFY')==1 and snap.count(b'SPLASH_WAIT')==2
                assert snap.count(b'DSI_HOST')==2 and snap.index(b'DSI_HOST') < snap.index(b'PANEL_REGISTER')
                assert snap.index(b'BEGIN') < snap.index(b'PANIC_REG') < snap.index(b'INIT_EXEC')
                assert b'+001\n-001=-2147483648\n' in snap and b'+400\n-400=-2147483648\n' in snap
                assert b'BUSY' not in snap and b'CPU_UP_RET rc=-110' in snap
                assert snap.count(b'MDP_RET')==2 and snap.count(b'MDP_DEFER')==1
                assert snap.count(b'PANIC_ENTER')==1
        assert recovered(kernel,b'BAD!'+raw[4:],True)==b''
    print('PASS recorder guards, IRQ-safe notification, bounds, per-stage deduplication, wrap and cursor saturation')
    print('PASS supplied TWRP ARM reader: magic and real 512 KiB cap/copy loop; five position cases, invalid magic')


if __name__=='__main__':
    main()
