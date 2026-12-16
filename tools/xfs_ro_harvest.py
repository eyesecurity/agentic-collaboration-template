#!/usr/bin/env python3
"""Read-only: run xfs_ro.py commands on an LV whose last part lives on a zip-streamed disk that was
reduced to a metadata harvest (tools/zip_xfs_meta_harvest.py).

Usage: xfs_ro_harvest.py --seg FILE:OFF:LEN ... --harvest PREFIX:LVSTART:MEMBERBASE:LEN XFS_RO_ARGS...
  --seg       ordinary segments first (as in xfs_ro.py), laid out from LV offset 0
  --harvest   a final segment of LEN bytes starting at LV offset LVSTART; LV byte x there is member
              offset MEMBERBASE + (x - LVSTART). Only 4 KiB blocks present in PREFIX.index/.blocks
              can be read; anything else raises IOError ("not harvested"), so file data is not readable.
  --overlay   optional, repeatable: FILE:MEMBEROFF:LEN, an already extracted window of the member
              (for example the start of each allocation group, which holds the superblock and AG
              headers that the harvester does not keep). Consulted when a block is not in the harvest.
The remaining arguments are passed to xfs_ro.main() unchanged (cmd, paths...).

LIMITS (read before running; the template's agents must):
Runs `xfs_ro.py` commands over a segment produced by `zip_xfs_meta_harvest.py`.
- File data is not readable: `cat`/`grep` on harvested parts fail with `not
  harvested`. Use it for directory walks, sizes and timestamps only.
- The harvest does not keep the superblock or AG headers; supply them with `--overlay`
  (an extracted window of the member) or a normal `--seg`, otherwise the walk fails.
- Only one harvest segment, and it must be the last part of the LV.
Also read the shared filesystem-reader limits in tools/README.md.
"""
import array
import bisect
import sys
import os

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import xfs_ro

BLK = 4096


class HarvestLV(xfs_ro.LV):
    def __init__(self, segs, h):
        super().__init__(segs)
        pre, self.hstart, self.hbase, hlen = h
        self.idx = array.array("Q")
        with open(pre + ".index", "rb") as f:
            self.idx.frombytes(f.read())
        self.blocks = open(pre + ".blocks", "rb")
        self.overlays = []
        self.hend = self.hstart + hlen
        self.base_size = self.size
        self.size = self.hend

    def _hblock(self, mo):
        i = bisect.bisect_left(self.idx, mo)
        if i == len(self.idx) or self.idx[i] != mo:
            for fh, a, n in self.overlays:
                if a <= mo and mo + BLK <= a + n:
                    fh.seek(mo - a)
                    return fh.read(BLK)
            raise IOError("member offset %d not harvested (file data or unkept block)" % mo)
        self.blocks.seek(i * BLK)
        return self.blocks.read(BLK)

    def read(self, off, n):
        out = bytearray()
        while n > 0:
            if off < self.hstart:
                k = min(n, self.hstart - off)
                out += super().read(off, k)
            elif off < self.hend:
                mo = self.hbase + (off - self.hstart)
                b0 = mo - mo % BLK
                blk = self._hblock(b0)
                k = min(n, BLK - (mo - b0))
                out += blk[mo - b0:mo - b0 + k]
            else:
                raise IOError("offset %d outside LV" % off)
            off += k
            n -= k
        return bytes(out)


def main():
    args = sys.argv[1:]
    segs, h, ovl = [], None, []
    sb = 0
    while args and args[0] in ("--seg", "--harvest", "--sb-offset", "--overlay"):
        if args[0] == "--seg":
            f, o, n = args[1].rsplit(":", 2)
            segs.append((f, int(o), int(n)))
        elif args[0] == "--overlay":
            f, a, n = args[1].rsplit(":", 2)
            ovl.append((open(f, "rb"), int(a), int(n)))
        elif args[0] == "--harvest":
            pre, a, b, c = args[1].rsplit(":", 3)
            h = (pre, int(a), int(b), int(c))
        else:
            sb = int(args[1])
        args = args[2:]
    lv = HarvestLV(segs, h)
    lv.overlays = ovl
    orig = xfs_ro.LV
    xfs_ro.LV = lambda _s: lv
    sys.argv = ["xfs_ro.py"] + (["--sb-offset", str(sb)] if sb else []) + args
    xfs_ro.main()


if __name__ == "__main__":
    main()
