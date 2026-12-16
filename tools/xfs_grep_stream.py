"""Stream one file from an XFS LV in 8 MiB chunks (read-only) and print lines matching a bytes regex.
Usage: xfs_grep_stream.py xfs_ro.py SEGSFILE PATH REGEX
Prints "bytes_read/size" on stderr at the end so coverage can be checked.

LIMITS (read before running; the template's agents must):
`xfs_grep_stream.py tools/xfs_ro.py SEGSFILE PATH REGEX` (SEGSFILE: whitespace list of
`--seg FILE:OFFSET:LENGTH`). Prints `read N/SIZE` on stderr. `xfs_ro.py grep PATH` now
does the same for one file, with `.gz` support and correct handling of holes; prefer it.
- Check `read N/SIZE`. A sparse file (holes between extents) or a small inline
  (local-format) file reads fewer bytes than its size; inline files read `0/SIZE`.
- No decompression; regex is case-sensitive (unlike `xfs_ro.py grep`).
Also read the shared filesystem-reader limits in tools/README.md.
"""
import sys, re, importlib.util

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
ino = xr.lookup(fs, sys.argv[3])
rx = re.compile(sys.argv[4].encode())
out = sys.stdout.buffer
n = 0
rest = b""
for so, sb, cnt, unw in sorted(ino.extents()):
    start = so * fs.bs
    length = min(cnt * fs.bs, ino.size - start)
    off = 0
    while off < length:
        k = min(8 << 20, length - off)
        ch = b"\0" * k if unw else fs.lv.read(fs.fsb(sb) + off, k)
        off += k
        n += k
        buf = rest + ch
        parts = buf.split(b"\n")
        rest = parts.pop()
        for ln in parts:
            if rx.search(ln):
                out.write(ln + b"\n")
if rest and rx.search(rest):
    out.write(rest + b"\n")
sys.stderr.write("read %d/%d\n" % (n, ino.size))
