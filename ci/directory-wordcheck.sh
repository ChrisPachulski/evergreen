#!/usr/bin/env bash
# Approximates the claude.ai directory's word check on the directory edition's text, so a rewrite
# can be checked before a push. The directory refuses, for organizations that are not Verified:
# shell commands, variables, web addresses and email addresses, install steps and package-manager
# names, names of settings or credentials files, hook names, agent-file names, Claude Code
# options, steps that start another AI agent, character codes, and links that are not plain
# [text](target). Its match is by word, so this list is deliberately broad. Exit 1 on any hit.
#   bash ci/directory-wordcheck.sh
set -euo pipefail
cd "$(git rev-parse --show-toplevel)"
status=0

# Every text file the edition takes from the full plugin needs a rewritten overlay.
while IFS= read -r path; do
  [ -f "directory/overlay/$path" ] || { echo "no overlay: $path"; status=1; }
done < <(git ls-files skills commands/winnow.md commands/flourish.md commands/cultivate.md \
  | grep -Ev '^skills/evergreen/(DIGEST\.md|hard-goals/seed\.md)$')

patterns=(
  'https?://' 'www\.' '[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+\.[A-Za-z]{2,}'
  '\b[a-z0-9-]+\.(com|io|org|dev|ai|net|sh|app)\b'
  '\$[A-Za-z_{(]' '&#?[A-Za-z0-9]+;' 'window\.'
  '\binstall' '\b(npm|npx|pip|pipx|brew|cargo|yarn|pnpm|curl|wget|apt|gem|uvx?)\b'
  '\bhooks?\b' 'SessionStart|PreToolUse|PostToolUse|UserPromptSubmit|SubagentStop'
  'CLAUDE\.md|AGENTS\.md|GEMINI\.md|\.mcp\.json|settings(\.local)?\.json|\.env\b'
  '\bsettings?\b' '\bcredentials?\b' '\bsecrets?\b' '\bpasswords?\b' '\bapi[ _-]?keys?\b' '\btokens?\b'
  '\bgrep' 'second AI|another AI' '\burls?\b' 'address' 'download' 'homepage' 'toolchain' '`[a-z]+_[a-z_]+\(' '\bagents?\b' 'subagent' '\bcodex\b' 'claude -p' '(^|\s|`)--[a-z][a-z-]+'
  '`(git|rg|grep|gh|python3?|bash|sh|zsh|find|sed|awk|cat|ls|mmdc|jq|node|make|diff|wc|head|tail|cd|echo|test)( |`)'
  '^```(sh|bash|shell|console|zsh)?[[:space:]]*$'
  '\]\([^)]* [^)]*\)' '<a '
)
args=()
for p in "${patterns[@]}"; do args+=(-e "$p"); done
if grep -rniE "${args[@]}" directory/README.md directory/PRIVACY.md directory/overlay; then status=1; fi
[ "$status" -eq 0 ] && echo "directory wordcheck: clean"
exit "$status"
