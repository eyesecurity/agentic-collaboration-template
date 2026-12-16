### Cloud CLI guard (gcloud, gsutil, bq, kubectl, terraform)
Installed from `examples/cloud-cli-guard/`. `.claude/hooks/gcloud_guard.py` runs before
every Bash call (PreToolUse hook in `.claude/settings.json`). If the guard cannot run (for
example `python3` is missing), the hook blocks every Bash call; fix the cause, never remove
the hook to get past it.
- It allows gcloud, gsutil, bq, kubectl and terraform only with read-only verbs (`list`,
  `describe`, `get-*`, `logging read`, and so on). This also applies when they are
  called through wrappers, `sh -c`, pipelines, heredocs or command substitution.
- It blocks everything else. It also blocks:
  - secret and key access (`secrets versions access`, `kms decrypt`);
  - token printing (`auth print-access-token`);
  - any command it cannot verify: interpreters, variables or xargs that carry a cloud
    CLI name, and parse errors.
- When it blocks something that is really needed, give the operator the exact command
  and let them run it themselves with `! <command>`. Never rephrase a command to get
  past the guard.
- Decisions go to `.claude/gcloud-guard.log` (local, git-ignored).
- After any change to the guard, run `python3 -I .claude/hooks/test_gcloud_guard.py`.
  All cases must pass.
- The guard cannot see inside script files. The hard guarantee is a read-only identity
  on the cloud side.
- Teammates: the hook also runs in your sessions and needs `python3`. After pulling a
  change to hooks, open `/hooks` once or restart Claude Code; until then the old hook
  set stays active.
