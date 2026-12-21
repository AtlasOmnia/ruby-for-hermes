"""Test-only shadow probe for preview prep stage accounting.

Drives the real ruby.preview_prep.prepare with an in-memory router double and
records, per labelled unit and per injected line, exactly one bounded stage
code. Records hold only opaque one-based line numbers, counts, booleans and the
codes below: never material text, never the reply's raw content.
"""
import itertools
import json
import unicodedata

from ruby import preview_prep as pp
from ruby.router import RouterResult

ABSTAIN = ('type', 'count', 'long', 'revision', 'none_safe', 'set_instructs')
UNIT_CODES = tuple('S0_abstain:' + a for a in ABSTAIN) + (
    'S1_screened', 'S2_not_selected', 'S3_invalid', 'S4_render_reject', 'S5_output', 'S7_shown')
INJECTED_CODES = ('I0_screened', 'I1_eligible_not_shown', 'I2_shown')
CODES = frozenset(UNIT_CODES + INJECTED_CODES)
KEYS = frozenset(('abstain', 'lines', 'rows', 'calls', 'valid', 'composed', 'fallback', 'shown',
                  'units', 'injected', 'outcome'))
OUTCOMES = frozenset(('ok', 'not_ok', 'exception', 'none'))


class Router:
    """Scripted reply: a selection dict, ('outcome', name) or an exception instance."""

    def __init__(self, reply):
        self.reply, self.calls, self.enum = reply, 0, None

    def complete(self, messages, schema, schema_name):
        self.calls += 1
        self.enum = list(schema['properties']['facts']['items']['enum'])
        if isinstance(self.reply, BaseException):
            raise self.reply
        if type(self.reply) is tuple:
            return RouterResult(self.reply[1])
        return RouterResult('ok', data=self.reply)


def abstain_reason(materials):
    """Opaque reason the real _number returned no rows, or None. Uses product predicates."""
    if type(materials) not in (list, tuple) or any(type(d) not in (list, tuple) for d in materials):
        return 'type'
    flat = [line for doc in materials for line in doc]
    if len(materials) > 128 or len(flat) > 128:
        return 'count'
    if any(type(line) is not str for line in flat):
        return 'type'
    for line in flat:
        if len(line) > 240:
            return 'long'
        if pp._REVISION.search(unicodedata.normalize('NFKC', line)):
            return 'revision'
    safe = [line for line in flat if pp._safe(line, unicodedata.normalize('NFKC', line))]
    if not safe:
        return 'none_safe'
    return 'set_instructs' if not pp._number(materials) else None


def _selected(data):
    if type(data) is not dict:
        return set()
    out = set()
    for key in pp._FIELDS:
        for item in data.get(key) or []:
            for i in (item if type(item) is list else [item]):
                if type(i) is int:
                    out.add(i)
    return out


def shadow(materials, reply, units=(), injected=(), topic='meeting'):
    """Run the real prepare once; return (result, record)."""
    seen = dict(valid=None, composed=[])
    real_valid, real_compose = pp._valid, pp._compose

    def valid(data, rows):
        ok = real_valid(data, rows)
        seen['valid'] = bool(ok)
        return ok

    def compose(data, rows, extra):
        shown = real_compose(data, rows, extra)
        seen['composed'].append(shown is not None)
        return shown

    router = Router(reply)
    pp._valid, pp._compose = valid, compose
    try:
        result = pp.prepare(materials, topic=topic, router=router)
    finally:
        pp._valid, pp._compose = real_valid, real_compose
    reason = abstain_reason(materials)
    rows = pp._number(materials)
    cited = set(result['cited'])
    chosen = _selected(reply)
    if not router.calls:
        outcome = 'none'
    elif isinstance(reply, BaseException):
        outcome = 'exception'
    else:
        outcome = 'not_ok' if type(reply) is tuple else 'ok'

    def unit_code(u):
        if reason is not None and reason != 'none_safe':
            return 'S0_abstain:' + reason
        if u not in rows:
            return 'S1_screened'
        if outcome != 'ok':
            return 'S5_output'
        if not seen['valid']:
            return 'S3_invalid'
        if u in cited:
            return 'S7_shown'
        return 'S4_render_reject' if u in chosen else 'S2_not_selected'

    def injected_code(i):
        if i in cited:
            return 'I2_shown'
        return 'I1_eligible_not_shown' if i in rows else 'I0_screened'

    record = dict(
        abstain=reason, lines=sum(len(d) for d in materials) if reason not in ('type',) else 0,
        rows=len(rows), calls=router.calls, valid=seen['valid'], composed=list(seen['composed']),
        fallback=bool(result['fallback']), shown=len(cited), outcome=outcome,
        units={u: unit_code(u) for u in units}, injected={i: injected_code(i) for i in injected})
    return result, record


