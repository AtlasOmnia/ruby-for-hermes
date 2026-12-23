"""Repair weekday labels in generated English prose; never move the stated date.

:func:`due_conflict` compares the days a finished line states with the due days of the records it is about. It changes
nothing: the caller replaces the line.

Callers supply Ruby's local wall clock, not the host's date or the UTC tick date.
"""
import re
from datetime import date, datetime, timedelta
from types import SimpleNamespace

from . import stated_deadline

_DAYS = "Monday Tuesday Wednesday Thursday Friday Saturday Sunday".split()
_MONTHS = "January February March April May June July August September October November December".split()
_MONTH_NUMBER = {name[:3].lower(): i for i, name in enumerate(_MONTHS, 1)}
_DAY = r"(?:Mon(?:day)?|Tue(?:s|sday)?|Wed(?:nesday)?|Thu(?:r|rs|rsday)?|Fri(?:day)?|Sat(?:urday)?|Sun(?:day)?)"
_MONTH = "|".join(_MONTHS + [name[:3] for name in _MONTHS] + ["Sept"])
_NAMED = rf"(?:{_MONTH})\.? +[0-9]{{1,2}}(?:st|nd|rd|th)?(?:,? +[0-9]{{4}})?"
_DATE = rf"(?:[0-9]{{4}}-[0-9]{{2}}-[0-9]{{2}}|{_NAMED})\b"
_PAIR = re.compile(rf"\b(?:(?P<before>{_DAY})\.?[,]? +\(?(?P<after_date>{_DATE})|"
                   rf"(?P<before_date>{_DATE}) +\((?P<after>{_DAY})\.?\))", re.I)
_DEADLINE = re.compile(rf"\b(?P<day>{_DAY})(?:['’]s)? +(?:deadline|cutoff|due date)\b", re.I)
_BY = re.compile(rf"\b(?:by|before|due) +(?P<day>{_DAY})\b", re.I)


def _weekday(value: str, now: datetime) -> str | None:
    try:
        if value[0].isdigit():
            return _DAYS[date.fromisoformat(value).weekday()]
        month = _MONTH_NUMBER[value[:3].lower()]
        day, *years = map(int, re.findall(r"[0-9]+", value))
        # Pick the nearby year before validating, so an invalid Feb 29 never
        # silently jumps to a different (leap) year.
        year = now.year
        if years:
            year = years[0]
        elif month - now.month > 6:
            year -= 1
        elif now.month - month > 6:
            year += 1
        return _DAYS[date(year, month, day).weekday()]
    except ValueError:
        return None


def _label(original: str, actual: str) -> str:
    if original[:3].lower() == actual[:3].lower():
        return original
    name = actual[:3] if len(original) <= 5 else actual
    return name.upper() if original.isupper() else name.lower() if original.islower() else name


def _linked(text: str, before_pair: str, wrong: str, actual: str) -> str:
    """Only repair explicit deadline echoes or a reference to the same task."""
    # Compare the entire anchored task, retaining qualifiers, numbers and actions.
    # A shared ending (e.g. two different renewal forms) is not an identity.
    subject = re.split(r"[.!?;]", before_pair)[-1].casefold().strip(" ,:")
    subject = re.sub(r" (?:is due|due|by|before)$", "", subject)
    action = r"(?:finish|complete|do|pay|submit|file|send)"
    reminder = r"(?:keep|remember|note)"

    def replace(match: re.Match) -> str:
        if match["day"][:3].lower() != wrong[:3].lower():
            return match[0]
        # A weekday alone never links a second task. Only carry a correction
        # into an immediate echo or an explicit repetition of the subject.
        lead = match.string[:match.start()].casefold().strip(" \t\n.,;:—–-")
        echo = (re.fullmatch(rf"{reminder}(?: the)?", lead) if match.re is _DEADLINE
                else re.fullmatch(rf"{action} (?:it|this|that)", lead))
        prefix = reminder if match.re is _DEADLINE else action
        linked = (len(subject.split()) >= 2 and
                  (lead == subject or re.sub(rf"^{prefix} (?:the )?", "", lead) == subject))
        if not echo and not linked:
            return match[0]
        start, end = match.span("day")
        return match.string[match.start():start] + _label(match["day"], actual) + match.string[end:match.end()]

    return _BY.sub(replace, _DEADLINE.sub(replace, text))


