#!/usr/bin/env python3
"""Read-only XFS v5 reader for LV images assembled from local segment files.
No mount, no Linux tools needed. Opens every source file read-only.

Usage:
  xfs_ro.py [--sb-offset LVOFF] --seg FILE:OFFSET:LENGTH [--seg ...] CMD [ARGS]
Segments are concatenated in the order given to form the LV. FILE may be the
literal HOLE (e.g. HOLE:0:LENGTH) for a segment that is not available locally;
any read into it fails with "offset N in HOLE segment" instead of misreading.
--sb-offset reads the superblock at that LV offset (a secondary superblock at the
start of an AG) when the primary one at offset 0 sits in a HOLE.
Commands:
  info                 superblock summary
  ls PATH              directory listing (inode, type, size, mtime UTC, name)
  find PATH [MAXDEPTH] recursive listing
  stat PATH            inode times (atime/mtime/ctime/crtime UTC), size, mode, uid/gid
  cat PATH             file content to stdout (binary, streamed)
  grep PATH REGEX      search of a regular file, or recursively of the regular files under
                       PATH (bytes regex, case-insensitive), streamed in 8 MiB chunks, no
                       size cap; files ending .gz are decompressed (also concatenated
                       members). Prints path:line for matching lines and, on stderr, one
                       line per file "READ path bytes_read/size" (on-disk bytes; ERROR ...
                       when the file failed) and "SKIPPED path (...)" for an entry whose
                       inode cannot be read, so coverage can be checked.
  findi INO [MAXDEPTH] / stati INO / cati INO / grepi INO REGEX
                       same, but starting from an inode number instead of a path
                       (for subtrees reachable when the root directory is in a HOLE)

LIMITS (read before running; the template's agents must):
Commands: `info`, `ls`, `find`, `stat`, `cat`, `grep`, plus `findi`/`stati`/`cati`/`grepi`
by inode; `--sb-offset` reads a secondary superblock when the primary sits in a HOLE.
- Written for XFS v5. v4 code paths exist (*untested*). No realtime subvolume.
- `cat` and `grep` stream in 8 MiB chunks, with no size cap. `grep` decompresses `.gz`
  and reports coverage per file (see the shared limits). Matching lines are cut at 400
  bytes and written as raw bytes; the regex is case-insensitive. A file `grep` that fails
  part-way reports `ERROR` for that file and goes on with the next.
- The streamed `cat`/`grep` (a later template change) were tested against simulated
  inodes, not yet against a real XFS image: on first use, compare `cat` of one small
  and one multi-extent file with a known hash. This is a check to run, not a limit to
  list. Where the expected hash comes from, best first:
  1. Debian/Ubuntu image: `/var/lib/dpkg/info/*.md5sums` (MD5, paths without the
     leading `/`). Independent of this tool, so it checks the whole reader.
  2. Otherwise: `Inode.data()`, the older whole-file read, which the change left as it
     was. It shares the extent mapping with `cat`, so it checks only the streaming code.
       python3 -I -c 'import sys,hashlib; sys.path.insert(0,"tools"); import xfs_ro as x
       i=x.lookup(x.XFS(x.LV([("IMG",0,LEN)])),"/PATH")
       print(len(i.extents()), hashlib.sha256(i.data()).hexdigest())'
     (same --seg list as the cat call; the first number is the extent count, so you
     can confirm the file has more than one) against
     `xfs_ro.py --seg ... cat /PATH | shasum -a 256`.
  Never hash `cat` output against itself.
- Library use: `Inode.data()` still loads the whole file into memory; scripts that import
  `xfs_ro` should use `Inode.chunks()` for large files.
- Unwritten extents and sparse holes read as zeros.
Also read the shared filesystem-reader limits in tools/README.md.
"""
import datetime
import re
import struct
import sys
import zlib


class LV:
    def __init__(self, segs):
        self.segs = []
        pos = 0
        for path, off, length in segs:
            fh = None if path == "HOLE" else open(path, "rb")
            self.segs.append((pos, pos + length, fh, off))
            pos += length
        self.size = pos

    def read(self, off, n):
        out = bytearray()
        while n > 0:
            for s, e, fh, base in self.segs:
                if s <= off < e:
                    if fh is None:
                        raise IOError(f"offset {off} in HOLE segment")
                    k = min(n, e - off)
                    fh.seek(base + off - s)
                    b = fh.read(k)
                    if len(b) != k:
                        raise IOError("short read")
                    out += b
                    off += k
                    n -= k
                    break
            else:
                raise IOError(f"offset {off} outside LV")
        return bytes(out)


