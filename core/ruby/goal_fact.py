"""One plain fact about a goal, worked out overnight. Off unless ``controls/goal_help.json`` says ``"fact": "on"``.

A fact is a line of arithmetic on the owner's own numbers and dates, for example

    From your own numbers: saved by the date = £800 (360 + 11 x 40; 11 Fridays from 8 January 2027 to 20 March
    2027); short of the price = £40 (840 - 800).

**The model never writes the line.** It names what to work out and states its working; code checks where every number
comes from, does every sum again itself, and writes the line from fixed words. The only words of the model's that are
shown are a short name for each result ("short of the price") and a unit, and both pass a screen first. Nothing is
sent: a fact waits in the table ``goal_facts`` for :func:`view`, and the owner answers it with :func:`review`.

The night (:func:`run_night`, started by ``ruby_goal_fact.py`` as one ``dream.json`` ``external_stages`` entry):

1. Gates. Nothing happens while the switch is off, a HOLD exists (at the start, before each goal and just before each
   write: an answer that arrives under a HOLD is discarded), the run is outside this night's dream window or Controls'
   hours, goals are switched off, or the store is missing. The store is never created or migrated here.
2. Record (code). For one goal: GOAL = its title, DONE = "by <finish date>" (or the title again), and the "+" lines:
   the owner's own ``told`` progress lines, ``told`` note lines of GOAL.md and steps with a due date. ``inferred``
   lines are Ruby's guesses and are left out. A goal with fewer than two lines holding a figure or a date, or
   with no such "+" line, is skipped with no call.
3. Which goals. At most :data:`MAX_GOALS` a night, the least recently looked at first. A goal is not looked at again
   until its record changes, whatever the last look gave.
4. The look (model, call 1): the critic build's look-around, unchanged. Code takes one finding from it
   (:func:`pick`): it must cite at least two record lines, one of them a "+" line, and may not be a ``settled`` one.
5. The working (model, call 2; :data:`WORK`): one to three steps, each a name for the result (``what``), the sum
   (``expr``), the result, a unit, and whether the result is rounded. A sum may use only
   - numbers written in his lines (a number that is only part of a date is not one of them),
   - ``s1``, ``s2``: the result of an earlier step,
   - the constants in :data:`CONSTANTS`, for changing units: a constant may only multiply or divide a number of
     his, never stand for an amount (``360 + 100 * 12`` and ``52 * 100`` are refused),
   - ``+ - * /`` and brackets,
   - ``days(A, B)``, ``weeks(A, B)`` and ``mondays(A, B)`` ... ``sundays(A, B)`` on the dates code read from his
     lines and handed over by name (``D1``, ``D2``, ..., ``today``). The model never writes a date. Only a date
     written with its year, the goal's own finish date and today are handed over: a date he wrote without a year
     ("5 December") is passed over everywhere, the title included, because nobody can say which year he meant. A
     count from or to ``today`` must run forwards: "days left" to a date that has passed is refused.
6. The check (code, :func:`verify`). Every step is parsed and worked out again here (the copied ``arithmetic``; no
   ``eval``). A number that is not his and not a constant, a name code did not give, anything else in the sum, a
   result that is not what the sum gives (exactly, or to the stated decimals when the step says it is rounded) or a
   result that is not above zero: any one of these is silence for the goal. A step whose name or unit breaks the
   screen (:func:`label_ok`, :func:`unit_ok`: no percentages), whose unit is a currency sign his lines do not speak
   of, or whose result is shown as less than :data:`MIN_SHOWN`, is dropped, and so is every later step that uses its
   result; the other steps stay. When no step is left, or none of those left gives a
   result that is new to him, it is silence for the goal. There is no second try.
7. The line (code, :func:`write`): "From your own numbers: " and, for each step, its name, "=", the result and the
   working in brackets, with "about" wherever what is shown is rounded (two decimals at most; money always to two). A count of days, weeks
   or weekdays is shown with its two dates, "today" as its date: the line stays true on a later day. One sentence.
8. The row. Every finished look writes one row: the line with its steps as JSON, or only the reason nothing is shown.
   One open fact per goal at most. A fact stays open until he answers it, the goal's record changes, or
   :data:`OPEN_DAYS` days pass; then it is no longer shown, and the next run closes it. After the days ran out the
   goal may be looked at again; after an answer, not until its record changes.

Two model calls a goal. When the router gives no answer at all (busy, offline, refused, no time left in the window)
the night stops there and writes no row for that goal, so it is tried again. A reply that is cut off or not in the
agreed shape is nothing. Every call uses the router's default ``restricted=True``: a cloud route refuses it.

Limits. Code proves the sums, not their meaning: a step can be right arithmetic under the wrong name ("saved by the
date" over a sum that is something else), or the right sum of the wrong two numbers of his. The name is at most eight
plain words with no digits and none of the listed judgement words, which bounds what it can say but does not make it
true. ``weeks`` are whole weeks, and a weekday count includes both end days: a model that meant something else is
caught only when its stated result differs. A date without a year is never counted, so a goal that gives its date
only that way gets no count of days or weeks. A currency is known by its sign or its word; "pounds" is taken for
money whatever he meant by it. English only.

Copied, unchanged, from the critic build's ``assist.py`` (sha256 3caaf75c...) and ``strategy.py``: the prompt ``LOOK``
and its schema, ``context``, ``arithmetic``, ``_ask``, ``outcome``, ``look``; ``loads``, ``_sha``, ``BAD_TEXT``. Nothing
that writes prose for the owner is here: no line, no draft or offer of one, no note, no conclusion.
"""
from __future__ import annotations

import ast
import hashlib
import json
import re
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from . import controls, goal_help, goals, paths, store
from . import router as router_mod
from .schedule import to_local, to_utc

TABLE = "goal_facts"
ANSWERS = ("useful", "not_useful")
MAX_GOALS = 3                  # goals looked at in one night
MAX_KNOW = 40                  # "+" lines of one record, the latest
MAX_STEPS = 3                  # steps of one working
MAX_LABEL_WORDS = 8            # words in the name of a result
MIN_SHOWN = 0.1                # a result shown as less than this is not a figure a person would use: its step is dropped
MAX_DATES = 12                 # dates of one record handed to the model by name
OPEN_DAYS = 14                 # a fact he has not answered closes after this many days
CONSTANTS = (7, 12, 52, 60, 24, 100, 1000, 365)       # for changing units; any other number must be his
OWNER = "the owner"            # Ruby keeps no name for her user; the prompts need a word for him
TIME_S = 300.0                 # the longest one call waits for a free machine
OFFLINE_GRACE_S = 90
OK, HELD, OUTSIDE, CONFIG, NO_STORE = 0, 3, 4, 5, 6      # exit codes, as ``ruby.anticipate``

