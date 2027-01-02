#!/bin/sh
# UI tests: node:test + jsdom + the host Desktop's React (read only from the Hermes checkout; nothing installed).
# Before anything runs, every tests/ui/*.test.mjs must run exactly once: listed in SUITES, or imported by exactly one
# listed suite (ideas.test.mjs is imported by v5.test.mjs). A suite that would never run, would run twice, or is listed
# but missing stops the run. --check prints that coverage and runs nothing.
set -eu
HERE="$(cd "$(dirname "$0")/.." && pwd)"
CORE="${HERMES_CORE:-$HOME/.hermes/hermes-agent}"
cd "$HERE"
SUITES="tests/ui/plugin.test.mjs tests/ui/max-support.test.mjs tests/ui/boost-tz.test.mjs tests/ui/behavior-status.test.mjs tests/ui/schedule.test.mjs tests/ui/strip.test.mjs tests/ui/v4.test.mjs tests/ui/acceptance.test.mjs tests/ui/r6.test.mjs tests/ui/v5.test.mjs tests/ui/style.test.mjs tests/ui/remed-T10.test.mjs tests/ui/missions.test.mjs tests/ui/hours-zone.test.mjs tests/ui/providers.test.mjs tests/ui/provider-activation.test.mjs tests/ui/discovery.test.mjs tests/ui/notices.test.mjs tests/ui/shell.test.mjs tests/ui/savebar.test.mjs tests/ui/home.test.mjs tests/ui/goals.test.mjs tests/ui/topics.test.mjs tests/ui/health.test.mjs tests/ui/routines.test.mjs tests/ui/prep.test.mjs tests/ui/connections.test.mjs tests/ui/review.test.mjs tests/ui/proactive.test.mjs tests/ui/preview.test.mjs tests/ui/start.test.mjs tests/ui/night.test.mjs tests/ui/conversations.test.mjs tests/ui/collectors-setup.test.mjs tests/ui/notes-setup.test.mjs tests/ui/day-picks.test.mjs tests/ui/work-channels.test.mjs tests/ui/calendar-setup.test.mjs tests/ui/relay.test.mjs tests/ui/assignments.test.mjs tests/ui/goal-check.test.mjs tests/ui/goal-notes.test.mjs tests/ui/conversation-memory.test.mjs tests/ui/spaces.test.mjs tests/ui/spaces-mobile.test.mjs tests/ui/spaces-conversation.test.mjs tests/ui/spaces-conversation-desktop.test.mjs tests/ui/news-reader.test.mjs tests/ui/news-reader-desktop.test.mjs"

check_suites() {
  bad=0 found=0 direct=0 via=""
  for s in $SUITES; do
    [ -f "$s" ] || { echo "run_ui_tests: listed suite $s does not exist" >&2; bad=1; }
  done
  for f in tests/ui/*.test.mjs; do
    [ -f "$f" ] || continue
    found=$((found + 1))
    # An import statement at the start of a line: await import('./x.test.mjs') or import './x.test.mjs'.
    name=$(printf '%s' "${f##*/}" | sed 's/[.]/[.]/g')
    pat="^[[:space:]]*((await[[:space:]]+)?import\\(['\"]\\./$name['\"]\\)|import[[:space:]]+['\"]\\./$name['\"])"
    listed=0
    for s in $SUITES; do [ "$s" = "$f" ] && listed=$((listed + 1)); done
    importers=""
    runs=$listed
    # One grep per target instead of one per pair. On Windows, spawning thousands
    # of Git Bash helpers can outlast the coverage check itself.
    matches=$(grep -El "$pat" tests/ui/*.test.mjs) || {
      rc=$?; [ "$rc" -eq 1 ] || { echo "run_ui_tests: cannot read suite imports" >&2; exit "$rc"; }
    }
    while IFS= read -r g; do
      [ -n "$g" ] && [ "$g" != "$f" ] || continue
      importers="$importers $g"; runs=$((runs + 1))
    done <<EOF
$matches
EOF
    if [ "$runs" -eq 0 ]; then
      echo "run_ui_tests: $f is never run: list it in SUITES (scripts/run_ui_tests.sh) or import it from a listed suite" >&2; bad=1
    elif [ "$runs" -gt 1 ]; then
      echo "run_ui_tests: $f would run $runs times (listed $listed time(s); imported by:${importers:- nothing})" >&2; bad=1
    elif [ -n "$importers" ]; then
      case " $SUITES " in
        *" ${importers# } "*) via="$via $f (imported by ${importers# })" ;;
        *) echo "run_ui_tests: $f is only imported by${importers}, which is not run directly" >&2; bad=1 ;;
      esac
    else
      direct=$((direct + 1))
    fi
  done
  if [ "$bad" -ne 0 ]; then echo "run_ui_tests: suite coverage check failed; nothing was run" >&2; exit 1; fi
  echo "run_ui_tests: $found suites found, $direct run directly, imported:${via:- none}; each runs exactly once"
}

check_suites
[ "${1:-}" = "--check" ] && exit 0
# SUITES is unquoted on purpose: relative paths without spaces, one argument each.
exec env RC_DESKTOP_NODE_MODULES="$CORE/apps/desktop/node_modules" NODE_ENV=development \
  node --import ./tests/ui/register.mjs --test --test-reporter=spec $SUITES
