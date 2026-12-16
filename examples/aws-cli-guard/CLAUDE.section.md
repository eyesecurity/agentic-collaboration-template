### AWS CLI guard
Installed from `examples/aws-cli-guard/`. `.claude/hooks/aws_guard.py` runs before every
Bash call (PreToolUse hook in `.claude/settings.json`). The operator's AWS profile may have
admin rights, so Claude and its subagents only read. If the guard cannot run (for example
`python3` is missing), the hook blocks every Bash call; fix the cause, never remove the
hook to get past it.
- Read-only `aws` calls run without a prompt (`describe-*`, `list-*`, `get-*`,
  `lookup-*`, `aws s3 ls`, downloads from S3 to the local machine).
- Anything that may change the account (create, delete, put, modify, invoke, `s3 cp` or
  `sync` to S3, `s3 mv/rm/mb/rb`, `configure set`, unknown operations) needs the
  operator's approval in the permission prompt. So does any aws command the guard
  cannot verify (`eval`, `xargs`, `ssh`, inline interpreter code, a heredoc fed
  to an interpreter, computed command names). Before such a call, say in one line
  what it changes and why.
- Secret values and credentials are blocked: `secretsmanager get-secret-value`, `ssm
  get-parameter* --with-decryption`, `kms decrypt`, `sts assume-role` /
  `get-session-token`, `ecr get-login-password`, `configure export-credentials`, `s3
  presign` and others, and any command that names `~/.aws/credentials` or a token
  cache. Do not open those files with the Read tool either.
- When it blocks something that is really needed, give the operator the exact command
  and let them run it themselves with `! <command>`. Never rephrase a command to get
  past the guard.
- Decisions go to `.claude/aws-guard.log` (local, git-ignored).
- After any change to the guard, run `python3 -I .claude/hooks/test_aws_guard.py`.
  All cases must pass.
- The guard cannot see inside script files or AWS SDK code. The hard guarantee is a
  read-only identity on the AWS side.
- Teammates: the hook also runs in your sessions and needs `python3`. After pulling a
  change to hooks, open `/hooks` once or restart Claude Code; until then the old hook
  set stays active.
