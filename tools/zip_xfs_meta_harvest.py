#!/usr/bin/env python3
"""Read-only: one forward pass over a zip member (a flat vmdk inside a deflate zip) that keeps
only the XFS v5 *metadata* 4 KiB blocks and drops file data.

Why: xfs_ro.py needs random access, a zip member only streams forward, and the metadata a
directory walk needs (inode chunks, directory data blocks, extent-map blocks) is scattered.
Harvesting it all in one pass lets the whole tree be walked offline, with no repeat passes.

Kept blocks (4096-byte aligned within the member):
  - inode chunks: first inode core magic 'IN' with di_version == 3 (byte 4)
  - directory data blocks: 'XDB3' (single block) and 'XDD3' (multi-block data)
  - extent-map (bmbt) blocks: 'BMA3'
  - symlink blocks: 'XSLM'
A file-data block that happens to start the same way is kept too; that is harmless (only costs
space), the reader validates what it parses.

Usage: zip_xfs_meta_harvest.py ZIPFILE MEMBER OUTPREFIX [START_BYTES [END_BYTES]]
Writes OUTPREFIX.blocks (raw 4 KiB blocks, in stream order) and OUTPREFIX.index (little-endian
uint64 member offsets, one per block, same order). The index is appended to every ~10 GiB so a
partial result stays usable. Source archive is only opened for reading.

LIMITS (read before running; the template's agents must):
WRITES EVIDENCE: its output is evidence-derived. Run by the operator, or on the operator's explicit
instruction with the output location given (01_raw/ or 02_parsed/, never a tracked folder).
One forward pass over a zip member; keeps 4 KiB blocks that look like XFS v5 inodes,
directory data, extent-map or symlink blocks.
- Assumes 4 KiB filesystem blocks and an XFS start that is 4 KiB-aligned within the
  member. Otherwise it keeps nothing useful; the walk then fails.
- XFS v5 only. Does not keep superblocks, AG headers or attribute blocks.
- Decompresses everything up to END: run time is proportional to the member size, not the
  amount kept. The index is appended to every ~10 GiB, so a stopped run is usable up to
  its last checkpoint.
- Prints DONE and exits 0 only when it read up to END (default: the member end). Refused
  before reading: START not 4 KiB-aligned, START >= END, END past the member end, an
  existing OUTPREFIX.blocks/.index. A member that ends early exits 1 with INCOMPLETE and
  the range the output covers; delete both files before a rerun.
"""
import array
import os
import re
import sys
import time
import zipfile
import zlib

# A corrupt or unreadable member raises one of these mid-stream (a bad CRC only at its end).
READ_ERRORS = (zipfile.BadZipFile, zlib.error, EOFError, OSError, RuntimeError, NotImplementedError)

BLK = 4096
CHUNK = 64 * 2**20  # multiple of BLK
CAND = re.compile(rb"[IXB]")


def keep(b):
    h = b[:4]
    if h[:2] == b"IN":
        return len(b) > 4 and b[4] == 3
    return h in (b"XDB3", b"XDD3", b"BMA3", b"XSLM")


def main():
    if not 4 <= len(sys.argv) <= 6:
        sys.exit("usage: zip_xfs_meta_harvest.py ZIPFILE MEMBER OUTPREFIX [START_BYTES [END_BYTES]]")
    zpath, member, prefix = sys.argv[1:4]
    try:
        start = int(sys.argv[4]) if len(sys.argv) > 4 else 0
        end = int(sys.argv[5]) if len(sys.argv) > 5 else None
    except ValueError:
        sys.exit("START and END must be integers (bytes)")
    if start < 0 or start % BLK:
        sys.exit(f"START {start} must be >= 0 and a multiple of {BLK}")
    try:
        z = zipfile.ZipFile(zpath)
        size = z.getinfo(member).file_size
    except KeyError:
        sys.exit(f"no member {member!r} in {zpath}")
    except (OSError, zipfile.BadZipFile) as e:
        sys.exit(f"cannot open {zpath}: {e}")
    if end is None:
        end = size
    elif end > size:
        sys.exit(f"END {end} is past the member end {size}")
    if start >= end:
        sys.exit(f"START {start} is at or past END {end} (member size {size})")
    if not os.path.isdir(os.path.dirname(prefix) or "."):
        sys.exit(f"no such directory for OUTPREFIX: {os.path.dirname(prefix)}")
    taken = [p for p in (prefix + ".blocks", prefix + ".index") if os.path.lexists(p)]
    if taken:
        sys.exit(f"output exists, not overwritten: {', '.join(taken)}. "
                 "Remove it or choose another OUTPREFIX.")
    try:
        f = z.open(member)
    except READ_ERRORS as e:
        sys.exit(f"cannot read member {member!r}: {type(e).__name__}: {e}")
    out = open(prefix + ".blocks", "xb")
    try:
        fi = open(prefix + ".index", "xb")  # reserved now, only ever appended to
    except OSError as e:
        out.close()
        os.remove(prefix + ".blocks")  # created empty by this run a moment ago
        sys.exit(f"cannot create {prefix}.index: {e}")
    idx = array.array("Q")
    written = 0
    covered = start  # member bytes whose kept blocks are all on disk and in the index

    def checkpoint():
        nonlocal written, covered
        out.flush()  # blocks first: the index never lists a block that is not on disk
        idx[written:].tofile(fi)
        fi.flush()
        written = len(idx)
        covered = pos

    pos = 0
    t0 = time.time()
    last_report = last_flush = 0
    try:
        while pos < start:
            n = min(CHUNK, start - pos)
            b = f.read(n)
            if not b:
                sys.exit(f"INCOMPLETE: member ended at {pos} while skipping to START {start}; "
                         f"{prefix}.blocks and .index are empty: delete them before a rerun.")
            pos += len(b)
        while pos < end:
            b = f.read(min(CHUNK, end - pos))
            if not b:
                break  # reported after the last checkpoint, below
            # first byte of every 4 KiB block, then only look at likely candidates
            firsts = b[::BLK]
            for m in CAND.finditer(firsts):
                o = m.start() * BLK
                blk = b[o:o + BLK]
                if len(blk) == BLK and keep(blk):
                    out.write(blk)
                    idx.append(pos + o)
            pos += len(b)
            if pos - last_report >= 5 * 2**30:
                last_report = pos
                el = time.time() - t0
                print("pos %.1f GiB kept %d blocks (%.1f MiB) %.0f MB/s" % (
                    pos / 2**30, len(idx), len(idx) * BLK / 2**20, (pos - start) / el / 1e6), file=sys.stderr, flush=True)
            if pos - last_flush >= 10 * 2**30:
                last_flush = pos
                checkpoint()
    except READ_ERRORS as e:
        err = f"{type(e).__name__}: {e}"
    else:
        err = None
    try:
        checkpoint()
        out.close()
        fi.close()
    except OSError as e:  # e.g. the disk filled up: what the last checkpoint wrote stands
        err = err or f"{type(e).__name__}: {e}"
    if err or pos < end:
        why = f"read or write failed at member byte {pos} ({err})" if err else f"member ended at {pos}, expected {end}"
        sys.exit(f"INCOMPLETE: {why}; output covers bytes {start}-{covered} only. "
                 "Keep it as a partial result or delete both files before a rerun.")
    print("DONE pos %.1f GiB kept %d blocks (%.1f MiB)" % (pos / 2**30, len(idx), len(idx) * BLK / 2**20), file=sys.stderr, flush=True)


if __name__ == "__main__":
    main()
