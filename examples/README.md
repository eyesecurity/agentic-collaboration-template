# Add-ons

Optional extensions of the case workspace. None of them is active until it is installed.
Create a new one with `/customize`, or by hand following the contract below.

| Add-on | What it does |
|---|---|
| [`cloud-cli-guard/`](cloud-cli-guard/README.md) | Blocks every non-read-only call to gcloud, gsutil, bq, kubectl and terraform (`PreToolUse` on Bash). |
| [`aws-cli-guard/`](aws-cli-guard/README.md) | AWS CLI: read-only calls run, changes need the person's approval, secret and credential reads are blocked (`PreToolUse` on Bash). Built with `/customize`. |

## The add-on contract

An add-on is a folder `examples/<name>/` (lowercase, digits and hyphens). It holds:

| File | Required | Purpose |
|---|---|---|
| `README.md` | yes | What it does, what it cannot do, the real control it relies on, the files, how to install, how to remove (safe order). |
| `install.sh` | yes | Installs the add-on into the workspace two levels up (`examples/<name>/../..`). Runs from anywhere. Safe to run twice: every step checks whether it was done. Ends by running the add-on's tests. |
| `CLAUDE.section.md` | yes | A `CLAUDE.md` subsection starting with a unique `### ` heading: what the add-on does, what the agent must do when it fires, and the escape hatch (`! <command>`). `install.sh` inserts it before `## Git sync`. |
| `settings.snippet.json` | when it adds a Claude Code hook | `{"hooks": {"<Event>": [...]}}`, merged into `.claude/settings.json` by `install.sh`. The command refers to the script as `"$CLAUDE_PROJECT_DIR"/.claude/hooks/<script>`. |
| the hook script(s) | when it adds a hook | Copied to `.claude/hooks/` (Claude Code hooks) by `install.sh`. Git-side checks go into the relevant `.githooks/<hook>` file as a block between `# >>> addon <name>` and `# <<< addon <name>`, after the `run_user_hook` line. |
| tests | yes | `test_*.py` or `test*.sh` that run in place and after install. They cover a known-bad input (blocked or flagged) and a known-good one (allowed). |

Rules:
- **Fail closed** where the add-on blocks: if the script cannot run or crashes, the
  command is blocked (exit code 2 from the hook command), never let through.
- **Benign input passes.** A `PreToolUse` hook must allow `echo ok`. Otherwise
  installing it locks every session that pulls it.
- **A person is the escape hatch.** When an add-on blocks something that is really
  needed, the agent gives the exact command and the person runs it with `! <command>`.
- **A hook guides; it does not enforce.** The README names the real control (a read-only
  identity, branch protection, a server-side check).
- **No secrets, no case data** in an add-on: it is tracked and may be reused in other
  cases.
- Logs go under `.claude/` and are git-ignored (`install.sh` adds the ignore line when
  the workspace does not already ignore it).

Check an add-on against the contract with:

```sh
bash tests/addon-check.sh examples/<name>
```

It runs the add-on's tests in place, installs it twice into a throwaway copy of the
workspace (the second run must change nothing), checks `.claude/settings.json` and
`CLAUDE.md`, sends a benign event to every hook command it registers, and runs
`.githooks/test-chain.sh` if the add-on touched `.githooks/`.
