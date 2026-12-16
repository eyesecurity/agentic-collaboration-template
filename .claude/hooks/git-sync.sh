#!/usr/bin/env bash
# Shared Claude Code hook (SessionStart + UserPromptSubmit).
# 1. Points git at the tracked .githooks/ (pre-commit guard; also runs the user's own git hooks).
# 2. Fast-forwards the default branch from origin. Never merges, rebases, stashes or forces.
# Silent when nothing changed; prints a systemMessage JSON when the user should act.
# After a successful pull it reports the pulled commits to the user (systemMessage) and
# to Claude (additionalContext), so Claude can summarise them and re-read the state file.
#
# Settings (environment, optional):
#   AGENT_SYNC_BRANCH  default branch to fast-forward (default: main)
#   AGENT_STATE_FILE   shared state file Claude must re-read after a pull (default: CASE.md)
# Requires git, jq, and either python3 or timeout for the bounded fetch.
set -u
base="${AGENT_SYNC_BRANCH:-main}"
state="${AGENT_STATE_FILE:-CASE.md}"
event=$(jq -r '.hook_event_name // "UserPromptSubmit"' 2>/dev/null || echo UserPromptSubmit)
root="${CLAUDE_PROJECT_DIR:-$(git rev-parse --show-toplevel 2>/dev/null)}"
cd "$root" 2>/dev/null || exit 0
git rev-parse --is-inside-work-tree >/dev/null 2>&1 || exit 0

msg() { jq -cn --arg m "git-sync: $1" '{systemMessage:$m}'; exit 0; }

# Only act on a repo whose root is this project folder. If the folder sits inside another
# repo, never touch that repo's config or branches.
top=$(cd "$(git rev-parse --show-toplevel)" && pwd -P)
[ "$top" = "$(pwd -P)" ] || msg "this folder is inside another Git repo ($top); sync is off. Run 'git init' here or move the folder."

[ "$(git config --local core.hooksPath)" = ".githooks" ] || git config --local core.hooksPath .githooks

# Local-only workspace (no remote yet): nothing to sync.
git remote get-url origin >/dev/null 2>&1 || exit 0

export GIT_TERMINAL_PROMPT=0
if command -v python3 >/dev/null; then
  python3 -I - 2>/dev/null <<'PY'
import os
import signal
import subprocess
import sys

fetch = subprocess.Popen(["git", "fetch", "-q", "origin"], stdin=subprocess.DEVNULL,
                         start_new_session=True)
try:
    sys.exit(fetch.wait(timeout=20))
except subprocess.TimeoutExpired:
    # Fetch can leave SSH or credential helpers waiting after its own PID exits.
    try:
        os.killpg(fetch.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    fetch.wait()
    sys.exit(124)
PY
  result=$?
elif command -v timeout >/dev/null; then
  timeout 20 git fetch -q origin </dev/null 2>/dev/null
  result=$?
else
  msg "a bounded fetch needs python3 or timeout; working on local copy."
fi
case $result in
  0) ;;
  124) msg "fetch from origin timed out; working on local copy.";;
  *) msg "fetch from origin failed (offline or no access); working on local copy.";;
esac
branch=$(git branch --show-current)
behind=$(git rev-list --count "HEAD..origin/$base" 2>/dev/null || echo 0)
[ "$behind" -eq 0 ] && exit 0
[ "$branch" = "$base" ] || msg "on branch '$branch'; origin/$base is $behind commit(s) ahead. Inspect the handover with git show origin/$base:$state."
git diff --quiet && git diff --cached --quiet || msg "local changes on $base; origin/$base is $behind commit(s) ahead. Inspect the handover with git show origin/$base:$state."
old=$(git rev-parse HEAD)
git merge -q --ff-only "origin/$base" 2>/dev/null || msg "$base has diverged from origin/$base. Not pulled; resolve manually."
new=$(git rev-parse HEAD)
log=$(git log --no-merges --format='%h %ad %an: %s' --date=format:'%d %b %H:%M' "$old..$new" | head -40)
files=$(git diff --stat "$old" "$new" | tail -1 | sed "s/^ *//")
statemsg=$(git diff --quiet "$old" "$new" -- "$state" && echo "$state unchanged" || echo "$state changed")
jq -cn --arg ev "$event" --arg u "git-sync: pulled $behind commit(s) from origin/$base ($files; $statemsg)." \
  --arg c "git-sync pulled $behind commit(s) from origin/$base (${old:0:7}..${new:0:7}). $statemsg. Commits:
$log
Per CLAUDE.md: summarise these changes for the user from the commit log, then re-read $state." \
  '{systemMessage:$u, hookSpecificOutput:{hookEventName:$ev, additionalContext:$c}}'
exit 0
