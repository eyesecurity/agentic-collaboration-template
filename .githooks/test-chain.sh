#!/bin/sh
# End-to-end test for the hooks in .githooks/: drives real git commands in a throwaway
# repo and bare remote, with fake user hooks in the places git looks for them.
# Never reads or changes the user's own git config: GIT_CONFIG_GLOBAL and
# GIT_CONFIG_SYSTEM point at temp files.
# Run from the repo root: sh .githooks/test-chain.sh   (all cases must print PASS)
set -u
src=$(cd "$(dirname "$0")" && pwd)
work=$(mktemp -d); trap 'rm -rf "$work"' EXIT
export GIT_CONFIG_GLOBAL="$work/gitconfig" GIT_CONFIG_SYSTEM="$work/sysconfig" HOME="$work/home"
unset GIT_CONFIG_NOSYSTEM
export GIT_AUTHOR_NAME=t GIT_AUTHOR_EMAIL=t@example.invalid GIT_COMMITTER_NAME=t GIT_COMMITTER_EMAIL=t@example.invalid
export RAN_DIR="$work"
mkdir -p "$HOME"
: > "$GIT_CONFIG_GLOBAL"; : > "$GIT_CONFIG_SYSTEM"
failures=0
check() { if [ "$1" -eq 0 ]; then echo "PASS  $2"; else echo "FAIL  $2"; failures=$((failures + 1)); fi; }

# mkhooks <dir>: fake user hooks that leave ran-<hook> (pre-push: its stdin) and exit
# with $FAKE_RC_<hook> (default 0).
mkhooks() {
  mkdir -p "$1"
  for h in pre-commit commit-msg pre-push post-checkout; do
    cat > "$1/$h" <<'EOF'
#!/bin/sh
h=$(basename "$0")
case "$h" in pre-push) cat > "$RAN_DIR/ran-$h" ;; *) : > "$RAN_DIR/ran-$h" ;; esac
eval "rc=\${FAKE_RC_$(echo "$h" | tr - _):-0}"
exit "$rc"
EOF
    chmod +x "$1/$h"
  done
}
mkhooks "$work/global"
mkhooks "$work/home/hooks"
mkhooks "$work/system"
mkhooks "$work/included"

git init -q --bare "$work/remote.git"
git init -q -b main "$work/repo"
cd "$work/repo" || exit 1
cp -R "$src" .githooks
git config core.hooksPath .githooks
git remote add origin "$work/remote.git"

reset() { rm -f "$work"/ran-*; }
ran() { [ -f "$work/ran-$1" ]; }
n=0
commit() { n=$((n + 1)); echo "$n" > "f$n"; git add "f$n"; git commit -qm "c$n" >/dev/null 2>&1; }
setglobal() { : > "$GIT_CONFIG_GLOBAL"; [ -z "${1:-}" ] || git config --global core.hooksPath "$1"; }

# --- Where the user's hooks live -------------------------------------------------------
# 1. No hooks anywhere: commit goes through.
reset; commit; check $? "no user hooks: commit succeeds"

# 2. Global core.hooksPath: pre-commit and commit-msg run.
setglobal "$work/global"; reset; commit
r=$?; ran pre-commit && ran commit-msg; check $((r + $?)) "global hooksPath: pre-commit and commit-msg run"

# 3. Global core.hooksPath written with ~.
setglobal "~/hooks"; reset; commit
r=$?; ran pre-commit; check $((r + $?)) "global hooksPath with ~ is expanded"

# 4. core.hooksPath in a file pulled in with [include].
setglobal; printf '[core]\n\thooksPath = %s\n' "$work/included" > "$work/inc"
printf '[include]\n\tpath = %s\n' "$work/inc" > "$GIT_CONFIG_GLOBAL"; reset; commit
r=$?; ran pre-commit; check $((r + $?)) "hooksPath from [include] is used"

# 5. core.hooksPath in a file pulled in with [includeIf "gitdir:..."] matching this repo.
printf '[includeIf "gitdir:%s/"]\n\tpath = %s\n' "$work/repo" "$work/inc" > "$GIT_CONFIG_GLOBAL"; reset; commit
r=$?; ran pre-commit; check $((r + $?)) "hooksPath from [includeIf] is used"

