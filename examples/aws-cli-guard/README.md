# Example: AWS CLI guard

An optional add-on, built with `/customize`. It keeps Claude and its subagents from
changing the customer's AWS account and from reading AWS secrets or credentials. It is a
Claude Code `PreToolUse` hook that inspects every Bash command before it runs.

| Command | Decision |
|---|---|
| Read-only calls: `describe-*`, `list-*`, `get-*`, `lookup-*`, `filter-*`, `aws s3 ls`, `aws logs start-query`, downloads from S3 to the local machine, help, `configure list` | allow |
| Anything that may change the account: create, delete, put, modify, attach, invoke, `s3 cp`/`sync` to S3, `s3 mv/rm/mb/rb`, `configure set`, unknown operations | **ask** (the person approves or refuses) |
| Any aws command it cannot verify: `eval`, `xargs`, `find -exec`, `ssh`, inline interpreter code or a heredoc fed to an interpreter, a shell reading stdin, computed or obfuscated command names, parse errors | **ask** |
| Secret values and credentials: `secretsmanager get-secret-value`, `ssm get-parameter* --with-decryption`, `kms decrypt` / `generate-data-key`, `sts assume-role*` / `get-session-token` / `get-federation-token`, `ecr get-login-password`, `configure export-credentials` / `get <key>`, `s3 presign`, `ec2 get-password-data`, `rds generate-db-auth-token`, `eks get-token`, … ; any command that names `~/.aws/credentials` or a token cache | **deny** |

Heredocs and here-strings fed to a shell (`bash <<EOF`) are checked as scripts. Fed to
other commands (`git commit -F - <<EOF`, `cat <<EOF > notes.md`) they are data, except
for `$(...)` and backticks in an unquoted heredoc, which the shell runs.

When one command line holds several commands, deny beats ask beats allow. Invalid hook
input, a guard error or a missing script blocks the command (fail closed).

## The real control, and an open item

Built for a case where the operator's AWS profile has **admin rights** and a read-only
role (for example `ReadOnlyAccess` or `SecurityAudit`) is planned. Until that role is in
use, this guard and the person answering the approval prompt are the only things between
an agent and a change to production. Don't approve a write you did not expect. Record
"read-only AWS role" as an open question in `CASE.md` until it is in place.

## What it cannot do

- It cannot see inside script files (`bash x.sh`, `python3 x.py`) or AWS SDK code.
- It only sees the Bash tool: the Read tool can still open `~/.aws/credentials` (the
  `CLAUDE.md` section tells the agent not to). Prefer SSO over long-lived keys on disk.
- It reads the command text. It catches the credentials file by name, globs under
  `~/.aws/` and `cd ~/.aws && cat credentials`, but not every route to a file.
- It does not see a variable set in an earlier Bash call (`$A s3 rm ...` alone).
- Commands typed with `!` in the prompt do not pass through it. That is the escape
  hatch for the person.
- "Ask" relies on the person reading the prompt. Approving by habit defeats it.

## Files

| File | Installed as | Purpose |
|---|---|---|
| `aws_guard.py` | `.claude/hooks/aws_guard.py` | The hook (Python 3 stdlib). |
| `test_aws_guard.py` | `.claude/hooks/test_aws_guard.py` | Regression tests: allow / ask / deny cases, evasions, fail-closed path, log, speed. |
| `settings.snippet.json` | merged into `.claude/settings.json` | Registers the hook for the Bash tool. |
| `CLAUDE.section.md` | inserted into `CLAUDE.md` | Tells every agent what the guard does and what to do when it fires. |
| `install.sh` | not installed | Does all of the above, then runs the tests. |

## Install

```sh
bash examples/aws-cli-guard/install.sh
```

Safe to run twice. Afterwards open `/hooks` once or restart Claude Code, and commit the
change as an artefact (see `CLAUDE.md`). Teammates get it on their next pull and also
open `/hooks` or restart.

## Test

```sh
python3 -I examples/aws-cli-guard/test_aws_guard.py   # in place
python3 -I .claude/hooks/test_aws_guard.py            # after install
bash tests/addon-check.sh examples/aws-cli-guard      # the add-on contract
```

Adding a wrapper or an operation: add the test case first, then change `aws_guard.py`
(`DENY_OPS`, `READ_PREFIXES`, `SERVICE_READ_OPS`, or the wrapper handling in
`analyze_simple`).

## Remove

1. Delete the `PreToolUse` entry that runs `aws_guard.py` from `.claude/settings.json`
   (and the `PreToolUse` key if it is then empty).
2. Open `/hooks` or restart Claude Code.
3. Then delete `.claude/hooks/aws_guard.py` and `.claude/hooks/test_aws_guard.py`, and the
   "AWS CLI guard" subsection from `CLAUDE.md`.

Keep this order: a registered hook whose script is gone blocks every Bash call.
