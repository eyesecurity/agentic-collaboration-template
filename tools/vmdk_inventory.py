#!/usr/bin/env python3
"""Read-only inventory of VMDK restore folders: is each disk export complete?

For every VMDK descriptor found (loose on disk, or inside a .zip), compares the
extent size the descriptor *declares* against the size of the flat file that is
actually present. That difference is what distinguishes a complete export from a
truncated one, a common failure mode for large exports.

Usage:
  vmdk_inventory.py DIR [DIR ...]          # one row per disk, TSV on stdout
  vmdk_inventory.py --names DIR [DIR ...]  # also print share/folder names

Opens every source read-only. Never writes to the source. Reads only descriptors
and zip central directories -- it does not read disk content, so it is cheap even
on multi-TB folders. Flat files are measured with stat(), not read.

Columns:
  folder  disk  form  declared_bytes  actual_bytes  pct  status  mtime

status:
  COMPLETE    actual == declared
  TRUNCATED   actual < declared        <- do not analyse; ask for a re-export
  OVERSIZE    actual > declared        <- unexpected; investigate before use
  INPROGRESS  a .crdownload/Unconfirmed file is present in the folder
  NOFLAT      descriptor present, flat file absent

LIMITS (read before running; the template's agents must):
Compares the size each descriptor declares with the flat file that is present (loose or
inside a top-level `.zip`), without reading disk content.
- Meaningful for flat exports (`FLAT`/`VMFS` extents). For `SPARSE` extents,
  streamOptimized single-file VMDKs and snapshot delta disks (`-000001.vmdk`), the file
  is smaller than the declared capacity by design and is reported `TRUNCATED` — a false
  alarm.
- Only `RW` extents are counted; `RDONLY`/`NOACCESS` extents are not listed.
- Looks one level deep in each folder given; subfolders are not scanned.
- For disks inside a zip, `mtime` is the zip's, not the member's.
- An active download anywhere in the folder marks every row `INPROGRESS`.
"""
import os
import re
import sys
import zipfile

EXTENT_RE = re.compile(rb'^RW\s+(\d+)\s+\w+\s+"([^"]+)"', re.M)
SECTOR = 512


def parse_descriptor(data):
    """Return [(declared_bytes, flat_name), ...] from descriptor text."""
    return [(int(n) * SECTOR, f.decode("ascii", "replace"))
            for n, f in EXTENT_RE.findall(data)]


def scan_loose(folder, rows, inprogress):
    try:
        names = os.listdir(folder)
    except OSError as e:
        rows.append((os.path.basename(folder), "-", "-", 0, 0, "", f"ERROR {e.strerror}", ""))
        return
    for name in sorted(names):
        if not name.endswith(".vmdk") or "-flat" in name or "-ctk" in name:
            continue
        path = os.path.join(folder, name)
        try:
            with open(path, "rb") as fh:
                desc = fh.read(65536)
        except OSError:
            continue
        for declared, flat in parse_descriptor(desc):
            fpath = os.path.join(folder, flat)
            try:
                st = os.stat(fpath)
                actual, mtime = st.st_size, st.st_mtime
            except OSError:
                rows.append((os.path.basename(folder), name, "loose",
                             declared, 0, "", "NOFLAT", ""))
                continue
            rows.append((os.path.basename(folder), name, "loose", declared, actual,
                         pct(actual, declared),
                         "INPROGRESS" if inprogress else status(actual, declared),
                         iso(mtime)))


def scan_zip(zpath, rows, inprogress):
    folder = os.path.basename(os.path.dirname(zpath))
    label = os.path.basename(zpath)
    try:
        zf = zipfile.ZipFile(zpath)
    except Exception as e:
        rows.append((folder, label, "zip", 0, 0, "", f"ERROR {type(e).__name__}", ""))
        return
    sizes = {i.filename: i.file_size for i in zf.infolist()}
    method = {i.filename: i.compress_type for i in zf.infolist()}
    for info in zf.infolist():
        n = info.filename
        if not n.endswith(".vmdk") or "-flat" in n or "-ctk" in n:
            continue
        try:
            desc = zf.open(n).read(65536)
        except Exception:
            continue
        for declared, flat in parse_descriptor(desc):
            actual = sizes.get(flat)
            form = "zip/deflate" if method.get(flat) == 8 else "zip/stored"
            if actual is None:
                rows.append((folder, f"{label}:{n}", form, declared, 0, "", "NOFLAT", ""))
                continue
            rows.append((folder, f"{label}:{n}", form, declared, actual,
                         pct(actual, declared),
                         "INPROGRESS" if inprogress else status(actual, declared),
                         iso(os.stat(zpath).st_mtime)))


def status(actual, declared):
    if actual == declared:
        return "COMPLETE"
    return "TRUNCATED" if actual < declared else "OVERSIZE"


def pct(actual, declared):
    return f"{100.0 * actual / declared:.1f}%" if declared else ""


def iso(ts):
    import datetime
    return datetime.datetime.fromtimestamp(
        ts, datetime.timezone.utc).strftime("%Y-%m-%d %H:%M")


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    rows = []
    for folder in args:
        try:
            names = os.listdir(folder)
        except OSError:
            names = []
        # An active download anywhere in the folder makes every size provisional.
        inprogress = any(n.endswith(".crdownload") or n.startswith("Unconfirmed")
                         for n in names)
        scan_loose(folder, rows, inprogress)
        for n in sorted(names):
            if n.endswith(".zip"):
                scan_zip(os.path.join(folder, n), rows, inprogress)
        if inprogress:
            active = [n for n in names
                      if n.endswith(".crdownload") or n.startswith("Unconfirmed")]
            rows.append((os.path.basename(folder), f"({len(active)} active downloads)",
                         "-", 0, 0, "", "INPROGRESS", ""))
    print("folder\tdisk\tform\tdeclared_bytes\tactual_bytes\tpct\tstatus\tmtime_utc")
    for r in rows:
        print("\t".join(str(x) for x in r))


if __name__ == "__main__":
    main()
