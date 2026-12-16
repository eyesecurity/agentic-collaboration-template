---
name: investigate
description: Send an investigative question to its own background agent stream (ir-investigator) instead of working it in the analyst's main session. Use when the user runs /investigate, or asks a question that needs reading evidence (disk images, Velociraptor collections, logs), a sweep, a per-host deep dive, a cross-host check or a consistency/reconciliation pass. Also use to check on or summarise running streams.
argument-hint: <question or host + angle>; or "status"
---

# /investigate: one question, one stream

The analyst's main session is for overview, decisions and messages. Evidence work runs in
separate agent streams with fresh context. Each stream answers one question, writes the
result to the case through its own PR, and reports back in at most 15 lines. The main
session never gets the tool output.

## When to use a stream, and when to work inline

**Stream** (this skill): anything that reads evidence; sweeps and IOC greps; per-host plan
steps (if the case has a numbered investigation plan); "is X also on host Y?"; reconciling
numbers between documents; checking a teammate's finding against primary evidence; anything
likely to take more than about 5 tool calls or more than a few minutes.

**Inline** (main session): status and "where are we" (`/where-are-we`), looking up what the
repo already says, decisions, drafting messages (`/draft-message`), git housekeeping, quick
single-command checks.

If unsure, use a stream.

## Launching

1. **Check it isn't done or running already.** `git fetch` and grep `CASE.md`, the host
   tracker and the open PRs (`gh pr list`) for the topic. If a teammate has done it or is
   on it, tell the user and stop. If a stream from this session is already on it, don't
   start a second one.
2. **Split the question.** One stream per host × question. Don't send "check everything on
   all hosts" as one stream. Run independent streams in parallel, **at most 3 at once**
   (share I/O and tokens). Ask the user before going above 3.
3. **Write the brief.** It is the only context the stream gets, so include:
   - the question, worded so it can be answered, plus what result would answer it;
   - host(s), evidence alias and folder, and the main checkout path for
     `00_evidence/share-paths.md` (or the case's equivalent), and the stream's own folder
     for raw output and progress, `01_raw/<host-or-topic>-<YYYYMMDD-HHMMSS>-<n>/`, where
     `<n>` numbers the streams you launch together (1, 2, 3). No two streams may share a
     folder: check it does not exist yet. Under `$CLAUDE_PROJECT_DIR` (write absolute
     paths);
   - whether the stream may run a *writes evidence* tool, and if so the output folder
     under `01_raw/` or `02_parsed/` (absolute path); otherwise "no";
   - what is already known or ruled out, with file and commit references (not your own
     conclusions or hunches about the answer);
   - limits the user set (time window, which disks, what to leave out);
   - the operator's name, for the `CASE.md` "who".
4. **Launch** with the Agent tool: `subagent_type: "ir-investigator"`,
   `isolation: "worktree"`, `run_in_background: true`, and a 3-5 word description naming
   host and question. Never fork the main session for this: a fork inherits the clutter.
5. **Tell the user** in one or two lines what is running, then carry on with the
   conversation. Don't poll and don't read the stream's output file.

## When a stream finishes

- Relay its summary briefly. **`FOR <case lead>:` lines go first, word for word.**
- Report the PR URL. If it says "not committed", say why and ask the user how to proceed.
- The next prompt's sync hook pulls the merged PR. Then follow `CLAUDE.md` "After every
  git pull" (one line is enough for a stream's own PR).
- If the summary contains a finding that will go to a stakeholder, it still goes through
  `/draft-message` (claim check) before anyone sends it.
- Offer follow-up streams from its "next question" only when they're useful. Ask at most
  one decision at a time.

## `/investigate status`

List the streams of this session: running or finished, host and question, and a one-line
result or PR for each. Don't read their transcripts.
