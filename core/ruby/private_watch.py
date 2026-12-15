"""Local, foreground Google indicators. No model, history, scheduled output or delivery."""
import argparse
import os
import sys
import time
from datetime import datetime, timezone

from . import controls, paths, planning_boundary
from .collectors import config, hosted_read


def _interactive():
    return sys.stdin.isatty() and sys.stdout.isatty() and sys.stderr.isatty()


def _guard(data, now):
    hosted_read._profile()
    if not _interactive() or paths.data_dir() != data or data.is_symlink():
        raise ValueError
    if controls._held(data, now) or os.path.lexists(data / 'STOP'):
        raise ValueError
    config.load(data)  # do not treat a broken configuration as a legacy workspace
    planning_boundary.require_input(data, 'production')


def _line(source, result):
    if type(result) is not dict or any(type(v) is not int for v in result.values()):
        raise ValueError
    if source == 'mail' and set(result) == {'unread', 'starred'}:
        n, flagged = result['unread'], result['starred']
        if 0 <= flagged <= 2500 and 0 <= n <= 2500:
            return f'Gmail: {n} unread in inbox, {flagged} starred across mail'
    if source == 'calendar' and set(result) == {'busy', 'next_minutes'}:
        n, mins = result['busy'], result['next_minutes']
        if 0 <= n <= 10000 and -1 <= mins <= 1440:
            return f'Calendar: {n} busy events' + (f' | next start in {mins} min' if mins >= 0 else '')
    raise ValueError


def main(argv=None):
    if not _interactive():
        return 2
    parser = argparse.ArgumentParser(allow_abbrev=False, description=__doc__)
    parser.add_argument('--calendar', metavar='ALIAS')
    parser.add_argument('--mail', metavar='ALIAS')
    parser.add_argument('--watch', action='store_true', help='Refresh every 15 minutes until Ctrl-C or a refusal')
    args = parser.parse_args(argv)
    selection = {s: {'provider':'hermes', 'account':alias, 'connector_lane':'work'}
                 for s, alias in [('calendar', args.calendar), ('mail', args.mail)] if alias is not None}
    if not selection:
        return 2
    try:
        data = paths.data_dir()
        cfg = config.parse(selection)
        while True:
            now = datetime.now(timezone.utc)
            lines = []
            for source in selection:
                _guard(data, datetime.now(timezone.utc))
                section = dict(cfg[source], timeout_s=30)
                lines.append(_line(source, hosted_read.google_counts(source, section, now)))
            _guard(data, datetime.now(timezone.utc))
            print('  /  '.join(lines), flush=True)
            if not args.watch:
                return 0
            time.sleep(900)
    except KeyboardInterrupt:
        return 130
    except Exception:
        print('Google check unavailable. Check profile, connection, policy and holds.', file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