DDL = ("""CREATE TABLE IF NOT EXISTS goal_facts (
    id INTEGER PRIMARY KEY,
    goal_id INTEGER NOT NULL,
    night TEXT NOT NULL,
    day TEXT NOT NULL,
    record_sha TEXT NOT NULL,
    outcome TEXT NOT NULL,
    sentence TEXT,
    steps TEXT,
    dated INTEGER NOT NULL DEFAULT 0,
    answer TEXT CHECK (answer IS NULL OR answer IN ('useful','not_useful')),
    answered_at TEXT,
    closed TEXT,
    created_at TEXT NOT NULL,
    UNIQUE (goal_id, night)
)""", """CREATE UNIQUE INDEX IF NOT EXISTS goal_facts_open ON goal_facts(goal_id)
    WHERE outcome = 'fact' AND answer IS NULL AND closed IS NULL""")

# ---------------------------------------------------------------- copied from the critic build (see the docstring)

BAD_TEXT = re.compile(r"[<>\x00-\x1f\x7f]")


class StrategyError(ValueError):
    """Refusal with a stable machine ``code`` (e.g. ``stale_draft``)."""

    def __init__(self, code, detail=""):
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code


def _fail(code, detail=""):
    raise StrategyError(code, detail)


def _canon(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
                      allow_nan=False)


def _sha(value):
    return hashlib.sha256(_canon(value).encode("utf-8")).hexdigest()


def loads(text):
    """Parse JSON text, refusing duplicate keys, NaN/Infinity and malformed input."""
    def pairs(items):
        out = {}
        for key, value in items:
            if key in out:
                _fail("duplicate_key", key)
            out[key] = value
        return out

    def constant(name):
        _fail("non_finite", name)

    try:
        return json.loads(text, object_pairs_hook=pairs, parse_constant=constant)
    except json.JSONDecodeError as exc:
        _fail("malformed", exc.msg)


MAX_OUTPUT = 65536
LABELS = ('problem', 'saving', 'settled', 'extra')

LOOK = (
    "You are Ruby, {owner}'s personal assistant. This is your quiet look around. Nothing you write here is "
    'shown to {owner} or sent to anyone yet.\n\nYou will get what has changed since you last looked, and what '
    '{owner} is working towards.\n\nWhat here would {owner} be glad someone had noticed? For example: two '
    'things that now clash, something that has just become possible, a promise that is drifting, a small job '
    'you could finish quietly, a good moment that is about to pass.\n\nList up to three, best first. For '
    'each:\n- what you noticed, with the numbers of the lines it rests on\n- what you could do about it now '
    "without anyone's permission: read, compare, work out, draft\n- what it would save or protect, and by when "
    'it matters\n\nFor each, also say what kind it is:\n- problem: the lines show something that will go '
    'wrong, be missed or cost {owner} unless someone does something different.\n- saving: {owner} is about to '
    'spend money, time or effort, or to give something up, and the lines show it is not needed.\n- settled: '
    'something {owner} is worried or unsure about that the lines already answer, and there is nothing they '
    'were about to do about it.\n- extra: a precaution, an improvement or something that would be nice. Most '
    'things are this.\nBe honest about the kind. A precaution against something the lines do not show is an '
    'extra, not a problem.\n\nAn empty list is a good answer when nothing qualifies. Do not weigh up whether '
    'to interrupt {owner}. That is decided separately.'
)

LOOK_SCHEMA = dict(type='object', additionalProperties=False, required=['items'], properties=dict(
    items=dict(type='array', maxItems=3, items=dict(type='object', additionalProperties=False,
               required=['noticed', 'lines', 'can_do', 'protects', 'kind'], properties=dict(
                   noticed=dict(type='string'), lines=dict(type='array', items=dict(type='integer')),
                   can_do=dict(type='string'), protects=dict(type='string'),
                   kind=dict(type='string', enum=list(LABELS)))))))
LOOK_FORMAT = dict(type='json_schema', json_schema=dict(name='look_around', strict=True, schema=LOOK_SCHEMA))


def context(entry):
    """The numbered record the model sees, and the same lines by number for the check."""
    g = entry['goal']
    lines = ['[1] GOAL: ' + g['outcome'], '[2] DONE LOOKS LIKE: ' + g['success']]
    know = ['[%d] %s (%s, %s)' % (n, k['text'], k['source'], k['date']) for n, k in enumerate(entry['know'], 3)]
    text = '\n'.join(['TODAY: ' + entry['today'], '', *lines, '', 'WHAT YOU KNOW', *know, '', 'YOU CAN USE',
                      'Nothing to look things up with in this session.',
                      "You cannot send, book, pay for or queue anything, and %s cannot answer you here. Whatever you write is a draft for %s to "
                      "read and act on." % (entry['person'], entry['person']),
                      '', 'ACTION LOG', 'Nothing yet.'])
    record = {1: g['outcome'], 2: g['success']}
    record.update({n: k['text'] for n, k in enumerate(entry['know'], 3)})
    return text, record


def arithmetic(expr):
    """Evaluate numbers with + - * / ( ) only. None if it is anything else."""
    try:
        tree = ast.parse(expr.replace(',', '').replace('\u00d7', '*').replace('\u00f7', '/').replace('\u2212', '-'), mode='eval')
    except SyntaxError:
        return None

    def ev(n):
        if isinstance(n, ast.Expression): return ev(n.body)
        if isinstance(n, ast.Constant) and type(n.value) in (int, float): return n.value
        if isinstance(n, ast.BinOp) and isinstance(n.op, (ast.Add, ast.Sub, ast.Mult, ast.Div)):
            a, b = ev(n.left), ev(n.right)
            return {ast.Add: lambda: a + b, ast.Sub: lambda: a - b, ast.Mult: lambda: a * b, ast.Div: lambda: a / b}[type(n.op)]()
        if isinstance(n, ast.UnaryOp) and isinstance(n.op, (ast.USub, ast.UAdd)):
            return -ev(n.operand) if isinstance(n.op, ast.USub) else ev(n.operand)
        raise ValueError
    try:
        return ev(tree)
    except (ValueError, ZeroDivisionError):
        return None


def _ask(generate, kind, messages, response_format=None):
    try:
        reply, finish = generate(kind, messages, response_format)
    except Exception:
        _fail('generation_failed')
    if not isinstance(reply, str) or len(reply) > MAX_OUTPUT:
        _fail('invalid_output')
    return reply, finish


