# Claude instructions: shared case workspace

<!--
TEMPLATE. Fill in every {{FILL: ...}} marker (find them with: grep -n '{{FILL'),
delete sections you do not need, and delete this comment. Or run /new-case.
See README.md for the setup.
-->

Read `CASE.md` first. It holds the handling rules, folder layout, current state of the
work and the chain of custody. It is the single source of truth that every person and
every agent works from.

## Current priority

<!-- Optional. One short block that every session must see first, for example a scope
     limit or a time-critical watch. Point to the detail in CASE.md; keep this short. -->
{{FILL: the current priority, what Claude may and may not do about it, and who to flag
signals to. Remove this section when there is no special priority.}}

## Human-approved outputs: change only when asked

Some generated files contain text that a person has reviewed and approved (for example,
message drafts for stakeholders). Do not create, change or regenerate that text unless
the user explicitly asks for it. "Update the report", "rebuild" or "update the findings"
is **not** a request to change approved text.

Approved text lives in: {{FILL: files / sections / keys, or "none yet; add them when a
person approves text"}}. Who may approve such text: see "Handling rules" in `CASE.md`.
If a build script rewrites approved text on every run:
1. Run the build, then check `git diff` on those places.
2. Restore the approved text as it is on `main` (`git checkout main -- <file>` for whole
   files; restore only the affected section or key in mixed files).
3. Keep every other change in those files.
4. If you cannot restore the approved text cleanly, do not commit. Tell the user.

Do not post anything to external channels (chat, email, ticketing) yourself.

## Environments: read-only for Claude

"The operator" is the person working in the current Claude session. Their identity may
have admin rights in the customer's environments, so Claude and its subagents only read.
Any change is made by the operator, not by Claude.

### Environments in scope
{{FILL: one bullet per environment Claude may query, with the identity used and whether it
is read-only, for example "- Azure / Entra / M365: read-only commands only; the operator
runs any change. Identity has admin rights: no guard hook, so take extra care."}}

### Evidence tools (`tools/`)
Before running any script in `tools/`, read its `LIMITS` (in the tool's docstring) and the
shared rules in `tools/README.md`. They list what each tool cannot see and where it fails silently. A negative result counts only within
those limits; name the ones that apply when you report it, and run any check a `LIMITS`
line asks for (see `tools/README.md`). Tools marked *writes evidence*
are run by the operator, or on the operator's explicit instruction with the output
location given; their output never goes into a tracked folder.

## Git sync (mandatory)

Remote: {{FILL: repo URL and visibility, for example "https://… (private)", or "none yet
(local only)"}}. Default branch: `main`.

### Automatic (shared hooks, no install needed)
`.claude/settings.json` runs `.claude/hooks/git-sync.sh` at session start and on every
prompt. It:
- sets `git config core.hooksPath .githooks`, which enables the tracked pre-commit guard
  in `.githooks/pre-commit`. The hooks in `.githooks/` also run the operator's own git
  hooks (see `.githooks/run-user-hook.sh`). If one of those refuses a
  commit or push, show the refusal to the user and stop; do not get around it;
- fast-forwards `main` from the remote. It never merges, rebases, stashes or forces. If
  it cannot pull (other branch, local changes, diverged, offline), it shows a `git-sync:`
  message. Tell the user and do not force anything.

In clients without these hooks, including Codex, run
`printf '{}\n' | .claude/hooks/git-sync.sh` from the case root at session start
and before picking up another analyst's work. Report any sync message and read
`CASE.md`. When local changes prevent a fast-forward, inspect the incoming
handover with `git show origin/main:CASE.md` (or the configured branch and state file).

### After every git pull
Every pull that brings in new commits, whether by the hook or by you (including
`git pull` after merging your own PR):
1. Tell the user what changed, using the commit log:
   `git log --no-merges --format='%h %ad %an: %s' --date=format:'%d %b %H:%M' <old>..<new>`.
   Group it by theme, name who made each change, and point out anything that changes
   findings, the timeline, open requests or decisions. For a pull that only brings in
   your own just-merged PR, one line is enough.
2. Re-read `CASE.md`, even if the log does not touch it, and use the current state from
   then on.

The hook makes this visible. After a successful pull it shows a
`git-sync: pulled N commit(s)` message to the user and gives Claude the commit list as
context.

Teammates: clone the repo, run `mkdir -p 00_evidence 01_raw 02_parsed`, open it in
Claude Code and accept the trust prompt for the project hooks. If you use git outside
Claude Code before the first session, run `git config core.hooksPath .githooks` once.

### After every artefact you create or change
An artefact is any new or changed file under `evidence_manifest/`, `03_analysis/`,
`04_timeline/`, `05_handoff/`, `tools/`, `examples/`, `tests/`, `.claude/settings.json`,
`.claude/hooks/`, `.claude/skills/`, `.claude/agents/`, `.githooks/`, or a change to
`CASE.md`, `CLAUDE.md` or `.gitignore`.
A new or changed file in `evidence_manifest/` must hold metadata and a hash only — never
the evidence itself (see `evidence_manifest/README.md`).
1. `git switch -c case/<short-topic>-<YYYYMMDD-HHMM>` from an up-to-date `main`.
2. Review `git status --short` and the existing index before staging only the paths
   or hunks belonging to this artefact. If unrelated changes are staged, leave the
   analyst's index intact and defer the commit. Check every path to be committed:
   - No path under `00_evidence/`, `01_raw/` or `02_parsed/`, and no archive, PDF, raw
     log or export.
   - No secrets, credentials, personal data or other material the handling rules in
     `CASE.md` exclude.
   - When in doubt, unstage the file and ask the user.
3. Commit with a short message and the attribution trailer from the session. Use
   the connected runtime's guarded commit command when configured. If it stages
   the entire checkout, defer until every changed file belongs to this commit.
4. `git push -u origin HEAD`, then `gh pr create --base main --fill`.
5. Merge: `gh pr merge --squash --delete-branch`. If branch protection with required
   checks is on, use `--auto` instead. Confirm with `gh pr view --json state` that the
   state is `MERGED`, then `git switch main && git pull --ff-only && git fetch --prune`.
6. Report the PR URL to the user.

### Never
- Never `git add -f`, never change `.gitignore` to admit sensitive data, never push to
  `main` directly (except the one-time bootstrap commit), never force-push, never
  rewrite history.
- Never commit files larger than 10 MB. The pre-commit hook (`.githooks/pre-commit`)
  blocks sensitive paths and large files; do not bypass it with `--no-verify`.
- If sensitive data was committed by mistake: stop, do not push, tell the user. If it
  was already pushed, tell the user immediately. Removal needs history rewriting and a
  purge request to the Git host, which is the user's decision.
