#!/usr/bin/env bash
# Evergreen Stop-hook — a non-blocking, post-turn audit REQUEST (not drift detection).
# Pattern credit: Jan-ARN/drift. Evergreen is a SKILL: this hook does NO doc analysis of its
# own. It only notices "you changed code in a repo that has docs" and asks the agent to run the
# freshness pass. Reads the persisted mode (silent unless light or strict). Four git guards inspect git STATE
# and file EXTENSION only — never doc content. Exits 0 ALWAYS (never blocks).
set -u

EG_ROOT="${CLAUDE_PROJECT_DIR:-$(git rev-parse --show-toplevel 2>/dev/null || pwd)}"
[ "${EG_ROOT#/}" = "$EG_ROOT" ] && EG_ROOT="$PWD"   # ensure absolute
MODE_FILE="$EG_ROOT/.evergreen-mode"
# The reflex is opt-in: no state file means off.
m=""
[ -r "$MODE_FILE" ] && m="$(tr -d '[:space:]' < "$MODE_FILE" 2>/dev/null || true)"
case "$m" in light|strict) ;; *) exit 0 ;; esac

# All git checks run against EG_ROOT, not the hook's cwd (which may differ from the project).
# By default git C-quotes a non-ASCII name, and the closing quote hides the extension matched below.
g() { git -c core.quotePath=off -C "$EG_ROOT" "$@"; }

# Guard 1: inside a git work tree.
g rev-parse --is-inside-work-tree >/dev/null 2>&1 || exit 0
# Guard 2: code (non-doc) actually changed — staged, unstaged, OR untracked.
changed="$( { g diff --name-only HEAD; g ls-files --others --exclude-standard; } 2>/dev/null )"
code_changed=0
while IFS= read -r f; do
  [ -z "$f" ] && continue
  fl="$(printf '%s' "$f" | tr '[:upper:]' '[:lower:]')"
  # .evergreen-mode is this plugin's own per-repo state. A mode change is not a code change,
  # and counting it made the tracker's write nudge the very turn that only switched modes.
  case "$fl" in *.md|*.markdown|*.mdx|*.rmd|*.qmd|*.rst|.evergreen-mode|*/.evergreen-mode) continue ;; esac
  code_changed=1; break
done <<EOF
$changed
EOF
[ "$code_changed" -eq 1 ] || exit 0
# Guard 3: the repo actually has tracked docs that could now be wrong.
g ls-files 2>/dev/null | grep -qiE '\.(md|markdown|mdx|rmd|qmd|rst)$' || exit 0

# Guard 4: fire once per distinct change state — not on every turn while the tree stays dirty.
# The tree being dirty means "changes exist", not "this turn changed something"; without this,
# one uncommitted edit makes the nudge fire after every response until commit. Signature =
# per-file diff stats + status; stored in .git/ (never tracked, gone on clone).
# Note: untracked files sign by name only — content-only edits to an untracked file don't
# re-fire; the turn that created it already did.
GITDIR="$(g rev-parse --absolute-git-dir 2>/dev/null || true)"
if [ -n "$GITDIR" ] && [ -d "$GITDIR" ]; then
  sig="$( { g diff HEAD --stat; g status --porcelain; } 2>/dev/null | cksum )"
  SIG_FILE="$GITDIR/evergreen-stop-sig"
  [ -r "$SIG_FILE" ] && [ "$(cat "$SIG_FILE" 2>/dev/null)" = "$sig" ] && exit 0
  printf '%s' "$sig" > "$SIG_FILE" 2>/dev/null || true
fi

printf '{"systemMessage":"evergreen: you changed code in a repo with docs — run the freshness pass on the changed surfaces (paths, contracts, snippets, then prose). Prove each finding against the code or drop it."}\n'
exit 0
