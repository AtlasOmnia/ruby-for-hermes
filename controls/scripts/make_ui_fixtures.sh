#!/bin/sh
# Regenerate tests/ui/fixtures from the REAL Ruby candidate entry (describe/status) in a disposable synthetic profile.
#   scripts/make_ui_fixtures.sh <ruby-candidate-checkout> <synthetic-root (must not exist)>
set -eu
CAND="$1"; R="$2"
HERE="$(cd "$(dirname "$0")/.." && pwd)"
F="$HERE/tests/ui/fixtures"
PY="${RUBY_PY:-$HOME/.hermes/hermes-agent/venv/bin/python}"
case "$R" in "$HOME/.hermes"*) echo "refusing a root under ~/.hermes" >&2; exit 2;; esac
[ -e "$R" ] && { echo "refusing an existing root" >&2; exit 2; }
mkdir -p "$R/profiles/ruby/workspace" "$R/profiles/ruby/scripts" "$F"
git -C "$CAND" archive HEAD ruby ruby_tick.py ruby_controls.py | tar -xf - -C "$R/profiles/ruby/scripts"
NOW="2026-11-23T10:05:00-05:00"
run() { env -i PATH=/usr/bin:/bin HERMES_HOME="$R/profiles/ruby" RUBY_NOW="$NOW" "$PY" -I -B "$R/profiles/ruby/scripts/ruby_controls.py" "$@"; }
echo '{}' | run describe > "$F/describe.json"
echo '{}' | run status > "$F/status-absent.json"
S1='{"schema":"ruby-controls/v1","profile":"ruby","support":{"preset":"balanced","checks":"balanced","nudges":"balanced"},"follow_through":{"tone":"gentle"}}'
D=$(echo "{\"settings\":$S1}" | run preview | "$PY" -c "import json,sys;print(json.load(sys.stdin)['digest'])")
echo "{\"settings\":$S1,\"base_revision\":0,\"digest\":\"$D\"}" | run save > /dev/null
echo '{}' | run status > "$F/status-saved.json"
env -i PATH=/usr/bin:/bin HERMES_HOME="$R/profiles/ruby" RUBY_NOW="$NOW" "$PY" -I -B "$R/profiles/ruby/scripts/ruby_tick.py"
echo '{}' | run status > "$F/status-loaded.json"
echo '{"action":"pause_1h"}' | run control > /dev/null
echo '{}' | run status > "$F/status-paused.json"
echo "fixtures from ruby $(git -C "$CAND" rev-parse HEAD)" > "$F/SOURCE.txt"
rm -rf "$R"