def outcome(labels):
    """The fixed rule for what one look says should reach the owner."""
    return 'draft' if 'problem' in labels or 'saving' in labels else 'note' if 'settled' in labels else 'quiet'


def look(entry, generate, kind='look'):
    """One look-around call. Returns (outcome, items). A failed call returns ('withheld', None)."""
    text, record = context(entry)
    try:
        reply, finish = generate(kind, [dict(role='system', content=LOOK.replace('{owner}', entry['person'])),
                                        dict(role='user', content=text)], LOOK_FORMAT)
    except Exception:
        return 'withheld', None
    if not isinstance(reply, str) or len(reply) > MAX_OUTPUT or finish != 'stop':
        return 'withheld', None
    try:
        items = loads(reply)['items']
        if not isinstance(items, list) or len(items) > 3:
            return 'withheld', None
        kept = []
        for item in items:
            if set(item) != {'noticed', 'lines', 'can_do', 'protects', 'kind'} or item['kind'] not in LABELS \
                    or not all(isinstance(item[k], str) for k in ('noticed', 'can_do', 'protects')):
                return 'withheld', None
            if any(n in record for n in item['lines']) and item['noticed'].strip():  # resting on no line of the record,
                kept.append(item)  # or saying nothing: not a finding
    except (StrategyError, KeyError, TypeError, AttributeError):
        return 'withheld', None
    return outcome([item['kind'] for item in kept]), kept

# ---------------------------------------------------------------- his figures and dates, as code reads them

_FIGURE = re.compile(r'(?<![\w.])\d[\d,]*(?:\.\d+)?')
_WORDS = dict(zip('two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen '
                  'seventeen eighteen nineteen twenty'.split(), range(2, 21)),
              thirty=30, forty=40, fifty=50, sixty=60, seventy=70, eighty=80, ninety=90)
_WORD = re.compile(r'\b(?:%s)\b' % '|'.join(_WORDS), re.I)
_MONTHS = ('january', 'february', 'march', 'april', 'may', 'june', 'july', 'august', 'september', 'october',
           'november', 'december')
_WEEKDAYS = ('Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday')
_MON = '|'.join('sep(?:t|tember)?' if m == 'september' else m[:3] + ('(?:%s)?' % m[3:] if m[3:] else '')
                for m in _MONTHS)
_DATE = re.compile((r'(?<![\w-])(\d{4})-(\d{2})-(\d{2})(?![\w-])'
                    r'|(?<![\w.])(\d{1,2})(?:st|nd|rd|th)?\s+(?:of\s+)?(MON)\.?,?\s+(\d{4})(?![\w-])'
                    r'|(?<!\w)(MON)\.?\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(\d{4})(?![\w-])').replace('MON', _MON), re.I)
_YEARLESS = re.compile((r'(?<![\w.])(\d{1,2})(?:st|nd|rd|th)?\s+(?:of\s+)?(MON)\b'
                        r'|(?<!\w)(MON)\.?\s+(\d{1,2})(?:st|nd|rd|th)?(?!\w)').replace('MON', _MON), re.I)
_TOLD = re.compile(r'^\s*[-*]\s+(\d{4}-\d{2}-\d{2})\s+\(told\):\s+(\S.*?)\s*$', re.M)   # as ``goals.note`` writes it


def figures(text):
    """Every figure in a text, in order, as (value, start, end): digits ("1,200" is 1200, "9.50" is 9.5) and the
    number words two to twenty and the tens. "one" is left out: it is mostly not a number."""
    found = [(float(m.group().replace(',', '')), m.start(), m.end()) for m in _FIGURE.finditer(text)]
    found += [(float(_WORDS[m.group().lower()]), m.start(), m.end()) for m in _WORD.finditer(text)]
    return sorted(found, key=lambda f: f[1])


def _month(name):
    return next(n for n, month in enumerate(_MONTHS, 1) if month.startswith(name[:3].lower()))


def dates(text):
    """Every date written with its year, in order, as (date, start, end): "2027-03-20", "20 March 2027",
    "March 20, 2027". These, the goal's own finish date and today are the only dates anything is counted from or to."""
    out = []
    for m in _DATE.finditer(text):
        g = m.groups()
        year, month, day = (g[0], g[1], g[2]) if g[0] else (g[5], g[4], g[3]) if g[3] else (g[8], g[6], g[7])
        try:
            month = int(month) if month.isdigit() else _month(month)
            out.append((date(int(year), month, int(day)), m.start(), m.end()))
        except ValueError:
            continue
    return out


def undated(text):
    """Where a day and a month stand without a year ("30 September", "Sept 30"), as (start, end). Such a date is
    never counted from or to, wherever it is written, the title included: "5 December" may be the one just gone or
    the one to come, and neither code nor the model may choose. Its day number is no figure for a sum either. A
    lower-case "may" is taken for the verb."""
    rest = text
    for _, start, end in dates(text):
        rest = rest[:start] + ' ' * (end - start) + rest[end:]
    out = []
    for m in _YEARLESS.finditer(rest):
        day, month = (m.group(1), m.group(2)) if m.group(1) else (m.group(4), m.group(3))
        if month == 'may':
            continue
        try:
            date(2028, _month(month), int(day))               # a leap year: 29 February is a day
        except ValueError:
            continue
        out.append((m.start(), m.end()))
    return out


_CURRENCY = (('\u00a3', re.compile(r'\u00a3|\b(?:pounds?|quid|gbp)\b', re.I)),
             ('$', re.compile(r'\$|\b(?:dollars?|bucks?|usd)\b', re.I)),
             ('\u20ac', re.compile(r'\u20ac|\b(?:euros?|eur)\b', re.I)))


def currencies(text) -> set:
    """The currency signs a text speaks of, by sign or by word ("840 pounds" is "\u00a3")."""
    return {sign for sign, said in _CURRENCY if said.search(text)}


def _same(a, b):
    return abs(a - b) <= 1e-9 * max(1.0, abs(a), abs(b))


def _material(record):
    """What code may reckon with: every figure in his lines, those that are not part of a date (what a sum may
    use), his dates by the name the model is given for each, with the lines each stands in, and the currencies his
    lines speak of. Only a date written with its year gets a name (:func:`dates`); one without a year is passed over
    (:func:`undated`)."""
    held, operands, found, money = set(), set(), {}, set()
    for n, text in sorted(record.items()):
        if n == 2 and text == record.get(1):
            continue                                      # DONE is the title again: one line, not two
        spans = [(a, b) for _, a, b in dates(text)] + undated(text)
        for d, _, _ in dates(text):
            found.setdefault(d, []).append(n)
        for value, start, end in figures(text):
            held.add(value)
            if not any(a <= start and end <= b for a, b in spans):
                operands.add(value)
        money |= currencies(text)
    names = {'d%d' % k: (d, lines) for k, (d, lines) in enumerate(list(found.items())[:MAX_DATES], 1)}
    return held, operands, names, money


