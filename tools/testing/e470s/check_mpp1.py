#!/usr/bin/env python3
"""Verify the one-property BOOT6A trial and replay the linked SPMI container filter."""
import argparse
from pathlib import Path
import struct

from unicorn import Uc, UC_ARCH_ARM, UC_MODE_ARM, UC_HOOK_CODE
from unicorn.arm_const import UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_SP, UC_ARM_REG_LR, UC_ARM_REG_PC
from check_arm_entry import parts, execute, inflate, sha
from check_driver_image import Tree, cells
from pack_magma import pack

BOOT6 = '9f15247293b80e064ac8daef3a46c5a3606f9bd5d3a919956deb88d4ad746c47'
STOCK = 'c033d6cfdcf75597ec8f4be83e49949d3116012af12fd7aacd200c175821115f'
RD1 = '29f452723f2a6406c866a5993b069052d59ee9a8cb80ee04448709d666174e2c'


def node(tree):
    parent, = [p for p,v in tree.nodes.items() if v.get('label') == b'pm8941-mpp\0']
    assert 'spmi-dev-container' in tree.nodes[parent]
    assert tree.nodes[parent]['compatible'] == b'qcom,qpnp-pin\0'
    tree.active(parent)
    path = parent+'/mpp@a000'
    assert cells(tree.nodes[path]['qcom,pin-num']) == (1,)
    assert cells(tree.nodes[path]['reg']) == (0xa000, 0x100)
    return parent, path


def members(t, root):
    return [(p, v) for p,v in t.nodes.items() if p.rpartition('/')[0] == root]


def spmi(image, syms, tree):
    # Use the released ARMv7 struct layouts. Feed the packed child order and
    # status strings. Run the linked count and population decisions, with
    # child traversal, locks, allocation and resource translation substituted.
    u = Uc(UC_ARCH_ARM, UC_MODE_ARM)
    u.mem_map(0xc0000000, 0x2000000)
    u.mem_write(syms['_text'], image)
    u.mem_map(0x100000, 0x20000)
    parent = 0x101000
    info = 0x102000
    store = 0x103000
    root, _ = node(tree)
    children = members(tree, root)
    ptrs = [0x104000+0x100*i for i in range(len(children))]
    pins = {}
    for addr, (_, v) in zip(ptrs, children):
        pins[addr] = cells(v['qcom,pin-num'])[0]
        if 'status' in v:
            raw = v['status']
            assert 0 < len(raw) < 64
            u.mem_write(addr+16, struct.pack('<I', addr+64))
            u.mem_write(addr+64, struct.pack('<4I', addr+96,len(raw),addr+128,0))
            u.mem_write(addr+96, b'status\0')
            u.mem_write(addr+128, raw)
    nxt = dict(zip([0]+ptrs, ptrs+[0]))
    sizes, selected = [], []
    sums, = [k for k in syms if k.startswith('of_spmi_sum_resources')]
    finished = []
    def stub(uc, pc, length, name):
        a, b = uc.reg_read(UC_ARM_REG_R0), uc.reg_read(UC_ARM_REG_R1)
        ret = 0
        if name == 'of_get_next_child':
            assert a == parent
            ret = nxt[b]
        elif name == '__kmalloc':
            sizes.append(a)
            ret = store
        elif name == sums:
            item, = struct.unpack('<I', uc.mem_read(a,4))
            if item == parent:
                finished.append(True)
                uc.emu_stop()
                return
            selected.append(pins[item])
        uc.reg_write(UC_ARM_REG_R0, ret)
        uc.reg_write(UC_ARM_REG_PC, uc.reg_read(UC_ARM_REG_LR))
    for fn in ('_raw_spin_lock_irqsave', '_raw_spin_unlock_irqrestore',
               'of_get_next_child', '__kmalloc', sums, 'of_property_read_string',
               'of_spmi_populate_resources.isra.4'):
        u.hook_add(UC_HOOK_CODE, stub, fn, begin=syms[fn], end=syms[fn])
    u.reg_write(UC_ARM_REG_SP, 0x11f000)
    u.reg_write(UC_ARM_REG_R0, info)
    u.reg_write(UC_ARM_REG_R1, parent)
    u.emu_start(syms['of_spmi_walk_dev_container'], 0, count=300000)
    assert finished and sizes == [len(selected)*16], (finished, sizes, selected)
    assert [pins[struct.unpack('<I', u.mem_read(store+16*i+8,4))[0]]
            for i in range(len(selected))] == selected
    return selected


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    for arg in ('control','stock','trial','build'):
        ap.add_argument(arg, type=Path)
    args = ap.parse_args()
    old, stock, trial = (p.read_bytes() for p in (args.control,args.stock,args.trial))
    assert sha(old)==BOOT6 and sha(stock)==STOCK
    assert pack(old, args.build)==trial and len(trial)<=20971520
    z, rd, before = parts(old)
    _, _, known = parts(stock)
    z2, rd2, after = parts(trial)
    assert z==z2 and rd==rd2 and sha(rd)==RD1
    assert old[:40]==trial[:40] and old[44:576]==trial[44:576]
    assert old[596:2048]==trial[596:2048] and trial.endswith(b'SEANDROIDENFORCE')
    syms = {name:int(addr,16) for addr,_,name in
            (l.split(maxsplit=2) for l in (args.build/'System.map').read_text().splitlines())}
    image = inflate(z,True)
    assert image==(args.build/'arch/arm/boot/Image').read_bytes()
    pos = syms['__initcall_start'] + (0x17b-1)*4 - syms['_text']
    assert struct.unpack_from('<I',image,pos)[0] == syms['qpnp_pin_init']
    for key in sorted(before):
        ref, prev, now = (Tree(x[key]) for x in (known,before,after))
        root, path = node(now)
        assert node(prev)==(root,path)
        assert ref.nodes[node(ref)[1]]['status']==b'disabled\0'
        assert 'status' not in prev.nodes[path]
        prev.nodes[path]['status'] = b'disabled\0'
        assert prev.nodes == now.nodes
        # No consumer may reference PM8941 MPP1. Keep all other controllers
        # (especially PM8841 MPP1) and all GPIO indices exactly as packed.
        handle = now.nodes[root].get('phandle')
        if handle:
            for name,props in now.nodes.items():
                for prop,v in props.items():
                    if 'gpio' in prop:
                        assert handle+b'\0\0\0\1' not in v, (name,prop)
        original = spmi(image,syms,Tree(before[key]))
        active = spmi(image,syms,now)
        assert original==list(range(1,9)) and active==original[1:]
        assert [cells(v['qcom,pin-num'])[0] for _,v in members(ref,node(ref)[0])
                if v.get('status',b'okay\0') in (b'okay\0',b'ok\0')]==active
        print('PASS', hex(key[0]),key[1],'one DT property, PM8941 MPP ARM filter',original,'->',active,flush=True)
        execute(z,rd,after[key],image,'unmapped' if key[1]==0 else 'busy')
    print('PASS unchanged BOOT6 zImage, RD1, slot 17b and four QCDT entries',sha(trial))


if __name__ == '__main__':
    if not __debug__:
        raise RuntimeError('assertions required')
    main()