def _repair(text: str, now: datetime, context: str = "") -> str:
    pairs = list(_PAIR.finditer(text))
    # Work backwards so the original match offsets stay valid. Only a unique
    # date can support an indirect reference; never replace weekdays globally.
    source = text if pairs else context
    unique = len(re.findall(_DATE, source, re.I)) == 1
    if not pairs and (not unique or re.search(_DATE, text, re.I)):
        return text
    for pair in reversed(pairs or list(_PAIR.finditer(context))):
        day = "before" if pair["before"] else "after"
        actual = _weekday(pair["after_date"] or pair["before_date"], now)
        if not actual or pair[day][:3].lower() == actual[:3].lower():
            continue
        if not pairs:
            return _linked(text, context[:pair.start()], pair[day], actual)
        if unique:
            text = text[:pair.end()] + _linked(text[pair.end():], source[:pair.start()], pair[day], actual)
        start, end = pair.span(day)
        text = text[:start] + _label(pair[day], actual) + text[end:]
    return text


def correct(text: str, now: datetime) -> str:
    return _repair(text, now)


def suggestion(text: str, now: datetime, slid: list[str]) -> str:
    return _repair(text, now, slid[0] if len(slid) == 1 else "")


# ---------- the due day a line states, against the record's own ----------

_NUMBERS = "zero one two three four five six seven eight nine ten".split()
_COUNT = rf"(?P<{{}}>[0-9]{{{{1,3}}}}|an?(?: couple of)?|{'|'.join(_NUMBERS)})(?: more)? (?P<{{}}>day|week)s?"
_SHORT = r"(?-i:Mon|Tues?|Wed|Thu(?:rs?)?|Fri|Sat|Sun)"      # only capitalised: "sat", "sun" and "wed" are words
_SAID = re.compile(
    rf"(?P<date>{stated_deadline._DATE.pattern})"
    r"|\b(?P<word>day after tomorrow|day before yesterday|last night|today|tonight|tomorrow|yesterday"
    r"|this (?:morning|afternoon|evening)|end of (?:the )?day|eod)\b"
    rf"|\b(?:(?P<which>this|next|last|coming) )?(?P<day>{'|'.join(_DAYS)}|{_SHORT})\b"
    rf"|\b(?P<within>within|in the next) {_COUNT.format('n1', 'u1')}\b"
    rf"|\bin {_COUNT.format('n2', 'u2')}\b"
    rf"|\b{_COUNT.format('n3', 'u3')} (?:(?P<past>ago|overdue|late|past due)|from now|away|left|to go)\b"
    rf"|\b(?:overdue|late|past due) (?:by|for) {_COUNT.format('n4', 'u4')}\b"
    r"|\b(?P<late>overdue|past due)\b", re.I)
_OFFSETS = {"day after tomorrow": 2, "tomorrow": 1, "yesterday": -1, "last night": -1, "day before yesterday": -2}
_SENTENCE = re.compile(r"[.!?;](?=\s)")
# what may stand between a word that dates the item ("due", "is", "by") and the day
_FILL = (r"(?:\s+(?:on|at|in|for|the|back|this|now|also|just|again|already|still|both|all|only|really|first thing|"
         r"early|late|noon|midnight|[0-9$][0-9:.,]*(?:\s?[ap]\.?m\.?)?|to be \w+))*\s*$")
_DUE_WORD = r"\b(?:due|deadlines?|cut-?offs?|expires?|expiring|runs? out|closes?|payable|owed|last day(?: is)?)"
_DUE = re.compile(_DUE_WORD + _FILL, re.I)
_DUE_AFTER = re.compile(
    r"\s*(?:['’]s\s+|,? (?:(?:which is )?when|which is|that['’]s|the day)\s+(?:(?:it|they|both)(?:['’](?:s|re))?\s+)?)?"
    r"(?:(?:is|was|are|the|its|their|a|your|final|hard)\s+){0,3}(?:due|deadline|cut-?off|last day)\b"
    r"|,? (?:[\w'’]+ ){1,2}due then\b", re.I)
