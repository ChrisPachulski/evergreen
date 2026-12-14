#!/usr/bin/env bash
# Build the `directory` branch: the plugin's runtime files only, from a commit on main.
# claude.ai/directory scans every file on the branch it tracks; tests, evals, CI and the Action
# stay on main. Run after each release, then push the branch:
#   bash ci/directory-branch.sh [ref]   # default HEAD
#   git push origin directory
set -euo pipefail

ref="${1:-HEAD}"
branch=directory
paths=(.claude-plugin/plugin.json .claude-plugin/icon.png README.md LICENSE PRIVACY.md
  commands skills hooks cli evergreen)

source_sha="$(git rev-parse --verify "$ref^{commit}")"
index="$(mktemp)"
trap 'rm -f "$index"' EXIT
rm -f "$index"
git ls-tree -r "$source_sha" -- "${paths[@]}" | GIT_INDEX_FILE="$index" git update-index --add --index-info
tree="$(GIT_INDEX_FILE="$index" git write-tree)"

parent_args=()
if parent="$(git rev-parse --verify --quiet "refs/heads/$branch")"; then
  if [ "$(git rev-parse "$parent^{tree}")" = "$tree" ]; then
    echo "$branch already matches $source_sha"
    exit 0
  fi
  parent_args=(-p "$parent")
fi
commit="$(git commit-tree "$tree" "${parent_args[@]}" -m "directory: runtime files from $source_sha")"
git update-ref "refs/heads/$branch" "$commit"
echo "$branch -> $commit (runtime files from $source_sha)"
