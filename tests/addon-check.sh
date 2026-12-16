#!/usr/bin/env bash
# Checks an add-on against the contract in examples/README.md.
# Usage: bash tests/addon-check.sh examples/<name>
# Never touches the real workspace: it installs into a throwaway copy.
set -uo pipefail
root=$(cd "$(dirname "$0")/.." && pwd -P)
failures=0
check() { if [ "$1" -eq 0 ]; then echo "PASS  $2"; else echo "FAIL  $2"; failures=$((failures + 1)); fi; }
die() { echo "addon-check: $*" >&2; exit 2; }

[ $# -eq 1 ] || die 'usage: bash tests/addon-check.sh examples/<name>'
src=$(cd "$1" 2>/dev/null && pwd -P) || die "no such folder: $1"
name=$(basename "$src")
[ "$(dirname "$src")" = "$root/examples" ] || die "an add-on lives in $root/examples/<name>"
command -v jq >/dev/null || die 'jq is required'

tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
export GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_NOSYSTEM=1
export GIT_AUTHOR_NAME=t GIT_AUTHOR_EMAIL=t@example.invalid GIT_COMMITTER_NAME=t GIT_COMMITTER_EMAIL=t@example.invalid

# --- 1. Structure ----------------------------------------------------------------------
printf '%s' "$name" | grep -Eq '^[a-z0-9][a-z0-9-]*$'; check $? "name '$name' is lowercase, digits and hyphens"
for f in README.md install.sh CLAUDE.section.md; do
  [ -f "$src/$f" ]; check $? "has $f"
done
heading=$(head -n 1 "$src/CLAUDE.section.md" 2>/dev/null)
case "$heading" in '### '?*) r=0;; *) r=1;; esac; check $r "CLAUDE.section.md starts with a '### ' heading"
grep -qi '^## *remove' "$src/README.md" 2>/dev/null; check $? "README.md has a 'Remove' section"
tests=$(cd "$src" && ls test_*.py test*.sh 2>/dev/null)
[ -n "$tests" ]; check $? "has tests (test_*.py or test*.sh)"
if [ -f "$src/settings.snippet.json" ]; then
  jq -e '.hooks | type == "object"' "$src/settings.snippet.json" >/dev/null; check $? "settings.snippet.json is {\"hooks\": {...}}"
fi
# Secrets do not belong in a tracked, reusable folder.
if grep -rEIl -- '-----BEGIN [A-Z ]*PRIVATE KEY-----|AKIA[0-9A-Z]{16}|ghp_[A-Za-z0-9]{36}|xox[baprs]-[A-Za-z0-9-]{10,}' "$src" >/dev/null 2>&1; then r=1; else r=0; fi
check $r "no obvious secrets in the add-on folder"

# --- 2. Tests run in place -------------------------------------------------------------
for t in $tests; do
  case "$t" in
    *.py) (cd "$root" && python3 -I "$src/$t") > "$tmp/test-$t.out" 2>&1;;
    *.sh) (cd "$root" && bash "$src/$t") > "$tmp/test-$t.out" 2>&1;;
  esac
  r=$?; check $r "test $t passes in place"; [ $r -eq 0 ] || tail -n 5 "$tmp/test-$t.out"
done

