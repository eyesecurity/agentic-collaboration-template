#!/usr/bin/env python3
"""Copy one file out of an XFS filesystem by inode, without mounting it (read-only).

For filesystems that cannot be mounted, e.g. an LV whose tail sits on a disk we do not
have. Uses `xfs_db -r` for the inode core and extent map, then plain reads of the device.
Extents at or beyond PRESENT_BLOCKS (filesystem blocks actually backed by evidence) are
written as zeros and reported, so a partially recoverable file is never silently
mistaken for a complete one.

Usage: xfs_extract.py DEVICE INODE OUTFILE [PRESENT_BLOCKS]
Prints a one-line JSON summary: size, times, extents, missing extents/bytes.

LIMITS (read before running; the template's agents must):
WRITES EVIDENCE: its output is evidence-derived. Run by the operator, or on the operator's explicit
instruction with the output location given (01_raw/ or 02_parsed/, never a tracked folder).
Linux only: needs `xfs_db`. Writes OUTFILE. With `PRESENT_BLOCKS`, extents beyond the
blocks you actually have are written as zeros and counted in `missing_extents` /
`missing_bytes`: check both before using the file. Refuses inline (local-format) files.
Also read the shared filesystem-reader limits in tools/README.md.
"""
import json
import re
import subprocess
import sys


def xfs_db(dev, *cmds):
    args = ["xfs_db", "-r"]
    for c in cmds:
        args += ["-c", c]
    args.append(dev)
    return subprocess.run(args, capture_output=True, text=True).stdout


def main():
    dev, ino, out = sys.argv[1], int(sys.argv[2]), sys.argv[3]
    present = int(sys.argv[4]) if len(sys.argv) > 4 else None
    sb = xfs_db(dev, "sb 0", "p blocksize agblocks")
    bs = int(re.search(r"blocksize = (\d+)", sb).group(1))
    agblocks = int(re.search(r"agblocks = (\d+)", sb).group(1))
    core = xfs_db(dev, f"inode {ino}",
                  "p core.mode core.size core.nextents core.format core.uid core.gid "
                  "core.mtime.sec core.ctime.sec core.atime.sec v3.crtime.sec")
    def field(name):
        m = re.search(re.escape(name) + r" = (.+)", core)
        return m.group(1).strip() if m else None
    size = int(field("core.size"))
    if field("core.format") not in ("2 (extents)", "3 (btree)"):
        sys.exit(f"inode {ino}: unsupported data fork format {field('core.format')}")
    bmap = xfs_db(dev, f"inode {ino}", "bmap")
    ext = re.findall(r"data offset (\d+) startblock \d+ \((\d+)/(\d+)\) count (\d+) flag (\d)", bmap)
    missing_ext, missing_bytes = 0, 0
    with open(dev, "rb") as d, open(out, "wb") as o:
        o.truncate(size)
        for off, ag, agbno, cnt, flag in ext:
            off, ag, agbno, cnt = int(off), int(ag), int(agbno), int(cnt)
            if flag == "1":  # unwritten extent: reads as zeros
                continue
            disk = ag * agblocks + agbno
            nbytes = min(cnt * bs, max(0, size - off * bs))
            if present is not None and disk + cnt > present:
                missing_ext += 1
                missing_bytes += nbytes
                continue
            d.seek(disk * bs)
            o.seek(off * bs)
            o.write(d.read(nbytes))
    print(json.dumps({
        "inode": ino, "out": out, "size": size, "uid": field("core.uid"),
        "mtime": field("core.mtime.sec"), "ctime": field("core.ctime.sec"),
        "atime": field("core.atime.sec"), "crtime": field("v3.crtime.sec"),
        "extents": len(ext), "missing_extents": missing_ext, "missing_bytes": missing_bytes,
    }))


if __name__ == "__main__":
    main()
