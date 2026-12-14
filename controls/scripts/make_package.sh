#!/bin/sh
# Build the INSTALL package (not the development source): exactly the files in scripts/package_files.txt at a
# committed, clean HEAD, under a top-level ruby-controls/ directory. Tests, harness, design notes and scripts are
# source-only and never shipped.   scripts/make_package.sh <out.tar.gz>
set -eu
OUT="$1"; HERE="$(cd "$(dirname "$0")/.." && pwd)"; cd "$HERE"
[ -z "$(git status --porcelain)" ] || { echo "refusing a dirty tree" >&2; exit 2; }
[ -e "$OUT" ] && { echo "refusing an existing output: $OUT" >&2; exit 2; }
# shellcheck disable=SC2046
git archive --format=tar --prefix=ruby-controls/ HEAD $(cat scripts/package_files.txt) | gzip -n > "$OUT"
echo "package HEAD $(git rev-parse HEAD) files $(wc -l < scripts/package_files.txt | tr -d ' ')"
