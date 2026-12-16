# tools/ — evidence readers and their limits

**Read a tool's `LIMITS` (in its docstring) before you run it.** They list what the tool
cannot see and where it fails *silently*. This file holds the index, the rules that apply
to every tool, and the limits the filesystem readers share. A result produced by one of these tools is only as
complete as its limits allow: when a limit applies to your question, name it in the
"what was not read" part of your result, in your own words; when a `LIMITS` line asks
for a check, run it (see the rules below).

The readers come from a real engagement, where they worked on the evidence
that case had. They have no automated tests. The limits below come from reading the
code, not from tests; a limit marked *untested* is a code path that exists but that the
engagement may never have exercised.

## Rules that apply to every tool

- Run Python tools as `python3 -I tools/<tool>.py ...` (Python 3.8+, standard library
  only). On Windows add `-X utf8`.
- Every source (image, segment, zip, tar, log) is opened read-only. No tool mounts
  anything or writes next to the source.
- **Stdout can hold evidence content** (file contents, matching log lines, paths). Send
  it to a subfolder of its own (one per stream or task) under `01_raw/` in the main checkout, never to a
  tracked folder. Tracked files get counts, hashes and masked excerpts only.
- **Tools that write evidence-derived files** are marked *writes evidence* below. Their
  output goes to `01_raw/` or `02_parsed/` in the main checkout. The `ir-investigator`
  stream does not run them on its own: the operator runs them, or explicitly tells the
  stream to and names the output folder under `01_raw/` or `02_parsed/`. Record the
  output and its hash in `evidence_manifest/` ("Derived from: EV-<NNN> by <tool>": the
  tool and subcommand only, never arguments, which can hold a password).
- "Not found" from a filesystem reader is not "absent" (see *Shared limits of the
  filesystem readers*).
- **A `LIMITS` line that asks for a check is a check, not a limit** (for example
  `xfs_ro.py`'s first-use hash comparison). Run it before you rely on the command, and
  report the file, where the expected hash came from, both hashes, and match or
  mismatch. If `CASE.md` already records the check for this image, cite it. On a
  mismatch, use nothing from that command.

## Which tool for which evidence

```mermaid
flowchart TD
  A[Evidence shape?] --> V[Velociraptor offline collection<br/>password-protected zip]
  A --> D[Disk export folder<br/>VMDK descriptors + flat files]
  A --> Z[Disk image inside a deflate zip]
  A --> R[Raw image / LV segment files<br/>random access]
  A --> T[Plain .tar of logs]
  A --> L[auditd logs]
  V --> vaz[velociraptor_aes_zip.py]
  D --> vmi[vmdk_inventory.py<br/>is the export complete?]
  vmi --> R
  Z --> zlp[zipdisk_lvm_probe.py<br/>partitions + LVM metadata]
  zlp --> zr[zip_member_ranges.py / zip_member_pack.py<br/>copy byte ranges out]
  zlp --> zh[zip_xfs_meta_harvest.py<br/>keep XFS metadata only]
  zh --> xrh[xfs_ro_harvest.py<br/>walk tree, no file data]
  zr --> R
  R --> lvm[lvm_dm_tables.py<br/>LV layout from LVM metadata]
  lvm --> fs{Filesystem?}
  fs -->|XFS| xfs[xfs_ro.py<br/>+ xfs_grep_stream.py, xfs_head.py]
  fs -->|ext2/3/4| ext[ext4_ro.py]
  fs -->|XFS, Linux host with xfs_db| xex[xfs_extract.py]
  T --> tar[tar_extract_small_by_name.py]
  L --> aud[audit_exec.awk]
```

| Tool | Input | Writes evidence | Runs on |
|---|---|---|---|
| `xfs_ro.py` | LV as segment files | no | any OS |
| `ext4_ro.py` | LV as segment files | no | any OS |
| `xfs_grep_stream.py` | LV segments + one path | no | any OS |
| `xfs_head.py` | LV segments + paths | no | any OS |
| `xfs_extract.py` | block device / image + inode | **yes** | Linux (`xfs_db`) |
| `xfs_ro_harvest.py` | segments + metadata harvest | no | any OS |
| `zip_xfs_meta_harvest.py` | disk image member in a zip | **yes** | any OS |
| `zip_member_ranges.py` | disk image member in a zip | **yes** | any OS |
| `zip_member_pack.py` | disk image member in a zip | **yes** | any OS |
| `zipdisk_lvm_probe.py` | disk image member in a zip | no | any OS |
| `lvm_dm_tables.py` | raw disk image | no | any OS (output is for Linux `dmsetup`) |
| `vmdk_inventory.py` | export folders | no | any OS |
| `velociraptor_aes_zip.py` | Velociraptor collection zip | no | any OS with OpenSSL `libcrypto` |
| `tar_extract_small_by_name.py` | plain `.tar` | **yes** | any OS |
| `audit_exec.awk` | auditd log files | no | any `awk` |

## Shared limits of the filesystem readers

Applies to `xfs_ro.py`, `ext4_ro.py` and everything built on `xfs_ro.py`.

- **Segments.** The LV is the `--seg FILE:OFFSET:LENGTH` list, concatenated in order.
  `HOLE:0:LENGTH` marks a part you do not have; any read into it fails loudly with
  `offset N in HOLE segment`. A wrong offset or order does not fail loudly: it shows up
  as `not XFS` / `not ext2/3/4`, bad inode magic, or garbage names. Get the layout from
  `lvm_dm_tables.py` or `zipdisk_lvm_probe.py`, not by guessing.
- **Symlinks are not followed in paths.** A path through a symlinked directory (for
  example `/lib` -> `usr/lib` on newer RHEL) gives `FileNotFoundError`. Look the link up
  with `ls` on its parent and use the target path, or use the inode commands.
- **Names.** Lookups are byte-exact and case-sensitive. Listings decode non-UTF-8 names
  with replacement characters, so such a name cannot be looked up by its printed form:
  use `findi` / `stati` / `cati` with the inode number from the listing.
- **No journal replay.** You read the on-disk state as exported. A crash-consistent
  snapshot can lack the last committed metadata changes. For ext4, `info` prints
  `incompat=`; bit `0x4` set means the journal needed recovery.
- **No deleted files.** Freed inodes and deleted directory entries are not shown or
  recovered. Absence of a file in a listing says nothing about whether it existed.
- **Not read:** extended attributes, ACLs, SELinux labels.
- **Times** are printed in UTC.
- **`grep` reports its coverage on stderr; read it.** Per file: `READ path
  bytes_read/size`, with `ERROR ...` when the file failed part-way. Per directory entry
  whose inode cannot be read (bad magic, a HOLE): `SKIPPED path (inode unreadable: ...)`.
  The search covers exactly the files with a clean `READ` line where `bytes_read` equals
  `size`; everything else is unread and goes into your result as such.
- **`grep` decompresses only files whose name ends in `.gz`.** `.bz2`, `.xz`, `.zst`,
  `.Z`, zip and tar members, and gzip files without the `.gz` name are searched as raw
  bytes and will not match.
- **A positive control must cover every format the negative claims.** A plain-text
  control that fires proves nothing about `.gz` files in the same search: show it firing
  inside a decompressed `.gz` (or another compressed format) too, or say those files are
  outside what the zero covers.


## Per-tool limits live in the tool

Each tool's own limits are in its docstring (top of the file; for `audit_exec.awk` the
comment header), under `LIMITS`, next to the code they describe. Read them before you run
the tool, together with the shared rules and shared filesystem-reader limits above. When
you change a tool, change its `LIMITS` in the same commit.

