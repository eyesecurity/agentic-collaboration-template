# Agent-to-agent collaboration via Git

A template for a repository where several people, each with their own Claude Code
session, work on the same case. The agents never talk to each other directly. They
coordinate through Git: one shared state file, small PRs, and hooks that keep every
session in sync and keep sensitive data out of the remote. Add-ons for a specific
environment, such as a read-only guard for cloud CLIs, live in `examples/` (see
"Customizing the repo").

## Quick start: `/new-case`

1. Create a private repo from this template (GitHub: "Use this template") and clone it,
   or copy the template into an empty folder.
2. Open the folder in Claude Code, accept the trust prompt for the project hooks, and
   run `/new-case`.
3. Claude runs a short triage interview (customer and codename, what happened, what is
   known, scope, environments, team, handling rules, deadlines), shows a summary for you
   to confirm, then fills `CLAUDE.md` and `CASE.md`, creates the folder layout, enables
   the hooks and, after a second confirmation, pushes to the remote.

Git repo handling: if the folder already has an `origin` (for example a repo made with
"Use this template"), `/new-case` asks whether to use it. If there is no remote, it asks
whether to create a new private/internal repo, use an existing empty repo, or stay
local for now. It runs `git init` when needed, refuses public repos, never force-pushes
and never pushes into a repo that already has other history.

Tools that provision cases can run the same local setup in a fresh export of this
template:

```sh
bash tools/bootstrap-case.sh "Orchid"
```

This installs the case ignore rules, folders and Git hooks, names the workspace in
`CASE.md`, and initializes a local `main` if needed. It leaves triage and remote
selection to the analyst. Run `/new-case` later to fill the remaining fields and
choose what can be published. Keep the template repository's Git history and
remote out of a fresh export.

## How it works

```
 person A + Claude ──┐                         ┌── person B + Claude
                     │  branch → PR → squash   │
                     ▼        merge to main    ▼
               ┌──────────────────────────────────┐
               │   remote repo (main = truth)     │
               │   CASE.md  = shared state        │
               │   CLAUDE.md = shared rules       │
               └──────────────────────────────────┘
                     ▲                         ▲
     git-sync.sh on  │ session start and on    │ every prompt:
     fast-forward main, tell Claude what changed, re-read CASE.md
```

1. **Shared rules.** `CLAUDE.md` is loaded into every session. All agents follow the same
   handling rules, branch flow and limits.
2. **Shared state.** `CASE.md` holds the current state, handling rules and chain of
   custody. Every agent re-reads it after a pull, so a decision made in one session
   reaches all others on their next prompt.
3. **Pull on every prompt.** `.claude/hooks/git-sync.sh` runs at session start and on
   every prompt. It fast-forwards `main` (never merges, rebases, stashes or forces) and
   gives Claude the list of new commits, with the instruction to summarise them for the
   user and re-read `CASE.md`.
4. **Push every artefact.** Each change goes on a short-lived branch, through a PR, and is
   squash-merged at once. `main` stays linear, so fast-forward pulls almost always work.
5. **Guards.**
   - `.githooks/pre-commit` blocks sensitive folders, secret files, archives, raw logs and
     files over 10 MB.
   - The default-deny `.gitignore` tracks only allow-listed folders.
   - Environment-specific guards are opt-in; see "Customizing the repo".

## Contents

| Path | Purpose |
|---|---|
| `CLAUDE.md` | Shared agent rules. Fill in the `{{FILL: ...}}` markers. |
| `CASE.md` | Skeleton of the shared state file. |
| `evidence_manifest/` | One tracked file per evidence item (metadata and hash, never the evidence itself) — the shared record of what each analyst holds on their own machine. |
| `gitignore.template` | Default-deny `.gitignore`. Copy it to `.gitignore`. |
| `.claude/settings.json` | Registers the hooks with Claude Code. |
| `.claude/skills/new-case/SKILL.md` | `/new-case`: triage interview and workspace setup. |
| `.claude/hooks/git-sync.sh` | Sync hook (SessionStart + UserPromptSubmit). |
| `.githooks/pre-commit` | Blocks sensitive paths and large files. |
| `.githooks/` (others) | Hand off to your own git hooks (`run-user-hook.sh`); `test-chain.sh` tests this. |
| `.claude/skills/customize/SKILL.md` | `/customize`: interview, then build a tested add-on in `examples/<name>/`. |
| `examples/README.md` | The add-on contract and the list of add-ons. |
| `examples/cloud-cli-guard/` | Optional read-only guard for gcloud, gsutil, bq, kubectl, terraform, with an installer. Not active by default. |
| `tests/` | Tests for `git-sync.sh`, `bootstrap-case.sh` and the cloud guard installer; `addon-check.sh` checks any add-on against the contract (`addon-check-selftest.sh` proves it catches broken ones). |
| `.claude/skills/` (others) | `/where-are-we`, `/investigate`, `/draft-message`. |
| `.claude/agents/` | `ir-investigator`, `claim-verifier` (launched by the skills). |
| `tools/` | Read-only evidence readers (XFS, ext4, LVM, zipped disks, VMDK exports, Velociraptor collections, auditd). Each tool's docstring lists its limits (`LIMITS`), `tools/README.md` the shared rules; agents read both before calling a tool. |

