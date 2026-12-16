#!/usr/bin/env bash
# Installs the cloud CLI guard example into the workspace that contains this folder.
# Run from anywhere: bash examples/cloud-cli-guard/install.sh
# Safe to run twice: every step checks whether it was already done.
#
# What it changes (all of it shows up in `git status`, review it before you commit):
#   .claude/hooks/gcloud_guard.py, .claude/hooks/test_gcloud_guard.py   copied in
#   .claude/settings.json   PreToolUse entry from settings.snippet.json appended
#   CLAUDE.md               "Cloud CLI guard" subsection inserted before "## Git sync"
#   .gitignore              .claude/gcloud-guard.log ignored (if it is not already)
# Then it runs the guard's regression tests.
set -euo pipefail

fail() { printf 'cloud-cli-guard: %s\n' "$*" >&2; exit 1; }
say() { printf 'cloud-cli-guard: %s\n' "$*"; }

here=$(cd "$(dirname "$0")" && pwd -P)
root=$(cd "$here/../.." && pwd -P)
cd "$root"

command -v python3 >/dev/null || fail 'python3 is required (the hook blocks every Bash call without it)'
command -v jq >/dev/null || fail 'jq is required'
for f in .claude/settings.json CLAUDE.md; do
    [[ -f $f && ! -L $f ]] || fail "expected a regular file: $root/$f"
done
jq -e . .claude/settings.json >/dev/null || fail '.claude/settings.json is not valid JSON'

# 1. Hook files.
mkdir -p .claude/hooks
for f in gcloud_guard.py test_gcloud_guard.py; do
    if [[ -f .claude/hooks/$f ]] && cmp -s "$here/$f" ".claude/hooks/$f"; then
        say "$f already installed"
    else
        [[ ! -e .claude/hooks/$f ]] || say "replacing .claude/hooks/$f with the example version"
        cp "$here/$f" ".claude/hooks/$f"
        say "installed .claude/hooks/$f"
    fi
done

# 2. Hook registration. Rewrite in place (cat >) so the file keeps its mode.
if jq -e '[.hooks.PreToolUse[]?.hooks[]?.command // empty
           | select(contains("gcloud_guard.py"))] | length > 0' .claude/settings.json >/dev/null; then
    say 'PreToolUse hook already registered'
else
    tmp=$(mktemp)
    trap 'rm -f "$tmp"' EXIT
    jq --slurpfile s "$here/settings.snippet.json" \
        '.hooks.PreToolUse = ((.hooks.PreToolUse // []) + $s[0].hooks.PreToolUse)' \
        .claude/settings.json > "$tmp"
    cat "$tmp" > .claude/settings.json
    say 'registered the PreToolUse hook in .claude/settings.json'
fi

# 3. Agent rules.
if grep -q '^### Cloud CLI guard' CLAUDE.md; then
    say 'CLAUDE.md already has the "Cloud CLI guard" subsection'
else
    tmp2=$(mktemp)
    awk -v sec="$here/CLAUDE.section.md" '
        function section(  l) { while ((getline l < sec) > 0) print l; close(sec) }
        !done && /^## Git sync/ { section(); print ""; done = 1 }
        { print }
        END { if (!done) { print ""; section() } }' CLAUDE.md > "$tmp2"
    cat "$tmp2" > CLAUDE.md
    rm -f "$tmp2"
    say 'added the "Cloud CLI guard" subsection to CLAUDE.md'
fi

# 4. Keep the decision log out of Git. A case's default-deny .gitignore already does.
if git check-ignore -q .claude/gcloud-guard.log 2>/dev/null; then
    say '.claude/gcloud-guard.log is already ignored'
else
    printf '\n# Cloud CLI guard decision log (examples/cloud-cli-guard)\n.claude/gcloud-guard.log\n' >> .gitignore
    say 'added .claude/gcloud-guard.log to .gitignore'
fi

# 5. Regression tests.
python3 -I .claude/hooks/test_gcloud_guard.py

say 'done. Open /hooks once or restart Claude Code to activate the hook, then commit the'
say 'changes as an artefact (see CLAUDE.md). Teammates get the hook with their next pull.'