def ts(sec, nsec=0):
    try:
        return datetime.datetime.fromtimestamp(sec, datetime.timezone.utc).strftime(
            "%Y-%m-%d %H:%M:%S")
    except (OverflowError, OSError, ValueError):
        return f"?{sec}"


S_IFMT = 0o170000
TYPES = {0o040000: "d", 0o100000: "f", 0o120000: "l", 0o020000: "c", 0o060000: "b",
         0o010000: "p", 0o140000: "s"}


class XFS:
    def __init__(self, lv, sb_offset=0):
        self.lv = lv
        sb = lv.read(sb_offset, 512)
        if sb[:4] != b"XFSB":
            raise ValueError("not XFS")
        self.bs = struct.unpack(">I", sb[4:8])[0]
        self.rootino = struct.unpack(">Q", sb[56:64])[0]
        self.agblocks = struct.unpack(">I", sb[84:88])[0]
        self.agcount = struct.unpack(">I", sb[88:92])[0]
        self.version = struct.unpack(">H", sb[100:102])[0] & 0xF
        self.isize = struct.unpack(">H", sb[104:106])[0]
        self.inopblog = sb[123]
        self.agblklog = sb[124]
        self.dirblklog = sb[192]
        self.incompat = struct.unpack(">I", sb[216:220])[0] if self.version == 5 else 0
        self.ftype = bool(self.incompat & 1)
        self.bigtime = bool(self.incompat & 0x8)
        self.label = sb[108:120].rstrip(b"\0").decode(errors="replace")
        self.dbs = self.bs << self.dirblklog

    def fsb(self, fsblock):
        agno = fsblock >> self.agblklog
        agbno = fsblock & ((1 << self.agblklog) - 1)
        return (agno * self.agblocks + agbno) * self.bs

    def inode(self, ino):
        agno = ino >> (self.agblklog + self.inopblog)
        agbno = (ino >> self.inopblog) & ((1 << self.agblklog) - 1)
        idx = ino & ((1 << self.inopblog) - 1)
        off = (agno * self.agblocks + agbno) * self.bs + idx * self.isize
        raw = self.lv.read(off, self.isize)
        if raw[:2] != b"IN":
            raise ValueError(f"bad inode magic for {ino}")
        return Inode(self, ino, raw)

    def extents_from_btree_block(self, fsblock, out):
        blk = self.lv.read(self.fsb(fsblock), self.bs)
        hdr = 72 if blk[:4] == b"BMA3" else 24
        level, nrec = struct.unpack(">HH", blk[4:8])
        if level == 0:
            for i in range(nrec):
                out.append(decode_ext(blk[hdr + 16 * i: hdr + 16 * i + 16]))
        else:
            maxr = (self.bs - hdr) // 16
            for i in range(nrec):
                p = struct.unpack(">Q", blk[hdr + maxr * 8 + 8 * i: hdr + maxr * 8 + 8 * i + 8])[0]
                self.extents_from_btree_block(p, out)


def decode_ext(rec):
    l0, l1 = struct.unpack(">QQ", rec)
    startoff = (l0 >> 9) & ((1 << 54) - 1)
    startblock = ((l0 & 0x1FF) << 43) | (l1 >> 21)
    count = l1 & ((1 << 21) - 1)
    unwritten = l0 >> 63
    return startoff, startblock, count, unwritten


