"""Print the first N lines of files on an XFS LV, read-only (first extent only).
Usage: xfs_head.py xfs_ro.py SEGSFILE N PATH [PATH ...]
SEGSFILE: whitespace list of "--seg" / "FILE:OFFSET:LENGTH" as for xfs_ro.py.

LIMITS (read before running; the template's agents must):
Reads at most the first 64 KiB of the first extent only. If a file starts with a
hole, what it prints is not the start of the file. Use for orientation, not as content.
Also read the shared filesystem-reader limits in tools/README.md.
"""
import sys, importlib.util

spec = importlib.util.spec_from_file_location("xfs_ro", sys.argv[1])
xr = importlib.util.module_from_spec(spec)
spec.loader.exec_module(xr)
segs = []
for l in open(sys.argv[2]).read().split():
    if l == "--seg":
        continue
    f, o, n = l.rsplit(":", 2)
    segs.append((f, int(o), int(n)))
fs = xr.XFS(xr.LV(segs))
n = int(sys.argv[3])
for p in sys.argv[4:]:
    ino = xr.lookup(fs, p)
    print("==", p, "size", ino.size)
    if ino.format == 1:
        data = ino.fork[:ino.size]
    else:
        so, sb, cnt, unw = sorted(ino.extents())[0]
        data = fs.lv.read(fs.fsb(sb), min(65536, ino.size))
    for ln in data.split(b"\n")[:n]:
        print(ln[:400].decode("latin-1"))
