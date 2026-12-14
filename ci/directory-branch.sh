#!/usr/bin/env bash
# Build the `directory` branch: the Markdown-only edition that claude.ai/directory lists.
# The directory accepts hooks and bundled programs only from Verified organizations, so this
# edition carries the skill, the winnow/flourish/cultivate commands, the icon, LICENSE, and its own
# README and PRIVACY from directory/. Run after each release, then push the branch:
#   bash ci/directory-branch.sh [ref]   # default HEAD
#   git push origin directory
set -euo pipefail

ref="${1:-HEAD}"
branch=directory
source_sha="$(git rev-parse --verify "$ref^{commit}")"
index="$(mktemp)"
rm -f "$index"
trap 'rm -f "$index"' EXIT

add_blob() { # <blob-sha> <path>
  printf '100644 blob %s\t%s\n' "$1" "$2" | GIT_INDEX_FILE="$index" git update-index --add --index-info
}

git ls-tree -r "$source_sha" -- .claude-plugin/icon.png LICENSE skills \
  commands/winnow.md commands/flourish.md commands/cultivate.md \
  | GIT_INDEX_FILE="$index" git update-index --add --index-info
add_blob "$(git rev-parse "$source_sha:directory/README.md")" README.md
add_blob "$(git rev-parse "$source_sha:directory/PRIVACY.md")" PRIVACY.md
manifest="$(git show "$source_sha:.claude-plugin/plugin.json" | python3 -c '
import json, sys
d = json.load(sys.stdin)
d.pop("network", None)
d["description"] = ("Keeps docs honest with the code they describe: winnow certifies or flags every "
    "changed claim with a cited line of code, flourish rewrites a doc and proves each claim, "
    "cultivate finds files that should not be tracked or public. Directory edition: skill and "
    "commands only; the hooks and Python CLI ship with the full install from GitHub.")
d["privacyPolicyUrl"] = "https://github.com/ChrisPachulski/evergreen/blob/directory/PRIVACY.md"
print(json.dumps(d, indent=2, ensure_ascii=False))
')"
add_blob "$(printf '%s\n' "$manifest" | git hash-object -w --stdin)" .claude-plugin/plugin.json
tree="$(GIT_INDEX_FILE="$index" git write-tree)"

parent_args=()
if parent="$(git rev-parse --verify --quiet "refs/heads/$branch")"; then
  if [ "$(git rev-parse "$parent^{tree}")" = "$tree" ]; then
    echo "$branch already matches $source_sha"
    exit 0
  fi
  parent_args=(-p "$parent")
fi
commit="$(git commit-tree "$tree" "${parent_args[@]}" -m "directory: Markdown-only edition from $source_sha")"
git update-ref "refs/heads/$branch" "$commit"
echo "$branch -> $commit (edition built from $source_sha)"
