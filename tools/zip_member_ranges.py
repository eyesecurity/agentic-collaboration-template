#!/usr/bin/env python3
"""Read-only: copy byte ranges of a zip member (e.g. a flat vmdk inside a deflate zip)
to local files in one forward pass, without extracting the whole member.

Usage: zip_member_ranges.py ZIPFILE MEMBER OUTDIR START:LENGTH[:NAME] ...
Offsets are bytes within the uncompressed member. Prints SHA-256 of each output and
progress to stderr. The source archive is only opened for reading.

LIMITS (read before running; the template's agents must):
WRITES EVIDENCE: its output is evidence-derived. Run by the operator, or on the operator's explicit
instruction with the output location given (01_raw/ or 02_parsed/, never a tracked folder).
Forward-only: the member is decompressed from the start up to the end of the last range,
so a range near the end of a 1 TB disk costs a full pass. Batch all ranges into one run.
- `zip_member_ranges.py` writes one file per range into OUTDIR and prints a SHA-256 per
  output. Before reading anything it refuses: overlapping ranges (use
  `zip_member_pack.py`; separate runs cost a full pass each), a range past the member
  end, a NAME that is not a plain file name (no `/`, `\\`, `..` or control characters),
  two NAMEs that differ only in case, and outputs that already exist. A run that fails
  part-way names the files it left; delete them before a rerun.
- `zip_member_pack.py` merges ranges into one `.bin` plus a `.map` and prints no
  hashes: hash the `.bin` yourself before recording it.
"""
import hashlib
import os
import sys
import time
import unicodedata
import zipfile
import zlib

CHUNK = 8 * 2**20


# A corrupt or unreadable member raises one of these mid-stream (a bad CRC only at its end).
READ_ERRORS = (zipfile.BadZipFile, zlib.error, EOFError, OSError, RuntimeError, NotImplementedError)


def main():
    if len(sys.argv) < 5:
        sys.exit("usage: zip_member_ranges.py ZIPFILE MEMBER OUTDIR START:LENGTH[:NAME] ...")
    zpath, member, outdir = sys.argv[1:4]
    ranges = []
    for spec in sys.argv[4:]:
        parts = spec.split(":")
        if len(parts) not in (2, 3):
            sys.exit(f"bad range {spec!r}: expected START:LENGTH[:NAME]")
        try:
            start, length = int(parts[0]), int(parts[1])
        except ValueError:
            sys.exit(f"bad range {spec!r}: START and LENGTH must be integers")
        if start < 0 or length < 0:
            sys.exit(f"bad range {spec!r}: START and LENGTH must be >= 0")
        name = parts[2] if len(parts) == 3 else f"range_{start}_{length}.bin"
        # NAME is a plain file name inside OUTDIR: no way out of it, nothing that forges a
        # second line in the hash output.
        if (not name or name in (".", "..") or "/" in name or "\\" in name
                or not name.isprintable()):
            sys.exit(f"bad NAME {name!r}: a plain file name, no path separators or control characters")
        ranges.append((start, length, name))
    ranges.sort()
    # Checked before anything is read or written: the stream only goes forward, so an
    # overlapping range would be copied from the wrong offset under the right label.
    nonempty = [r for r in ranges if r[1]]  # a zero-length range copies nothing, overlaps nothing
    for (s1, l1, n1), (s2, _, n2) in zip(nonempty, nonempty[1:]):
        if s2 < s1 + l1:
            sys.exit(f"ranges overlap: {n1} ({s1}+{l1}) and {n2} (starts {s2}); use "
                     "zip_member_pack.py, which merges them in one pass")
    names = [n for _, _, n in ranges]
    # Compared the way case-insensitive, normalising filesystems (APFS, NTFS) compare them.
    if len({unicodedata.normalize("NFC", n).casefold() for n in names}) != len(names):
        sys.exit("two ranges have the same output name (compared ignoring case and Unicode form)")
    try:
        z = zipfile.ZipFile(zpath)
        size = z.getinfo(member).file_size
    except KeyError:
        sys.exit(f"no member {member!r} in {zpath}")
    except (OSError, zipfile.BadZipFile) as e:
        sys.exit(f"cannot open {zpath}: {e}")
    s, n, name = ranges[-1]
    if s + n > size:
        sys.exit(f"range {name} ends at {s + n}, past the member end {size}")
    taken = [n for n in names if os.path.lexists(os.path.join(outdir, n))]
    if taken:
        sys.exit(f"output exists in {outdir}, not overwritten: {', '.join(taken)}. "
                 "Remove it or choose another OUTDIR.")
    os.makedirs(outdir, exist_ok=True)
    try:
        f = z.open(member)
    except READ_ERRORS as e:
        sys.exit(f"cannot read member {member!r}: {type(e).__name__}: {e}")
    pos, t0 = 0, time.time()
    written, current = [], None  # finished outputs; the one being written

    def fail(msg):
        if written:
            msg += f"\nComplete outputs left in {outdir}: {', '.join(written)}"
        if current:
            msg += f"\nIncomplete output left: {os.path.join(outdir, current)}"
        if written or current:
            msg += "\nDelete them before a rerun."
        sys.exit(msg)

    try:
        for start, length, name in ranges:
            while pos < start:
                n = len(f.read(min(CHUNK, start - pos)))
                if not n:
                    fail(f"member ended at {pos}, while skipping to {start}")
                pos += n
                if pos % (2**30) < CHUNK:
                    print(f"skip {pos/2**30:.1f} GiB {pos/(time.time()-t0)/1e6:.0f} MB/s",
                          file=sys.stderr, flush=True)
            h = hashlib.sha256()
            out = os.path.join(outdir, name)
            left = length
            with open(out, "xb") as o:
                current = name  # exists now; incomplete until its hash is printed
                while left:
                    b = f.read(min(CHUNK, left))
                    if not b:
                        fail(f"member ended at {pos}, inside range {name}")
                    o.write(b)
                    h.update(b)
                    left -= len(b)
                    pos += len(b)
                    if pos % (2**30) < CHUNK:
                        print(f"copy {pos/2**30:.1f} GiB", file=sys.stderr, flush=True)
            written.append(name)
            current = None
            print(f"{h.hexdigest()}  {name}  member_offset={start} length={length}", flush=True)
    except FileExistsError as e:
        current = None
        fail(f"output appeared during the run, not overwritten: {e.filename}")
    except READ_ERRORS as e:
        fail(f"read or write failed at member byte {pos}: {type(e).__name__}: {e}")


if __name__ == "__main__":
    main()
