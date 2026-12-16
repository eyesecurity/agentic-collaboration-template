#!/usr/bin/env python3
"""Read-only: one forward pass over a zip member (e.g. a flat vmdk inside a deflate zip) that
packs many byte ranges into ONE local file, plus a map, for later offline reading.

Usage: zip_member_pack.py ZIPFILE MEMBER OUTPREFIX RANGESFILE
RANGESFILE: one range per line, "START LENGTH" (bytes within the uncompressed member).
Overlapping/adjacent ranges are merged. Writes OUTPREFIX.bin (the ranges back to back, ascending)
and OUTPREFIX.map ("START LENGTH PACKOFFSET" per merged range). The archive is only read.
Use the .map to build xfs_ro.py --seg lists (a segs view is merged from several packs by a small helper script).

LIMITS (read before running; the template's agents must):
WRITES EVIDENCE: its output is evidence-derived. Run by the operator, or on the operator's explicit
instruction with the output location given (01_raw/ or 02_parsed/, never a tracked folder).
Forward-only: the member is decompressed from the start up to the end of the last range,
so a range near the end of a 1 TB disk costs a full pass. Batch all ranges into one run.
- `zip_member_ranges.py` writes one file per range, refuses to overwrite, and prints a
  SHA-256 per output.
- `zip_member_pack.py` merges ranges into one `.bin` plus a `.map` and prints no
  hashes: hash the `.bin` yourself before recording it. Before reading anything it
  refuses: a malformed line in RANGESFILE (blank lines and `#` comments are fine), a
  range past the member end, and an existing `.bin` or `.map`. Zero-length ranges are
  ignored. The `.map` lists a range only once its bytes are in the `.bin`; a run that
  fails part-way says so and names both files: delete them before a rerun.
"""
import os
import sys
import time
import zipfile
import zlib

CHUNK = 8 * 2**20


# A corrupt or unreadable member raises one of these mid-stream (a bad CRC only at its end).
READ_ERRORS = (zipfile.BadZipFile, zlib.error, EOFError, OSError, RuntimeError, NotImplementedError)


def main():
    if len(sys.argv) != 5:
        sys.exit("usage: zip_member_pack.py ZIPFILE MEMBER OUTPREFIX RANGESFILE")
    zpath, member, prefix, rfile = sys.argv[1:5]
    rr = []
    with open(rfile) as fr:
        for ln, line in enumerate(fr, 1):
            p = line.split()
            if not p or p[0].startswith("#"):
                continue
            try:
                if len(p) != 2:
                    raise ValueError
                s, n = int(p[0]), int(p[1])
            except ValueError:
                sys.exit(f"{rfile}:{ln}: expected \"START LENGTH\" (two integers), got {line.strip()!r}")
            if s < 0 or n < 0:
                sys.exit(f"{rfile}:{ln}: START and LENGTH must be >= 0, got {line.strip()!r}")
            if n:
                rr.append((s, n))
    if not rr:
        sys.exit(f"no ranges in {rfile} (one \"START LENGTH\" per line)")
    rr.sort()
    merged = []
    for s, n in rr:
        if merged and s <= merged[-1][0] + merged[-1][1]:
            e = max(merged[-1][0] + merged[-1][1], s + n)
            merged[-1] = (merged[-1][0], e - merged[-1][0])
        else:
            merged.append((s, n))
    try:
        z = zipfile.ZipFile(zpath)
        size = z.getinfo(member).file_size
    except KeyError:
        sys.exit(f"no member {member!r} in {zpath}")
    except (OSError, zipfile.BadZipFile) as e:
        sys.exit(f"cannot open {zpath}: {e}")
    last_end = merged[-1][0] + merged[-1][1]
    if last_end > size:
        sys.exit(f"a range ends at {last_end}, past the member end {size}")
    if not os.path.isdir(os.path.dirname(prefix) or "."):
        sys.exit(f"no such directory for OUTPREFIX: {os.path.dirname(prefix)}")
    taken = [p for p in (prefix + ".bin", prefix + ".map") if os.path.lexists(p)]
    if taken:
        sys.exit(f"output exists, not overwritten: {', '.join(taken)}. "
                 "Remove it or choose another OUTPREFIX.")
    total = sum(n for s, n in merged)
    print("ranges %d -> merged %d, %.2f GB to pack, last end %.1f GiB" % (
        len(rr), len(merged), total / 1e9, last_end / 2**30), file=sys.stderr, flush=True)
    try:
        f = z.open(member)
    except READ_ERRORS as e:
        sys.exit(f"cannot read member {member!r}: {type(e).__name__}: {e}")
    out = open(prefix + ".bin", "xb")
    try:
        mp = open(prefix + ".map", "x")
    except OSError as e:
        out.close()
        os.remove(prefix + ".bin")  # created empty by this run a moment ago
        sys.exit(f"cannot create {prefix}.map: {e}")
    pos = 0
    packed = 0
    t0 = time.time()
    last = 0

    def fail(msg):
        out.close()
        mp.close()
        sys.exit(f"{msg}\nINCOMPLETE: {prefix}.map lists only the ranges fully in {prefix}.bin; "
                 "delete both before a rerun.")

    try:
        for s, n in merged:
            while pos < s:  # skip (decompress) forward
                k = f.read(min(CHUNK, s - pos))
                if not k:
                    fail(f"member ended at {pos}, while skipping to {s}")
                pos += len(k)
                if pos - last >= 5 * 2**30:
                    last = pos
                    print("skip %.1f GiB %.0f MB/s" % (pos / 2**30, pos / (time.time() - t0) / 1e6), file=sys.stderr, flush=True)
            left = n
            while left:
                k = f.read(min(CHUNK, left))
                if not k:
                    fail(f"member ended at {pos}, inside range {s}+{n}")
                out.write(k)
                left -= len(k)
                pos += len(k)
            mp.write("%d %d %d\n" % (s, n, packed))  # only once the range is fully written
            packed += n
    except READ_ERRORS as e:
        fail(f"read or write failed at member byte {pos}: {type(e).__name__}: {e}")
    out.close()
    mp.close()
    print("DONE packed %.3f GB, %d ranges" % (packed / 1e9, len(merged)), file=sys.stderr, flush=True)


if __name__ == "__main__":
    main()
