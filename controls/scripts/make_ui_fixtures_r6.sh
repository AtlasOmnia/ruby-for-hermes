#!/bin/sh
# 0.4.2 (Ruby R6): regenerate the R6 UI fixtures (status with Ruby's own ``limits`` block) from the REAL Ruby candidate
# entry in a disposable synthetic profile. Same method as make_ui_fixtures_v4.sh.
#   scripts/make_ui_fixtures_r6.sh <ruby-candidate-checkout (R6)> <synthetic-root (must not exist)>
set -eu
CAND="$1"; R="$2"
HERE="$(cd "$(dirname "$0")/.." && pwd)"
F="$HERE/tests/ui/fixtures/r6"
PY="${RUBY_PY:-$HOME/.hermes/hermes-agent/venv/bin/python}"
case "$R" in "$HOME/.hermes"*) echo "refusing a root under ~/.hermes" >&2; exit 2;; esac
[ -e "$R" ] && { echo "refusing an existing root" >&2; exit 2; }
mkdir -p "$R/profiles/ruby/workspace" "$R/profiles/ruby/scripts" "$F"
git -C "$CAND" archive HEAD ruby ruby_tick.py ruby_controls.py | tar -xf - -C "$R/profiles/ruby/scripts"
# pilot at the ceiling ramp, stamped like `rubyctl mode pilot` (synthetic profile only)
printf '{"mode":"pilot","ramp":"ceiling","mode_set_by":"fixture","mode_set_at":"2026-12-01T12:00:00-05:00","mode_set_via":"rubyctl"}\n' \
  > "$R/profiles/ruby/workspace/config.json"
NOW="2026-12-07T07:30:00-05:00"
run() { env -i PATH=/usr/bin:/bin HERMES_HOME="$R/profiles/ruby" RUBY_NOW="$NOW" "$PY" -I -B "$R/profiles/ruby/scripts/ruby_controls.py" "$@"; }
field() { "$PY" -c "import json,sys;print(json.load(sys.stdin)['$1'])"; }
SC='{"contract":"ruby-controls/v4"}'
echo "$SC" | run describe > "$F/describe.json"
DAYS='"mon":{"start":"08:00","end":"22:00"},"tue":{"start":"08:00","end":"22:00"},"wed":{"start":"08:00","end":"22:00"},"thu":{"start":"08:00","end":"22:00"},"fri":{"start":"08:00","end":"22:00"},"sat":{"start":"08:00","end":"22:00"},"sun":{"start":"08:00","end":"22:00"}'
H="{\"timezone\":\"America/New_York\",\"days\":{$DAYS},\"evening_from\":\"19:00\",\"quiet_extra\":[],\"busy_suppression\":false}"
ALL='["mon","tue","wed","thu","fri","sat","sun"]'
save() {   # $1 settings JSON, $2 base revision
  D=$(echo "{\"settings\":$1}" | run preview | field digest)
  echo "{\"settings\":$1,\"base_revision\":$2,\"digest\":\"$D\"}" | run save > /dev/null
}
# a typical shape: Close outside the schedule, Max every day 08:00-22:00
V4="{\"schema\":\"ruby-controls/v4\",\"profile\":\"ruby\",\"intensity\":{\"default\":\"close\",\"schedule\":[{\"days\":$ALL,\"start\":\"08:00\",\"end\":\"22:00\",\"level\":\"max\"}],\"custom\":null},\"override\":null,\"hours\":$H,\"follow_through\":{}}"
save "$V4" 0
NOW="2026-12-07T10:05:00-05:00"; echo "$SC" | run status > "$F/status-max-weekday.json"
NOW="2026-12-07T20:30:00-05:00"; echo "$SC" | run status > "$F/status-max-evening.json"
NOW="2026-12-12T11:00:00-05:00"; echo "$SC" | run status > "$F/status-max-weekend.json"
NOW="2026-12-07T10:10:00-05:00"; echo '{"action":"pause","hours":1}' | run control > /dev/null
NOW="2026-12-07T10:15:00-05:00"; echo "$SC" | run status > "$F/status-max-paused.json"
NOW="2026-12-07T10:20:00-05:00"; echo '{"action":"resume"}' | run control > /dev/null
# Close with no schedule (the everyday level), then the Installed level (the legacy ramp applies)
NOW="2026-12-07T10:25:00-05:00"
C="{\"schema\":\"ruby-controls/v4\",\"profile\":\"ruby\",\"intensity\":{\"default\":\"close\",\"schedule\":[],\"custom\":null},\"override\":null,\"hours\":$H,\"follow_through\":{}}"
save "$C" 1
NOW="2026-12-07T10:30:00-05:00"; echo "$SC" | run status > "$F/status-close.json"
I="{\"schema\":\"ruby-controls/v4\",\"profile\":\"ruby\",\"intensity\":{\"default\":\"current\",\"schedule\":[],\"custom\":null},\"override\":null,\"hours\":$H,\"follow_through\":{}}"
save "$I" 2
NOW="2026-12-07T10:35:00-05:00"; echo "$SC" | run status > "$F/status-installed.json"
echo "fixtures from ruby $(git -C "$CAND" rev-parse HEAD) (describe contract ruby-controls/v4, R6 status limits)" > "$F/SOURCE.txt"
rm -rf "$R"
