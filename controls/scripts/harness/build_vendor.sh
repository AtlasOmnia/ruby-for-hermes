#!/bin/sh
# ESM build of the host Desktop's own React 19 (apps/desktop/node_modules, read only) for the harness page.
#   build_vendor.sh <out-dir>
set -eu
OUT="$1"; HERE="$(cd "$(dirname "$0")" && pwd)"; CORE="${HERMES_CORE:-$HOME/.hermes/hermes-agent}"
NM="$CORE/apps/desktop/node_modules"
mkdir -p "$OUT"
cd "$HERE"
NODE_PATH="$NM" "$NM/.bin/esbuild" vendor-entry-react.js vendor-entry-jsx.js vendor-entry-dom.js --bundle --format=esm \
  --splitting --outdir="$OUT" --define:process.env.NODE_ENV='"production"' --log-level=warning \
  --entry-names='[name]' --chunk-names='chunk-[hash]'
mv "$OUT/vendor-entry-react.js" "$OUT/react.mjs"; mv "$OUT/vendor-entry-jsx.js" "$OUT/jsx-runtime.mjs"
mv "$OUT/vendor-entry-dom.js" "$OUT/react-dom-client.mjs"
# The host's own theme presets (apps/shared/src/theme-presets.ts, read only) for the harness theme seeds.
"$NM/.bin/esbuild" "$CORE/apps/shared/src/theme-presets.ts" --bundle --format=esm --outfile="$OUT/theme-presets.mjs" --log-level=warning
echo "react $(node -p "require('$NM/react/package.json').version") built into $OUT"
