#!/usr/bin/env bash
# Tests examples/cloud-cli-guard/install.sh on a copy of the template:
# the template ships without the guard, a first run installs all four layers,
# a second run changes nothing.
set -euo pipefail
root=$(cd "$(dirname "$0")/.." && pwd -P)
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
export GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_NOSYSTEM=1

ws="$tmp/ws"
mkdir -p "$ws"
cp -R "$root"/{CLAUDE.md,.gitignore,.claude,examples} "$ws"
cd "$ws"
git init -q -b main
rm -f .claude/hooks/gcloud_guard.py .claude/hooks/test_gcloud_guard.py .claude/settings.local.json

registered() {
    jq '[.hooks.PreToolUse[]?.hooks[]?.command // empty | select(contains("gcloud_guard.py"))] | length' \
        .claude/settings.json
}

# The template ships without the guard.
[[ $(registered) == 0 ]]
if grep -q '^### Cloud CLI guard' CLAUDE.md; then exit 1; fi
[[ ! -e "$root/.claude/hooks/gcloud_guard.py" ]]

# First run installs every layer.
bash examples/cloud-cli-guard/install.sh > "$tmp/run1.txt"
[[ -f .claude/hooks/gcloud_guard.py && -f .claude/hooks/test_gcloud_guard.py ]]
[[ $(registered) == 1 ]]
jq -e '.hooks.SessionStart and .hooks.UserPromptSubmit' .claude/settings.json >/dev/null
[[ $(grep -c '^### Cloud CLI guard' CLAUDE.md) == 1 ]]
# The subsection sits before "## Git sync".
[[ $(grep -n '^### Cloud CLI guard' CLAUDE.md | cut -d: -f1) -lt $(grep -n '^## Git sync' CLAUDE.md | cut -d: -f1) ]]
git check-ignore -q .claude/gcloud-guard.log

# The installed hook blocks a write and allows a read.
deny=$(printf '%s' '{"tool_name":"Bash","tool_input":{"command":"gcloud projects delete p"}}' |
    CLAUDE_PROJECT_DIR="$ws" python3 -I .claude/hooks/gcloud_guard.py)
grep -q '"deny"' <<<"$deny"
allow=$(printf '%s' '{"tool_name":"Bash","tool_input":{"command":"gcloud projects list"}}' |
    CLAUDE_PROJECT_DIR="$ws" python3 -I .claude/hooks/gcloud_guard.py)
[[ -z $allow ]]

# Second run changes nothing.
snap() { cat .claude/settings.json CLAUDE.md .gitignore .claude/hooks/*.py | cksum; }
before=$(snap)
bash examples/cloud-cli-guard/install.sh > "$tmp/run2.txt"
[[ $(snap) == "$before" ]]

echo 'all cases passed'
