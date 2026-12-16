<!-- Copy to EV-<NNN>-<short-slug>.md (next free number: check existing files in this
     folder) and fill in. Metadata and hashes only — never the evidence itself. See
     README.md in this folder for what may and may not go in this file. -->

# EV-{{FILL: NNN}}: {{FILL: short description}}

- Status: {{FILL: collected / under analysis / returned / destroyed}}
- Collected by: {{FILL: name / Git host handle}}
- Collected (UTC): {{FILL: YYYY-MM-DD HH:MM}}
- Source / system: {{FILL: where it came from}}
- Description: {{FILL: what it is}}
- Format / approximate size: {{FILL: format and size}}
- Hash: {{FILL: algorithm}} {{FILL: value}}
- Custodian / machine: {{FILL: who holds the original, and on which machine (name the
  machine, not just a local path — "Alice's laptop, 00_evidence/mail_export.pst")}}
- Copies: {{FILL: who else has a copy, where, when made, or "none"}}
- Shared copy: {{FILL: <ALIAS>/<path> (alias from 00_evidence/share-paths.md, never the
  real share or bucket name), for an item too large or too widely needed to sit only on
  one laptop; or "none"}}
- Derived from: {{FILL: "original", or EV-<NNN> by <tool and subcommand only, e.g.
  "velociraptor_aes_zip.py cat"; never the arguments>}}
- Local derivatives: {{FILL: 01_raw/ and 02_parsed/ paths on the custodian's machine of
  output that has no EV file of its own, or "none". Items with their own EV file are not
  listed here: they point back with "Derived from" (find them with
  grep -l "Derived from: EV-<NNN>" evidence_manifest/)}}
<!-- No passwords, keys, tokens, signed URLs or other credentials in any field. -->
- Notes: {{FILL: anything else}}

## Custody log
| When (UTC) | Who | Action |
|---|---|---|
| {{FILL}} | {{FILL}} | created in manifest |
