# Evidence manifest

Tracks *what evidence exists and who holds it* — never the evidence itself. The actual
bytes stay on whichever analyst's machine collected them, under their own local
`00_evidence/` / `01_raw/` / `02_parsed/` (untracked, never pushed). This folder is the
only git-tracked record that ties those local copies together across analysts.

## One file per item, not one shared table

Each evidence item gets its own file: `EV-<NNN>-<short-slug>.md`, copied from
`_TEMPLATE.md`. Do not keep a single running table — with several analysts on their own
machines, each adding items on their own branch, a shared append-only table conflicts on
almost every merge. Separate files merge cleanly.

- Numbers are assigned sequentially by whoever adds the item. If two people pick the same
  number on parallel branches, the PR for the second one shows the collision: rename that
  file to the next free number before merging. Never renumber a file once its PR has
  merged — other commits may already refer to that ID.
- `CASE.md`'s "Chain of custody" table stays for case/workspace-level events (for example
  "workspace created", "case handed off"). Per-item custody — collection, copies, returns,
  destruction — lives in that item's file here; its history is `git log` on the file.

## What goes in a manifest file, and what never does

Metadata and hashes only: description, source system, who collected it and when, hash,
who currently holds the original and on which machine, who has copies, status. A hash is
safe to commit; the evidence is not.

Never paste: evidence content, raw log excerpts, screenshots of evidence, secrets, or
personal data beyond what `CASE.md` → "Handling rules" / the commit consent allows.
Defang any indicator the same way the rest of the case does. Local paths under
`00_evidence/`, `01_raw/`, `02_parsed/` are fine to name (they are never pushed), but
describe the machine too — a bare path is meaningless once it is not your own laptop.
"Alice's laptop" names the analyst's machine and is fine; customer host, user and
mailbox names inside a path are masked as the commit consent requires.

Stdout and progress files in a stream's or task's folder under `01_raw/` are not evidence items; they get
an entry only when a finding rests on them. Files written by a *writes evidence* tool
always get an entry, with "Derived from" pointing at its source item. "Derived from" names
the tool and subcommand, never its arguments: some tools take a password on the command
line. An item too large for a laptop goes to a share or bucket; "Shared copy" gets its
alias path (`SHARE-A/...`, resolved through `00_evidence/share-paths.md`), never the real
share or bucket name.

## Workflow

Same branch → PR → squash-merge flow as any other artefact (see `CLAUDE.md`). Whoever
collects an item or takes custody of it adds or updates its file as its own small PR.
