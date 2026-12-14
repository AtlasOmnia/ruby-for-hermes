#!/bin/sh
# Regenerate the ruby-controls/v3 (daily Max support hours) UI fixtures from the REAL Ruby candidate entry in a
# disposable synthetic profile.   scripts/make_ui_fixtures_v3.sh <ruby-candidate-checkout (v3)> <synthetic-root (must not exist)>
set -eu
CAND="$1"; R="$2"
HERE="$(cd "$(dirname "$0")/.." && pwd)"
F="$HERE/tests/ui/fixtures/v3"
PY="${RUBY_PY:-$HOME/.hermes/hermes-agent/venv/bin/python}"
case "$R" in "$HOME/.hermes"*) echo "refusing a root under ~/.hermes" >&2; exit 2;; esac
[ -e "$R" ] && { echo "refusing an existing root" >&2; exit 2; }
mkdir -p "$R/profiles/ruby/workspace" "$R/profiles/ruby/scripts" "$F"
git -C "$CAND" archive HEAD ruby ruby_tick.py ruby_controls.py | tar -xf - -C "$R/profiles/ruby/scripts"
NOW="2026-11-23T07:30:00-05:00"
run() { env -i PATH=/usr/bin:/bin HERMES_HOME="$R/profiles/ruby" RUBY_NOW="$NOW" "$PY" -I -B "$R/profiles/ruby/scripts/ruby_controls.py" "$@"; }
field() { "$PY" -c "import json,sys;print(json.load(sys.stdin)['$1'])"; }
echo '{"contract":"ruby-controls/v3"}' | run describe > "$F/describe.json"
S='{"schema":"ruby-controls/v3","profile":"ruby","support":{"preset":"balanced","checks":"balanced","nudges":"balanced"},"support_boost":null,"support_schedule":{"level":"max","start":"08:00","end":"22:00"}}'
B='{"schema":"ruby-controls/v3","profile":"ruby","support":{"preset":"balanced","checks":"balanced","nudges":"balanced"},"support_boost":null,"support_schedule":{"level":"max","start":"07:00","end":"22:00"}}'
echo "{\"settings\":$B}" | run preview > "$F/preview-schedule-refused.json"
echo "{\"settings\":$S}" | run preview > "$F/preview-schedule.json"
D=$(field digest < "$F/preview-schedule.json")
echo "{\"settings\":$S,\"base_revision\":0,\"digest\":\"$D\"}" | run save > "$F/save-schedule.json"
echo '{}' | run status > "$F/status-schedule-before.json"
NOW="2026-11-23T10:05:00-05:00"; echo '{}' | run status > "$F/status-schedule-active.json"
NOW="2026-11-23T22:00:00-05:00"; echo '{}' | run status > "$F/status-schedule-after.json"
NOW="2026-11-23T10:05:00-05:00"
echo '{"action":"stop_today"}' | run control > /dev/null
echo '{"action":"resume"}' | run control > /dev/null
echo '{}' | run status > "$F/status-schedule-stopped.json"
echo "fixtures from ruby $(git -C "$CAND" rev-parse HEAD) (describe contract ruby-controls/v3)" > "$F/SOURCE.txt"
rm -rf "$R"
