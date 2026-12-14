#!/bin/sh
# Secondary-profile plugin-host probe (harness, not shipped).
#   scripts/harness/run_plugin_host_probe.sh <ruby-candidate> <install-package.tar.gz> <synthetic-root (new, outside ~/.hermes)>
# Launch profile assistant, ?profile=ruby -> the Ruby profile's REAL plugin host child. The parent runs on the install's
# store interpreter through hermes_bootstrap (as the gateway does); a foreign interpreter makes the child re-exec and
# lose its protocol pipes. First run prepares the synthetic root's dependency environment (~1.3 GB, inside the root).
set -eu
CAND="$1"; PKG="$2"; ROOT="$3"; HERE="$(cd "$(dirname "$0")/../.." && pwd)"
CORE="${HERMES_CORE:-$HOME/.hermes/hermes-agent}"
RUNTIME="${HERMES_RUNTIME_DIR:-$HOME/.hermes/tools}"   # the Hermes install's managed runtime (read only)
STORE="${HERMES_STORE_PY:-$(ls -d "$RUNTIME"/python-3.*/bin/python3 | tail -1)}"
case "$ROOT" in "$HOME/.hermes"*) echo "refusing a root under ~/.hermes" >&2; exit 2;; esac
[ -e "$ROOT" ] && { echo "refusing an existing root: $ROOT" >&2; exit 2; }
mkdir -p "$ROOT/home" "$ROOT/kanban" "$ROOT/locks" "$ROOT/tmp"
for P in ruby assistant; do
  mkdir -p "$ROOT/profiles/$P/workspace" "$ROOT/profiles/$P/plugins"
  tar -xzf "$PKG" -C "$ROOT/profiles/$P/plugins" ruby-controls
  printf 'plugins:\n  enabled:\n  - ruby-controls\n' > "$ROOT/profiles/$P/config.yaml"
done
mkdir -p "$ROOT/profiles/ruby/scripts"
git -C "$CAND" archive HEAD ruby ruby_tick.py ruby_controls.py | tar -xf - -C "$ROOT/profiles/ruby/scripts"
echo "package $(shasum -a 256 "$PKG" | cut -c1-64) ruby $(git -C "$CAND" rev-parse HEAD) core $(git -C "$CORE" rev-parse HEAD) store $STORE"
cd "$HERE"
env -i HOME="$ROOT/home" PATH=/usr/bin:/bin LANG=en_US.UTF-8 TMPDIR="$ROOT/tmp" HERMES_HOME="$ROOT/profiles/assistant" \
  HERMES_KANBAN_HOME="$ROOT/kanban" HERMES_GATEWAY_LOCK_DIR="$ROOT/locks" HERMES_RUNTIME_DIR="$RUNTIME" \
  RC_SYNTH_ROOT="$ROOT" "$STORE" -P -B -c "import sys, runpy; sys.path.insert(0, '$CORE'); import hermes_bootstrap; \
sys.argv=['plugin_host_probe.py']; runpy.run_path('scripts/harness/plugin_host_probe.py', run_name='__main__')"
