---
name: new-case
description: Set up this repo as a new shared case workspace. Runs a short triage interview (customer, what happened, what is known, scope, environments, team, handling rules, Git repo), fills CLAUDE.md and CASE.md, creates the folder layout, enables the hooks and, after confirmation, connects or creates the private remote. Use when the user runs /new-case or asks to start, set up, initialise or install a new case from the template.
---

# /new-case: triage and workspace setup

You turn a fresh copy of the template into a working case repo. Work in this order. Do
not skip the confirmation steps. Every value to fill in the template is marked
`{{FILL: ...}}`; `grep -n '{{FILL' CLAUDE.md CASE.md` finds them.

## 0. Pre-checks

1. **Is this a fresh template?** Continue only if all of these are true:
   - Either `gitignore.template` exists (fresh), or the workspace has been prepared by
     `tools/bootstrap-case.sh` (a named `# CASE: ...` heading, the case default-deny
     `.gitignore`, and `core.hooksPath=.githooks`; on a fresh clone the local hook
     setting may still be unset). In prepared mode, keep the codename, Git history,
     hooks, settings, imports and runtime files. Only complete the remaining triage.
   - `grep -c '{{FILL' CLAUDE.md CASE.md` finds markers in both files;
   - the "Chain of custody" table in `CASE.md` has no data rows:
     `sed -n '/^## Chain of custody/,$p' CASE.md | tail -n +4 | grep -c '|'` prints 0.
   Otherwise the workspace is already set up (or partly set up): stop, tell the user what
   you found, and do not overwrite anything.
2. **Tools.** Required: `git`, `jq` and `python3` (the sync hook uses Python to bound
   fetches, or GNU `timeout` if Python is missing; the tools in `tools/` and the
   optional cloud CLI guard need Python). Optional: `gh`,
   only needed for a GitHub remote (`gh auth status`). Report what is missing and how to
   install it (macOS: `brew install jq` for missing jq). Stop if a required tool is missing.
3. Do not run any cloud CLI during setup.
4. **Git state.** Detect it and remember it for round 5 and step 4:
   - Compare `git rev-parse --show-toplevel` (resolved with `pwd -P`) with this folder.
   - **A. No repo:** the command fails.
   - **P. Inside another repo:** the top level is a parent folder. Stop and tell the user:
     the template must be its own repo. Do not run `git init` inside another repo without
     explicit confirmation. (The sync hook already refuses to touch the parent repo.)
   - **B. Repo, no remote:** `git remote get-url origin` fails.
   - **C. Repo with remote:** inspect all fetch and push URLs (`git remote get-url
     --all origin` and `git remote get-url --push --all origin`) and note the current
     branch. Stop if any URL points to the shared template; create a private case from the
     template or export its contents to a new folder. For a case remote, run
     `git fetch origin`. The remote counts as "template only" if both are true:
     - `git ls-tree -r --name-only origin/main | while read -r f; do [ -e "$f" ] || echo "$f"; done`
       prints nothing (every file on the remote also exists here);
     - `git show origin/main:CASE.md | grep -c '{{FILL'` is more than 0.
     Anything else (a remote with its own case history) is "not empty". Also note whether
     the remote is on GitHub: the PR flow in `CLAUDE.md` uses `gh`.
   Also note uncommitted changes (`git status --short`); never discard them.

## 1. Triage interview

Ask in rounds. Use `AskUserQuestion` for choices; ask open questions as plain text and
wait for the answer. Accept "unknown" for any answer and record it as an open question.
Never invent facts: everything you write comes from the user's answers. Convert all
times to UTC and keep the original timezone in brackets.

**Round 1: case identity**
- Customer (organisation name) and the short **codename** to use in repo, branch and file
  names. Recommend a codename that does not reveal the customer.
- Case ID / ticket reference, if any.
- Case lead (person who owns decisions) and team members (names and Git host handles).
- Customer contacts who may be contacted, and by whom.

**Round 2: what happened**
- How and when the incident was detected, and by whom.
- Short description in the user's words.
- Incident type (choice, multi-select): account compromise, ransomware, data theft /
  exfiltration, fraud / payment abuse, malware, web application compromise, insider,
  other.
- Is the attacker believed to be still active? (yes / no / unknown)

**Round 3: what do we know**
- Affected systems, accounts and environments.
- Known indicators (IPs, domains, accounts, hashes, tools). Record them defanged
  (`hxxp`, `1.2.3[.]4`).
