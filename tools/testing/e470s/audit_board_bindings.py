#!/usr/bin/env python3
"""Inventory every packed DT node and look up compatible records in the linked ARM ELF."""
import argparse
from collections import Counter, defaultdict
import csv
from pathlib import Path
import re
import subprocess

from check_driver_image import Tree, parts
from check_framebuffer import release_dtbs


def of_tables(elf, candidates):
    # On both 32-bit ARM branches struct of_device_id is 32 + 32 + 128 + 4.
    data = elf.read_bytes()
    if data[:6] != b"\x7fELF\x01\x01" or int.from_bytes(data[18:20], "little") != 40:
        raise ValueError("expected a little-endian ARM32 vmlinux")
    sections = {}
    for line in subprocess.check_output(["readelf", "-WS", elf], text=True).splitlines():
        m = re.match(r"\s*\[\s*(\d+)\]\s+\S+\s+PROGBITS\s+([\da-f]+)\s+([\da-f]+)\s+([\da-f]+)\s+\S+\s+(\S+)", line)
        if m and "A" in m[5]:
            sections[m[1]] = tuple(int(x, 16) for x in m.group(2, 3, 4))
    matches = defaultdict(set)
    for line in subprocess.check_output(["readelf", "-Ws", elf], text=True).splitlines():
        fields = line.split()
        if len(fields) != 8 or fields[3] != "OBJECT" or fields[6] not in sections:
            continue
        size = int(fields[2], 0)
        address, file_off, length = sections[fields[6]]
        start = int(fields[1], 16) - address
        if size < 196 or size % 196 or start < 0 or start + size > length:
            continue
        for pos in range(file_off + start, file_off + start + size, 196):
            compat = data[pos+64:pos+192].rstrip(b"\0")
            if compat in candidates:
                matches[compat].add(fields[7])
    return matches


def dt_status(nodes, path):
    while True:
        status = nodes[path].get("status", b"okay\0").rstrip(b"\0").decode()
        if status not in ("ok", "okay"):
            return status + "@" + path
        if path == "/":
            return "enabled"
        path = path.rpartition("/")[0] or "/"


def source_uses(source, build, compatibles):
    # A reference is a lead only. A property parser may own a child node.
    if not compatibles:
        return {}
    patterns = b"".join(b'"' + c + b'"\n' for c in sorted(compatibles))
    found = subprocess.run(["git", "-C", str(source), "grep", "-F", "-f", "-", "--",
                            "*.c", "*.h"], input=patterns, capture_output=True)
    if found.returncode not in (0, 1):
        raise RuntimeError(found.stderr.decode())
    quoted = re.compile(rb'"([^"\n]*)"')
    references = defaultdict(set)
    for row in found.stdout.splitlines():
        path, _, line = row.partition(b":")
        file = Path(path.decode())
        compiled = file.suffix == ".c" and (build / file.with_suffix(".o")).is_file()
        for key in quoted.findall(line):
            if key in compatibles:
                references[key].add(str(file) + (" [object present]" if compiled else ""))
    return references


def analyze(image, build, writer):
    blob = image.read_bytes()
    zimage = (build / "arch/arm/boot/zImage").read_bytes()
    if parts(blob)[0] != zimage:
        raise ValueError(f"{image} does not contain the zImage from {build}")
    packed = release_dtbs(blob)
    revisions = {0, 3}
    chips = {0x7e015201, 0xb8015201}
    if set(packed) != {(c, r) for c in chips for r in revisions}:
        raise ValueError("unexpected QCDT selector set")
    for rev in revisions:
        if packed[0x7e015201, rev] != packed[0xb8015201, rev]:
            raise ValueError(f"chip selectors differ at r{rev:02}")
    trees = {rev: Tree(packed[0x7e015201, rev]).nodes for rev in sorted(revisions)}
    candidates = {c for nodes in trees.values() for props in nodes.values()
                  for c in props.get("compatible", b"").split(b"\0") if c}
    tables = of_tables(build / "vmlinux", candidates)
    references = source_uses(build / "source", build, candidates - tables.keys())
    for rev, nodes in trees.items():
        counts = Counter()
        for path, props in sorted(nodes.items()):
            status = dt_status(nodes, path)
            compat = [c for c in props.get("compatible", b"").split(b"\0") if c]
            evidence = [c.decode() + "=" + ",".join(sorted(tables[c])) for c in compat if c in tables]
            counts["nodes"] += 1
            if status == "enabled" and compat:
                counts["enabled_with_compatible"] += 1
                counts["with_ELF_table_record" if evidence else "requires_manual_match"] += 1
            writer.writerow([image.name, f"r{rev:02}", path, status, " | ".join(c.decode() for c in compat),
                             " | ".join(evidence),
                             " | ".join(sorted({p for c in compat for p in references.get(c, ())}))])
        print(image.name, f"r{rev:02}", dict(counts))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pair", nargs=2, action="append", type=Path, required=True,
                        metavar=("BOOT_IMG", "BUILD_DIR"))
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    with args.output.open("w", newline="", encoding="utf-8") as stream:
        out = csv.writer(stream, delimiter="\t", lineterminator="\n")
        out.writerow(["image", "revision", "node", "effective DT status", "compatible", "linked OF table records", "source references for unmatched strings"])
        for image, build in args.pair:
            analyze(image, build, out)
