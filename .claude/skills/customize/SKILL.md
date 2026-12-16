---
name: customize
description: Add a customization to this workspace through a short interview - a rule for every agent, a permission rule, a Claude Code hook (for example a guard that blocks commands) or a git-side check - and package it as a tested, installable add-on in examples/<name>/ following the add-on contract. Use when the user runs /customize, or asks to add a guard, a hook, a check, a block, a rule or an add-on to the workspace, or to "customize the repo".
argument-hint: [optional: what you want to add, in your own words]
---

# /customize: interview, then a tested add-on

Every agent in this workspace loads the same `CLAUDE.md` and `.claude/settings.json`,
and teammates get changes on their next pull. A customization therefore reaches every
session, and so does a broken one: a hook that blocks harmless input locks every
teammate's Bash. This skill finds the lightest mechanism that does the job and builds it
to the add-on contract in `examples/README.md`. It installs the add-on only after
`tests/addon-check.sh` passes, and only if the user says so.

The cloud CLI guard in `examples/cloud-cli-guard/` is the reference implementation.
Read it and `examples/README.md` before you build anything.

## 0. Pre-checks

1. `examples/README.md`, `tests/addon-check.sh` and `examples/cloud-cli-guard/` exist.
   If they don't, stop: this workspace predates add-ons.
2. Tools: `jq`, `python3`. Stop if one is missing.
3. Git: follow `CLAUDE.md` "After every artefact": work on a fresh
   `case/customize-<name>-<YYYYMMDD-HHMM>` branch from an up-to-date `main`. If there are
   unrelated local changes, leave them alone and stage only the add-on's files later.
4. **Out of scope. Refuse these and tell the user to make them through a normal reviewed
   PR:**
   - anything that loosens a control: auto-approving permissions, `allow` rules that
     widen what agents may do, `PermissionRequest` hooks that approve, disabling or
     weakening the pre-commit guard, the sync hook, the default-deny `.gitignore`, or
     another add-on;
   - changes to the core files (`git-sync.sh`, `.githooks/pre-commit`,
     `run-user-hook.sh`), except a marked add-on block in a `.githooks/` file;
   - add-ons that send data off the machine (network calls, webhooks, telemetry);
   - add-ons that hold secrets, credentials or case data. Add-ons are tracked and may be
     reused in other cases.

## 1. Interview

Use `AskUserQuestion` for choices. Ask at most two rounds of free-text questions. If
the user gave the need as an argument, start from that and only ask what is missing.

**Round 1: the need**
- What should happen, or never happen? Ask for one concrete situation from real work,
  for example "an agent ran `aws s3 rm` with the operator's profile" or "a commit message
  had no case codename".
- Who does it apply to? Only Claude sessions, or also people using git directly? The
  second needs a git-side check.
- What already protects against it (an identity, branch protection, the pre-commit
  guard)? This becomes the "real control" in the README. If there is none, say that the
  add-on only guides behaviour, and record the missing control as an open question.

**Round 2: the mechanism.** Propose the lightest option on this ladder and say why. The
user confirms or picks another.

| Option | Use when | Cost |
|---|---|---|
| Rule in `CLAUDE.md` only | judgement is needed, or a missed case is cheap | none; the agent can still get it wrong |
| `permissions.deny` / `ask` in `.claude/settings.json` | a fixed command or path pattern is enough | none; prefix matching only, easy to get around by rewording |
| Claude Code hook (`PreToolUse`, `PostToolUse`, `UserPromptSubmit`, `SessionStart`, `Stop`) | the check needs parsing or context, or must hold when the agent tries rewording | runs on every matching event; can lock sessions if it is broken |
| Git hook block in `.githooks/<hook>` | it must also hold for people using git without Claude | runs on every commit or push for everyone |
| Server side (CI check, branch protection) | it must be guaranteed | outside this repo; tell the user, don't build it here |

A `CLAUDE.md` rule or a `permissions` entry is still an add-on (contract, tests, install,
remove), but its "tests" check that the rule or entry is present after install.

**Round 3: behaviour** (hooks only)
- Event and matcher: which event, and which tool(s) (`Bash`, `Read`, `Edit|Write`, an MCP
  tool name).
- What it inspects (the command, a file path, the prompt, the result) and what it
  decides.
- When it fires: **block** (`PreToolUse` deny; the agent sees the reason), **ask** (the
  person decides), **warn** (context for the agent, no block) or **log only**.
- Failure mode: a blocking hook fails closed. The hook command ends with
  `|| { echo '<name> could not run; blocking this command' >&2; exit 2; }`, as in
  `examples/cloud-cli-guard/settings.snippet.json`. A warn or log-only hook fails open
  and says so in its README.
- Escape hatch: when it blocks something that is really needed, the agent gives the exact
  command and the person runs it with `! <command>`. Confirm that this is acceptable.
- Speed: the hook runs on every matching event. Aim for under 100 ms. Check cheaply
  first (for example "does the command mention `aws` at all?") and exit 0 at once if not.
