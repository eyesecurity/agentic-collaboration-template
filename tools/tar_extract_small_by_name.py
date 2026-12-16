#!/usr/bin/env python3
"""Stream a .tar read-only once and copy small members whose path matches a regex to OUTDIR (flattened names).
Usage: python3 -I tar_extract_small_by_name.py TAR OUTDIR REGEX [MAXBYTES]
Output names keep only [A-Za-z0-9._-] (everything else becomes '_'), so a member name from the evidence can never
leave OUTDIR on any OS. Existing files are never overwritten: a name collision is reported as SKIPPED.
Members over MAXBYTES are reported as SKIPPED too.

LIMITS (read before running; the template's agents must):
WRITES EVIDENCE: its output is evidence-derived. Run by the operator, or on the operator's explicit
instruction with the output location given (01_raw/ or 02_parsed/, never a tracked folder).
- Plain (uncompressed) `.tar` only. It opens the tar as an uncompressed stream, so a
  `.tar.gz` fails.
- Members larger than MAXBYTES (default 50 MB) are not copied; each is reported as
  `SKIPPED (over MAXBYTES)` on stderr and counted in `skipped`.
- Output names are the member path with `/` replaced by `__` and every character outside
  `[A-Za-z0-9._-]` replaced by `_`, cut to the last 200 characters. Existing files are
  never overwritten: two paths that map to the same name give `SKIPPED (name collision)`
  for the second. Use an empty OUTDIR per run. Read stderr and the `skipped` count before
  treating the copy as complete.
"""
import sys, tarfile, re, os
tar, out, rx = sys.argv[1], sys.argv[2], re.compile(sys.argv[3])
mx = int(sys.argv[4]) if len(sys.argv) > 4 else 50_000_000
os.makedirs(out, exist_ok=True)
root = os.path.realpath(out)
n = hit = skipped = 0
with tarfile.open(tar, 'r|') as t:
    for m in t:
        n += 1
        if not (m.isfile() and rx.search(m.name)):
            continue
        if m.size > mx:
            skipped += 1; print('SKIPPED (over MAXBYTES)', m.name, m.size, file=sys.stderr); continue
        name = re.sub(r'[^A-Za-z0-9._-]', '_', m.name.replace('/', '__'))[-200:].lstrip('.') or 'member'
        dest = os.path.realpath(os.path.join(root, name))
        if os.path.dirname(dest) != root:
            skipped += 1; print('SKIPPED (unsafe name)', m.name, file=sys.stderr); continue
        try:
            o = open(dest, 'xb')
        except FileExistsError:
            skipped += 1; print('SKIPPED (name collision)', m.name, '->', name, file=sys.stderr); continue
        f = t.extractfile(m)
        with o:
            while True:
                b = f.read(1 << 20)
                if not b: break
                o.write(b)
        hit += 1; print(m.name, m.size, name)
print('members', n, 'matched', hit, 'skipped', skipped)