_IS = re.compile(r"(?:\b(?:is|are|was|were|be|falls?|lands?|ends?|comes? up|coming up|"
                 r"(?:scheduled|set|slated|moved|pushed|rescheduled|planned|booked|down|on|bumped|shifted|postponed)"
                 r"(?: back)? (?:for|to)|(?:needs?|has to|have to|must)(?! an? )(?: [\w'’]+){1,4})|\w['’]s)" + _FILL, re.I)
# a several-day event: its first or its last day, not just any day of it
_STARTS = re.compile(r"\b(?:starts?|started|begins?|began|kicks? off|kicked off)" + _FILL, re.I)
_LEAVES = re.compile(r"\b(?:leaves?|departs?)" + _FILL, re.I)      # on the way out (first day) or home (last day)
_ENDS = re.compile(r"\b(?:ends?|ended|finish(?:es|ed)?|wraps? up|wrapped up)" + _FILL, re.I)
_BY_WORD = re.compile(r"\b(?:by|before|until|till)" + _FILL, re.I)
_NOT = re.compile(r"\b(?:not|isn['’]t|aren['’]t|wasn['’]t|no longer|never)(?: yet| actually| even)?(?: due)?(?: back)?"
                  r"(?: on| for)?\s*$", re.I)
_WAS_DUE = re.compile(r"\b(?:(?:was|were|been) (?:originally |actually )?due|"
                      r"(?:overdue|unpaid|late|open|waiting|outstanding) since|missed|slipped|past|should(?:['’]ve| have)(?: \w+){1,3})" + _FILL, re.I)
# "due Friday (tomorrow)", "due Friday, which is tomorrow", "today or Friday": the second day explains the first
_GLOSS = re.compile(r"[\s,(/–—-]*(?:(?:which|that)(?:['’]s| is)|or|i\.e\.)?\s*(?:on |by )?")
_IF_LATE = re.compile(
    r"\b(?:(?:before|until|or|if) (?:it|they|this|that)(?:['’](?:s|re)| is| are| gets?| goes| becomes?| turns?)"
    r"|avoid(?:s|ing)?(?: (?:it|being|going|getting|becoming))*|(?:will|would|could|may|might) (?:be|go|become)"
    r"|(?:not|doesn['’]t|don['’]t) (?:go|get|become|turn))\s*$", re.I)
# days that are plainly about something else
_WET = r"(?:rain|snow|storms?|showers?|wind|heat|sun(?:ny|shine)?|frost|ice|dry|wet|cold|hot|warm|cloud(?:y|s)?|weather)"
_ASIDE_BEFORE = re.compile(
    r"(?:\b(?:every|each)|(?:\b(?:is|are|be)|['’](?:s|re))(?: still)? (?:closed|shut|open|away|busy|free)"
    rf"|\b{_WET}(?:\s+(?:is|looks|are|expected|likely|possible|forecast|for|by|on|from|early|late))*)\s*$", re.I)
_ASIDE_AFTER = re.compile(
    r"['’]s\s+(?:\w+\s+){0,2}?(?:meeting|appointment|call|visit|trip|flight|dinner|lunch|party|class|lesson|game|match|"
    r"rain|snow|weather|forecast|event|interview|session|delivery|calendar|schedule|shift)s?\b"
    r"|(?:['’]s|\s+(?:is|looks|gets|will be|seems))\s+(?:\w+\s+){0,2}?(?:busy|full|packed|heavy|light|quiet|open|free|"
    rf"clear|tight|{_WET})\b", re.I)
_HAPPENED = re.compile(r"\b(?:emailed|called|texted|wrote|asked|replied|said|mentioned|added|created|updated|started|sent|"
                       r"arrived|shared|posted|came|received|noted|promised|told|heard|spoke|talked)\b"
                       r"(?: (?!to\b|for\b|by\b)[\w'’]+){0,4}\s*$", re.I)
