#!/usr/bin/env bash
set -euo pipefail

fail() { printf 'bootstrap-case: %s\n' "$*" >&2; exit 1; }

[[ $# == 1 && -n $1 && $1 != *[[:cntrl:]]* ]] || fail 'usage: bash tools/bootstrap-case.sh <single-line codename>'
codename=$1
[[ $(LC_ALL=C printf '%s' "$codename" | wc -c) -le 128 ]] || fail 'codename exceeds 128 bytes'
umask 077
[[ ! -L .git && ! -f .git ]] || fail 'bootstrap requires a standalone checkout'

dirs=(00_evidence 01_raw 02_parsed 03_analysis 04_timeline 05_handoff tools)
for path in "${dirs[@]}" .claude .claude/hooks .githooks .gitignore CASE.md gitignore.template .claude/hooks/git-sync.sh .githooks/pre-commit; do
    [[ ! -L $path ]] || fail "refusing symlink: $path"
done
for path in .gitignore CASE.md gitignore.template .claude/hooks/git-sync.sh .githooks/pre-commit; do
    [[ -f $path ]] || fail "expected fresh template file: $path"
done
for dir in "${dirs[@]}"; do
    [[ ! -e $dir || -d $dir ]] || fail "expected directory: $dir"
done
for dir in 03_analysis 04_timeline 05_handoff tools; do
    [[ ! -L $dir/.gitkeep ]] || fail "refusing symlink: $dir/.gitkeep"
done
IFS= read -r title < CASE.md
[[ $title == '# CASE: {{FILL: codename}}' || $title == "# CASE: $codename" ]] || fail 'CASE.md already names another case'
grep -Fqx -- '- Status: {{FILL: open / contained / closed}}' CASE.md || fail 'case triage has already started'

if top=$(git rev-parse --show-toplevel 2>/dev/null); then
    [[ $(cd "$top" && pwd -P) == "$(pwd -P)" ]] || fail 'case directory is inside another repository'
    if git remote | grep -Fx origin >/dev/null; then
        fetch_urls=$(git remote get-url --all origin)
        push_urls=$(git remote get-url --push --all origin)
        template='(^|[/:@])github\.com(:[0-9]+)?[:/]your-org/claude-git-collab-template(\.git)?/?$'
        if printf '%s\n' "$fetch_urls" "$push_urls" | grep -Ei "$template" >/dev/null; then
            fail 'export the template or use a private case repository before bootstrapping'
        fi
    fi
    hooks=$(git config --local --get core.hooksPath) || hooks=''
    [[ -z $hooks || $hooks == .githooks ]] || fail 'this checkout already uses a different hooks directory'
else
    [[ ! -e .git && ! -L .git ]] || fail 'invalid Git checkout'
    git init -q -b main
fi

mkdir -p "${dirs[@]}"
for dir in 03_analysis 04_timeline 05_handoff tools; do
    [[ -e $dir/.gitkeep ]] || touch "$dir/.gitkeep"
done
chmod +x .claude/hooks/git-sync.sh .githooks/*
git config --local core.hooksPath .githooks

tmp=$(mktemp .bootstrap-case.XXXXXX)
trap 'rm -f "$tmp"' EXIT
{ printf '# CASE: %s\n' "$codename"; tail -n +2 CASE.md; } > "$tmp"
mv "$tmp" CASE.md
# The template checkout may already contain additional local ignore rules.
{ cat .gitignore; printf '\n'; cat gitignore.template; } > "$tmp"
mv "$tmp" .gitignore
rm gitignore.template
