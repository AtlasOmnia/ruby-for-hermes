#!/bin/sh
# Regenerate the ruby-controls/v2 UI fixtures from the REAL Ruby candidate entry in a disposable synthetic profile.
#   scripts/make_ui_fixtures_v2.sh <ruby-candidate-checkout (v2)> <synthetic-root (must not exist)>
# The candidate has no runtime behaviour provider yet, so every `behavior` section here is the truthful `unknown`;
# the UI tests derive scheduled / promise / suppression variants from these files in the frozen v2 §5 shape.
set -eu
CAND="$1"; R="$2"
HERE="$(cd "$(dirname "$0")/.." && pwd)"
F="$HERE/tests/ui/fixtures/v2"
PY="${RUBY_PY:-$HOME/.hermes/hermes-agent/venv/bin/python}"
case "$R" in "$HOME/.hermes"*) echo "refusing a root under ~/.hermes" >&2; exit 2;; esac
[ -e "$R" ] && { echo "refusing an existing root" >&2; exit 2; }
mkdir -p "$R/profiles/ruby/workspace" "$R/profiles/ruby/scripts" "$F"
git -C "$CAND" archive HEAD ruby ruby_tick.py ruby_controls.py | tar -xf - -C "$R/profiles/ruby/scripts"
NOW="2026-11-23T10:05:00-05:00"
run() { env -i PATH=/usr/bin:/bin HERMES_HOME="$R/profiles/ruby" RUBY_NOW="$NOW" "$PY" -I -B "$R/profiles/ruby/scripts/ruby_controls.py" "$@"; }
tick() { env -i PATH=/usr/bin:/bin HERMES_HOME="$R/profiles/ruby" RUBY_NOW="$NOW" "$PY" -I -B "$R/profiles/ruby/scripts/ruby_tick.py"; }
field() { "$PY" -c "import json,sys;print(json.load(sys.stdin)['$1'])"; }
echo '{"contract":"ruby-controls/v2"}' | run describe > "$F/describe.json"
echo '{}' | run status > "$F/status-absent.json"
S='{"schema":"ruby-controls/v2","profile":"ruby","support":{"preset":"balanced","checks":"balanced","nudges":"balanced"},"support_boost":{"level":"max","set_at":"2026-11-23T15:05:00.000Z","expires_at":"2026-11-23T17:05:00.000Z"}}'
echo "{\"settings\":$S}" | run preview > "$F/preview-boost.json"
D=$(field digest < "$F/preview-boost.json")
echo "{\"settings\":$S,\"base_revision\":0}" | run save > "$F/save-no-digest.json"
echo "{\"settings\":$S,\"base_revision\":0,\"digest\":\"$D\"}" | run save > "$F/save-boost.json"
echo "{\"settings\":$S,\"base_revision\":0,\"digest\":\"$D\"}" | run save > "$F/save-stale.json"
echo '{}' | run status > "$F/status-boost-saved.json"
tick
echo '{}' | run status > "$F/status-boost-active.json"
NOW="2026-11-23T12:30:00-05:00"; echo '{}' | run status > "$F/status-boost-expired.json"; NOW="2026-11-23T10:05:00-05:00"
echo '{"action":"pause_1h"}' | run control > /dev/null
echo '{}' | run status > "$F/status-boost-held.json"
echo '{"action":"resume"}' | run control > /dev/null
echo '{"action":"stop_today"}' | run control > /dev/null
echo '{}' | run status > "$F/status-boost-stopped.json"
echo "fixtures from ruby $(git -C "$CAND" rev-parse HEAD) (describe contract ruby-controls/v2)" > "$F/SOURCE.txt"
rm -rf "$R"
