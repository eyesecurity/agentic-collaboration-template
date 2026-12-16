#!/usr/bin/env bash
set -euo pipefail
root=$(cd "$(dirname "$0")/.." && pwd -P)
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
export GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_NOSYSTEM=1
export GIT_AUTHOR_NAME=Fixture GIT_AUTHOR_EMAIL=fixture@example.invalid
export GIT_COMMITTER_NAME=$GIT_AUTHOR_NAME GIT_COMMITTER_EMAIL=$GIT_AUTHOR_EMAIL
unset AGENT_SYNC_BRANCH AGENT_STATE_FILE

git init -q --bare -b main "$tmp/origin"
git init -q -b main "$tmp/analyst-a"
cd "$tmp/analyst-a"
mkdir -p .claude/hooks
cp "$root/.claude/hooks/git-sync.sh" .claude/hooks/
printf 'Initial case\n' > CASE.md
git add .claude CASE.md
git commit -qm 'Open case'
git remote add origin "$tmp/origin"
git push -q origin main
git clone -q "$tmp/origin" "$tmp/analyst-b"

# Exercise the normal macOS installation even on machines with GNU coreutils.
mkdir "$tmp/bin"
for cmd in bash git jq python3 head tail sed; do
    ln -s "$(command -v "$cmd")" "$tmp/bin/$cmd"
done
sync_case() {
    (cd "$tmp/analyst-b" && printf '{"hook_event_name":"SessionStart"}\n' |
        env PATH="$tmp/bin" CLAUDE_PROJECT_DIR="$PWD" .claude/hooks/git-sync.sh)
}

printf 'Handover to analyst B\n' >> CASE.md
git commit -qam 'Assign follow-up'
git push -q origin main
notice=$(sync_case)
jq -e '.hookSpecificOutput.hookEventName == "SessionStart" and
       (.hookSpecificOutput.additionalContext | contains("Assign follow-up"))' <<< "$notice" >/dev/null
cmp CASE.md "$tmp/analyst-b/CASE.md"
[[ -z $(sync_case) ]]

printf 'Incoming finding\n' >> CASE.md
git commit -qam 'Record finding'
git push -q origin main
printf 'Uncommitted note\n' >> "$tmp/analyst-b/CASE.md"
notice=$(sync_case)
jq -e '.systemMessage | contains("git show origin/main:CASE.md")' <<< "$notice" >/dev/null
grep -Fxq 'Uncommitted note' "$tmp/analyst-b/CASE.md"
if grep -Fxq 'Incoming finding' "$tmp/analyst-b/CASE.md"; then exit 1; fi
[[ $(git -C "$tmp/analyst-b" show origin/main:CASE.md) == "$(cat CASE.md)" ]]
