#!/bin/sh
# UI tests: node:test + jsdom + the host Desktop's React (read only from the Hermes checkout; nothing installed).
set -eu
HERE="$(cd "$(dirname "$0")/.." && pwd)"
CORE="${HERMES_CORE:-$HOME/.hermes/hermes-agent}"
cd "$HERE"
exec env RC_DESKTOP_NODE_MODULES="$CORE/apps/desktop/node_modules" NODE_ENV=development \
  node --import ./tests/ui/register.mjs --test --test-reporter=spec tests/ui/plugin.test.mjs tests/ui/max-support.test.mjs tests/ui/boost-tz.test.mjs tests/ui/behavior-status.test.mjs tests/ui/schedule.test.mjs tests/ui/strip.test.mjs tests/ui/v4.test.mjs tests/ui/acceptance.test.mjs tests/ui/r6.test.mjs tests/ui/v5.test.mjs tests/ui/style.test.mjs