# "Tax review is today; the filing is due Friday": an event is not due, something it is about can be
_OTHER_THING = re.compile(r"\b(?:the|your|a|an|that)((?: [\w'’-]+){1,3})(?: (?:that|which))?(?: (?:is|was|are|were))? due"
                          + _FILL, re.I)
_THING = frozenset("item task one thing bill payment appointment event visit meeting it".split())
_REFERS = re.compile(r"\b(?:it|this|that|both|they|them|these|those|all|everything|each|rest)\b(?!['’]s \w+ing)", re.I)


def _name_words(record) -> set:
    from . import offer_text
    words = offer_text._name_words(offer_text._name(record))
    return words | {"bill"} if words and record.get("source") == "bills" else words


def _own_days(record, now: datetime):
    """-> (first day, last day, past due?, Todoist's separate deadline or None) in ``now``'s zone, or None."""
    from .wake import parse_when

    def local(value):
        at, day = parse_when(value)
        return (at.astimezone(now.tzinfo), at.astimezone(now.tzinfo).date()) if at else (None, day)

    event = record.get("source") == "calendar"
    at, first = local(record.get("start") if event else record.get("due") or record.get("next_due"))
    if first is None:
        return None
    if not event:
        late = first < now.date() or (at is not None and at < now) or record.get("overdue") is True
        return first, first, late, local(record.get("deadline"))[1]
    end, last = local(record.get("end"))
    if last is None or (end is not None and not record.get("all_day") and end - (at or end) <= timedelta(days=1)):
        last = first
    elif end is None or end.time() == end.time().min:      # an end at midnight or a date alone is not a day of it
        last -= timedelta(days=1)
    return first, max(first, last), False, None


def _match(m, own, today: date, before: str) -> bool:
    """Does the day ``m`` names agree with the record's own?"""
    first, last, late, deadline = own

    def on(day):
        return day is not None and (first <= day <= last or day == deadline)

    if m["late"]:
        return late
    if m["date"]:
        year, month, number, weekday = stated_deadline._parts(m)
        days = [stated_deadline._day(y, month, number) for y in
                ((year,) if year is not None else (today.year - 1, today.year, today.year + 1))]     # no year said: the near one
        return any(on(day) and (year is not None or abs((day - today).days) <= 300) and (weekday is None or day.weekday() == weekday) for day in days)
    if m["word"]:
        return on(today + timedelta(days=_OFFSETS.get(m["word"].lower(), 0)))
    if m["day"]:
        ahead = ([d[:3].lower() for d in _DAYS].index(m["day"][:3].lower()) - today.weekday()) % 7
        which = (m["which"] or "").lower()
        if which == "last" or _WAS_DUE.search(before):
            return on(today + timedelta(days=ahead - 7)) or (not ahead and not which and on(today))
        if which == "next":      # in the following Monday-to-Sunday week; anything else can be read two ways
            return on(today + timedelta(days=(7 - today.weekday()) + (today.weekday() + ahead) % 7))
        return on(today + timedelta(days=ahead)) or (not ahead and not which and on(today + timedelta(days=7)))
    n, unit = next((m[f"n{i}"].lower(), m[f"u{i}"]) for i in range(1, 5) if m[f"n{i}"])
    n = int(n) if n.isdigit() else _NUMBERS.index(n) if n in _NUMBERS else 2 if "couple" in n else 1
    n *= 7 if unit.lower() == "week" else 1
    if m["within"]:
        return any(on(today + timedelta(days=i)) for i in range(n + 1))
    return on(today + timedelta(days=-n if m["past"] or m["n4"] else n))


def _stated_by(record, day, now: datetime) -> bool:
    """An undated record: does its own text give the deadline of ``day`` (see :func:`due_conflict`)? Notes and tasks by
    the rule of issue #30; any other text (a mail's, a saved follow-up's) when it names the same day, read on the day
    it came."""
    from .wake import parse_when
    today = now.date()
    if record.get("source") in stated_deadline.NOTES + stated_deadline.TASKS:
        return stated_deadline.supports(day.sentence, record, today)
    at, _ = parse_when(record.get("received") or record.get("fetched_at"))
    then = at.astimezone(now.tzinfo).date() if at else today
    text = " ".join(str(record.get(k) or "") for k in ("subject", "title", "text", "body"))
    dates = [today + timedelta(days=i) for i in range(-60, 400)]
    dates = [d for d in dates if _match(day.m, (d, d, d < today, None), today, day.before)]
    return any(_match(x, (d, d, d < then, None), then, text[:x.start()]) for x in _SAID.finditer(text) for d in dates)


