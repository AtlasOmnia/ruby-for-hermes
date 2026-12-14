#!/bin/sh
# Ideas render check (NOT shipped): isolated HOME / HERMES_HOME / TMPDIR, headless system Chrome, host React + CSS
# read only from the Hermes checkout, page reachable only on 127.0.0.1.
#   tests/ui/render/run.sh <scratch-dir> <screenshot-dir>
set -eu
SCRATCH="$1"; SHOTS="$2"
HERE="$(cd "$(dirname "$0")" && pwd)"; PLUGIN="$(cd "$HERE/../../.." && pwd)"
CORE="${HERMES_CORE:-$HOME/.hermes/hermes-agent}"
NODE_DIR="$(dirname "${RC_NODE:-$(command -v node)}")"
CHROME="${RC_CHROME:-/Applications/Google Chrome.app/Contents/MacOS/Google Chrome}"
PWC="${RC_PLAYWRIGHT_CORE:-$(ls -d "$CORE"/node_modules/.pnpm/playwright-core@*/node_modules/playwright-core | tail -1)}"
CSS="${RC_HOST_CSS:-$(ls "$CORE"/apps/desktop/dist/assets/main-*.css | head -1)}"
mkdir -p "$SCRATCH/home" "$SCRATCH/hermes-home" "$SCRATCH/tmp" "$SHOTS"
env -i PATH="/usr/bin:/bin:$NODE_DIR" HOME="$SCRATCH/home" TMPDIR="$SCRATCH/tmp" HERMES_CORE="$CORE" \
  sh "$PLUGIN/scripts/harness/build_vendor.sh" "$SCRATCH/vendor"
exec env -i PATH="/usr/bin:/bin:$NODE_DIR" HOME="$SCRATCH/home" HERMES_HOME="$SCRATCH/hermes-home" TMPDIR="$SCRATCH/tmp" \
  RUBY_NO_NETWORK=1 RC_PLAYWRIGHT_CORE="$PWC" RC_CHROME="$CHROME" RC_HOST_CSS="$CSS" \
  node "$HERE/shoot.mjs" "$SCRATCH/vendor" "$SHOTS"
