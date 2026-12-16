# Sourced by every hook in .githooks/ (not a hook itself: git ignores this name).
#
# Why: .claude/hooks/git-sync.sh sets `core.hooksPath .githooks` in this repo. That
# REPLACES the hooks folder git would otherwise use instead of adding to it, so the
# user's own hooks (secret scanning, commit-message checks, push guards, git-lfs) would
# never run in a case repo. Each hook in .githooks/ therefore first runs the hook git
# would have run without the override, then the case's own checks (if any).
#
# "The hook git would have run": git uses the last core.hooksPath it finds in its
# config; without one, it uses $GIT_COMMON_DIR/hooks (.git/hooks). We take the same
# value while ignoring this repo's own config levels (local, worktree), which hold the
# override. `git config` without --global/--system reads every level and follows
# [include] and [includeIf]; --type=path expands ~.
# Hooks defined in config (`hook.<name>.command`) are not affected by core.hooksPath:
# git runs those itself.
#
# Every client-side hook from githooks(5) has a file here except two, left out on
# purpose: `reference-transaction` and `post-index-change`. They fire on every ref
# update and index write, and the handoff costs about 25-30 ms per call; with them a
# commit took ~570 ms instead of ~230 ms (measured 2026-11-30, macOS). A user hook of
# either name does not run in a case repo. (`fsmonitor-watchman` is not run by name;
# git starts it through core.fsmonitor. Server-side hooks do not apply to a clone.)
#
# run_user_hook <hook-name> [args...]
#   Runs that hook as a child process with the same arguments and stdin and returns
#   its exit code. Returns 0 if there is no such hook, if it is not executable, or if
#   it is the calling hook itself (a user hooks path that points at a .githooks/
#   folder must not loop).
run_user_hook() {
  _name="$1"; shift
  _dir=$(git config --type=path --show-scope --get-all core.hooksPath 2>/dev/null |
    awk -F'\t' '$1 != "local" && $1 != "worktree" { v = $2 } END { print v }')
  if [ -z "$_dir" ]; then
    _common=$(git rev-parse --path-format=absolute --git-common-dir 2>/dev/null) || return 0
    _dir="$_common/hooks"
  fi
  _hook="$_dir/$_name"
  [ -f "$_hook" ] && [ -x "$_hook" ] || return 0
  [ "$_hook" -ef "$0" ] && return 0
  "$_hook" "$@"
}