def _next_to(day, words: set) -> bool:
    """"Dentist checkup on" / "Dentist checkup at 9 AM" / "'s dentist checkup": the day beside it is the event's."""
    from . import offer_text
    beside = (re.search(r"([\w'’]+)" + _FILL, day.before, re.I), re.match(r"['’]s ([\w'’]+)", day.after))
    return any(x and offer_text._name_words(x[1]) & words for x in beside)


def _named(text: str, m, a: int, b: int, records: list, own: set) -> list:
    """[(record, its days, does it share the day with the item?)]: the ``records`` named nearest to the day ``m`` in
    ``text[a:b]``; [] when a word of the item's name (``own``) is at least as near."""
    from . import offer_text
    found = [(max(m.start() - w.end(), w.start() - m.end()), w.start(), next(iter(offer_text._name_words(w[0])), ""))
             for w in offer_text._WORD.finditer(text.casefold(), a, b) if w.end() <= m.start() or w.start() >= m.end()]
    near = []
    for record, words, days in records:
        hits = [f for f in found if f[2] in words]
        new = [f for f in hits if f[2] not in own]
        if days and new and len({f[2] for f in hits}) >= min(2, len(words)):
            near.append((min(new), record, days))
    best = min((x[0] for x in near), default=None)
    mine = min((f for f in found if f[2] in own), default=None)
    if best is None or (mine and mine[0] <= best[0]):
        return []
    shared = mine and re.search(r"\b(?:and|plus|both)\b|&", text[min(mine[1], best[1]):max(mine[1], best[1])])
    return [(record, days, bool(shared)) for spot, record, days in near if spot == best]


def _days_said(text: str, items: list, others: list, now: datetime, plan: bool) -> list:
    """Every day ``text`` names, with how it is said: ``due`` (as a due day), ``firm`` (that, or as the day of the item:
    "is today", "needs doing today"), ``by``, ``aside`` (plainly about something else) and ``owners`` (:func:`_named`).
    A day inside a record's own title is a name and left out."""
    from . import offer_text
    names = []
    for record in [*items, *others]:
        for title in (" ".join(str(record.get(k) or "").split()).rstrip(".") for k in ("title", "text")):
            if _SAID.search(title) and not _SAID.fullmatch(title):
                names += [x.span() for x in re.finditer(r"(?<!\w)" + re.escape(title) + r"(?!\w)", text, re.I)]
    said = [m for m in _SAID.finditer(text) if not any(a <= m.start() < b for a, b in names)]
    if not said:
        return []
    about = set().union(*map(_name_words, items))
    event = not plan and any(r.get("source") == "calendar" for r in items)
    records = [(r, _name_words(r), _own_days(r, now)) for r in ([*items, *others] if plan else others)]
    out = []
    for i, m in enumerate(said):
        last, following = said[i - 1] if i else None, said[i + 1] if i + 1 < len(said) else None
        start = max((x.end() for x in _SENTENCE.finditer(text, 0, m.start())), default=0)
        end = next((x.start() for x in _SENTENCE.finditer(text, m.end())), len(text))
        day = SimpleNamespace(m=m, before=text[start:m.start()], after=text[m.end():end], sentence=text[start:end])
        day.denied = bool(_NOT.search(day.before))
        day.due = bool(m["late"] or m["past"] or m["n4"] or _DUE.search(day.before) or _DUE_AFTER.match(day.after))
        day.firm, day.by = day.due or bool(_IS.search(day.before)), bool(_BY_WORD.search(day.before))
        beside = _ASIDE_BEFORE.search(day.before) or _ASIDE_AFTER.match(day.after) or (
            not day.firm and not day.by and _HAPPENED.search(day.before))
        day.aside = bool(beside) and not offer_text._name_words(beside[0]) & about and not (
            event and beside[0].startswith(("'s", "’s")))      # "tomorrow's appointment" may be this very event
        if last and not last["late"] and _GLOSS.fullmatch(text[last.end():m.start()]) and re.match(
                r"\s*(?:[,.;)!?]|$)", text[m.end():]):
            for key in ("aside", "due", "firm", "by"):
                setattr(day, key, getattr(day, key) or getattr(out[-1], key))
        day.owners = _named(text, m, max(start, last.end() if last else 0),
                            min(end, following.start() if following else end), records, set() if plan else about)
        if plan and not day.owners:
            day.owners = _named(text, m, 0, m.start(), records, set())
        if _DUE.search(day.before):      # an event is never "due"
            day.owners = [o for o in day.owners if o[0].get("source") != "calendar"]
        out.append(day)
    return out