## Requirements

Every collaborator needs:
- Claude Code;
- `git`, `jq` and `python3`. The sync hook bounds each fetch to 20 seconds using
  Python's standard library, or GNU `timeout` when Python is unavailable. The tools in
  `tools/` and the optional cloud CLI guard need Python;
- `gh` (GitHub CLI), logged in with access to the repo;
- access to a **private** remote repo.

## Set up a new repo

1. Create a private repo on the Git host (default branch `main`) and clone it.
2. Copy the template into the root of the clone:
   ```sh
   git clone <url-of-your-copy-of-this-template>
   rm -rf claude-git-collab-template/.git
   cp -R claude-git-collab-template/. <new-repo>/
   cd <new-repo>
   bash tools/bootstrap-case.sh "Orchid"
   ```
3. Adapt to your case:
   - `CLAUDE.md` and `CASE.md`: replace every `{{FILL: ...}}` marker
     (`grep -n '{{FILL' CLAUDE.md CASE.md` must print nothing when you are done);
     delete sections you do not need (for example "Current priority").
   - `.gitignore` and `.githooks/pre-commit`: make the allow-list and the blocked paths
     match your folder layout. Keep the two in step.
   - gcloud, gsutil, bq, kubectl or terraform in the case? Install the guard:
     `bash examples/cloud-cli-guard/install.sh` (see "Customizing the repo").
4. Test:
   ```sh
   sh .githooks/test-chain.sh                          # all cases must pass
   echo '{}' | .claude/hooks/git-sync.sh               # silent, or a git-sync: message
   ```
5. Bootstrap commit, the only direct push to `main`:
   ```sh
   git add -A && git status --short    # check every path
   git commit -m "Bootstrap <codename> case workspace"
   git push -u origin main
   ```
   Your own git hooks also run here (see "Git hooks" under "Limits"). If one of them
   refuses pushes to `main`, use that hook's own override for this one push.
6. Optional on GitHub: allow squash merges and "Automatically delete head branches".
   If you add required checks, change step 5 of the PR flow in `CLAUDE.md` to
   `gh pr merge --auto`.

## Join as a teammate

1. Clone the repo, create the untracked folders
   (`mkdir -p 00_evidence 01_raw 02_parsed`) and open it in Claude Code.
2. Accept the trust prompt for the project hooks. From then on, the sync hook runs on
   every prompt and also sets `core.hooksPath`.
3. If you use git before your first Claude session, run
   `git config core.hooksPath .githooks` once.
4. After pulling a change to the hooks, open `/hooks` once or restart Claude Code. Until
   then the old hook set stays active.

## Settings

`git-sync.sh` reads two optional environment variables:

| Variable | Default | Meaning |
|---|---|---|
| `AGENT_SYNC_BRANCH` | `main` | Branch that is fast-forwarded. |
| `AGENT_STATE_FILE` | `CASE.md` | State file Claude must re-read after a pull. |

Set them in the `env` block of `.claude/settings.json` so they are the same for all
collaborators. If you change them, also update `CLAUDE.md`.

## What the sync hook does and does not do

| Situation | Result |
|---|---|
| Up to date | Silent. |
| On `main`, clean, behind | Fast-forward; user sees `git-sync: pulled N commit(s)`; Claude gets the commit list. |
| On another branch | Not pulled; message to the user. |
| Local changes on `main` | Not pulled; message to the user. |
| Diverged | Not pulled; message to resolve by hand. |
| Offline / no access | Not pulled; works on the local copy. |
| No remote yet (local only) | Silent. |
| Folder is inside another repo | Does nothing to that repo; message to the user. |

It never merges, rebases, stashes or forces. Conflicts are left to a person.

## Customizing the repo

The core (shared `CLAUDE.md` and `CASE.md`, the sync hook, the PR flow, the pre-commit
guard) is the same for every case. Anything that depends on the environment you work in
is an add-on in `examples/<name>/`, built by hand or with `/customize`. An add-on
touches up to four places, and because they are all tracked,
one merged PR rolls it out to every teammate's agent:

| Layer | File | What it does |
|---|---|---|
| Enforcement | a script in `.claude/hooks/` | Code that runs on a Claude Code event, here before every Bash call. |
| Registration | `.claude/settings.json` | Tells Claude Code when to run the script. |
| Instructions | a subsection in `CLAUDE.md` | Tells every agent what the hook does and what to do when it fires. |
| Tests | next to the script | Prove the hook still does what the instructions say. |

