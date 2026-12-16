---
name: where-are-we
description: Current-state briefing for the case from the repo as it is now, not from memory of this session. Use when the user runs /where-are-we or asks "where are we", "where do we stand", "what's next", "anything new", "what about <topic/host>", or starts a session with a status question.
argument-hint: [optional topic or host]
---

# /where-are-we: briefing from the current repo

Teammates merge PRs every few minutes, so never answer from what you remember of this
session. Every briefing is rebuilt from `origin/main`.

## Steps

1. **Sync.** `git fetch --prune`. Then show branch, `git status --short`, and whether local
   `main` is behind `origin/main`. If it is behind and clean, `git switch main && git pull
   --ff-only`. Never force anything. If a pull brings in new commits, also follow
   `CLAUDE.md` "After every git pull".
2. **What's new since the last briefing.** The marker is `.git/where-are-we.last` (local,
   untracked). Show
   `git log --no-merges --format='%h %ad %an: %s' --date=format:'%d %b %H:%M' <marker>..origin/main`.
   With no marker, show the last 24 hours. Group by theme and name who did each. Then write
   `git rev-parse origin/main` to the marker.
3. **Read the current state.** Read the top of `CASE.md` "Current state" down to the
   entries already covered by the last marker, and the "Open requests / waiting on" list.
   For a topic or host argument, grep `CASE.md`, `03_analysis/` and the open PRs
   (`gh pr list`) for it **before** saying anything about it. "Nothing new" is only
   allowed after that grep, and cites what was searched.
4. **Flags.** Grep `CASE.md` for `FOR <the case lead named in "Triage">` and `FLAG` and
   list those that are new or still open. Separately, list any host or system named in new
   commits that isn't already in `CASE.md` (the escalation rule in `CLAUDE.md`, if the case
   has one).
5. **Running work.** Background streams and shells of this session (running or finished,
   not yet reported) and teammates' open PRs.

## Output (at most about 25 lines, no headings beyond the ones below)

- **Flags for the case lead** (if any), first.
- **New since <time>**: who did what, one line each, findings that change something marked.
- **Per host**: one line per host that changed (verdict word: clean in the evidence
  analysed / not yet assessed / compromised / open), file reference.
- **Waiting on**: open requests to the customer, with the request number if the case
  tracks one.
- **Next**: at most 3 steps, each marked *stream* (suggest `/investigate`) or *you*
  (decision or contact). Ask at most one question.

Don't restate the whole case. When unsure whether something is current, say what you read
and from which commit.