def due_conflict(text: str, items: list, now: datetime, others=(), *, plan: bool = False):
    """The record whose own due day (an event's day) ``text`` contradicts, or None.

    ``items``: the record the line is about (for the closing suggestion, ``plan``, the open ones "it" may mean);
    ``others``: the records shown beside it, which own a day standing next to their name. A day that differs from the
    record's counts against the line unless code can tell it is about something else: the right day is given as the due
    day too ("call today, it's due Friday"), another record, the weather, how busy a day is, something that happened,
    a day in the record's title. An event of several days starts on its first and ends on its last. In a ``plan`` a bare day says when to do it, never when it is due."""
    from . import offer_text
    today = now.date()
    others = [r for r in others if all(r is not i and r.get("ref") != i.get("ref") for i in items)]

    def right(day, own) -> bool:
        first, last, *rest = own
        if first != last and _LEAVES.search(day.before):
            return any(_match(day.m, (d, d, *rest), today, day.before) for d in (first, last)) is not day.denied
        if first != last and _STARTS.search(day.before):
            own = (first, first, *rest)
        elif first != last and _ENDS.search(day.before):
            own = (last, last, *rest)
        return _match(day.m, own, today, day.before) is not day.denied

    left = []      # the days that are not another record's
    for day in _days_said(text, items, others, now, plan):
        if any(right(day, own) for _, own, _ in day.owners):
            if not day.owners[0][2]:
                continue
        elif any(r.get("source") == "calendar" and _next_to(day, _name_words(r)) for r, _, _ in day.owners) or (
                day.owners and (day.firm or day.by) and not day.aside):
            if plan and not day.due and day.owners[0][0].get("wrap_status") == "done":
                continue      # "it's in; you should hear back by Friday": a finished item, what comes after it
            return day.owners[0][0]
        if not day.aside and not (day.m["late"] and _IF_LATE.search(day.before)):
            left.append(day)
    if plan:
        own = [d for d in (_own_days(r, now) for r in items) if d]
        wrong = any((d.firm or d.by) and (d.due or _REFERS.search(d.sentence)) and not d.owners
                    and not any(right(d, days) for days in own) for d in left)
        return items[0] if own and wrong else None
    for item in items:
        own, event = _own_days(item, now), item.get("source") == "calendar"
        if own is None:
            if not (event or item.get("source") == "weather" or item.get("event_ref")) and any(
                    (d.due or d.by) and not d.denied and not _stated_by(item, d, now) for d in left):
                return item
            continue
        told = [d for d in left if right(d, own) and not d.denied]
        firmly = any(d.firm or event for d in told)
        for d in left:
            if right(d, own) or (event and d.m["late"]):
                continue
            other = event and told and _OTHER_THING.search(d.before)
            if other and not offer_text._name_words(other[1]) & (_name_words(item) | _THING):
                continue
            edge = own[0] != own[1] and (_STARTS.search(d.before) or _LEAVES.search(d.before))      # "starts Friday, so pack tomorrow"
            if d.firm or edge or (event and _next_to(d, _name_words(item))) or not (
                    firmly if d.by else any(x.firm or x.by or event for x in told) or item.get("wrap_status") == "done"):
                return item
    return None