# --- 3. Install into a throwaway workspace ---------------------------------------------
ws="$tmp/ws"
mkdir -p "$ws/examples"
cp -R "$root"/CLAUDE.md "$root"/.gitignore "$root"/.claude "$root"/.githooks "$ws"/
cp -R "$src" "$ws/examples/$name"
rm -f "$ws/.claude/settings.local.json" "$ws"/.claude/*.log
(cd "$ws" && git init -q -b main && git config core.hooksPath .githooks)
cp "$ws/.claude/settings.json" "$tmp/settings.before.json"

snap() { (cd "$ws" && find . -path ./.git -prune -o -type f -print | LC_ALL=C sort | xargs cksum | cksum); }

bash "$ws/examples/$name/install.sh" > "$tmp/install1.out" 2>&1
r=$?; check $r "install.sh succeeds"; [ $r -eq 0 ] || tail -n 10 "$tmp/install1.out"
after1=$(snap)
bash "$ws/examples/$name/install.sh" > "$tmp/install2.out" 2>&1
r=$?; check $r "install.sh succeeds a second time"
[ "$(snap)" = "$after1" ]; check $? "second install changes nothing"

# --- 4. What the install did -----------------------------------------------------------
s="$ws/.claude/settings.json"
jq -e . "$s" >/dev/null; check $? "settings.json is valid JSON"
for ev in $(jq -r '.hooks | keys[]' "$tmp/settings.before.json"); do
  [ "$(jq -c ".hooks[\"$ev\"]" "$tmp/settings.before.json")" = \
    "$(jq -c ".hooks[\"$ev\"][:$(jq ".hooks[\"$ev\"] | length" "$tmp/settings.before.json")]" "$s")" ]
  check $? "existing $ev hooks are kept, in order"
done
n=$(grep -cxF -- "$heading" "$ws/CLAUDE.md")
[ "$n" -eq 1 ]; check $? "CLAUDE.md has '$heading' exactly once"
sec=$(grep -nxF -- "$heading" "$ws/CLAUDE.md" | head -n 1 | cut -d: -f1)
git_sync=$(grep -n '^## Git sync' "$ws/CLAUDE.md" | head -n 1 | cut -d: -f1)
[ -n "$sec" ] && [ -n "$git_sync" ] && [ "$sec" -lt "$git_sync" ]; check $? "the subsection sits before '## Git sync'"
if [ -f "$src/settings.snippet.json" ]; then
  want=$(jq '[.hooks[][] | .hooks[]? | .command] | length' "$src/settings.snippet.json")
  got=0
  while IFS= read -r cmd; do
    jq -e --arg c "$cmd" '[.hooks[][] | .hooks[]? | .command] | index($c) != null' "$s" >/dev/null && got=$((got + 1))
  done < <(jq -r '.hooks[][] | .hooks[]? | .command' "$src/settings.snippet.json")
  [ "$got" -eq "$want" ]; check $? "all $want hook command(s) from the snippet are registered"
fi

# --- 5. Benign events pass every registered hook ---------------------------------------
# A hook that blocks harmless input would lock every session that pulls the add-on.
limit=''; command -v timeout >/dev/null && limit='timeout 30'
if [ -f "$src/settings.snippet.json" ]; then
  jq -c '.hooks | to_entries[] | .key as $ev | .value[] | {ev: $ev, matcher: (.matcher // ""), cmds: [.hooks[]? | .command]}' \
    "$src/settings.snippet.json" > "$tmp/entries"
  while IFS= read -r e; do
    ev=$(jq -r .ev <<<"$e"); matcher=$(jq -r .matcher <<<"$e")
    tool=Bash
    printf '%s' "$matcher" | grep -Eq '^[A-Za-z_]+$' && tool=$matcher
    case "$ev" in
      PreToolUse|PostToolUse)
        case "$tool" in
          Bash) input='{"command":"echo ok"}';;
          Read|Edit|Write) input="{\"file_path\":\"$ws/CLAUDE.md\"}";;
          *) input='{}';;
        esac
        payload="{\"hook_event_name\":\"$ev\",\"tool_name\":\"$tool\",\"tool_input\":$input,\"cwd\":\"$ws\"}";;
      UserPromptSubmit) payload="{\"hook_event_name\":\"$ev\",\"prompt\":\"hello\",\"cwd\":\"$ws\"}";;
      *) payload="{\"hook_event_name\":\"$ev\",\"cwd\":\"$ws\"}";;
    esac
    while IFS= read -r cmd; do
      out=$(cd "$ws" && printf '%s' "$payload" | CLAUDE_PROJECT_DIR="$ws" $limit bash -c "$cmd" 2>"$tmp/hook.err")
      r=$?
      if [ $r -eq 0 ] && ! printf '%s' "$out" | grep -Eq '"(permissionDecision|decision)" *: *"(deny|block)"'; then ok=0; else ok=1; fi
      check $ok "$ev hook ($tool) lets a benign event through"
      [ $ok -eq 0 ] || { echo "      exit $r; $(head -c 300 "$tmp/hook.err")"; }
    done < <(jq -r '.cmds[]' <<<"$e")
  done < "$tmp/entries"
fi

# --- 6. Git hooks still work -----------------------------------------------------------
if ! diff -rq "$root/.githooks" "$ws/.githooks" >/dev/null; then
  grep -q "# >>> addon $name" "$ws"/.githooks/*; check $? "changes to .githooks/ are marked '# >>> addon $name'"
  (cd "$ws" && sh .githooks/test-chain.sh) > "$tmp/chain.out" 2>&1
  r=$?; check $r ".githooks/test-chain.sh passes after install"; [ $r -eq 0 ] || grep FAIL "$tmp/chain.out"
fi

echo
if [ "$failures" -eq 0 ]; then echo "addon-check: $name: all checks passed"; else echo "addon-check: $name: $failures check(s) failed"; fi
[ "$failures" -eq 0 ]
