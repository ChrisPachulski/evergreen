#!/usr/bin/env bash
# Build the `directory` branch: the edition without hooks or programs that claude.ai/directory lists.
# The directory accepts hooks and bundled programs only from Verified organizations, so this
# edition carries the skill, the winnow/flourish/cultivate commands, LICENSE, and its own README and
# PRIVACY from directory/. No images: an unverified bundle may not carry them; the listing icon is
# imported once at submission and reviewed on its own. Run after each release, then push the branch:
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

# DIGEST.md and the seed hard goal describe parts this edition leaves out, so they stay out.
git ls-tree -r "$source_sha" -- LICENSE skills \
  commands/winnow.md commands/flourish.md commands/cultivate.md \
  | grep -Ev $'\tskills/evergreen/(DIGEST\\.md|hard-goals/seed\\.md)$' \
  | GIT_INDEX_FILE="$index" git update-index --add --index-info
# The directory checks bundled text word by word: no shell commands, variables, web addresses,
# install steps, hook or agent-file names. directory/overlay/ holds the edition's rewritten text,
# one file per edition path; each replaces the file of the same path from the full plugin.
# Refresh an overlay when the skill or a command changes on main, and run ci/directory-wordcheck.sh.
git ls-tree -r "$source_sha" -- directory/overlay | while IFS=$'\t' read -r meta path; do
  add_blob "$(printf '%s' "$meta" | awk '{print $3}')" "${path#directory/overlay/}"
done
add_blob "$(git rev-parse "$source_sha:directory/README.md")" README.md
add_blob "$(git rev-parse "$source_sha:directory/PRIVACY.md")" PRIVACY.md
manifest="$(git show "$source_sha:.claude-plugin/plugin.json" | python3 -c '
import json, sys
d = json.load(sys.stdin)
d.pop("network", None)
d.pop("icon", None)
# No web addresses in the bundled manifest: the listing links were imported at submission and
# newer versions do not change them, and the word check refused the link fields here.
for key in ("homepage", "repository", "privacyPolicyUrl"):
    d.pop(key, None)
if isinstance(d.get("author"), dict):
    d["author"].pop("url", None)
d["description"] = ("Keeps docs honest with the code they describe: winnow certifies or flags every "
    "changed claim with a cited line of code, flourish rewrites a doc and proves each claim, "
    "cultivate finds files that should not be tracked or public. Directory edition: the skill and "
    "three commands; the full plugin lives in its GitHub repository.")
d["keywords"] = [k for k in d.get("keywords", []) if "agent" not in k]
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
# bash 3.2 (macOS /bin/bash) treats an empty array as unbound under set -u.
commit="$(git commit-tree "$tree" ${parent_args[@]+"${parent_args[@]}"} -m "directory: Markdown-only edition from $source_sha")"
git update-ref "refs/heads/$branch" "$commit"
echo "$branch -> $commit (edition built from $source_sha)"
