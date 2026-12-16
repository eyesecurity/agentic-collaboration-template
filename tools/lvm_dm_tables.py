#!/usr/bin/env python3
"""Emit dmsetup linear tables for every LV in a raw disk image, from its on-disk LVM2 metadata.

Lets LVs be mapped read-only with dmsetup without running LVM tools against evidence.
Usage: lvm_dm_tables.py IMAGE META_PV_SECTOR PVNAME=[DEVICE:]PARTITION_START_SECTOR [...]
  PVNAME=START         PV inside IMAGE; its device is written as {dev} in the output.
  PVNAME=DEVICE:START  PV on another (read-only) block device, e.g. pv2=/dev/loop1:0;
                       DEVICE is written as-is. Use this when a VG spans several disks.
Output: one line per LV: "<LV> <dmsetup table, ';'-separated rows>".

LIMITS (read before running; the template's agents must):
Prints a `dmsetup` table per LV (and the `seqno` used, on stderr). The same numbers give
the `--seg` list for the readers above.
- Linear LVs only. Stops with `unsupported segment type` on striped (more than one
  stripe), mirrored, RAID, thin or snapshot LVs, and with `gap in segments` on gaps.
- Reads 1 MiB from `META_PV_SECTOR` and uses the copy with the highest `seqno` it finds
  there. If the metadata ring buffer has wrapped, the newest copy can be split and an
  older copy is used without warning: compare the printed `seqno` with what
  `zipdisk_lvm_probe.py` (or the metadata area header) shows.
- Every PV in the VG needs a location on the command line, or it stops.
"""
import re
import sys


def read_latest_metadata(image, sector):
    with open(image, "rb") as f:
        f.seek(sector * 512)
        text = f.read(1024 * 1024).decode("latin-1", errors="ignore")
    pattern = r'([A-Za-z0-9_.\-]+)\s*\{\s*\n\s*id\s*=\s*"[^"]+"\s*\n\s*seqno\s*=\s*(\d+)'
    starts = [(int(m.group(2)), m.start()) for m in re.finditer(pattern, text)]
    if not starts:
        sys.exit("no LVM metadata found")
    seqno, pos = max(starts)
    return text[pos:], seqno


def block(text, name):
    """Return the body of `name { ... }` with balanced braces."""
    m = re.search(r'(?m)^\s*' + re.escape(name) + r'\s*\{', text)
    if not m:
        return None
    depth, i = 0, m.end() - 1
    for j in range(i, len(text)):
        if text[j] == "{":
            depth += 1
        elif text[j] == "}":
            depth -= 1
            if depth == 0:
                return text[i + 1:j]
    sys.exit(f"unbalanced block {name}")


def children(body):
    """Yield (name, body) for each direct child block."""
    i = 0
    while True:
        m = re.compile(r'([A-Za-z0-9_.\-+]+)\s*\{').search(body, i)
        if not m:
            return
        depth = 0
        for j in range(m.end() - 1, len(body)):
            if body[j] == "{":
                depth += 1
            elif body[j] == "}":
                depth -= 1
                if depth == 0:
                    yield m.group(1), body[m.end():j]
                    i = j + 1
                    break


def num(body, key):
    return int(re.search(r'(?m)^\s*' + key + r'\s*=\s*(\d+)', body).group(1))


def main():
    if len(sys.argv) < 4:
        sys.exit(__doc__)
    image, meta_sector = sys.argv[1], int(sys.argv[2])
    pv_part = dict(a.split("=") for a in sys.argv[3:])
    text, seqno = read_latest_metadata(image, meta_sector)
    vg = block(text, re.match(r'\s*([A-Za-z0-9_.\-]+)', text).group(1))
    extent = num(vg, "extent_size")
    pv_base, pv_dev = {}, {}
    for name, body in children(block(vg, "physical_volumes")):
        if name not in pv_part:
            sys.exit(f"no location given for {name}")
        dev, _, start = pv_part[name].rpartition(":")
        pv_dev[name] = dev or "{dev}"
        pv_base[name] = int(start) + num(body, "pe_start")
    print(f"# seqno={seqno} extent_size={extent} sectors", file=sys.stderr)
    for lv, body in children(block(vg, "logical_volumes")):
        rows = []
        for seg, sbody in children(body):
            if 'type = "striped"' not in sbody or num(sbody, "stripe_count") != 1:
                sys.exit(f"{lv}/{seg}: unsupported segment type")
            pv, pe = re.search(r'stripes\s*=\s*\[\s*"([^"]+)",\s*(\d+)', sbody).groups()
            rows.append((num(sbody, "start_extent") * extent, num(sbody, "extent_count") * extent,
                         pv_dev[pv], pv_base[pv] + int(pe) * extent))
        rows.sort()
        expect = 0
        for start, length, _, _ in rows:
            if start != expect:
                sys.exit(f"{lv}: gap in segments at {start}")
            expect = start + length
        print(lv + " " + ";".join(f"{s} {l} linear {d} {o}" for s, l, d, o in rows))


if __name__ == "__main__":
    main()