# 6. core.hooksPath only in the system config.
setglobal; printf '[core]\n\thooksPath = %s\n' "$work/system" > "$GIT_CONFIG_SYSTEM"; reset; commit
r=$?; ran pre-commit; check $((r + $?)) "system hooksPath is used"
: > "$GIT_CONFIG_SYSTEM"

# 7. No user hooksPath: .git/hooks/ is used (pre-commit framework, init.templateDir, git-lfs).
mkhooks "$work/repo/.git/hooks"; reset; commit
r=$?; ran pre-commit; check $((r + $?)) "no user hooksPath: .git/hooks/ is used"

# 8. A user hooksPath is set: .git/hooks/ is NOT used (git would not use it either).
rm -rf "$work/alt"; mkdir -p "$work/alt"; setglobal "$work/alt"; reset; commit
r=$?; ! ran pre-commit; check $((r + $?)) "user hooksPath set: .git/hooks/ is ignored, as git does"
rm -f "$work/repo/.git/hooks/pre-commit" "$work/repo/.git/hooks/commit-msg" \
      "$work/repo/.git/hooks/pre-push" "$work/repo/.git/hooks/post-checkout"

# --- Which hooks ---------------------------------------------------------------------
setglobal "$work/global"

# 9. post-checkout (git-lfs uses it) is handed off.
reset; git checkout -q -b side 2>/dev/null; git checkout -q main 2>/dev/null
ran post-checkout; check $? "post-checkout is handed off"

# 10. pre-push gets git's ref list on stdin; a refusal blocks the push.
reset; git push -q origin main >/dev/null 2>&1
r=$?; grep -q 'refs/heads/main' "$work/ran-pre-push" 2>/dev/null
check $((r + $?)) "pre-push runs and receives the ref list on stdin"
commit >/dev/null; reset
(export FAKE_RC_pre_push=1; git push -q origin main >/dev/null 2>&1); r=$?
[ "$r" -ne 0 ]; check $? "user pre-push refusal blocks the push"

# 11. A user pre-commit or commit-msg refusal blocks the commit.
# (Subshells: in POSIX sh a `VAR=x func` prefix assignment outlives the function call.)
reset; (export FAKE_RC_pre_commit=1; commit); r=$?; git reset -q
[ "$r" -ne 0 ]; check $? "user pre-commit refusal blocks the commit"
reset; (export FAKE_RC_commit_msg=1; commit); r=$?; git reset -q
[ "$r" -ne 0 ]; check $? "user commit-msg refusal blocks the commit"

# --- Order and the case guard ---------------------------------------------------------
# 12. Case guard blocks every untracked folder. (This repo has no .gitignore, so the
#     guard is the only thing standing between these paths and the commit.)
for d in 01_raw 02_parsed 00_evidence; do
  reset; mkdir -p "$d"; echo x > "$d/x"; git add "$d/x"
  git commit -qm evidence >/dev/null 2>&1; r=$?; git reset -q
  [ "$r" -ne 0 ]; check $? "case guard blocks $d/"
  [ "$d" = 00_evidence ] || rm -rf "$d"
done