- Log: where decisions go (`.claude/<name>.log`, git-ignored), or no log.

**Round 4: examples, name, scope**
- At least three inputs that must be blocked or flagged, and three that must pass, in the
  user's own words. Add the hard cases yourself (wrappers, `sh -c`, pipelines,
  quoting, paths) and show them to the user. These become the tests.
- Name: `examples/<name>/`, lowercase, digits and hyphens, saying what it guards
  (`aws-cli-guard`, `commit-msg-codename`). It must not exist yet.
- Install now in this workspace, or only add it to `examples/` for later?

## 2. Confirm

Show one compact summary:
- the need, the mechanism chosen and why, the behaviour and failure mode, the real control;
- the test inputs (must block / must pass);
- the files you will write under `examples/<name>/`, and what `install.sh` will change
  (`.claude/hooks/`, `.claude/settings.json`, `CLAUDE.md`, `.gitignore`, `.githooks/`);
- install now or not.

Write nothing before the user confirms.

## 3. Build (tests first)

Work in `examples/<name>/`. Copy the structure of `examples/cloud-cli-guard/`.

1. **Tests first:** `test_<name>.py` (stdlib only, run as `python3 -I`) or
   `test_<name>.sh` (POSIX sh or bash). Find the script next to the test file, so the
   test runs both in place and after install. Cover every confirmed input, the hard
   cases, a benign `echo ok`, invalid hook JSON (must block for a blocking hook) and,
   for a blocking hook, the fail-closed path. Run the tests and watch them fail before
   the script exists.
2. **The script.** Python 3 stdlib (`python3 -I`) or POSIX sh. It reads the hook JSON
   from stdin. No network, no secrets, no writes outside `.claude/<name>.log`. Protocol,
   as `gcloud_guard.py` uses it:
   - allow: exit 0, no output;
   - block or ask from `PreToolUse`: exit 0 and print
     `{"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny" | "ask", "permissionDecisionReason": "<reason>"}}`.
     The reason names the add-on, says what was blocked and why, says not to rephrase
     the command to get past it, and offers the `! <command>` route;
   - add context (`UserPromptSubmit`, `SessionStart`): print
     `{"hookSpecificOutput": {"hookEventName": "<event>", "additionalContext": "<text>"}}`;
   - a git hook block: exit non-zero with a message on stderr.
   For any other event or field, check the current Claude Code hooks documentation
   before relying on it. Don't guess.
3. **`settings.snippet.json`** (Claude Code hooks only): `{"hooks": {"<Event>": [...]}}`,
   with the command as `"$CLAUDE_PROJECT_DIR"/.claude/hooks/<script>` and a `timeout`.
4. **`CLAUDE.section.md`:** a unique `### ` heading, what it does, what the agent must do
   when it fires, the escape hatch, the log, how to test after a change, and that a
   pulled change to hooks needs `/hooks` or a restart.
5. **`README.md`:** purpose, what it cannot do, the real control, files, install, test,
   and `## Remove` with the safe order: settings first, reload hooks, then delete
   the script.
6. **`install.sh`:** start from `examples/cloud-cli-guard/install.sh`. Every step checks
   whether it was done. Rewrite files in place (`cat tmp > file`) so they keep their
   mode. Insert `CLAUDE.section.md` before `## Git sync`. For a git hook, insert the
   block between `# >>> addon <name>` and `# <<< addon <name>` after the
   `run_user_hook` line. End by running the tests.
7. Add a row for the add-on to the table in `examples/README.md`.

## 4. Verify

```sh
bash tests/addon-check.sh examples/<name>      # every line must be PASS
```

It runs the tests in place, installs twice into a throwaway copy (the second run must
change nothing), checks `settings.json` and `CLAUDE.md`, sends a benign event to every
registered hook command and runs `.githooks/test-chain.sh` if `.githooks/` changed.

If something fails, fix the add-on and run the check again, at most three rounds. Then
stop and show the user the failing lines. Never weaken a test or the checker to get a
pass. Show the user the final `PASS` list and one or two blocked examples with the
reason the agent would see.

## 5. Install (only if the user chose it)

1. `bash examples/<name>/install.sh`, then `git diff` on the files it changed.
2. Hooks: Claude Code may pick up the changed `.claude/settings.json` in this session
   too. If a Bash call is blocked after install in a way the benign check did not
   predict, stop. Don't remove or edit the hook to get past it. Tell the user and give
   them the removal steps from the README to run with `! <command>`.
3. Tell the user to open `/hooks` or restart Claude Code if the hook is not active yet.

## 6. Commit and report

Commit per `CLAUDE.md` "After every artefact": stage only `examples/<name>/`,
`examples/README.md` and, if installed, the files `install.sh` changed. Then push, PR and
merge. Report:
- the PR URL;
- what the add-on does and what it cannot do;
- whether it is installed;
- for teammates: they get it on their next pull and must open `/hooks` or restart;
- if the add-on is reusable, a reminder that the user can propose it for the template
  repository themselves.
