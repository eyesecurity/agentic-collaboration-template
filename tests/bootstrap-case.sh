#!/usr/bin/env bash
set -euo pipefail
root=$(cd "$(dirname "$0")/.." && pwd -P)
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
export GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_NOSYSTEM=1

fixture() {
    mkdir -p "$1"
    cp -R "$root"/{CASE.md,.gitignore,gitignore.template,.claude,.githooks,tools} "$1"
}

fixture "$tmp/local"
(
    cd "$tmp/local"
    bootstrap=(bash tools/bootstrap-case.sh)
    if "${bootstrap[@]}" $'bad\ncodename'; then exit 1; fi
    [[ ! -e .git ]]
    "${bootstrap[@]}" 'Orchid & Co'
    [[ $(head -n 1 CASE.md) == '# CASE: Orchid & Co' ]]
    [[ $(git symbolic-ref --short HEAD) == main && -z $(git remote) ]]
    [[ $(git config --local core.hooksPath) == .githooks ]]
    [[ -x .githooks/pre-commit && -x .claude/hooks/git-sync.sh ]]
    [[ -f 03_analysis/.gitkeep && ! -e gitignore.template ]]
    grep -qF '{{FILL: open / contained / closed}}' CASE.md
    git check-ignore -q 00_evidence/private
    if git check-ignore -q .claude/agents/ir-investigator.md; then exit 1; fi
    if git rev-parse --verify HEAD 2>/dev/null; then exit 1; fi
    if "${bootstrap[@]}" Other; then exit 1; fi
)
fixture "$tmp/existing"
(
    cd "$tmp/existing"
    git init -q -b custom
    git remote add origin git@github.com:your-org/claude-git-collab-template.git
    if bash tools/bootstrap-case.sh Orchid; then exit 1; fi
    [[ -f gitignore.template && ! -d 00_evidence ]]
    git remote set-url origin "$tmp/remote"
    git remote set-url --add --push origin "$tmp/remote"
    template_url=ssh://git@github.com:22/your-org/claude-git-collab-template.git
    git remote set-url --add --push origin "$template_url"
    if bash tools/bootstrap-case.sh Orchid; then exit 1; fi
    git config --unset-all remote.origin.pushurl
    printf 'extra-local-ignore\n' >> .gitignore
    bash tools/bootstrap-case.sh Orchid
    [[ $(git symbolic-ref --short HEAD) == custom ]]
    [[ $(git remote get-url origin) == "$tmp/remote" ]]
    grep -qxF 'extra-local-ignore' .gitignore
)
fixture "$tmp/existing/nested"
if (cd "$tmp/existing/nested" && bash tools/bootstrap-case.sh Nested); then exit 1; fi
[[ ! -e "$tmp/existing/nested/.git" ]]
fixture "$tmp/symlink"
ln -s "$tmp/local" "$tmp/symlink/03_analysis"
if (cd "$tmp/symlink" && bash tools/bootstrap-case.sh Orchid); then exit 1; fi
[[ ! -e "$tmp/symlink/.git" ]]
