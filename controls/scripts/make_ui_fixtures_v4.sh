#!/bin/sh
# Regenerate the ruby-controls/v4 UI fixtures from the REAL Ruby candidate entry in a disposable synthetic profile.
#   scripts/make_ui_fixtures_v4.sh <ruby-candidate-checkout (v4)> <synthetic-root (must not exist)>
set -eu
CAND="$1"; R="$2"
HERE="$(cd "$(dirname "$0")/.." && pwd)"
F="$HERE/tests/ui/fixtures/v4"
PY="${RUBY_PY:-$HOME/.hermes/hermes-agent/venv/bin/python}"
case "$R" in "$HOME/.hermes"*) echo "refusing a root under ~/.hermes" >&2; exit 2;; esac
[ -e "$R" ] && { echo "refusing an existing root" >&2; exit 2; }
mkdir -p "$R/profiles/ruby/workspace" "$R/profiles/ruby/scripts" "$F"
git -C "$CAND" archive HEAD ruby ruby_tick.py ruby_controls.py | tar -xf - -C "$R/profiles/ruby/scripts"
NOW="2026-12-07T07:30:00-05:00"
run() { env -i PATH=/usr/bin:/bin HERMES_HOME="$R/profiles/ruby" RUBY_NOW="$NOW" "$PY" -I -B "$R/profiles/ruby/scripts/ruby_controls.py" "$@"; }
field() { "$PY" -c "import json,sys;print(json.load(sys.stdin)['$1'])"; }
echo '{"contract":"ruby-controls/v4"}' | run describe > "$F/describe.json"
SC='{"contract":"ruby-controls/v4"}'   # what the 0.4.0 backend sends to a v4 Ruby (adds v4_upgrade for v1-v3 files)
# a v3 file with Do-not-disturb on and a running Quiet override, in a second synthetic profile
R2="$R/dnd"; mkdir -p "$R2/profiles/ruby/workspace"; ln -s "$R/profiles/ruby/scripts" "$R2/profiles/ruby/scripts"
run2() { env -i PATH=/usr/bin:/bin HERMES_HOME="$R2/profiles/ruby" RUBY_NOW="$NOW" "$PY" -I -B "$R2/profiles/ruby/scripts/ruby_controls.py" "$@"; }
V3D='{"schema":"ruby-controls/v3","profile":"ruby","support":{"preset":"close","checks":"close","nudges":"close"},"support_boost":null,"support_schedule":{"level":"max","start":"08:00","end":"22:00"},"dnd":{"enabled":true,"timezone":"America/New_York","weekday":{"start":"12:00","end":"13:00"},"weekend":{"start":"23:00","end":"08:00"}},"override":{"level":"quiet","set_at":"2026-12-07T07:00:00-05:00","expires_at":"2026-12-07T15:00:00-05:00"}}'
DV3D=$(echo "{\"settings\":$V3D}" | run2 preview | field digest)
echo "{\"settings\":$V3D,\"base_revision\":0,\"digest\":\"$DV3D\"}" | run2 save > /dev/null
echo "$SC" | run2 status > "$F/status-v3-dnd.json"
# a typical v3 file first: the page shows it in the new layout
V3='{"schema":"ruby-controls/v3","profile":"ruby","support":{"preset":"close","checks":"close","nudges":"close"},"support_boost":null,"support_schedule":{"level":"max","start":"08:00","end":"22:00"}}'
echo "{\"settings\":$V3}" | run preview > "$F/preview-v3.json"
DV3=$(field digest < "$F/preview-v3.json")
echo "{\"settings\":$V3,\"base_revision\":0,\"digest\":\"$DV3\"}" | run save > /dev/null
echo "$SC" | run status > "$F/status-v3.json"
DAYS='"mon":{"start":"08:00","end":"22:00"},"tue":{"start":"08:00","end":"22:00"},"wed":{"start":"08:00","end":"22:00"},"thu":{"start":"08:00","end":"22:00"},"fri":{"start":"08:00","end":"22:00"},"sat":{"start":"08:00","end":"22:00"},"sun":{"start":"08:00","end":"22:00"}'
H="{\"timezone\":\"America/New_York\",\"days\":{$DAYS},\"evening_from\":\"19:00\",\"quiet_extra\":[],\"busy_suppression\":false}"
ALL='["mon","tue","wed","thu","fri","sat","sun"]'
V4="{\"schema\":\"ruby-controls/v4\",\"profile\":\"ruby\",\"intensity\":{\"default\":\"close\",\"schedule\":[{\"days\":$ALL,\"start\":\"08:00\",\"end\":\"22:00\",\"level\":\"max\"}],\"custom\":null},\"override\":null,\"hours\":$H,\"follow_through\":{}}"
echo "{\"settings\":$V4}" | run preview > "$F/preview-v4.json"
D=$(field digest < "$F/preview-v4.json")
echo "{\"settings\":$V4,\"base_revision\":1,\"digest\":\"$D\"}" | run save > "$F/save-v4.json"
echo "$SC" | run status > "$F/status-v4-before.json"
NOW="2026-12-07T10:05:00-05:00"; echo "$SC" | run status > "$F/status-v4-active.json"
NOW="2026-12-07T22:10:00-05:00"; echo "$SC" | run status > "$F/status-v4-after.json"
# the commute example: weekdays Max 8-17, Balanced 17-19, Max 19-22
WK='["mon","tue","wed","thu","fri"]'
C="{\"schema\":\"ruby-controls/v4\",\"profile\":\"ruby\",\"intensity\":{\"default\":\"close\",\"schedule\":[{\"days\":$ALL,\"start\":\"08:00\",\"end\":\"17:00\",\"level\":\"max\"},{\"days\":$WK,\"start\":\"17:00\",\"end\":\"19:00\",\"level\":\"balanced\"},{\"days\":[\"sat\",\"sun\"],\"start\":\"17:00\",\"end\":\"19:00\",\"level\":\"max\"},{\"days\":$ALL,\"start\":\"19:00\",\"end\":\"22:00\",\"level\":\"max\"}],\"custom\":null},\"override\":null,\"hours\":$H,\"follow_through\":{}}"
NOW="2026-12-07T07:30:00-05:00"; echo "{\"settings\":$C}" | run preview > "$F/preview-commute.json"
B=$(echo "$V4" | sed 's/"end":"22:00","level":"max"/"end":"23:00","level":"max"/')
echo "{\"settings\":$B}" | run preview > "$F/preview-outside-hours.json"
echo "{\"settings\":$V3,\"base_revision\":2,\"digest\":\"$DV3\"}" | run save > "$F/save-downgrade.json"
echo "fixtures from ruby $(git -C "$CAND" rev-parse HEAD) (describe contract ruby-controls/v4)" > "$F/SOURCE.txt"
rm -rf "$R"
