#!/usr/bin/env python3
"""Read-only ext2/3/4 reader for LV images assembled from segment files (companion to xfs_ro.py).
No mount, no Linux tools needed. Opens every source file read-only; never writes to it. No journal
replay: what is read is the on-disk state of the image as exported (a crash-consistent snapshot may
lack the last uncommitted metadata; say so when it matters).

Usage:
  ext4_ro.py --seg FILE:OFFSET:LENGTH [--seg ...] CMD [ARGS]
Segments are concatenated in the order given to form the LV (same form as xfs_ro.py; HOLE allowed).
Commands:
  info                 superblock summary (block size, counts, features, last mount/write time)
  ls PATH              directory listing (inode, type, size, mtime UTC, name)
  find PATH [MAXDEPTH] recursive listing
  timeline PATH        recursive TSV: path, kind, size, uid, gid, mode, mtime, ctime, crtime (UTC)
  stat PATH            inode times (atime/mtime/ctime/crtime UTC), size, mode, uid/gid
  cat PATH             file content to stdout (binary, streamed)
  grep PATH REGEX      recursive search of regular files under PATH (bytes regex, case-insensitive),
                       streamed in 8 MiB chunks, no size cap; files ending .gz are decompressed.
                       Prints path:line for matching lines and, on stderr, one line per file
                       "READ path bytes_read/size" so coverage can be checked (bytes are on-disk bytes),
                       and "SKIPPED path (...)" for an entry whose inode cannot be read.
  findi INO [MAXDEPTH] / stati INO / cati INO
Run with `python3 -I -X utf8` on Windows (see the xfs_ro.py note on cp1252 output).

LIMITS (read before running; the template's agents must):
Commands: `info`, `ls`, `find`, `timeline` (recursive TSV with mtime/ctime/crtime),
`stat`, `cat`, `grep`, plus `findi`/`stati`/`cati`.
- Refuses `META_BG` filesystems (`META_BG layout not supported`).
- Inline-data files are cut at 60 bytes, silently (the rest lives in an extended
  attribute that is not read). `stat` shows `format=inline` for such files. Inline-data
  directories raise an error.
- Encrypted (fscrypt) directories and files come out as ciphertext.
- `grep` streams in 8 MiB chunks with no size cap, decompresses `.gz` and reports
  coverage per file (see the shared limits). A truncated gzip stream is not flagged
  here (`xfs_ro.py` flags it); check `bytes_read` against `size`.
- `crtime` is `-` when the inode is too small to hold it (128-byte inodes, ext2/3).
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


def ts(sec):
    try:
        return datetime.datetime.fromtimestamp(sec, datetime.timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    except (OverflowError, OSError, ValueError):
        return f"?{sec}"


INCOMPAT_64BIT = 0x80
INCOMPAT_META_BG = 0x10
EXT4_EXTENTS_FL = 0x80000
EXT4_INLINE_DATA_FL = 0x10000000
KINDS = {0x4: "d", 0x8: "f", 0xA: "l", 0x2: "c", 0x6: "b", 0x1: "p", 0xC: "s"}


class EXT4:
    def __init__(self, lv):
        self.lv = lv
        sb = lv.read(1024, 1024)
        if struct.unpack_from("<H", sb, 56)[0] != 0xEF53:
            raise ValueError("not ext2/3/4")
        self.sb = sb
        self.inodes_count, blo = struct.unpack_from("<II", sb, 0)
        self.first_data_block, log_bs = struct.unpack_from("<II", sb, 20)
        self.bs = 1024 << log_bs
        self.blocks_per_group = struct.unpack_from("<I", sb, 32)[0]
        self.inodes_per_group = struct.unpack_from("<I", sb, 40)[0]
        self.mtime, self.wtime = struct.unpack_from("<II", sb, 44)
        self.rev = struct.unpack_from("<I", sb, 76)[0]
        self.isize = struct.unpack_from("<H", sb, 88)[0] if self.rev else 128
        self.compat, self.incompat, self.ro_compat = struct.unpack_from("<III", sb, 92)
        self.label = sb[120:136].rstrip(b"\0").decode(errors="replace")
        self.last_mounted = sb[136:200].split(b"\0")[0].decode(errors="replace")
        self.is64 = bool(self.incompat & INCOMPAT_64BIT)
        self.desc_size = struct.unpack_from("<H", sb, 254)[0] if self.is64 else 32
        bhi = struct.unpack_from("<I", sb, 0x150)[0] if self.is64 else 0
        self.blocks_count = blo | (bhi << 32)
        if self.incompat & INCOMPAT_META_BG:
            raise ValueError("META_BG layout not supported")
        self.ngroups = (self.blocks_count - self.first_data_block + self.blocks_per_group - 1) // self.blocks_per_group
        gdt = lv.read((self.first_data_block + 1) * self.bs, self.ngroups * self.desc_size)
        self.itable = []
        for g in range(self.ngroups):
            d = gdt[g * self.desc_size:(g + 1) * self.desc_size]
            lo = struct.unpack_from("<I", d, 8)[0]
            hi = struct.unpack_from("<I", d, 0x28)[0] if self.desc_size >= 64 else 0
            self.itable.append(lo | (hi << 32))
        self.rootino = 2

    def block(self, b, n=1):
        return self.lv.read(b * self.bs, n * self.bs)

    def inode(self, ino):
        return Inode(self, ino)


class Inode:
    def __init__(self, fs, ino):
        if not 1 <= ino <= fs.inodes_count:
            raise ValueError(f"bad inode {ino}")
        self.fs, self.ino = fs, ino
        g, idx = divmod(ino - 1, fs.inodes_per_group)
        raw = fs.lv.read(fs.itable[g] * fs.bs + idx * fs.isize, fs.isize)
        self.raw = raw
        self.mode, uid_lo, size_lo = struct.unpack_from("<HHI", raw, 0)
        atime, ctime, mtime, self.dtime = struct.unpack_from("<IIII", raw, 8)
        gid_lo, self.links = struct.unpack_from("<HH", raw, 24)
        self.flags = struct.unpack_from("<I", raw, 32)[0]
        self.iblock = raw[40:100]
        size_hi = struct.unpack_from("<I", raw, 108)[0]
        uid_hi, gid_hi = struct.unpack_from("<HH", raw, 120)
        self.uid, self.gid = uid_lo | (uid_hi << 16), gid_lo | (gid_hi << 16)
        self.size = size_lo | (size_hi << 32)
        self.kind = KINDS.get(self.mode >> 12, "?")
        self.format = "extents" if self.flags & EXT4_EXTENTS_FL else (
            "inline" if self.flags & EXT4_INLINE_DATA_FL else "blockmap")
        extra = struct.unpack_from("<H", raw, 128)[0] if fs.isize > 128 else 0

        def t(lo_off, extra_off):
            sec = struct.unpack_from("<i", raw, lo_off)[0]
            if 128 + extra >= extra_off + 4 and extra_off + 4 <= fs.isize:
                ex = struct.unpack_from("<I", raw, extra_off)[0]
                sec += (ex & 3) << 32
            return ts(sec)
        self.times = {"atime": t(8, 140), "mtime": t(16, 136), "ctime": t(12, 132)}
        if extra >= 24 and fs.isize >= 152:
            self.times["crtime"] = t(144, 148)
        else:
            self.times["crtime"] = "-"

    # (logical_block, physical_block, count, unwritten)
    def extents(self):
        if self.format == "extents":
            out = []
            self._walk(self.iblock, out)
            return sorted(out)
        if self.format == "inline":
            return []
        return self._blockmap()

    def _walk(self, node, out):
        magic, entries, _mx, depth = struct.unpack_from("<HHHH", node, 0)
        if magic != 0xF30A:
            raise IOError(f"inode {self.ino}: bad extent header")
        for i in range(entries):
            e = node[12 + 12 * i:24 + 12 * i]
            if depth == 0:
                lblk, ln, shi, slo = struct.unpack("<IHHI", e)
                unw = ln > 32768
                out.append((lblk, slo | (shi << 32), ln - 32768 if unw else ln, unw))
            else:
                lblk, llo, lhi, _ = struct.unpack("<IIHH", e)
                self._walk(self.fs.block(llo | (lhi << 32)), out)

    def _blockmap(self):
        bs = self.fs.bs
        per = bs // 4
        nblocks = (self.size + bs - 1) // bs
        ptrs = list(struct.unpack("<15I", self.iblock))
        out = []
        lb = 0

        def add(p):
            nonlocal lb
            if lb < nblocks and p:
                out.append((lb, p, 1, False))
            lb += 1

        def ind(p, level):
            nonlocal lb
            if lb >= nblocks:
                return
            if not p:
                lb += per ** level
                return
            for q in struct.unpack(f"<{per}I", self.fs.block(p)):
                if level == 1:
                    add(q)
                else:
                    ind(q, level - 1)
                if lb >= nblocks:
                    return
        for p in ptrs[:12]:
            add(p)
        ind(ptrs[12], 1)
        ind(ptrs[13], 2)
        ind(ptrs[14], 3)
        # merge contiguous runs
        merged = []
        for l, p, c, u in out:
            if merged and merged[-1][0] + merged[-1][2] == l and merged[-1][1] + merged[-1][2] == p:
                merged[-1] = (merged[-1][0], merged[-1][1], merged[-1][2] + 1, False)
            else:
                merged.append((l, p, c, u))
        return merged

    def chunks(self, step=8 << 20):
        """Yield the file content in pieces; holes and unwritten extents are zeros."""
        size = self.size
        if self.kind == "l" and size < 60 and self.format != "extents":
            yield self.iblock[:size]
            return
        if self.format == "inline":
            yield self.iblock[:min(size, 60)]
            return
        bs = self.fs.bs
        pos = 0
        for lblk, pblk, cnt, unw in self.extents():
            start = lblk * bs
            if start >= size:
                break
            if start > pos:
                gap = start - pos
                while gap > 0:
                    k = min(gap, step)
                    yield b"\0" * k
                    gap -= k
                pos = start
            length = min(cnt * bs, size - start)
            off = 0
            while off < length:
                k = min(step, length - off)
                yield b"\0" * k if unw else self.fs.lv.read(pblk * bs + off, k)
                off += k
            pos = start + length
        while pos < size:
            k = min(step, size - pos)
            yield b"\0" * k
            pos += k

    def data(self):
        return b"".join(self.chunks())

    def entries(self):
        if self.kind != "d":
            raise NotADirectoryError(str(self.ino))
        if self.format == "inline":
            raise IOError(f"inode {self.ino}: inline-data directory not supported")
        buf = self.data()
        bs = self.fs.bs
        for b0 in range(0, len(buf), bs):
            blk = buf[b0:b0 + bs]
            p = 0
            while p + 8 <= len(blk):
                ino, rec_len, name_len, _ft = struct.unpack_from("<IHBB", blk, p)
                if rec_len < 8:
                    break
                if ino:
                    yield blk[p + 8:p + 8 + name_len], ino
                p += rec_len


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
        return f"{ino:>10} {i.kind} {i.size:>12} {i.times['mtime']} {name}{target}"
    except Exception as e:
        return f"{ino:>10} ? ({e}) {name}"


def children(ino):
    for name, child in ino.entries():
        if name in (b".", b".."):
            continue
        yield name.decode(errors="replace"), child


def walk(fs, ino, path, depth, maxdepth, out=None):
    for n, child in children(ino):
        p = path.rstrip("/") + "/" + n
        try:
            ci = fs.inode(child)
        except Exception as e:
            print(f"  ! {p}: {e}", flush=True)
            continue
        if out is None:
            print(row(fs, p, child), flush=True)
        else:
            print("\t".join([p, ci.kind, str(ci.size), str(ci.uid), str(ci.gid), oct(ci.mode),
                             ci.times["mtime"], ci.times["ctime"], ci.times["crtime"]]), flush=True)
        if ci.kind == "d" and depth < maxdepth:
            try:
                walk(fs, ci, p, depth + 1, maxdepth, out)
            except Exception as e:
                print(f"  ! {p}: {e}", flush=True)


def grep_file(ci, p, rx, outb):
    read = 0
    rest = b""
    dec = zlib.decompressobj(31) if p.endswith(".gz") else None
    try:
        for ch in ci.chunks():
            read += len(ch)
            if dec is not None:
                ch = dec.decompress(ch)
                if dec.eof:
                    tail = dec.unused_data
                    dec = zlib.decompressobj(31)  # concatenated gzip members
                    ch += dec.decompress(tail) if tail.startswith(b"\x1f\x8b") else b""
            buf = rest + ch
            lines = buf.split(b"\n")
            rest = lines.pop()
            for ln in lines:
                if rx.search(ln):
                    outb.write(p.encode() + b": " + ln[:400] + b"\n")
        if rest and rx.search(rest):
            outb.write(p.encode() + b": " + rest[:400] + b"\n")
        status = ""
    except Exception as e:
        status = f" ERROR {e}"
    outb.flush()
    print(f"READ {p} {read}/{ci.size}{status}", file=sys.stderr, flush=True)


def grep(fs, ino, path, rx):
    outb = sys.stdout.buffer
    if ino.kind == "f":
        grep_file(ino, path, rx, outb)
        return
    for n, child in children(ino):
        p = path.rstrip("/") + "/" + n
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
    while args and args[0] == "--seg":
        f, o, n = args[1].rsplit(":", 2)
        segs.append((f, int(o), int(n)))
        args = args[2:]
    if not segs or not args:
        sys.exit(__doc__)
    fs = EXT4(LV(segs))
    cmd = args[0]
    if cmd in ("findi", "stati", "cati"):
        i = fs.inode(int(args[1]))
        if cmd == "findi":
            walk(fs, i, f"<ino {i.ino}>", 1, int(args[2]) if len(args) > 2 else 99)
        elif cmd == "stati":
            print(f"ino={i.ino} kind={i.kind} mode={oct(i.mode)} uid={i.uid} gid={i.gid} "
                  f"size={i.size} format={i.format} links={i.links} {i.times}")
        else:
            for ch in i.chunks():
                sys.stdout.buffer.write(ch)
        return
    if cmd == "info":
        print(f"bs={fs.bs} blocks={fs.blocks_count} groups={fs.ngroups} inodes={fs.inodes_count} "
              f"isize={fs.isize} 64bit={fs.is64} incompat={fs.incompat:#x} label={fs.label!r} "
              f"last_mounted_dir={fs.last_mounted!r} last_mount={ts(fs.mtime)} last_write={ts(fs.wtime)}")
    elif cmd == "ls":
        for name, ino in lookup(fs, args[1]).entries():
            print(row(fs, name.decode(errors="replace"), ino))
    elif cmd == "find":
        walk(fs, lookup(fs, args[1]), args[1], 1, int(args[2]) if len(args) > 2 else 99)
    elif cmd == "timeline":
        walk(fs, lookup(fs, args[1]), args[1], 1, 99, out=True)
    elif cmd == "stat":
        i = lookup(fs, args[1])
        print(f"ino={i.ino} kind={i.kind} mode={oct(i.mode)} uid={i.uid} gid={i.gid} "
              f"size={i.size} format={i.format} links={i.links} {i.times}")
    elif cmd == "cat":
        for ch in lookup(fs, args[1]).chunks():
            sys.stdout.buffer.write(ch)
    elif cmd == "grep":
        grep(fs, lookup(fs, args[1]), args[1], re.compile(args[2].encode(), re.I))
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main()
