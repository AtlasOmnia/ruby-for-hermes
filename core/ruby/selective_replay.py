"""Offline, single-target synthetic replay. No persistence, model or delivery.

Run `python -m ruby.selective_replay` with one JSON snapshot per line.
Use one process per target, successive lines for its snapshots. The fixture author supplies correlation keys;
these are not inferred from real task titles or calendar records.
"""
import json
import sys

from . import planning_firewall as firewall
from . import selective_day, selective_guard, selective_identity, selective_selection


def _key(row):
    return tuple(row[k] for k in ('account', 'entity', 'occurrence', 'source'))


def _new_enough(old, new):
    if old is None:
        return True
    rev, observed, at, status = old
    return (new['observed'] >= observed and
            (new['revision'] > rev or
             (new['revision'] == rev and (new['at'], new['status']) == (at, status))))


class Replay:
    """In-memory decision stream. A ticket is a local step number, not authorization.

    One structurally valid decision consumes it. Advancing abandons an undecided
    ticket; unchanged inputs do not reissue it. This measures observations only."""

    def __init__(self):
        self._policy = firewall.parse_policy({'environment': 'synthetic', 'strict': True})
        self._last_time = 0
        self._sequence = 0
        self._current = None
        self._target = None
        self._history = {}
        self._disputed_through = 0
        self._state = None

    def check(self, ticket, decision):
        if type(ticket) is not int or ticket != self._current or not selective_guard.accepts(decision):
            return False
        self._current = None
        return True

    def step(self, now, target, evidence, not_before=None):
        self._current = None
        self._sequence += 1
        unknown = {'reason': 'unknown'}
        if (type(now) is not int or not self._last_time <= now <= 2147483647 or now < 1
                or type(evidence) is not list or len(evidence) > 32):
            return unknown
        self._last_time = now
        if not_before is not None and (type(not_before) is not int or not 1 <= not_before <= 2147483647):
            return unknown
        records = [target, *evidence]
        if not all(selective_identity.valid(row, now) for row in records):
            return unknown
        admitted, error = firewall.admit_records(self._policy, 'synthetic', records)
        if error or (self._target is not None and _key(target) != self._target):
            return unknown
        self._target = _key(target)
        # Omission on the following line cannot resolve a disputed target.
        echoes = [r['revision'] for r in admitted[1:] if _key(r) == self._target]
        if echoes:
            self._disputed_through = max(self._disputed_through, target['revision'], *echoes)
        if target['revision'] <= self._disputed_through:
            return unknown
        matching = [r for r in admitted[1:] if selective_identity.relevant(target, r, now)]
        selected = selective_selection.select(target, matching)
        if selected is None:
            return unknown
        current = (target, *selected)
        if not all(_new_enough(self._history.get(_key(r)), r) for r in current):
            return unknown
        # A missing source cannot retract evidence. Require an explicit revision.
        if self._history.keys() - {_key(r) for r in current}:
            return unknown
        packet = selective_guard.packet(target, selected)
        if packet is None:
            return unknown
        try:
            reason, state = selective_day.transition(self._state, target, selected, now, not_before)
        except ValueError:
            return unknown
        try:
            firewall.require_output(self._policy, 'simulated', {'synthetic'})
        except firewall.FirewallError:
            return unknown
        for r in current:
            self._history[_key(r)] = (r['revision'], r['observed'], r['at'], r['status'])
        self._state = state
        if reason not in ('changed', 'due'):
            return {'reason': reason}
        self._current = self._sequence
        return {'reason': reason, 'packet': packet, 'ticket': self._current}


def _unique(pairs):
    if len(dict(pairs)) != len(pairs):
        raise ValueError('duplicate key')
    return dict(pairs)


def main():
    replay = Replay()
    for line in iter(lambda: sys.stdin.buffer.readline(32769), b''):
        try:
            if len(line) > 32768:
                raise ValueError('oversize')
            row = json.loads(line, object_pairs_hook=_unique)
            if type(row) is not dict or set(row) - {'now', 'target', 'evidence', 'not_before'}:
                raise ValueError('snapshot')
            out = replay.step(row['now'], row['target'], row['evidence'], row.get('not_before'))
        except (KeyError, ValueError, RecursionError):
            print('{"reason":"invalid_input"}')
            return 2
        print(json.dumps(out, sort_keys=True))
    return 0


if __name__ == '__main__':
    sys.exit(main())
