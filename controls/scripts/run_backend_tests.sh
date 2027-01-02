#!/bin/sh
# Run the Ruby Controls backend suite against the REAL Hermes host app in a disposable synthetic root.
#   scripts/run_backend_tests.sh <ruby-candidate-checkout> <synthetic-root (must not exist, outside ~/.hermes)> [pytest args]
# Nothing under ~/.hermes is written: HERMES_HOME, the kanban home, the gateway lock dir, TMPDIR and pytest's
# basetemp and HERMES_RUNTIME_DIR all live inside the synthetic root. HERMES_CORE = the Hermes checkout (default
# ~/.hermes/hermes-agent), HERMES_TEST_PY = an interpreter with its test dependencies (default its venv).
# RC_RUBY_WORKTREE=1: take every Ruby entry (the ruby package, the v1-v5 entries and the Ideas runner) from the
# candidate's WORKING TREE and call no git at all (an uncommitted integration candidate).
set -eu
CAND="$(cd "$1" && pwd)"; ROOT="$2"; shift 2
HERE="$(cd "$(dirname "$0")/.." && pwd)"
CORE="${HERMES_CORE:-$HOME/.hermes/hermes-agent}"
PY="${HERMES_TEST_PY:-$CORE/venv/bin/python}"
case "$ROOT" in "$HOME/.hermes"*) echo "refusing a root under ~/.hermes" >&2; exit 2;; esac
[ -e "$ROOT" ] && { echo "refusing an existing root: $ROOT" >&2; exit 2; }
mkdir -p "$ROOT/home" "$ROOT/kanban" "$ROOT/locks" "$ROOT/tmp" "$ROOT/basetemp" "$ROOT/runtime"
for P in ruby assistant; do
  mkdir -p "$ROOT/profiles/$P/workspace" "$ROOT/profiles/$P/plugins/ruby-controls"
  if [ -n "${RC_PACKAGE:-}" ]; then   # the exact install package from scripts/make_package.sh
    tar -xzf "$RC_PACKAGE" -C "$ROOT/profiles/$P/plugins" ruby-controls
  else                               # the same allowlist, from the working tree
    (cd "$HERE" && tar -cf - $(cat scripts/package_files.txt)) | tar -xf - -C "$ROOT/profiles/$P/plugins/ruby-controls"
  fi
  printf 'plugins:\n  enabled:\n  - ruby-controls\n' > "$ROOT/profiles/$P/config.yaml"
done
mkdir -p "$ROOT/profiles/ruby/scripts"
# Ruby's own workspace is owner-only, as rubyctl install leaves it (it opens the store first, which makes it 0700);
# the root, profiles, state and the other profile keep the caller's umask, as Hermes makes them (usually 0755).
chmod 700 "$ROOT/profiles/ruby/workspace"
ENTRIES="ruby ruby_tick.py ruby_controls.py"
# #45 optional profile setup is shipped with Ruby; old candidates retain their original entry set.
for F in calendarctl.py rubyctl.py scripts/ruby_calendar.py ruby_spaces.py; do [ -f "$CAND/$F" ] && ENTRIES="$ENTRIES $F"; done
if [ -n "${RC_RUBY_WORKTREE:-}" ]; then
  for F in ruby_goals.py ruby_controls_goals.py ruby_ideas_run.py ruby_notice.py ruby_goal_check.py; do [ -f "$CAND/$F" ] && ENTRIES="$ENTRIES $F"; done
  (cd "$CAND" && tar -cf - --exclude __pycache__ --exclude '*.pyc' $ENTRIES) | tar -xf - -C "$ROOT/profiles/ruby/scripts"
  echo "ruby entries from the candidate WORKING TREE (no git): $ENTRIES"
  for F in ruby/ideas.py ruby_controls_goals.py ruby_ideas_run.py; do
    [ -f "$ROOT/profiles/ruby/scripts/$F" ] && echo "  $F $(shasum -a 256 "$ROOT/profiles/ruby/scripts/$F" | cut -d' ' -f1)"
  done
  echo "install package: ${RC_PACKAGE:-working-tree allowlist}"
  echo "python: $PY"
else
  for F in ruby_goals.py ruby_controls_goals.py; do   # 0.5.0 (v5): only when the candidate's HEAD has them
    git -C "$CAND" cat-file -e "HEAD:$F" 2>/dev/null && ENTRIES="$ENTRIES $F"
  done
  git -C "$CAND" cat-file -e "HEAD:./ruby_notice.py" 2>/dev/null && ENTRIES="$ENTRIES ruby_notice.py"
  git -C "$CAND" cat-file -e "HEAD:./ruby_goal_check.py" 2>/dev/null && ENTRIES="$ENTRIES ruby_goal_check.py"   # goal help
  git -C "$CAND" archive HEAD $ENTRIES | tar -xf - -C "$ROOT/profiles/ruby/scripts"
  if [ -n "${RC_V5_WORKTREE:-}" ] && [ -f "$CAND/ruby_controls_goals.py" ]; then   # opt-in: the uncommitted v5 bridge
    cp "$CAND/ruby_controls_goals.py" "$ROOT/profiles/ruby/scripts/"
    echo "v5 bridge from the candidate WORKING TREE (uncommitted): $(shasum -a 256 "$CAND/ruby_controls_goals.py" | cut -d' ' -f1)"
  fi
  echo "install package: ${RC_PACKAGE:-working-tree allowlist}"
  echo "candidate ruby HEAD: $(git -C "$CAND" rev-parse HEAD)"
  echo "plugin tree: $(cd "$HERE" && git rev-parse HEAD 2>/dev/null || echo uncommitted) dirty=$(cd "$HERE" && git status --porcelain | wc -l | tr -d ' ')"
  echo "hermes core: $(git -C "$CORE" rev-parse HEAD) python: $PY"
fi
cd "$HERE"
RC=0
for LAUNCH in ruby assistant; do
  echo "== launch profile: $LAUNCH"
  env -i HERMES_DISABLE_LAZY_INSTALLS=1 UV_OFFLINE=1 PIP_NO_INDEX=1 HOME="$ROOT/home" PATH=/usr/bin:/bin LANG=en_US.UTF-8 TMPDIR="$ROOT/tmp" \
    HERMES_HOME="$ROOT/profiles/$LAUNCH" HERMES_KANBAN_HOME="$ROOT/kanban" HERMES_GATEWAY_LOCK_DIR="$ROOT/locks" \
    HERMES_RUNTIME_DIR="$ROOT/runtime" PYTHONPATH="$CORE" RC_SYNTH_ROOT="$ROOT" RC_RUBY_CORE="$CAND" RUBY_NO_NETWORK=1 \
    "$PY" -B -m pytest -p no:cacheprovider --basetemp="$ROOT/basetemp/$LAUNCH" -q -rs tests "$@" || RC=1
done
echo "synthetic root size: $(du -sh "$ROOT" | cut -f1)"
exit $RC