def _day(d):
    return '%d %s %d' % (d.day, _MONTHS[d.month - 1].capitalize(), d.year)


def _long(d):
    return '%s %s' % (_WEEKDAYS[d.weekday()], _day(d))


def _short(d):
    return '%d %s %d' % (d.day, _MONTHS[d.month - 1][:3].capitalize(), d.year)


# ---------------------------------------------------------------- the working: asked for, checked, written out

AVOID = ('realistic', 'ambitious', 'achievable', 'sensible', 'should', 'consider', 'recommend', 'on track', 'behind',
         'needed', 'unnecessary', 'enough', 'too', 'only', 'just', 'still', 'yet', 'but', 'although', 'aggressive',
         'easy', 'hard')
_SCREEN = re.compile(r"\b(?:(?:un)?realistic(?:ally)?|(?:over)?ambitious(?:ly)?|(?:un)?achievabl[ey]|sensibl[ey]|"
                     r"should(?:n['\u2019]?t)?|consider(?:s|ed|ing)?|recommend(?:s|ed|ing|ations?)?|on\s+track|"
                     r"behind|needed|unnecessary|enough|too|only|just|still|yet|but|although|aggressive|easy|hard)\b",
                     re.I)
_LABEL = re.compile(r"[A-Za-z][A-Za-z' -]*\Z")
_UNIT = re.compile(r"(?:[\u00a3$\u20ac]|[A-Za-z]{1,12}(?: [A-Za-z]{1,12})?)?\Z")
_PERCENT = re.compile(r"per ?cent(?:age)?|pct", re.I)
_MONEY = ('\u00a3', '$', '\u20ac')
_ALIKE = (('lb', 'lbs', 'pound', 'pounds'), ('kg', 'kilo', 'kilos', 'kilogram', 'kilograms'), ('g', 'gram', 'grams'),
          ('h', 'hr', 'hrs', 'hour', 'hours'), ('min', 'mins', 'minute', 'minutes'), ('day', 'days'),
          ('week', 'weeks'), ('month', 'months'), ('m', 'metre', 'metres', 'meter', 'meters'),
          ('km', 'kilometre', 'kilometres', 'kilometer', 'kilometers'), ('mile', 'miles'))
_COUNTS = ('days', 'weeks', 'mondays', 'tuesdays', 'wednesdays', 'thursdays', 'fridays', 'saturdays', 'sundays')
_SIGNS = {ast.Add: ('+', '+', 1), ast.Sub: ('-', '-', 1), ast.Mult: ('*', 'x', 2), ast.Div: ('/', '/', 2)}

WORK = (
    "You are Ruby, {owner}'s personal assistant. Looking over one of {owner}'s goals you noticed something that can "
    "be worked out from {owner}'s own numbers. Write down the working and nothing else. {owner} will not see your "
    "words: a program does every sum again and shows {owner} the sums.\n\n"
    "You will get the record with numbered lines, the dates the program read from those lines, and what you "
    "noticed.\n\n"
    "Work out what you noticed. When the lines give an amount to reach and a date to reach it by, the time left "
    "from today to that date and the amount a week or a month that it takes are good steps to give.\n\n"
    "Give one to three steps, in the order they are worked out. Each step is one sum:\n"
    "- what: a short name for the result, a noun phrase of at most 8 words with no digits, such as \"hours a month\", "
    "\"saved by the date\", \"short of the price\", \"spare seed\". Name the thing and nothing more: no opinion and no "
    "advice. None of these words may be in it: {avoid}.\n"
    "- expr: the sum. It may hold ONLY\n"
    "  - numbers that are written in the record lines, without commas (a number that is part of a date is not one "
    "of them)\n"
    "  - s1 or s2: the result of an earlier step\n"
    "  - these constants, for changing units: {constants}\n"
    "  - + - * / and brackets\n"
    "  - these functions on the names from the DATES list (D1, D2, ... and today), never on a date you write "
    "yourself:\n"
    "      days(D1, D2)      the days from D1 to D2\n"
    "      weeks(D1, D2)     the whole weeks from D1 to D2\n"
    "      fridays(D1, D2)   how many Fridays fall from D1 to D2, both of those days included; in the same way "
    "mondays, tuesdays, wednesdays, thursdays, saturdays, sundays\n"
    "  Never count days, weeks or weekdays yourself and write the count as a number: write the function, and the "
    "program counts.\n"
    "- result: the number the sum gives.\n"
    "- unit: a currency sign, or a short unit such as \"kg\" or \"hours\", or \"\" when the name already says it.\n"
    "- approx: true when the result you give is rounded, false when it is exact.\n\n"
    "A number from anywhere else makes the whole answer unusable: do not estimate, and do not use what you know "
    "about the world. If what you noticed cannot be worked out this way, return an empty list of steps.\n\n"
    'Return JSON only: {"steps": [{"what": "", "expr": "", "result": 0, "unit": "", "approx": false}]}'
)
WORK_SCHEMA = dict(type='object', additionalProperties=False, required=['steps'], properties=dict(
    steps=dict(type='array', maxItems=MAX_STEPS, items=dict(
        type='object', additionalProperties=False, required=['what', 'expr', 'result', 'unit', 'approx'],
        properties=dict(what=dict(type='string'), expr=dict(type='string'), result=dict(type='number'),
                        unit=dict(type='string'), approx=dict(type='boolean'))))))
WORK_FORMAT = dict(type='json_schema', json_schema=dict(name='working', strict=True, schema=WORK_SCHEMA))


class Refused(Exception):
    """A step code does not accept. ``args[0]`` is why: a fixed word, never the model's text."""


def label_ok(what) -> bool:
    """The screen for the name of a result, the only prose of the model's that is shown: at most
    :data:`MAX_LABEL_WORDS` words, letters only (no digit, no mark but an apostrophe or a hyphen) and none of the
    judgement or advice words. "goal" and "target" are plain nouns and pass ("hourly rate at the target")."""
    return bool(_LABEL.match(what)) and len(what.split()) <= MAX_LABEL_WORDS and not _SCREEN.search(what)


