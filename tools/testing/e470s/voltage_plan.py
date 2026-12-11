#!/usr/bin/env python3
"""Inventory a packed board DTB; optionally print one offline, reversible candidate."""
import argparse
import csv
from pathlib import Path
import re
import subprocess
import sys


def cells(text):
    return [int(token, 0) for token in text.split()]


def triples(text):
    values = cells(text)
    if len(values) % 3:
        raise ValueError('unexpected DT table width')
    return list(zip(values[::3], values[1::3], values[2::3]))


def read_board(dtc, dtb):
    tree = subprocess.check_output([dtc,'-q','-I','dtb','-O','dts',dtb],text=True)
    board = re.search(r'model = "(Samsung JACTIVE rev[0-9.]+)"',tree)[1]
    plans = {key:triples(value) for key,value in re.findall(
        r'(qcom,speed\d+-pvs\d+-bin-v\d+) = <([^>]+)>;',tree)}
    clocks = dict((khz,(l2,bw)) for khz,l2,bw in triples(
        re.search(r'qcom,cpufreq-table = <([^>]+)>;',tree)[1]))
    rails = re.findall(r'compatible = "qcom,krait-regulator";([^}]+)',tree)
    if len(rails) != 4 or not plans:
        raise ValueError('unexpected CPU regulator topology or missing PVS tables')
    bounds = [(cells(re.search('regulator-min-microvolt = <([^>]+)>',r)[1])[0],
               cells(re.search('regulator-max-microvolt = <([^>]+)>',r)[1])[0]) for r in rails]
    return board, plans, clocks, max(v[0] for v in bounds),min(v[1] for v in bounds)


def propose(board, plans, clocks, rail_min, rail_max, evidence, kernel, freq, step):
    if step != 5000:
        raise ValueError('confirmed step must match the Krait LV/LDO 5000 uV driver step')
    if not re.search(r'^boot=1$',evidence,re.M) or f'model={board}\n' not in evidence:
        raise ValueError('require completed boot and matching board model')
    if not re.search(r'^release=3\.4\.113[^\n]*LeeG',evidence,re.M):
        raise ValueError('require E470S 3.4 LeeG boot')
    uptime = re.search(r'^uptime=([0-9.]+)',evidence,re.M)
    if not uptime or float(uptime[1]) < 300:
        raise ValueError('collect post-boot evidence after five minutes of settling')
    if re.search('Defaulting to 0|Safe voltage plan loaded|Unable to load voltage plan|user voltage table modified',kernel,re.I):
        raise ValueError('fallback or runtime table modification in kernel log')
    numbers = []
    for field in ('Speed bin','PVS bin','PVS version'):
        hits = set(re.findall(r'\b'+field+r': (\d+)\b',kernel))
        if len(hits) != 1:
            raise ValueError('missing or ambiguous fuse evidence: '+field)
        numbers.append(int(hits.pop()))
    name = 'qcom,speed%d-pvs%d-bin-v%d'%tuple(numbers)
    if name not in plans or 'table='+name+'\n' not in evidence:
        raise ValueError('selected table and fuse evidence disagree')
    available = re.search(r'^available=([0-9 ]+)$', evidence, re.M)
    if not available or freq not in [int(x) for x in available[1].split()]:
        raise ValueError('frequency absent from runtime policy')
    live = {int(k):int(v)*1000 for k,v in re.findall(r'^(\d+)mhz:\s+(\d+) mV\s*$',evidence,re.M)}
    rows = [(hz//1000,uv) for hz,uv,_ in plans[name] if hz]
    for khz,uv in rows:
        if khz in clocks and live.get(khz//1000) != uv:
            raise ValueError('runtime voltage table differs from raw board plan or is incomplete')
    for i,(khz,uv) in enumerate(rows):
        if khz == freq and khz in clocks:
            candidate = uv-step
            if uv % step or candidate < max(rail_min,600000) or uv > rail_max or (i and candidate < rows[i-1][1]):
                raise ValueError('no one-step candidate within table, regulator and interface limits')
            return name,khz,uv,candidate
    raise ValueError('requested frequency absent from selected PVS table')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('dtb')
    parser.add_argument('--dtc',default='dtc')
    parser.add_argument('--evidence-dir',type=Path)
    parser.add_argument('--khz',type=int)
    parser.add_argument('--confirmed-step-uv',type=int)
    args = parser.parse_args()
    board,plans,clocks,lo,hi = read_board(args.dtc,args.dtb)
    if any(x is not None for x in (args.evidence_dir,args.khz,args.confirmed_step_uv)):
        if not all((args.evidence_dir,args.khz,args.confirmed_step_uv)):
            parser.error('a candidate requires evidence-dir, khz and confirmed-step-uv together')
        def log(name):
            return (args.evidence_dir/name).read_text(encoding='utf-8-sig').replace('\x00','')
        row = propose(board,plans,clocks,lo,hi,log('voltage-evidence.txt'),log('kernel-final.txt'),
                      args.khz,args.confirmed_step_uv)
        print('Offline candidate only: %s %d kHz, current %d uV, candidate %d uV' % row)
    else:
        writer = csv.writer(sys.stdout)
        writer.writerow(['board','plan','kHz','dt_uV','scaling_table_entry','L2_kHz','bus_vote'])
        for name,rows in sorted(plans.items()):
            for hz,uv,_ in rows:
                if hz:
                    khz=hz//1000
                    writer.writerow([board,name,khz,uv,int(khz in clocks),*clocks.get(khz,('',''))])


if __name__ == '__main__':
    try:
        main()
    except (ValueError, OSError, subprocess.CalledProcessError) as exc:
        sys.exit(str(exc))
