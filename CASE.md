# CASE: {{FILL: codename}}

<!-- TEMPLATE. The shared state file. Every person and every Claude session re-reads it
     after a pull, so keep the top of the file current and short.
     Every value to fill in is marked {{FILL: ...}}. Find the rest with: grep -n '{{FILL' -->

## Current state (update on every change)
- Status: {{FILL: open / contained / closed}}
- Last update: {{FILL: YYYY-MM-DD HH:MM UTC}}, {{FILL: who}}
- Open requests / waiting on: {{FILL: open requests}}
- Next actions and owners: {{FILL: next actions}}

## Triage (filled by /new-case; keep updated)
- Customer / codename: {{FILL: customer}} / {{FILL: codename}}
- Case ID: {{FILL: case ID or "none"}}
- Case lead / team: {{FILL: case lead and team, with Git host handles}}
- Customer contacts (and who may contact them): {{FILL: contacts by role; names only if agreed}}
- Detected: {{FILL: when (UTC), how, by whom}}
- What happened: {{FILL: short description}}
- Incident type: {{FILL: incident type}}
- Attacker still active: {{FILL: yes / no / unknown}}
- Affected systems, accounts, environments: {{FILL: affected}}
- Known indicators (defanged): {{FILL: indicators}}
- First / last known attacker activity: {{FILL: first / last activity (UTC)}}
- Actions already taken: {{FILL: actions taken, by whom, when}}
- Evidence collected and location: {{FILL: short summary; the full per-item list lives in
  `evidence_manifest/`}}
- Deliverables and deadlines: {{FILL: deliverables and deadlines (UTC)}}
- Open questions: {{FILL: open questions}}

Details that may not be committed (for example customer staff names or mailbox
addresses, if the handling rules exclude them) are kept in `00_evidence/case_private.md`,
which is not tracked. This file then refers to them by role.

## Scope
- In scope: {{FILL: in scope}}
- Out of scope / needs extension first: {{FILL: out of scope}}
- Environments Claude may query (read-only): {{FILL: environments}}
- Read-only identity for the case: {{FILL: yes / no / planned, per environment}}

## Handling rules
- What may be committed: {{FILL: work products, masked excerpts, ...}}
- What must never be committed: {{FILL: evidence, raw logs, secrets, personal data, ...}}
- Triage details agreed for commit: {{FILL: which contact names, addresses, indicators may be in this file}}
- Who may contact the customer and third parties: {{FILL: who}}
- Who may approve text for external use: {{FILL: who}}
- Repo visibility: {{FILL: private / internal / local only; checked how, or confirmed by whom}}

## Folder layout
| Folder | Content | Tracked in Git |
|---|---|---|
| `00_evidence/` | Original evidence, read-only; `case_private.md` | No |
| `01_raw/` | Extracted raw data, including raw tool output (stdout that may hold evidence content) and progress files, in a subfolder per stream or task (for example `<host-or-topic>-<YYYYMMDD-HHMMSS>-<n>/`; never shared by two at once) | No |
| `02_parsed/` | Parsed copies of raw data | No |
| `evidence_manifest/` | One file per evidence item: metadata and hash, never the evidence itself (see its `README.md`) | Yes |
| `03_analysis/` | Analysis notes and findings | Yes |
| `04_timeline/` | Timeline | Yes |
| `05_handoff/` | Stakeholder messages and handoff material | Yes |
| `tools/` | Scripts | Yes |

The untracked folders do not come with a clone. Each teammate creates them once:
`mkdir -p 00_evidence 01_raw 02_parsed`.

Evidence collected by any analyst, on any machine, gets an entry in `evidence_manifest/`
(one file per item, `EV-<NNN>-<slug>.md` from `_TEMPLATE.md`) — that is the shared,
git-tracked list of what exists and who holds it. The table below is for
case/workspace-level events only (for example a handover), not individual evidence items.

## Chain of custody (workspace / case-level events)
| When (UTC) | Who | Item | Action | Hash |
|---|---|---|---|---|