def unit_ok(unit) -> bool:
    """The screen for a unit: a currency sign, one or two short words, or nothing. Never a percentage, by sign or by
    word: code cannot tell 0.43 from 43 per cent, so a step that gives one is not shown."""
    return bool(_UNIT.match(unit)) and not _SCREEN.search(unit) and not _PERCENT.search(unit)


def _number(value, money=False):
    if abs(value - round(value)) < 1e-9:
        return '{:,}'.format(int(round(value)))
    return '{:,.2f}'.format(value) if money else '{:,.4f}'.format(value).rstrip('0').rstrip('.')


def _decimals(value):
    text = repr(float(value))
    if 'e' in text or '.' not in text:
        return 6
    return 0 if text.endswith('.0') else min(len(text.split('.')[1]), 6)


def _count(name, a, b):
    """What a date function gives from ``a`` to ``b``, and the word for it: the days between them, the whole weeks
    between them, or how often a weekday falls from ``a`` to ``b`` with both days included."""
    if name == 'days':
        return (b - a).days, 'day'
    if name == 'weeks':
        return (b - a).days // 7, 'whole week'
    weekday = _COUNTS.index(name) - 2
    first = a + timedelta(days=(weekday - a.weekday()) % 7)
    return (0 if first > b else (b - first).days // 7 + 1), _WEEKDAYS[weekday]


def _evaluate(expr, operands, names, today, done, digits=2):
    """One step's sum, worked out by code. Every part of it must be allowed: a number of his or a constant, an
    earlier step, ``+ - * /``, brackets, or a date function on names code gave. Returns the value, the working as it
    is shown, the value the shown working gives (an earlier result is shown to ``digits`` decimals), the date counts
    in words, whether a count starts or ends today, and which earlier steps it uses. Raises :class:`Refused` for
    anything else."""
    text = re.sub(r'(?<=\d),(?=\d{3}(?!\d))', '', expr).replace('\u00d7', '*').replace('\u00f7', '/')
    try:
        tree = ast.parse(text.replace('\u2212', '-').strip(), mode='eval') if len(text) <= 200 else None
    except SyntaxError:
        tree = None
    if tree is None:
        raise Refused('expr')
    notes, dated, uses = [], [], set()

    def walk(n):
        if isinstance(n, ast.BinOp) and type(n.op) in _SIGNS:
            (exact_a, show_a, again_a, rank_a, own_a), (exact_b, show_b, again_b, rank_b, own_b) = walk(n.left), walk(n.right)
            sign, shown, rank = _SIGNS[type(n.op)]
            if rank == 1 and not (own_a and own_b):
                raise Refused('operand')
            show_a = '(%s)' % show_a if rank_a < rank else show_a
            show_b = '(%s)' % show_b if rank_b < rank or (rank_b == rank and sign in '-/') else show_b
            return ('(%s %s %s)' % (exact_a, sign, exact_b), '%s %s %s' % (show_a, shown, show_b),
                    '(%s %s %s)' % (again_a, sign, again_b), rank, own_a or own_b)
        if isinstance(n, ast.Constant) and type(n.value) in (int, float):
            value = float(n.value)
            own = any(_same(value, his) for his in operands)
            if not own and value not in CONSTANTS:
                raise Refused('operand')                                   # not his number and not a constant
            return repr(value), _number(value), repr(value), 3, own
        if isinstance(n, ast.Name) and re.fullmatch(r'[sS]\d', n.id):
            if not 1 <= int(n.id[1:]) <= len(done):
                raise Refused('step')                                      # not an earlier step
            earlier = done[int(n.id[1:]) - 1]
            uses.add(int(n.id[1:]))
            ref = _number(round(earlier['value'], digits))
            return repr(earlier['value']), ref, ref.replace(',', ''), 3, True
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id.lower() in _COUNTS \
                and len(n.args) == 2 and not n.keywords and all(isinstance(a, ast.Name) for a in n.args):
            ends = []
            for arg in n.args:
                name = arg.id.lower()
                if name != 'today' and name not in names:
                    raise Refused('date')                                  # not a date code read from his lines
                ends.append((today, True) if name == 'today' else (names[name][0], False))
            if (ends[0][1] or ends[1][1]) and ends[0][0] > ends[1][0]:
                raise Refused('date')          # days left to a date that has passed, or since one still to come
            (a, a_today), (b, b_today) = sorted(ends)
            if a == b:
                raise Refused('date')
            count, word = _count(n.func.id.lower(), a, b)
            notes.append('%d %s%s from %s to %s' % (count, word, '' if count == 1 else 's', _day(a), _day(b)))
            dated.append(a_today or b_today)       # "today" is shown as its date: the line is read on later days too
            return str(count), str(count), str(count), 3, True
        raise Refused('expr')

    exact, shown, again, _, own = walk(tree.body)
    if not own:
        raise Refused('operand')
    value, check = arithmetic(exact), arithmetic(again)
    if value is None or check is None:                                     # a division by nothing
        raise Refused('expr')
    if isinstance(tree.body, ast.Call):
        shown = ''                                                         # a count alone: its words say it all
    return dict(value=float(value), working=shown, check=float(check), notes=notes, dated=any(dated), uses=uses)


def verify(steps, held, operands, names, money, today):
    """Code's check of a working. Returns (the steps as they will be shown, whether one counts from today, None),
    or (None, False, why) when nothing is shown for the goal.

    A sum that is off silences the whole working: a number that is not his, a constant that stands for an amount, a
    result that is not what the sum gives or is not above zero, a date or name code did not give, a count from today
    that runs backwards, a shape that is not the agreed one. Four things only drop the one step, and with it every
    later step that uses its result: a name or a unit that breaks the screen, a currency sign his lines do not speak
    of (``money``), and a result shown as less than :data:`MIN_SHOWN`. What is left is shown when at least one of its
    results is new to him; else nothing is."""
    if not isinstance(steps, list) or not steps:
        return None, False, 'no_steps'
    if len(steps) > MAX_STEPS:
        return None, False, 'too_many_steps'
    done, dates_from_today, dropped = [], [], {}       # ``dropped``: step number -> why it is not shown
    for number, raw in enumerate(steps, 1):
        if not isinstance(raw, dict) or set(raw) != {'what', 'expr', 'result', 'unit', 'approx'} \
                or not isinstance(raw['what'], str) or not isinstance(raw['expr'], str) \
                or not isinstance(raw['unit'], str) or type(raw['result']) not in (int, float) \
                or type(raw['approx']) is not bool:
            return None, False, 'shape'
        what, unit = ' '.join(raw['what'].split()), raw['unit'].strip()
        try:
            got = _evaluate(raw['expr'], operands, names, today, done)
            value, stated = got['value'], float(raw['result'])
            if value <= 0:
                return None, False, 'not_positive'
            exact, whole = _same(stated, value), _same(round(value, 4), value)
            if not exact and not (raw['approx'] and abs(stated - value) <= 0.5 * 10 ** -_decimals(stated) + 1e-9):
                return None, False, 'result'                               # not what the sum gives
            places = min(_decimals(stated), 2) if not exact else _decimals(round(value, 4)) if whole else 2
            if unit in _MONEY:
                places = min(places, 2)                # money is written to two decimals: 3.125 is "about 3.12"
            shown = round(value, places)
            for digits in (3, 4, 5, 6, None):          # the working as shown must give that figure: an earlier
                if abs(round(got['check'], places) - shown) <= 1e-9:       # result gets the decimals it takes
                    break
                if digits is None:
                    return None, False, 'rounding'
                got = _evaluate(raw['expr'], operands, names, today, done, digits)
        except Refused as exc:
            return None, False, exc.args[0]
        about = not _same(shown, value) or not _same(got['check'], value)
        done.append(dict(what=what, unit=unit, expr=raw['expr'], working=got['working'], notes=got['notes'],
                         value=value, shown=shown, about=about))           # in its place: a later sum may use it
        dates_from_today.append(got['dated'])
        if not label_ok(what) or not unit_ok(unit):
            dropped[number] = 'label'
        elif unit in _MONEY and unit not in money:
            dropped[number] = 'unit'                   # a currency he did not write
        elif shown < MIN_SHOWN:
            dropped[number] = 'too_small'
        elif any(n in dropped for n in got['uses']):
            dropped[number] = dropped[min(n for n in got['uses'] if n in dropped)]     # it rests on a dropped step
    kept = [n for n in range(1, len(done) + 1) if n not in dropped]
    if not kept:
        return None, False, dropped[1]
    if all(any(_same(done[n - 1]['shown'], his) for his in held) for n in kept):
        return None, False, 'nothing_new'                                  # it would only repeat him
    return [done[n - 1] for n in kept], any(dates_from_today[n - 1] for n in kept), None


def _alike(unit, word) -> bool:
    """Is the unit the word the name already starts with: "hours" and "hours a month", "kg" and "kilos a week"."""
    unit, word = unit.lower(), word.lower()
    return unit == word or any(unit in group and word in group for group in _ALIKE)


def write(steps) -> str:
    """The line he reads, from fixed words and verified steps: for each, its name, "=", the result and the working
    in brackets. A count of days is said in words once. A unit is left out when the name already starts with it."""
    parts, said = [], []
    for step in steps:
        unit, amount = step['unit'], _number(step['shown'], money=step['unit'] in _MONEY)
        if unit in _MONEY:
            amount = unit + amount
        elif unit and not _alike(unit, step['what'].split()[0]):
            amount += ' ' + unit
        notes = [note for note in step['notes'] if note not in said]
        said += notes
        working = '; '.join(filter(None, [step['working'], *notes]))
        parts.append('%s = %s%s%s' % (step['what'], 'about ' if step['about'] else '', amount,
                                      ' (%s)' % working if working else ''))
    return 'From your own numbers: ' + '; '.join(parts) + '.'


def pick(items, record, plus):
    """The finding to work out. It must cite at least two lines of the record, at least one of them a "+" line,
    and may not be a ``settled`` one. A problem or a saving goes before an extra; otherwise the look's own order
    stands. None when no finding qualifies."""
    fit = []
    for item in items:
        cited = {n for n in item['lines'] if type(n) is int and n in record}
        if item['kind'] != 'settled' and len(cited) >= 2 and cited & set(plus):
            fit.append(item)
    return next((i for i in fit if i['kind'] in ('problem', 'saving')), fit[0] if fit else None)


def ask_working(entry, item, today):
    """The working request for one finding: (messages, what code may reckon with)."""
    text, record = context(entry)
    held, operands, names, money = _material(record)
    listed = ['today = ' + _long(today)] + ['%s = %s (line %s)' % (name.upper(), _long(d), ', '.join(map(str, lines)))
                                             for name, (d, lines) in names.items()]
    system = WORK.replace('{owner}', entry['person']).replace('{avoid}', ', '.join(AVOID)) \
        .replace('{constants}', ', '.join(map(str, CONSTANTS)))
    user = 'RECORD\n' + text + '\n\nDATES\n' + '\n'.join(listed) + '\n\nWHAT YOU NOTICED\n' + item['noticed']
    return [dict(role='system', content=system), dict(role='user', content=user)], (held, operands, names, money)


def consider(entry, generate, plus, today):
    """One goal: the look, then the working, then code's check of it. Two calls at most. Returns
    ``{'outcome': 'fact', 'sentence', 'steps', 'dated'}`` or ``{'outcome': <why nothing is shown>}``."""
    _, record = context(entry)
    _, items = look(entry, generate)
    if items is None:
        return dict(outcome='look_failed')
    item = pick(items, record, plus)
    if item is None:
        return dict(outcome='nothing_found')
    messages, material = ask_working(entry, item, today)
    try:
        reply, finish = _ask(generate, 'working', messages, WORK_FORMAT)
        steps = loads(reply)['steps'] if finish == 'stop' else None
    except (StrategyError, KeyError, TypeError):
        steps = None
    if steps is None:
        return dict(outcome='working_failed')                # cut off, unreadable, or no answer
    done, dated, why = verify(steps, *material, today)
    if why:
        return dict(outcome=why)
    return dict(outcome='fact', sentence=write(done), steps=done, dated=dated)


# ---------------------------------------------------------------- the record of one goal

def _local_day(iso_text):
    return to_local(datetime.fromisoformat(iso_text)).date()


def entry_for(conn, data, g, day):
    """The record of one goal as the copied chain reads it, and its fingerprint: ``(entry, sha)``. Built from his own
    words only: the title and the finish date (changing either needs his word), his ``told`` progress and note lines,
    and his steps with a due date. None when the goal cannot be used: a line holds a character the record refuses,
    the notes page is unsafe, fewer than two lines hold a figure or a date, or no "+" line does. Call it inside the
    user's zone (``controls.zone_scope``)."""
    know = [(_local_day(r["at"]), r["text"]) for r in conn.execute(
        "SELECT at, text FROM goal_entries WHERE goal_id = ? AND provenance = 'told' ORDER BY at, id", (g["id"],))]
    try:
        notes, _ = goals.read_notes(goals.notes_file(Path(data), g["slug"]))
    except (goals.GoalError, OSError):
        return None
    for m in _TOLD.finditer(notes or ''):
        try:
            know.append((date.fromisoformat(m.group(1)), m.group(2)))
        except ValueError:
            continue
    for m in conn.execute("SELECT id, title, due, done_at, created_at FROM goal_milestones WHERE goal_id = ? "
                          "AND due IS NOT NULL ORDER BY id", (g["id"],)):
        done = ', done %s' % _local_day(m["done_at"]).isoformat() if m["done_at"] else ''
        know.append((_local_day(m["created_at"]), 'Step: %s (due %s%s)' % (m["title"], m["due"], done)))
    know = [(d, ' '.join(text.split())) for d, text in sorted(know, key=lambda k: k[0])][-MAX_KNOW:]
    done = 'by %s' % g["target_date"] if g["target_date"] else None
    lines = [g["title"]] + ([done] if done else []) + [text for _, text in know]
    if any(BAD_TEXT.search(text) for text in lines):
        return None
    if sum(1 for text in lines if figures(text)) < 2 or not any(figures(text) for _, text in know):
        return None
    entry = dict(goal=dict(outcome=g["title"], success=done or g["title"]), person=OWNER, today=_long(day),
                 know=[dict(text=text, source=OWNER, date=_short(d)) for d, text in know])
    return entry, _sha([g["title"], g["target_date"], [[text, d.isoformat()] for d, text in know]])


# ---------------------------------------------------------------- the table

def _present(conn) -> bool:
    found = conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (TABLE,)).fetchone()
    return found is not None


