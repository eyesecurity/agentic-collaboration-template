#!/usr/bin/env bash
# Proves tests/addon-check.sh catches broken add-ons, not only passes good ones.
# Works on a throwaway copy of the repo; never adds anything to the real examples/.
set -euo pipefail
root=$(cd "$(dirname "$0")/.." && pwd -P)
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
copy="$tmp/repo"
mkdir -p "$copy"
(cd "$root" && tar -cf - --exclude=./.git --exclude='./.claude/*.log' --exclude=./.claude/settings.local.json .) | tar -xf - -C "$copy"
failures=0
check() { if [ "$1" -eq 0 ]; then echo "PASS  $2"; else echo "FAIL  $2"; failures=$((failures + 1)); fi; }

# mkaddon <name> <hook body> <install tail>: a minimal add-on with one PreToolUse hook.
mkaddon() {
  d="$copy/examples/$1"
  mkdir -p "$d"
  printf '# %s\n\n## Remove\nDelete it.\n' "$1" > "$d/README.md"
  printf '### Add-on %s\nTest add-on.\n' "$1" > "$d/CLAUDE.section.md"
  printf '#!/bin/sh\n%s\n' "$2" > "$d/hook_$1.sh"
  printf '#!/bin/sh\nexit 0\n' > "$d/test_$1.sh"
  cat > "$d/settings.snippet.json" <<EOF
{"hooks": {"PreToolUse": [{"matcher": "Bash", "hooks": [{"type": "command", "command": "sh \"\$CLAUDE_PROJECT_DIR\"/.claude/hooks/hook_$1.sh"}]}]}}
EOF
  cat > "$d/install.sh" <<EOF
#!/usr/bin/env bash
set -euo pipefail
here=\$(cd "\$(dirname "\$0")" && pwd -P); cd "\$here/../.."
cp "\$here/hook_$1.sh" .claude/hooks/
jq -e '[.hooks.PreToolUse[]?.hooks[]?.command | select(contains("hook_$1.sh"))] | length > 0' .claude/settings.json >/dev/null || {
  t=\$(mktemp); jq --slurpfile s "\$here/settings.snippet.json" '.hooks.PreToolUse = ((.hooks.PreToolUse // []) + \$s[0].hooks.PreToolUse)' .claude/settings.json > "\$t"; cat "\$t" > .claude/settings.json; rm -f "\$t"; }
grep -q '^### Add-on $1' CLAUDE.md || { t=\$(mktemp); awk -v sec="\$here/CLAUDE.section.md" '!d && /^## Git sync/ { while ((getline l < sec) > 0) print l; print ""; d=1 } { print }' CLAUDE.md > "\$t"; cat "\$t" > CLAUDE.md; rm -f "\$t"; }
$3
EOF
}

run() { (cd "$copy" && bash tests/addon-check.sh "examples/$1") > "$tmp/$1.out" 2>&1; }

mkaddon good 'exit 0' ''
run good; check $? "a well-formed add-on passes"

mkaddon blocks-all 'exit 2' ''
if run blocks-all; then r=1; else r=0; fi; check $r "an add-on whose hook blocks everything fails"
grep -q 'FAIL  PreToolUse hook (Bash) lets a benign event through' "$tmp/blocks-all.out"; check $? "  ... on the benign-event check"

mkaddon denies-all 'cat >/dev/null; echo "{\"hookSpecificOutput\":{\"permissionDecision\":\"deny\"}}"' ''
if run denies-all; then r=1; else r=0; fi; check $r "an add-on whose hook denies everything via JSON fails"

mkaddon not-idempotent 'exit 0' 'echo "# run" >> CLAUDE.md'
if run not-idempotent; then r=1; else r=0; fi; check $r "an add-on whose install is not repeatable fails"
grep -q 'FAIL  second install changes nothing' "$tmp/not-idempotent.out"; check $? "  ... on the second-install check"

mkaddon no-remove 'exit 0' ''
printf '# no-remove\n' > "$copy/examples/no-remove/README.md"
if run no-remove; then r=1; else r=0; fi; check $r "an add-on without removal steps fails"

echo
[ "$failures" -eq 0 ] && echo 'all cases passed'
[ "$failures" -eq 0 ]