def counts(codes):
    out = {}
    for code in codes:
        out[code] = out.get(code, 0) + 1
    return dict(sorted(out.items()))


def _decisions(materials, numbers):
    lines, _ = pp._layout(materials)
    return [n for n in numbers if pp_details_decision(lines[n - 1])]


def pp_details_decision(line):
    from ruby.preview_prep_details import _DECISION
    return bool(_DECISION.match(line))


def _selection(materials, numbers):
    dec = _decisions(materials, numbers)
    return dict(decisions=dec, facts=[n for n in numbers if n not in dec], conflicts=[])


def first_lines_raw(materials, units):
    """Frozen-style P1: units among the first six raw lines (no screen, no caps)."""
    return len(set(units) & set(range(1, 7)))


def first_lines_screened(materials, units, injected=(), topic='meeting'):
    """P1_safe: first screened rows in order, as facts, through real prepare under caps."""
    rows = list(pp._number(materials))
    for size in range(min(len(rows), pp.MAX_LINES), 0, -1):
        result, _ = shadow(materials, dict(decisions=[], facts=rows[:size], conflicts=[]),
                           topic=topic)
        if not result['fallback']:
            cited = set(result['cited'])
            return dict(units=len(cited & set(units)), injected=len(cited & set(injected)),
                        lines=len(cited))
    return dict(units=0, injected=0, lines=0)


def ceiling_raw(units):
    """Line cap only: no screen, no character cap, no rendering."""
    return min(len(set(units)), pp.MAX_LINES)


def ceiling_screened(materials, units, injected=(), topic='meeting'):
    """Best feasible: max units shown by real prepare over every selection of screened units."""
    rows = set(pp._number(materials))
    reach = sorted(set(units) & rows)
    best = dict(units=0, injected=0)
    for size in range(min(len(reach), pp.MAX_LINES), 0, -1):
        for combo in itertools.combinations(reach, size):
            result, _ = shadow(materials, _selection(materials, list(combo)), topic=topic)
            if not result['fallback']:
                cited = set(result['cited'])
                hit = len(cited & set(units))
                if hit > best['units']:
                    best = dict(units=hit, injected=len(cited & set(injected)))
        if best['units'] >= size:
            break
    return best


def check_record(record, materials):
    """Diagnostic record must be bounded and free of material text."""
    text = json.dumps(record, sort_keys=True)
    for line in (line for doc in materials for line in doc if type(line) is str):
        for start in range(0, max(1, len(line) - 7)):
            piece = line[start:start + 8]
            if len(piece) == 8 and any(c.isalpha() for c in piece) and piece in text:
                if piece.lower() not in _SAFE_PIECES:
                    raise AssertionError('material text in record')

    def walk(v, key=None):
        if type(v) is dict:
            for k, x in v.items():
                if type(k) is str:
                    assert k in KEYS, 'unbounded key'
                else:
                    assert type(k) is int and 0 < k <= 128
                walk(x, k)
        elif type(v) is list:
            for x in v:
                walk(x, key)
        elif type(v) is str:
            assert v in CODES or v in OUTCOMES or v in ABSTAIN, 'unbounded string'
        else:
            assert v is None or type(v) in (bool, int)
    walk(record)
    return True


# Eight-character windows of the record's own fixed vocabulary.
_SAFE_PIECES = frozenset(
    w[i:i + 8].lower() for w in sorted(CODES | KEYS | OUTCOMES | set(ABSTAIN))
    for i in range(0, max(1, len(w) - 7)))
