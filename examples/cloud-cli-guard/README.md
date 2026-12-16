# Example: read-only guard for cloud CLIs

An optional add-on, and the worked example for "Customizing the repo" in the main
`README.md`. It is not installed by default.

In incident response the operator's identity often has admin rights in the customer's
cloud. One wrong command from an agent could change production. This guard is a Claude
Code `PreToolUse` hook that inspects every Bash command before it runs and blocks any
call to `gcloud`, `gsutil`, `bq`, `kubectl` or `terraform` that is not on a read-only
allow-list.

## Files

| File | Installed as | Purpose |
|---|---|---|
| `gcloud_guard.py` | `.claude/hooks/gcloud_guard.py` | The hook. |
| `test_gcloud_guard.py` | `.claude/hooks/test_gcloud_guard.py` | Regression tests (145 cases). |
| `settings.snippet.json` | merged into `.claude/settings.json` | Registers the hook for the Bash tool. |
| `CLAUDE.section.md` | inserted into `CLAUDE.md` | Tells every agent what the guard does and what to do when it blocks. |
| `install.sh` | not installed | Does all of the above, then runs the tests. |

## Install

```sh
bash examples/cloud-cli-guard/install.sh
```

`/new-case` offers this when Google Cloud or Kubernetes / Terraform is in scope. The
script is safe to run twice. Afterwards:
1. Open `/hooks` once or restart Claude Code. Hooks are read at session start.
2. Review `git status` and commit the change as an artefact (branch, PR, merge; see
   `CLAUDE.md`). Teammates get the hook on their next pull and also need to open
   `/hooks` or restart.

The tests also run in place, without installing:
`python3 -I examples/cloud-cli-guard/test_gcloud_guard.py`.

## How it works

- It allows only read-only verbs and blocks writes, secret access, token printing and
  anything it cannot verify (fail closed). Wrappers, `sh -c`, pipelines, heredocs and
  command substitution are parsed. The `mac`/`macctl` and `orb` wrapper prefixes are
  examples of how to support a local wrapper; add your own in `analyze_cmd` and add test
  cases.
- It cannot see inside script files. The hard guarantee must come from a read-only
  identity on the cloud side; the guard is defence in depth.
- When it blocks something that is really needed, Claude gives the exact command and the
  person runs it with `! <command>` in the prompt. That path does not pass through the
  hook.
- Decisions are logged to `.claude/gcloud-guard.log` (git-ignored).
- If the guard itself cannot run (for example `python3` is missing, the file was moved,
  or it crashes), the hook command exits with code 2 and Claude Code blocks the Bash
  call. Every Bash call stays blocked until the cause is fixed. Claude must not remove
  the hook to get past this; a person decides.
- After any change, run `python3 -I .claude/hooks/test_gcloud_guard.py`. All cases must
  pass.

## Remove

Delete the `PreToolUse` entry that runs `gcloud_guard.py` from `.claude/settings.json`
(and the `PreToolUse` key if it is then empty), delete the two files from
`.claude/hooks/`, delete the "Cloud CLI guard" subsection from `CLAUDE.md`, then open
`/hooks` or restart Claude Code. Do the settings change and the restart **before**
deleting the files: a registered hook whose file is gone blocks every Bash call.