# 12b. Names git would quote (non-ASCII, a double quote) are matched by the folder rule
#      itself (the guard reads raw names), and a name holding a newline is refused as such.
#      The reason is checked, not only the refusal.
for c in "02_parsed/café.txt|blocked sensitive path" '01_raw/q"uote.txt|blocked sensitive path' \
         "$(printf '03_analysis/a\nb.md')|contains a newline"; do
  p=${c%|*}; want=${c##*|}
  reset; mkdir -p "$(dirname "$p")"; echo x > "$p"; git add "$p"
  out=$(git commit -qm evidence 2>&1 >/dev/null); r=$?; git reset -q; rm -rf 02_parsed 01_raw 03_analysis
  [ "$r" -ne 0 ] && printf '%s' "$out" | grep -q "$want"
  check $? "case guard blocks odd name ($want): $(printf '%s' "$p" | tr '\n' '?')"
done

# 12b+. The same odd characters in a tracked folder still commit.
reset; mkdir -p 03_analysis; echo x > "03_analysis/café notes.md"; echo x > '03_analysis/q"uote.md'
git add 03_analysis; git commit -qm notes >/dev/null 2>&1; check $? "non-ASCII and quoted names in a tracked folder commit"
git rm -rqf --cached 03_analysis >/dev/null 2>&1; git commit -qm cleanup >/dev/null 2>&1; git reset -q; rm -rf 03_analysis

# 12d. A name with invalid UTF-8 (possible from a Linux commit) does not end the check
#      early in a UTF-8 locale: the file staged after it is still blocked. Needs a UTF-8
#      locale to mean anything; without one it is skipped, not passed.
utf8=$(locale -a 2>/dev/null | grep -i -m1 -E '^(en_US|C)\.utf-?8$')
if [ -z "$utf8" ]; then echo "SKIP  invalid UTF-8 name (no UTF-8 locale on this machine)"; else
reset; blob=$(printf x | git hash-object -w --stdin)
git update-index --add --cacheinfo "100644,$blob,$(printf '01_raw/caf\351.txt')"
mkdir -p 02_parsed; echo x > 02_parsed/z.txt; git add 02_parsed/z.txt
out=$(LC_ALL=$utf8 git commit -qm evidence 2>&1 >/dev/null); r=$?; git reset -q; rm -rf 02_parsed
[ "$r" -ne 0 ] && printf '%s' "$out" | grep -q '02_parsed/z.txt'
check $? "invalid UTF-8 name does not hide the names after it ($utf8)"
fi

# 12e. A large file named "0:<tracked file>" is measured itself, not as stage 0 of f1.
reset; dd if=/dev/zero of=0:f1 bs=1048576 count=11 2>/dev/null; git add 0:f1
git commit -qm big >/dev/null 2>&1; r=$?; git reset -q; rm -f 0:f1
[ "$r" -ne 0 ]; check $? "case guard measures a large file named 0:<tracked>"

# 12c. A file over 10 MB whose name is two tracked names joined by a newline: checked
#      as fragments, each fragment would resolve to the small tracked file. Refused.
reset; p=$(printf 'f1\nf2'); dd if=/dev/zero of="$p" bs=1048576 count=11 2>/dev/null; git add "$p"
git commit -qm big >/dev/null 2>&1; r=$?; git reset -q; rm -f "$p"
[ "$r" -ne 0 ]; check $? "case guard blocks a large file named <tracked>+newline+<tracked>"

# 13. A user pre-commit that stages an evidence file is still caught: the case guard
#     runs after the user hook, on what will actually be committed.
mkdir -p "$work/stager"
cat > "$work/stager/pre-commit" <<'EOF'
#!/bin/sh
git add 00_evidence/x
EOF
chmod +x "$work/stager/pre-commit"; setglobal "$work/stager"
reset; commit; r=$?
leaked=$(git log -1 --name-only --format= | grep -c '^00_evidence/'); git reset -q
[ "$r" -ne 0 ] && [ "$leaked" -eq 0 ]; check $? "evidence staged by a user hook is still blocked"
rm -rf 00_evidence

# --- Loops and skips ---------------------------------------------------------------
# 14. User hooksPath pointing at this repo's .githooks (absolute and relative): no loop.
setglobal "$work/repo/.githooks"; reset; commit; check $? "user hooksPath == .githooks (absolute) does not loop"
setglobal ".githooks"; reset; commit; check $? "user hooksPath == .githooks (relative) does not loop"

# 15. User hook present but not executable: skipped, as git does.
setglobal "$work/global"; chmod -x "$work/global/pre-commit"; reset; commit
r=$?; ! ran pre-commit; check $((r + $?)) "non-executable user hook is skipped"

echo
[ "$failures" -eq 0 ] && echo "all cases passed" || { echo "$failures case(s) failed"; exit 1; }
