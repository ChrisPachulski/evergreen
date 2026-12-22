#!/usr/bin/env bash
# One measured cultivate run in a real disposable repository.
# Usage: bash eval/cultivate/run.sh  (EVAL_MODEL=<model> overrides the CLI default)
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
command -v claude >/dev/null 2>&1 || { echo "needs the claude CLI on PATH" >&2; exit 1; }
mkdir -p "$ROOT/eval/cultivate/out"
OUT="$ROOT/eval/cultivate/out/run-$(date +%Y%m%d-%H%M%S).txt"
REPO="$(bash "$ROOT/eval/cultivate/setup.sh")"

cleanup() {
  find "$REPO" -depth -delete
}
trap cleanup EXIT

PROMPT="$(
  awk 'NR==1 && /^---[[:space:]]*$/ {f=1; next} f && /^---[[:space:]]*$/ {f=0; next} !f' \
    "$ROOT/skills/evergreen/SKILL.md"
  printf '\n'
  cat "$ROOT/commands/cultivate.md"
  printf '\n'
  cat "$ROOT/eval/cultivate/prompt.md"
)"
# The judged run executes in a disposable repository that holds only the fixture: it has no
# cli/evergreen of its own, and the plugin-root variable commands/cultivate.md spells the judge
# with is only set inside an installed plugin. So the task names the absolute entry point, as
# eval/run.sh and eval/seed/run.sh do.
PROMPT="$PROMPT

## Judge entry point

Run the judge as \`python3 $ROOT/cli/evergreen judge\`; \`--repo .\` is this disposable repository."

(
  cd "$REPO"
  claude -p "$PROMPT" --allowedTools "Bash,Read,Grep,Glob" \
    ${EVAL_MODEL:+--model "$EVAL_MODEL"}
) | tee "$OUT"
echo
echo "--- score ($OUT) ---"
python3 "$ROOT/eval/cultivate/score.py" "$OUT"