def _write(conn, sql, args, *, create=False) -> int:
    conn.execute("BEGIN IMMEDIATE")
    try:
        for stmt in DDL if create else ():
            conn.execute(stmt)
        n = conn.execute(sql, args).rowcount
        conn.execute("COMMIT")
        return n
    except BaseException:
        conn.execute("ROLLBACK")
        raise


def _open(conn, data, today):
    """Every open fact with its goal and why it is no longer shown: None, or ``gone`` (no such active goal),
    ``stale`` (the record has changed since) or ``expired`` (:data:`OPEN_DAYS` days have passed since its morning).
    A fact that counted from its own day is kept like any other: its line names the dates it counted between."""
    out = []
    if not _present(conn) or not goals.present(conn):
        return out
    for r in conn.execute("SELECT * FROM goal_facts WHERE outcome = 'fact' AND answer IS NULL AND closed IS NULL "
                          "ORDER BY id").fetchall():
        g = conn.execute("SELECT * FROM goals WHERE id = ? AND status = 'active'", (r["goal_id"],)).fetchone()
        made = entry_for(conn, data, dict(g), today) if g is not None else None
        why = 'gone' if g is None else 'stale' if made is None or made[1] != r["record_sha"] else \
            'expired' if date.fromisoformat(r["day"]) + timedelta(days=OPEN_DAYS) <= today else None
        out.append((r, g, why))
    return out