### Worked example: a read-only guard for cloud CLIs

`examples/cloud-cli-guard/` keeps Claude and its subagents read-only towards Google
Cloud, Kubernetes and Terraform. It blocks any `gcloud`, `gsutil`, `bq`, `kubectl` or
`terraform` call that is not on a read-only allow-list, including calls hidden in
wrappers, `sh -c`, pipelines or command substitution. Details are in its
[README](examples/cloud-cli-guard/README.md).

Install it with:

```sh
bash examples/cloud-cli-guard/install.sh
```

`/new-case` offers this when Google Cloud or Kubernetes / Terraform is in scope. The
installer fills the four layers:

1. **Enforcement:** copies `gcloud_guard.py` to `.claude/hooks/`.
2. **Registration:** adds a `PreToolUse` entry with matcher `Bash` from
   `settings.snippet.json` to `.claude/settings.json`. If the script cannot run, the
   entry exits with code 2, so Claude Code blocks the command instead of letting it
   through (fail closed).
3. **Instructions:** inserts `CLAUDE.section.md` into `CLAUDE.md`. The most important
   rule there: when the guard blocks something that is really needed, Claude hands the
   exact command to the person, who runs it with `! <command>`. Claude never rephrases
   a command to get past the guard.
4. **Tests:** copies `test_gcloud_guard.py` and runs it (145 cases).

Then open `/hooks` or restart Claude Code, and commit the change as an artefact. On
their next prompt, teammates' sync hooks pull it. They open `/hooks` or restart too.

### Writing your own add-on: `/customize`

Run `/customize` and Claude interviews you:
1. **The need:** what should happen or never happen, a concrete situation from real
   work, who it applies to (only Claude sessions, or also people using git directly),
   and what already protects against it.
2. **The mechanism:** Claude proposes the lightest option that does the job: a rule in
   `CLAUDE.md`, a `permissions` entry, a Claude Code hook, a git hook block, or "this
   needs a server-side control, outside this repo".
3. **The behaviour** (hooks): event and matcher, block / ask / warn / log, fail closed
   or open, the escape hatch, speed.
4. **Examples:** inputs that must be blocked and inputs that must pass. These become the
   tests, written before the hook.

After you confirm, Claude builds `examples/<name>/` to the contract in
[`examples/README.md`](examples/README.md) and runs `bash tests/addon-check.sh
examples/<name>`. The check installs the add-on twice into a throwaway copy (the second
run must change nothing) and sends a harmless event to every hook it registers, so a
broken hook is caught before it locks anyone's session. Claude installs it only if you
ask, then commits it through the usual PR. `/customize` refuses add-ons that loosen
controls (auto-approval, weakening the pre-commit or sync hooks), send data off the
machine, or hold secrets. Those go through a normal reviewed PR.

By hand, the same rules apply:
- Start from the example: a script in `.claude/hooks/`, a settings snippet, a
  `CLAUDE.md` section, tests, and an installer that is safe to run twice. Check it with
  `bash tests/addon-check.sh examples/<name>`.
- Fail closed. A guard that crashes must block, not allow.
- Keep the person as the escape hatch (`! <command>`), and tell the agent so in
  `CLAUDE.md`.
- A hook guides behaviour; it is not a security boundary. Pair it with a real control,
  such as a read-only identity.
- Removing an add-on: change `.claude/settings.json` and reload hooks first, then delete
  the script. A registered hook whose script is gone blocks every call it guards.

## Limits

- Hooks are a guard rail, not a security boundary. Access control on the remote and on
  the cloud identity is the real control.
- The pre-commit hook only runs where `core.hooksPath` is set. Add a server-side check
  (for example a CI job that runs the same checks) if you need a guarantee.
- Git hooks: `core.hooksPath .githooks` replaces the hooks folder git would otherwise use,
  instead of adding to it. So each hook in `.githooks/` first runs your own hook of the
  same name from the folder git would have used: your `core.hooksPath` from the system
  or global config (includes and `includeIf` count), or `.git/hooks/` if you set none.
  Then it runs the case checks, so a hook of yours that stages files is still checked.
  A hook of yours that refuses also blocks the commit or push here. Hooks defined in
  config (`hook.<name>.command`) are not affected; git runs them itself.
  Not handed off: `reference-transaction` and `post-index-change` (they fire on every
  ref update and index write, and the handoff would make each commit about 0.3 s
  slower). `sh .githooks/test-chain.sh` checks all of this.
- If sensitive data is pushed by mistake, removal needs a history rewrite and a purge
  request to the Git host. Decide that as a team; agents must stop and report.
