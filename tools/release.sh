#!/usr/bin/env bash
# Build the release files and attach them to the GitHub release of a tag, creating the release if it is missing.
#
#     tools/release.sh v0.3.1 [<commit>]
#
# A pushed tag, or a release published in the UI, already exists: its files are replaced (--clobber, so a second
# run is safe). A new version from CI does not: the release is created at <commit>, which also creates its tag.
# Needs uv, gh and GH_TOKEN. The checkout needs its whole history: build.py dates the release by the last commit
# that changed the data.
#
# gh creates a release as a draft, uploads the files, then publishes it, and the tag appears only then. A job killed
# in between leaves a draft and no tag, so the next run asks for the same version and finds the draft. With <commit>,
# that draft is published at <commit> once the files are on it, or no later release could ever be published.
set -euo pipefail
cd "$(dirname "$0")/.."

TAG=$1
TARGET=${2:-}
uv run python tools/build.py --version "${TAG#v}"
# Every asset the build wrote, as its SHA256SUMS lists them, and SHA256SUMS. A file an older build left in dist/ is not
# one of them.
files=(dist/SHA256SUMS)
while read -r _ name; do
    files+=("dist/$name")
done < dist/SHA256SUMS
if gh release view "$TAG" > /dev/null 2>&1; then
    gh release upload "$TAG" "${files[@]}" --clobber
    if [ -n "$TARGET" ] && [ "$(gh release view "$TAG" --json isDraft --jq .isDraft)" = true ]; then
        gh release edit "$TAG" --draft=false --target "$TARGET" --latest
    fi
else
    gh release create "$TAG" "${files[@]}" --generate-notes ${TARGET:+--target "$TARGET"}
fi
