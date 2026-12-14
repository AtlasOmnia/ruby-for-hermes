#!/bin/sh
# v5 UI fixtures: REAL outputs of the Ruby candidate's ruby_controls_goals.py on a synthetic profile (invented data).
#   scripts/make_ui_fixtures_v5.sh <ruby-candidate-checkout> <scratch-dir (created, must not exist)>
set -eu
CAND="$1"; ROOT="$2"
HERE="$(cd "$(dirname "$0")/.." && pwd)"
PY="${RUBY_PY:-python3}"
[ -e "$ROOT" ] && { echo "refusing an existing dir: $ROOT" >&2; exit 2; }
H="$ROOT/profiles/ruby"; WS="$H/workspace"; OUT="$HERE/tests/ui/fixtures/v5"
mkdir -p "$WS/controls" "$H/cron" "$OUT"
NOW=2026-12-12T15:00:00+00:00
run() { printf '%s' "$2" | env -i HERMES_HOME="$H" PATH=/usr/bin:/bin LANG=C.UTF-8 RUBY_NOW="$NOW" "$PY" -I -B "$CAND/ruby_controls_goals.py" "$1"; }
env -i PATH=/usr/bin:/bin "$PY" -I -B -c "import sys; sys.path.insert(0, '$CAND'); from pathlib import Path; from ruby import store; store.open_store(Path('$WS')).close()"
printf '{"schema": "ruby-goals/v1", "mode": "on"}' > "$WS/controls/goals.json"
save() {
  PV=$(run goals_preview "{\"op\": $1}")
  D=$(printf '%s' "$PV" | "$PY" -c 'import json,sys; d=json.load(sys.stdin); print(d["digest"], d["revision"])')
  set -- "$1" $D
  run goals_save "{\"op\": $1, \"digest\": \"$2\", \"base_revision\": $3}" > /dev/null
}
save '{"op": "create", "title": "Run a 10k", "category": "health", "why": "Feel stronger", "target": "2027-05-01"}'
save '{"op": "milestone_add", "goal": "run-a-10k", "title": "Run 5k twice", "due": "2027-01-15"}'
save '{"op": "progress", "goal": "run-a-10k", "text": "Ran 4 km on Saturday"}'
save '{"op": "update", "goal": "run-a-10k", "momentum": "on_track"}'
save '{"op": "create", "title": "Emergency fund", "category": "finance", "target": "2027-12-31"}'
save '{"op": "create", "title": "Learn to bake bread", "category": "interests"}'
save '{"op": "complete", "goal": "learn-to-bake-bread"}'
cat > "$H/cron/jobs.json" <<'EOF'
{"jobs": [
 {"name": "Ruby tick", "last_status": "ok", "failure_streak": 0, "last_run_at": "2026-12-12T14:30:00+00:00", "next_run_at": "2026-12-12T15:30:00+00:00"},
 {"name": "Ruby dream", "last_status": "error", "failure_streak": 2, "last_error": "synthetic failure text that must not be shown", "last_run_at": "2026-12-12T08:00:00+00:00"},
 {"name": "Ruby digest", "state": "paused", "paused_at": "2026-12-01T12:00:00+00:00"}
]}
EOF
run describe '{}' > "$OUT/describe.json"
run status '{}' > "$OUT/status.json"
run goals_show '{"goal": "run-a-10k"}' > "$OUT/show-run-a-10k.json"
printf '{"goals_off": true}' > /dev/null
printf '{"schema": "ruby-goals/v1", "mode": "off"}' > "$WS/controls/goals.json"
run status '{}' > "$OUT/status-goals-off.json"
echo "candidate: $(git -C "$CAND" rev-parse HEAD) (+ working tree) entry sha256: $(shasum -a 256 "$CAND/ruby_controls_goals.py" | cut -d' ' -f1)" > "$OUT/SOURCE.txt"
ls "$OUT"