- First known attacker activity and last known activity.
- Actions already taken (containment, resets, blocks) and by whom.
- Evidence already collected and where it is. For each item already collected, offer to
  add an entry to `evidence_manifest/` now (copy `_TEMPLATE.md`); metadata and hash only,
  never the evidence itself.

**Round 4: scope and rules**
- In scope and out of scope (systems, entities, time window). Anything that needs a
  scope extension before work may start?
- Environments Claude may query (multi-select): Google Cloud, Kubernetes / Terraform,
  AWS, Azure / Entra / M365, EDR, SIEM, none. For each: is the operator's identity
  read-only or does it have admin rights? If admin: recommend a read-only identity for
  the case and ask whether one will be used. Record the answer under "Read-only
  identity for the case" in `CASE.md` ("planned" also goes under "Open questions").
- **Cloud CLI guard** (only if Google Cloud or Kubernetes / Terraform was selected, and
  `examples/cloud-cli-guard/install.sh` exists): ask (`AskUserQuestion`) "Install the
  read-only guard for gcloud, gsutil, bq, kubectl and terraform?" Options: install
  (recommended; blocks every non-read-only call to those CLIs before it runs, and every
  Bash call if `python3` is missing); don't install. Explain in one line that it is
  defence in depth and does not replace a read-only identity. In a prepared workspace
  where `.claude/hooks/gcloud_guard.py` already exists, skip the question: it is
  installed.
- Handling rules: what may be committed (default: analysis notes, timeline, reports,
  scripts, masked excerpts) and what must never be committed (evidence, personal data,
  secrets, payment data, attacker code, ...).
- **Commit consent** (`AskUserQuestion`, multi-select): which triage details from rounds
  1 to 3 may be written to the committed `CASE.md`? Options: customer organisation name;
  names of customer staff; email addresses and account names of customer staff and
  systems; indicators (attacker IPs, domains, hashes and attacker email addresses, all
  defanged). Anything not agreed goes into the untracked `00_evidence/case_private.md`,
  and `CASE.md` uses the codename or a role instead ("the customer's CISO", "the finance
  mailbox").
- Who may contact the customer and third parties. Who may approve text for external use.
- Current priority, if any (for example: a likely next target to watch).
- Deliverables and deadlines (handoff report, timeline, notification deadlines such as
  GDPR 72 h or NIS2 24 h / 72 h).

**Round 5: Git repo** (depends on the state from pre-check 4)
- **C (remote exists):** show the `origin` URL and whether it is "template only".
  - If it is not "template only": stop and ask. Never push into or merge with an
    existing case history.
  - Otherwise ask (`AskUserQuestion`): "Use this repo for the case?" Options: use it
    (recommended); use a different repo. For a different repo, ask as for B, and in
    step 4 first rename the old remote (`git remote rename origin template-origin`),
    then add the new one. Never delete the old remote.
- **A or B (no remote):** ask (`AskUserQuestion`):
  1. **Create a new repo on GitHub** (recommended; needs `gh`): ask for the owner (org or
     user; if `gh api user/orgs --jq '.[].login'` returns exactly one org, propose it)
     and the name (propose `ir-<codename>-<YYYYMM>`). The name must be free:
     `gh repo view <owner>/<name>` must fail.
  2. **Use an existing empty repo:** ask for the URL. It must be empty:
     `git ls-remote <url>` prints nothing. If it is not empty, stop and ask.
  3. **Local only for now:** no remote. Tell the user that teammates cannot join and the
     PR flow does not work until a remote is added, and record "Remote: to be added" as
     an open question in `CASE.md`.
- **Visibility.** Never public. For a new repo: private (default) or internal. For an
  existing GitHub repo, check with `gh repo view <owner>/<name> --json visibility`. For
  a non-GitHub host or when the check fails, ask the user to confirm that the repo is
  private. Record the result under "Repo visibility" in `CASE.md`.
- **Not GitHub:** the PR flow in `CLAUDE.md` uses `gh pr create` / `gh pr merge`. Tell the
  user, and ask whether to replace those steps with the host's equivalent (for example
  `glab mr create`) or to add the note "PR steps: adapt to <host> before first use" at
  the top of that section.

## 2. Confirm

Show a compact summary of all answers (one table), what goes into `CASE.md` versus
`00_evidence/case_private.md`, the Git plan (state, remote, visibility) and the list of
files you will write. Ask the user to confirm or correct. Do not write anything before
confirmation.

## 3. Write the workspace

1. In state B or C, ask before renaming an existing branch to `main`. In a fresh
   template run `bash tools/bootstrap-case.sh "<codename>"` with the confirmed
   codename passed as one literal argument. In prepared mode skip bootstrap and
   review the existing setup; recreate the untracked evidence folders on a new clone.