def _due(conn, data, night, day):
    """Tonight's goals as ``(goal, entry, sha)``, the least recently looked at first: active goals with a usable
    record that was not looked at before, :data:`MAX_GOALS` a night at most (earlier looks of this night count).
    A look whose fact ran out unanswered (``expired``) does not count: that goal may be looked at again."""
    seen, tonight = {}, 0
    if _present(conn):
        for r in conn.execute("SELECT goal_id, night, record_sha, closed FROM goal_facts ORDER BY id"):
            last, shas = seen.setdefault(r["goal_id"], ['', set()])
            seen[r["goal_id"]][0] = max(last, r["night"])
            if r["closed"] != 'expired':
                shas.add(r["record_sha"])
            tonight += r["night"] == night
    due = []
    for g in conn.execute("SELECT * FROM goals WHERE status = 'active' AND kind = 'goal' ORDER BY id").fetchall():
        last, shas = seen.get(g["id"], ('', ()))
        made = entry_for(conn, data, dict(g), day) if last != night else None
        if made is not None and made[1] not in shas:
            due.append((last, g["id"], dict(g), *made))
    return [d[2:] for d in sorted(due, key=lambda d: d[:2])][:max(0, MAX_GOALS - tonight)]


# ---------------------------------------------------------------- Ruby's router under the chain

class Stopped(Exception):
    """The router gave no answer (busy, offline, refused, no time left): the night stops here."""


class Asker:
    """``generate(kind, messages, response_format)`` for the chain, over Ruby's router. Every request has a schema.
    The llama.cpp client is asked to think, with the largest allowance the router gives a thinking call; the other
    clients have no such switch and keep their own settings. An answer that used the whole allowance, or is not in
    the agreed shape, comes back as a cut-off reply, which the chain reads as nothing. ``restricted`` is never passed:
    the router's default (true) stands, so a cloud route refuses. When the router gives no answer, ``stopped`` says
    why and no further request is made."""

    def __init__(self, router, wait):
        self.router, self.wait, self.calls, self.stopped = router, wait, 0, None
        self.kw = {}
        if isinstance(router, router_mod.Router) and router.hermes is None and not router.local \
                and router.cfg.get("client") == router_mod.LEGACY_CLIENT:
            self.kw = {"thinking": True, "max_tokens": router_mod.THINKING_TOKENS_CEILING}
        cfg = getattr(router, "cfg", None) or {}
        self.cap = int(self.kw.get("max_tokens") or cfg.get("max_tokens") or router_mod.DEFAULTS["max_tokens"])

    def __call__(self, kind, messages, response_format):
        if self.stopped is None:
            deadline = self.wait()
            if deadline is None:
                self.stopped = "window_short"
        if self.stopped is not None:
            raise Stopped(self.stopped)
        asked = response_format["json_schema"]
        self.calls += 1
        res = self.router.complete(messages, asked["schema"], schema_name="ruby_goal_" + asked["name"],
                                   deadline_s=deadline, offline_grace_s=OFFLINE_GRACE_S, transport_retries=1, **self.kw)
        if res.outcome == "ok" and res.tokens_out < self.cap:
            return json.dumps(res.data), "stop"
        if res.outcome in ("ok", "invalid_output"):
            return "", "length"
        self.stopped = "router:%s" % (res.error or res.outcome)
        raise Stopped(self.stopped)


def make_router(data):
    """Ruby's own router from ``router.json``, or None when the file is absent or is refused."""
    data = Path(data)
    if not (data / router_mod.FILE_NAME).exists():
        return None
    try:
        cfg = router_mod.load_config(data)
        return router_mod.Router(cfg, gpu_lease=router_mod.file_gpu_lease(cfg.get("gpu_lease_path")
                                                                         or paths.gpu_lease_path(data)))
    except router_mod.ConfigError:
        return None


