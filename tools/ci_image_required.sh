#!/usr/bin/env bash
# Skip image builds only for a verified diff containing solely documentation.
set -euo pipefail

classify_paths() {
  local path
  while IFS= read -r -d '' path; do
    case "$path" in
      README.md|SECURITY.md|LICENSE|docs/*.md|docs/images/*|openHAB/*.md) echo "docs" ;;
      *) echo "full" ;;
    esac
  done
}

if [[ $# -ne 2 ]]; then
  echo "Usage: $0 BASE_SHA HEAD_SHA" >&2
  exit 2
fi
base=$1
head=$2
sha='^[a-f0-9]{40}$'
image_required=true
if [[ "$base" =~ $sha && "$head" =~ $sha ]] &&
  git merge-base --is-ancestor "$base" "$head" 2>/dev/null; then
  if changes=$(git diff --no-renames --name-only -z "$base" "$head" | classify_paths); then
    if [[ -n "$changes" && "$changes" != *full* ]]; then
      image_required=false
    fi
  fi
fi
printf '%s\n' "$image_required"