2. If any details were not agreed for commit (round 4), write them to
   `00_evidence/case_private.md` (untracked).
3. `CASE.md`: replace every `{{FILL: ...}}` marker with the answers, within the commit
   consent. Write "unknown" where the answer is unknown, and list it under "Open
   questions". Fill "Current state" (status, last update now, open requests, next
   actions). Add a custody row with the current UTC time and operator. Record
   "workspace created" for fresh setup or "triage completed" for a prepared case.
4. `CLAUDE.md`:
   - Title: `Claude instructions: <codename> case workspace`. Use the codename, not the
     customer name.
   - "Current priority": fill it from round 4, or delete the section.
   - "Human-approved outputs": if nothing is approved yet, write
     `none yet; add them when a person approves text`.
   - "Environments in scope": one bullet per environment from round 4, with the access
     level. For an admin identity without a guard hook, say so in the bullet.
   - Do not replace "the operator" with a name: `CLAUDE.md` is shared, and "the
     operator" means whoever runs the session.
   - "Remote:": the repo URL and visibility from round 5, or `none yet (local only)`.
5. `README.md`: add one line directly below the title: "Case workspace for <codename>.
   Set up with /new-case on <date>."
6. Enable and test the hooks:
   ```sh
   chmod +x .claude/hooks/git-sync.sh .githooks/*
   git config core.hooksPath .githooks
   sh .githooks/test-chain.sh                       # all cases must pass
   echo '{}' | .claude/hooks/git-sync.sh            # silent, or a git-sync: message
   ```
   If the user chose to install the cloud CLI guard in round 4, run
   `bash examples/cloud-cli-guard/install.sh`. It copies the hook, registers it in
   `.claude/settings.json`, adds the "Cloud CLI guard" subsection to `CLAUDE.md` and runs
   the guard's tests (all cases must pass). If it fails, stop and show the output. Tell
   the user to open `/hooks` or restart Claude Code after setup to activate it.
7. Remove the IR template's fill markers and instructional comments from the
   completed sections. Preserve imports, integration markers and unrelated notes.

## 4. Commit and connect the remote

1. Review `git status --short` and stage the approved triage changes. In a prepared
   workspace, leave unrelated analyst edits in place. Defer the commit if it would
   include unrelated changes (including files a guarded commit command auto-stages).
   Use the workspace's guarded commit command if configured. Check every path: nothing under
   `00_evidence/`, `01_raw/`, `02_parsed/`; no archives or secrets; `CASE.md` holds only
   what the commit consent allows.
2. Commit: `Bootstrap <codename> case workspace` with the session attribution trailer.
3. Before first publication, review any existing commits that will be pushed
   against the agreed handling rules. If an earlier commit contains excluded material,
   stop before publishing. Show the exact commands for the choice in round 5 and
   wait for confirmation:
   - **New repo:** `gh repo create <owner>/<name> --private --source . --remote origin --push`
     (or `--internal`).
   - **Existing empty repo:** (state C with a different repo: first
     `git remote rename origin template-origin`) then `git remote add origin <url>` and
     `git push -u origin main`.
   - **Existing origin (state C, template only):** `git push -u origin main`. If the push
     is rejected (the remote moved on), stop and tell the user. Never force-push.
   - **Local only:** skip the push and step 4.
   This bootstrap commit is the only direct push to `main`; from then on, follow the PR
   flow in `CLAUDE.md`. The operator's own git hooks run on this push too. If one refuses
   it (for example a guard against pushes to `main`), stop, show the refusal and give
   the operator the command to run themselves with `! <command>`. Never use a hook's
   override yourself.
4. Check: `git status -sb` shows `main...origin/main`. For GitHub, also
   `gh repo view --json url,visibility` (must not be public).
5. Remove this skill from the case repo only if the user asks; it is harmless to keep.

## 5. Report

Give the user: the repo URL (or "local only"), the triage summary, the open questions,
what was kept out of Git (`00_evidence/case_private.md`), any evidence items already
entered in `evidence_manifest/` (and a reminder that every analyst adds their own items
there as they go, metadata and hash only), a warning if the remote is not on GitHub (PR
steps in `CLAUDE.md` need the host's equivalent), and the steps for teammates: clone,
`mkdir -p 00_evidence 01_raw 02_parsed`, open in Claude Code, accept the hook trust
prompt. If the cloud CLI guard was installed, say so and remind the user to open `/hooks`
or restart Claude Code before the first cloud command.