def _request_s(router) -> float:
    """The longest a sent request may run, as ``ruby.anticipate`` reckons it."""
    cfgs = [getattr(router, "cfg", None) or {}] + [ep.cfg for _, ep in (getattr(router, "chain", None) or [])]
    return max(float(c.get("total_timeout_s", router_mod.DEFAULTS["total_timeout_s"])) for c in cfgs)


# ---------------------------------------------------------------- the night

def _result(code: int, outcome: str, night, **extra) -> dict:
    return {"code": code, "outcome": outcome, "night": night, **extra}


def gate(data, now: datetime, night):
    """Why the overnight stage may not run now, as ``(exit code, outcome)``, or None when it may: any HOLD (a Controls
    pause included), a run outside ``night``'s dream window or Controls' hours, a ``dream.json`` that cannot be read."""
    from . import anticipate                       # the dream's window, read without importing the dream
    data = Path(data)
    if paths.hold_path(data).exists():
        return HELD, "held"
    with controls.zone_scope(data, now):
        try:
            start, end = anticipate.dream_window(data)
        except anticipate.ConfigError:
            return CONFIG, "config_invalid"
        if not anticipate.in_window(now, night, start, end):
            return OUTSIDE, "outside_window"
        try:
            closed = controls.dream_gate(data, now)
        except Exception:  # noqa: BLE001
            closed = "controls_error"
    return (OUTSIDE, "outside_window") if closed is not None else None


def run_night(data, *, now: datetime, night, router=None, clock=time.monotonic) -> dict:
    """One night's facts. Returns ``{"code", "outcome", "night", ...}``; ``code`` is the stage's exit code."""
    data = Path(data)
    if not goal_help.load(data)["fact"]:
        return _result(OK, "disabled", night)
    closed = gate(data, now, night)
    if closed is not None:
        return _result(*closed, night)
    try:
        if goals.load_switch(data) != "on":
            return _result(OK, "goals_off", night)
    except goals.GoalError:
        return _result(CONFIG, "config_invalid", night)
    conn = store.open_existing(data)               # never creates or migrates the store
    if conn is None:
        return _result(NO_STORE, "no_store", night)
    try:
        with controls.zone_scope(data, now):
            return _night(conn, data, now, night, router, clock)
    finally:
        conn.close()


def _night(conn, data, now, night, router, clock) -> dict:
    from . import anticipate
    if not goals.present(conn):
        return _result(OK, "no_goals", night)
    held = paths.hold_path(data).exists
    day = date.fromisoformat(night) + timedelta(days=1)          # the morning he reads it
    for r, _, why in _open(conn, data, day):
        if why is not None:
            _write(conn, "UPDATE goal_facts SET closed = ? WHERE id = ?", (why, r["id"]))
    due = _due(conn, data, night, day)
    if not due:
        return _result(OK, "nothing_due", night, looked=0, facts=0)
    router = router if router is not None else make_router(data)
    if router is None:
        return _result(OK, "no_router", night, looked=0, facts=0)
    t0, end = clock(), to_utc(anticipate.window_end(night, anticipate.dream_window(data)[1]))

    def wait():
        """How long the next call may wait for a free machine and still end inside the window; None = no time."""
        room = (end - to_utc(now)).total_seconds() - (clock() - t0) - _request_s(router)
        return max(0.0, min(TIME_S, room)) if room > 0 else None

    ask, looked, facts = Asker(router, wait), 0, 0
    for g, entry, sha in due:
        if held():
            return _result(HELD, "held", night, looked=looked, facts=facts)
        got = consider(entry, ask, range(3, 3 + len(entry["know"])), day)
        if ask.stopped is not None:                # no answer: no row, so this goal is tried again
            return _result(OK, "stopped", night, reason=ask.stopped, looked=looked, facts=facts)
        if held():                                 # HOLD while we worked: the answer is discarded
            return _result(HELD, "held", night, looked=looked, facts=facts)
        steps = json.dumps(got["steps"], ensure_ascii=False) if got["outcome"] == "fact" else None
        _write(conn, "INSERT INTO goal_facts(goal_id, night, day, record_sha, outcome, sentence, steps, dated, "
                     "created_at) VALUES (?,?,?,?,?,?,?,?,?)",
               (g["id"], night, day.isoformat(), sha, got["outcome"], got.get("sentence"), steps,
                int(bool(got.get("dated"))), store.iso(now)), create=True)
        looked, facts = looked + 1, facts + (got["outcome"] == "fact")
    return _result(OK, "done", night, looked=looked, facts=facts, calls=ask.calls)


# ---------------------------------------------------------------- what the owner sees, and his answer

def view(data, now: datetime | None = None) -> list:
    """Read-only: the open facts, oldest first, as ``[{"id", "goal", "title", "day", "text"}]``. ``text`` is the line
    code wrote (:func:`write`), plain text: draw it as text. ``day`` is the morning it was worked out for. Empty
    while the switch is off.
    Left out: a fact whose goal is closed or whose record has changed since, one that is :data:`OPEN_DAYS` days
    old, and tonight's before its morning."""
    data, now = Path(data), now or datetime.now(timezone.utc)
    if not goal_help.load(data)["fact"]:
        return []
    conn = store.open_existing(data)
    if conn is None:
        return []
    try:
        with controls.zone_scope(data, now):
            today = to_local(now).date()
            return [{"id": r["id"], "goal": g["slug"], "title": g["title"], "day": r["day"],
                     "text": r["sentence"]}
                    for r, g, why in _open(conn, data, today) if why is None and r["day"] <= today.isoformat()]
    finally:
        conn.close()


def review(data, fact_id, useful: bool, now: datetime | None = None) -> bool:
    """Keep his answer to one fact, useful or not; it then leaves :func:`view`. A later answer replaces an earlier
    one. False when the switch is off or there is no such fact."""
    if not isinstance(useful, bool) or type(fact_id) is not int:
        raise ValueError("answer")
    data, now = Path(data), now or datetime.now(timezone.utc)
    if not goal_help.load(data)["fact"]:
        return False
    conn = store.open_existing(data)
    if conn is None:
        return False
    try:
        if not _present(conn):
            return False
        return _write(conn, "UPDATE goal_facts SET answer = ?, answered_at = ? WHERE id = ? AND outcome = 'fact' "
                            "AND closed IS NULL", (ANSWERS[0] if useful else ANSWERS[1], store.iso(now), fact_id)) == 1
    finally:
        conn.close()