class Inode:
    def __init__(self, fs, ino, raw):
        self.fs, self.ino, self.raw = fs, ino, raw
        self.mode = struct.unpack(">H", raw[2:4])[0]
        self.ver = raw[4]
        self.format = raw[5]
        self.uid, self.gid = struct.unpack(">II", raw[8:16])
        self.size = struct.unpack(">Q", raw[56:64])[0]
        self.nextents = struct.unpack(">I", raw[76:80])[0]
        self.forkoff = raw[82]
        self.flags2 = struct.unpack(">Q", raw[120:128])[0] if self.ver == 3 else 0
        core = 176 if self.ver == 3 else 100
        fsize = self.forkoff * 8 if self.forkoff else fs.isize - core
        self.fork = raw[core:core + fsize]

    def t(self, off):
        if self.flags2 & 0x8:  # bigtime
            v = struct.unpack(">Q", self.raw[off:off + 8])[0]
            return ts(v // 10**9 - 2**31)
        sec, _ = struct.unpack(">iI", self.raw[off:off + 8])
        return ts(sec)

    @property
    def times(self):
        d = {"atime": self.t(32), "mtime": self.t(40), "ctime": self.t(48)}
        if self.ver == 3:
            d["crtime"] = self.t(144)
        return d

    @property
    def kind(self):
        return TYPES.get(self.mode & S_IFMT, "?")

    def extents(self):
        if self.format == 2:
            return [decode_ext(self.fork[16 * i:16 * i + 16]) for i in range(self.nextents)]
        if self.format == 3:
            level, nrec = struct.unpack(">HH", self.fork[:4])
            maxr = (len(self.fork) - 4) // 16
            out = []
            for i in range(nrec):
                p = struct.unpack(">Q", self.fork[4 + maxr * 8 + 8 * i: 4 + maxr * 8 + 8 * i + 8])[0]
                self.fs.extents_from_btree_block(p, out)
            return out
        return []

    def data(self, limit=None):
        if self.format == 1:  # local
            return self.fork[:self.size]
        size = self.size if limit is None else min(self.size, limit)
        buf = bytearray(size)
        for so, sb, cnt, unw in self.extents():
            start = so * self.fs.bs
            if start >= size or unw:
                continue
            n = min(cnt * self.fs.bs, size - start)
            buf[start:start + n] = self.fs.lv.read(self.fs.fsb(sb), n)
        return bytes(buf)

    def chunks(self, step=8 << 20):
        """Yield the file content in pieces; holes and unwritten extents are zeros."""
        size = self.size
        if self.format == 1:  # local
            yield self.fork[:size]
            return
        bs = self.fs.bs
        pos = 0
        for so, sb, cnt, unw in sorted(self.extents()):
            start = so * bs
            if start >= size:
                break
            while pos < start:
                k = min(step, start - pos)
                yield b"\0" * k
                pos += k
            length = min(cnt * bs, size - start)
            off = 0
            while off < length:
                k = min(step, length - off)
                yield b"\0" * k if unw else self.fs.lv.read(self.fs.fsb(sb) + off, k)
                off += k
            pos = start + length
        while pos < size:
            k = min(step, size - pos)
            yield b"\0" * k
            pos += k

    def entries(self):
        fs = self.fs
        if self.format == 1:
            f = self.fork
            count, i8 = f[0], f[1]
            isz = 8 if i8 else 4
            p = 2 + isz
            for _ in range(count or i8):
                nl = f[p]
                name = f[p + 3:p + 3 + nl]
                q = p + 3 + nl + (1 if fs.ftype else 0)
                ino = int.from_bytes(f[q:q + isz], "big")
                yield name, ino
                p = q + isz
            return
        leaf_off = (32 * 2**30) // fs.bs
        for so, sb, cnt, unw in self.extents():
            if so >= leaf_off:
                continue
            for b in range(0, cnt, 1 << fs.dirblklog):
                blk = fs.lv.read(fs.fsb(sb + b), fs.dbs)
                magic = blk[:4]
                if magic not in (b"XDB3", b"XDD3", b"XD2B", b"XD2D"):
                    continue
                hdr = 64 if magic in (b"XDB3", b"XDD3") else 16
                end = fs.dbs
                if magic in (b"XDB3", b"XD2B"):
                    cnt_leaf = struct.unpack(">I", blk[-8:-4])[0]
                    end = fs.dbs - 8 - cnt_leaf * 8
                p = hdr
                while p < end:
                    if blk[p:p + 2] == b"\xff\xff":
                        ln = struct.unpack(">H", blk[p + 2:p + 4])[0]
                        if ln == 0:
                            break
                        p += ln
                        continue
                    ino = struct.unpack(">Q", blk[p:p + 8])[0]
                    nl = blk[p + 8]
                    name = blk[p + 9:p + 9 + nl]
                    size = 8 + 1 + nl + (1 if fs.ftype else 0) + 2
                    size = (size + 7) & ~7
                    yield name, ino
                    p += size


def lookup(fs, path):
    ino = fs.inode(fs.rootino)
    for part in [p for p in path.split("/") if p]:
        if ino.kind != "d":
            raise FileNotFoundError(path)
        for name, child in ino.entries():
            if name == part.encode():
                ino = fs.inode(child)
                break
        else:
            raise FileNotFoundError(path)
    return ino


def row(fs, name, ino):
    try:
        i = fs.inode(ino)
        target = ""
        if i.kind == "l":
            target = " -> " + i.data().decode(errors="replace")
        return f"{ino:>12} {i.kind} {i.size:>12} {i.times['mtime']} {name}{target}"
    except Exception as e:
        return f"{ino:>12} ? ({e}) {name}"


def walk(fs, ino, path, depth, maxdepth):
    for name, child in ino.entries():
        if name in (b".", b".."):  # block-format dirs store these as real entries
            continue
        n = name.decode(errors="replace")
        p = path.rstrip("/") + "/" + n
        print(row(fs, p, child), flush=True)
        if depth < maxdepth:
            try:
                ci = fs.inode(child)
                if ci.kind == "d":
                    walk(fs, ci, p, depth + 1, maxdepth)
            except Exception as e:
                print(f"  ! {p}: {e}")


def grep_file(ci, p, rx, outb):
    # Streamed; bytes out, so no console encoding can stop the run. Every file reports its
    # coverage on stderr: a silent skip would look identical to "searched, no match".
    read = 0
    rest = b""
    dec = zlib.decompressobj(31) if p.endswith(".gz") else None
    try:
        for ch in ci.chunks():
            read += len(ch)
            if dec is not None:
                ch = dec.decompress(ch)
                while dec.eof and dec.unused_data:  # concatenated gzip members
                    tail = dec.unused_data
                    if not tail.startswith(b"\x1f\x8b"):
                        break
                    dec = zlib.decompressobj(31)
                    ch += dec.decompress(tail)
            buf = rest + ch
            lines = buf.split(b"\n")
            rest = lines.pop()
            for ln in lines:
                if rx.search(ln):
                    outb.write(p.encode() + b": " + ln[:400] + b"\n")
        if rest and rx.search(rest):
            outb.write(p.encode() + b": " + rest[:400] + b"\n")
        status = ""
        if dec is not None and not dec.eof:
            status = " ERROR gzip stream truncated"
    except Exception as e:
        status = f" ERROR {e}"
    outb.flush()
    print(f"READ {p} {read}/{ci.size}{status}", file=sys.stderr, flush=True)


def grep(fs, ino, path, rx):
    outb = sys.stdout.buffer
    if ino.kind == "f":
        grep_file(ino, path, rx, outb)
        return
    for name, child in ino.entries():
        if name in (b".", b".."):  # block-format dirs store these as real entries
            continue
        p = path.rstrip("/") + "/" + name.decode(errors="replace")
        try:
            ci = fs.inode(child)
        except Exception as e:
            print(f"SKIPPED {p} (inode unreadable: {e})", file=sys.stderr, flush=True)
            continue
        if ci.kind == "d":
            grep(fs, ci, p, rx)
        elif ci.kind == "f":
            grep_file(ci, p, rx, outb)


def main():
    args = sys.argv[1:]
    segs = []
    sb_offset = 0
    while args and args[0] in ("--seg", "--sb-offset"):
        if args[0] == "--sb-offset":
            sb_offset = int(args[1])
        else:
            f, o, n = args[1].rsplit(":", 2)
            segs.append((f, int(o), int(n)))
        args = args[2:]
    fs = XFS(LV(segs), sb_offset)
    cmd = args[0]
    if cmd in ("findi", "stati", "cati", "grepi"):
        i = fs.inode(int(args[1]))
        label = f"<ino {i.ino}>"
        if cmd == "findi":
            walk(fs, i, label, 1, int(args[2]) if len(args) > 2 else 99)
        elif cmd == "stati":
            print(f"ino={i.ino} kind={i.kind} mode={oct(i.mode)} uid={i.uid} gid={i.gid} "
                  f"size={i.size} format={i.format} {i.times}")
        elif cmd == "cati":
            for ch in i.chunks():
                sys.stdout.buffer.write(ch)
        else:
            grep(fs, i, label, re.compile(args[2].encode(), re.I))
        return
    if cmd == "info":
        print(f"bs={fs.bs} agcount={fs.agcount} agblocks={fs.agblocks} isize={fs.isize} "
              f"v{fs.version} ftype={fs.ftype} bigtime={fs.bigtime} label={fs.label!r} "
              f"rootino={fs.rootino}")
    elif cmd == "ls":
        for name, ino in lookup(fs, args[1]).entries():
            print(row(fs, name.decode(errors="replace"), ino))
    elif cmd == "find":
        walk(fs, lookup(fs, args[1]), args[1], 1, int(args[2]) if len(args) > 2 else 99)
    elif cmd == "stat":
        i = lookup(fs, args[1])
        print(f"ino={i.ino} kind={i.kind} mode={oct(i.mode)} uid={i.uid} gid={i.gid} "
              f"size={i.size} format={i.format} {i.times}")
    elif cmd == "cat":
        for ch in lookup(fs, args[1]).chunks():
            sys.stdout.buffer.write(ch)
    elif cmd == "grep":
        grep(fs, lookup(fs, args[1]), args[1], re.compile(args[2].encode(), re.I))


if __name__ == "__main__":
    main()
