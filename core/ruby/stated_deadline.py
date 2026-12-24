"""Issue #30: a deadline written in the cited item's own text (a note, or a task without a due date).

``supports(claim, item, today)`` is the only entry: True when ``claim`` (one sentence or clause of the model's wording)
repeats a deadline the item states. Code reads both sides; nothing here adds or changes wording. It lists what it
understands and refuses the rest: a true deadline left out is a small loss, a wrong one is not.

The item: its text is read as short lines. Exactly one line gives a full date ("Reply to the landlord by Friday 12
February", "Expires 20 May 2027") directly after a deadline word, with nothing after it but a clock time. No other day,
month or number may appear anywhere, and every other line must be a plain to-do ("Get photos taken"). So a note that
also says the date moved, or that holds prose, states nothing. A bare weekday or 12/2 is not a full date. Without a year
the date is the one nearest to when the note was last changed (for a task: to today); a weekday beside it must agree.

The claim: the same kind of deadline word, the same day, not past, no clock time the line lacks, and exactly the matter
the item names, in the same words and order (small words and plurals aside; ``_forms``). A note's title says whose or
what it is, so the claim has to give it too; "It is due Friday" names nothing and is refused. Only a question
may follow in the same sentence. Protected items (WORK or unknown lane, ``local_only``, ``pointer_only``) and mail,
whose text is the sender's, are never read.
"""
from __future__ import annotations

import re
from datetime import date, datetime, timedelta

NOTES = ("notes_obsidian", "notes_apple")
NOTE_SOURCE = re.compile(r"notes_[a-z][a-z0-9]{1,23}", re.ASCII)   # issue #40: any notes app


def is_note(source) -> bool:
    return source in NOTES or (isinstance(source, str) and NOTE_SOURCE.fullmatch(source) is not None)
TASKS = ("todoist", "reminders")
LANES = ("personal", "business")
MAX_ITEM, MAX_CLAIM = 2000, 400

_DAYS = "monday tuesday wednesday thursday friday saturday sunday".split()
_MONTHS = "january february march april may june july august september october november december".split()
_WD = r"(?:mon(?:day)?|tue(?:s(?:day)?)?|wed(?:nesday)?|thu(?:rs(?:day)?)?|fri(?:day)?|sat(?:urday)?|sun(?:day)?)\b\.?"
_MO = "(?:" + "|".join(m if len(m) < 5 else f"{m}|{m[:3]}" for m in _MONTHS) + r"|jun|jul|sept)\b\.?"
_DATE = re.compile(
    rf"\b(?:(?P<wd>{_WD}),?\s(?:the\s)?)?"
    rf"(?:(?P<iso>\d{{4}}-\d\d-\d\d)\b"
    rf"|(?:(?P<d1>\d{{1,2}})(?:st|nd|rd|th)?\s(?:of\s)?(?P<m1>{_MO})|(?P<m2>{_MO})\s(?P<d2>\d{{1,2}})(?:st|nd|rd|th)?\b)"
    rf"(?:,?\s(?P<y>\d{{4}})\b)?)", re.I)
_RELATIVE = re.compile(r"\b(?:today|tomorrow|" + "|".join(_DAYS) + r")\b")
_CLOCK = re.compile(r"\b(\d{1,2})(?:[:.](\d\d))?\s?([ap])\.?m\b\.?|\b(\d{1,2}):(\d\d)\b", re.I)
# anything beside the one date that could be another day, or a number nobody explained
_DAYLIKE = re.compile(rf"\d|\b(?:{_WD}|{_MO}|today|tonight|tomorrow|yesterday|weekend|week|weeks|month|months|days?|until)\b", re.I)

_KIND = {"by": "due", "due": "due", "deadline": "due", "before": "before",
         "expires": "expires", "expire": "expires", "expiring": "expires", "expiry": "expires", "expiration": "expires"}
_JOIN = frozenset("is are on at the this date day back".split())      # may stand between the deadline word and the date
_PHRASES = ((re.compile(r"\bno later than\b", re.I), "by"), (re.compile(r"\bvalid until\b", re.I), "expires"),
            # "Get photos done." only: a lone "Done" at the end of a note must stay visible (line breaks are gone by now)
            (re.compile(r"\b([Gg]et(?: [a-z]+){1,4}?) (?:done|sorted)\b(?=\s*(?:[.!;,]|$))"), r"\1"),
            (re.compile(r"\b(?:don't|do not) forget\b", re.I), " "), (re.compile(r"\bheads[- ]up\b", re.I), " "))
# small words that change nothing about which matter it is; "from", "for", "with", "and" and "not" are not among them
_SMALL = frozenset("a an the this that it it's its is are be to of on in at has have must should please need needs "
                   "remember reminder just still make sure".split())
_SMALL_CLAIM = _SMALL | {"your", "you", "you're", "hi", "hello"}
_SMALL_ITEM = (_SMALL | {"my", "our", "your", "i", "we", "them"}) - {"need", "needs", "has", "have", "should", "must"}
_DO = frozenset("reply respond answer pay send submit return renew file book call ring phone email write buy order get take "
                "bring ask find check print sign fill fix collect pick drop measure clean pack post choose decide confirm "
                "register apply cancel review finish complete hand give update schedule arrange plan prepare draft "
                "upload download scan copy read compare visit water move".split())
# a line that is only one of these is about the note's title ("Rent": "Pay by 12 February" -> "The rent is due")
_DUE_DO = frozenset("reply pay send submit return renew file".split())
# "Pay the rent by" may be said "The rent is due", but "Pay the plumber by" is not "The plumber is due"
_BILL_DO = frozenset("pay submit renew file".split())
_BILLS = frozenset("rent tax bill invoice fee deposit insurance subscription membership licence license permit form application "
                   "report premium fine passport registration essay expense claim return bid".split())
# "Reply to the landlord" in a note called "Heat pump quote": the quote is due
_ANSWERED = frozenset("quote offer estimate proposal invitation invite".split())
_TODO = frozenset("reply respond answer pay send submit book call ring phone email write buy order get take bring ask find "
                  "check print sign fill collect measure clean pack compare scan copy prepare".split())
_HEADINGS = frozenset(("to do", "todo", "to do list", "todo list", "tasks", "next", "next steps", "steps", "reminders", "errands",
                       "notes"))
# a to-do that points back at something, or at somebody else's part, may undo the line ("Call to cancel it")
_POINTS = re.compile(r":|\b(?:it|they|them|he|she|him|her|this|that|cancel|end|quit|more|on|to|back|payment|receipt|refund|withdraw|"
                     r"leave|through)\b", re.I)
_CONTACT = frozenset("ask email call ring phone write".split())      # "Ask Dad - return the drill by": his job, not yours
_ODD_TITLE = re.compile(r"[^\w\s'\".,&()/+-]|\b[A-Za-z]\.")
_AFTER_LINK = frozenset("to will must should can could would and or not don't the a an my your our his her their if".split())
# words that make a line, or a note, something other than a plain statement
_UNPLAIN = re.compile(
    r"\b(?:no|not|never|nothing|without|cannot|if|unless|maybe|might|perhaps|probably|possibly|ideally|hopefully|hope|try|"
    r"tbc|tbd|tentative|provisional|unconfirmed|unknown|proposed|was|were|had|old|former|last|previous|example|said|says|"
    r"extended|extension|postponed?|moved|pushed|rescheduled?|delayed|deferred|cancell?ed|withdrawn|longer|instead|actually|"
    r"correction|corrected|updated|changed?|new|now|another|extra|later|late|early|earlier|wrong|already|closed|ignore|"
    r"obsolete|superseded|done|completed|finished|submitted|sent|replied|renewed|paid|returned|sorted|dealt|off|skip|drop|"
    r"scam|spam|fake|phishing|template|sample|story|stories|ideas?|fiction|"
    r"forget|unable|stop|stopped|passed|missed|gone|over|over(?:due|ruled))\b|n't\b|~~|[✓✔✅☑☒]|\[[^\] ]\]", re.I)
# two everyday ways to say "reply to X by <day>" / "do X by <day>", put back into that form before anything is compared
_NEEDS_REPLY = re.compile(r"^((?:the|your)\s[\w' ]{1,60}?)\s(?:needs|wants|expects|is waiting for|is expecting)\s(?:a|an|your)\s"
                          r"(?:reply|answer|response)\b")
_HAVE_UNTIL = re.compile(r"^you have until\s([\w, -]{3,40}?)\sto\s([^,;:?!—–]{3,120}?)([.!]?)$")
_LEAD_IN = re.compile(r"^(?:(?:just\s)?(?:a\s)?(?:quick\s)?reminder(?:\sthat|:|,)?\s|[,:;—–-]\s)+")
_SAME = {"answer": "reply", "respond": "reply", "response": "reply"}
_ASKS = re.compile(r"\s*(?:[,;:—–-]\s*)?(?:(?:and|but|so)\s+)?(?:want me to|would you|could you|can you|will you|have you|"
                   r"do you|are you|should (?:i|we)|shall (?:i|we))\b(?!.*\b(?:know|same)\b)")
_CUT = re.compile(r"[.!?;•|\n](?=\s|$)|\s[-+•*–—](?=\s)|[#>]+")
_TOKEN = re.compile(r"[^\W_]+(?:'[^\W_]+)?")


def _flat(text) -> str:
    text = str(text or "").replace("’", "'")
    for pattern, word in _PHRASES:
        text = pattern.sub(word, text)
    return " ".join(text.split())


def _stem(word: str) -> str:
    """A plain plural only: "rental" is not "rent", and "Dad's" is somebody, not "dad"."""
    if len(word) > 4 and word.endswith("ies"):
        return word[:-3] + "y"
    return word[:-1] if len(word) > 3 and word.endswith("s") and not word.endswith(("ss", "'s")) else word


def _tokens(text) -> list:
    return _TOKEN.findall(text)


def _key(tokens, small) -> tuple:
    return tuple(_stem(_SAME.get(w, w)) for w in tokens if w not in small)


def _clocks(text) -> set:
    """Clock times; "5:30" without am or pm stays its own thing, so nobody turns it into the morning."""
    out = set()
    for h, m, half, h24, m24 in _CLOCK.findall(text):
        hour = int(h) % 12 + (12 if half.lower() == "p" else 0) if half else int(h24)
        out.add((hour, int((m if half else m24) or 0), None if half or not 1 <= hour <= 12 else "unclear"))
    return out


def _day(y, mo, d) -> date | None:
    try:
        return date(y, mo, d)
    except ValueError:
        return None


def _parts(m) -> tuple:
    """(year or None, month, day, weekday index or None) of a ``_DATE`` match."""
    wd = next((i for i, d in enumerate(_DAYS) if m["wd"] and d[:3] == m["wd"][:3].lower()), None)
    if m["iso"]:
        y, mo, d = map(int, m["iso"].split("-"))
        return y, mo, d, wd
    name = (m["m1"] or m["m2"])[:3].lower()
    return (int(m["y"]) if m["y"] else None, next(i for i, x in enumerate(_MONTHS, 1) if x[:3] == name),
            int(m["d1"] or m["d2"]), wd)


def _deadline(before: str, small):
    """``before`` = the words up to the date -> (kind, the words that say what it is about, "back"?) or None."""
    words = _tokens(_CLOCK.sub(" ", before.lower()))
    at = len(words)
    while at and (words[at - 1] in _JOIN or words[at - 1] in _KIND):
        at -= 1
    if len(words) - at > 8 or ("back" in words[at:] and "due" not in words[at:]):
        return None
    kinds = {_KIND[w] for w in words[at:] if w in _KIND}
    head = words[:at]
    if not kinds:      # "the deadline for replies is 12 February"
        start = next((i for i, w in enumerate(head) if w not in small), 0)
        if "is" not in words[at:] or head[start:start + 2] != ["deadline", "for"]:
            return None
        kinds, head = {"due"}, head[:start] + head[start + 2:]
    if len(kinds) != 1 or any(w in _KIND for w in head):
        return None
    return kinds.pop(), head, "back" in words[at:]


def _lines(text: str) -> list:
    """The short lines of an item's text. Collected notes have no line breaks: bullets, headings and full stops end a
    line, and so does a capitalised to-do verb or deadline word ("Expires 20 May 2027 Get photos taken")."""
    dates = [m.span() for m in _DATE.finditer(text)]
    cuts = {0, len(text)}
    for m in _CUT.finditer(text):
        if not any(a <= m.start() < b - 1 for a, b in dates):      # "12 February." ends a line, "12 Feb. 2027" does not
            cuts |= {m.start(), m.end()}
    prev = ""
    for m in _TOKEN.finditer(text):
        word = m.group()
        if word[0].isupper() and prev not in _AFTER_LINK and word.lower() in _TODO | _DUE_DO:
            cuts.add(m.start())
        prev = word.lower()
    cuts = sorted(cuts)
    return [text[a:b].strip(" *_`") for a, b in zip(cuts, cuts[1:])]


def _stated(title: str, body: str, near: date, note: bool):
    """The one deadline the item states -> (day, kind, forms the claim may take, clock times) or None."""
    text = f"{title} . {body}"
    if len(text) > MAX_ITEM or _UNPLAIN.search(text):
        return None
    found = list(_DATE.finditer(text))
    if len(found) != 1:
        return None
    titled = bool(_DATE.search(title))
    lines = _lines(title) + ([""] + _lines(body) if note else [])
    at = [i for i, x in enumerate(lines) if _DATE.search(x)]
    if len(at) != 1:
        return None
    line = lines[at[0]]
    m = _DATE.search(line)
    if re.sub(r"[\s,.(:)]|\bat\b|\bby\b", "", _CLOCK.sub("", line[m.end():]).lower()):
        return None
    if at[0] + 1 < len(lines) and lines[at[0] + 1].startswith("?"):
        return None
    y, mo, d, wd = _parts(m)
    days = [x for x in ([_day(y, mo, d)] if y else [_day(near.year + k, mo, d) for k in (-1, 0, 1)]) if x]
    day = min(days, key=lambda x: abs((x - near).days)) if days else None
    if day is None or (wd is not None and day.weekday() != wd):
        return None
    got = _deadline(line[:m.start()], _SMALL_ITEM)
    if got is None or _RELATIVE.search(line[:m.start()].lower()):
        return None
    kind, head, back = got
    if not titled and (_DAYLIKE.search(title) or _ODD_TITLE.search(title)):
        return None
    of_title = 0 if titled else len(_lines(title))
    for i, other in enumerate(lines):
        words = _tokens(other.lower())
        if i == at[0] or i < of_title or not words or " ".join(words) in _HEADINGS or other.lower() == title.lower():
            continue
        if words[0] not in _TODO or words[-1] in _AFTER_LINK or _DAYLIKE.search(other) or _POINTS.search(other):
            return None
        if i < at[0] and not any(_tokens(x) for x in lines[i + 1:at[0]]) and words[0] in _CONTACT and len(words) < 4:
            return None
    return day, kind, _forms(head, kind, "" if titled or not note else title, back), _clocks(line)


def _forms(head: list, kind: str, title: str, back: bool) -> set:
    """Every way the claim may name the matter. A title says whose or what it is, so it has to be there, unless it is
    only a heading ("To do") or the line names it as well. After an instruction the title never comes first: "Landlord":
    "Reply by 12 February" is not "The landlord needs to reply"."""
    own = _key(head, _SMALL_ITEM)
    first = next((w for w in head if w not in _SMALL_ITEM), "")
    told = first in _DO
    bill = own[1:] if kind == "due" and len(own) > 1 and first in _BILL_DO and own[-1] in _BILLS else None
    words = _tokens(title.lower())
    name = _key(words, _SMALL_ITEM)
    if not name or " ".join(words) in _HEADINGS:
        forms = {own, bill}
    elif not own:                                         # "Passport": "Expires 20 May 2027"
        forms = {name}
    else:
        forms = {own + name, own + ("about",) + name, own + ("for",) + name}
        if not told:                                      # "Library": "Books due back" -> "Your library books"
            forms |= {name + own, name[:-1] + (name[-1] + "'s",) + own}
        elif len(own) == 1 and first in _DUE_DO and kind == "due":      # "Rent": "Pay by", but not "Plumber": "Pay by"
            forms |= {name} if name[-1] in _BILLS | _ANSWERED else set()
            forms |= {name + ("back",)} if first == "return" else set()
        elif first == "reply" and name[-1] in _ANSWERED:
            forms.add(name)
        if set(name) <= set(own):
            forms |= {own, bill}
    forms -= {None, ()}
    return forms | {f + ("back",) for f in forms} if back else forms


def _claimed(text: str, today: date):
    """The one deadline ``text`` claims -> (day, kind, its words, clock times), or None."""
    from .offer_text import _PRESSURE   # the wording guard's own list: a question that follows may not press either
    low = _LEAD_IN.sub("", text.lower())
    low = _HAVE_UNTIL.sub(r"\2 by \1\3", _NEEDS_REPLY.sub(r"reply to \1", low))
    m = _DATE.search(low)
    if m:
        y, mo, d, wd = _parts(m)      # without a year people mean the next one
        day = _day(y, mo, d) if y else next(
            (x for x in (_day(today.year + k, mo, d) for k in (0, 1)) if x and x >= today), None)
        if day is None or (wd is not None and day.weekday() != wd):
            return None
    else:
        m = _RELATIVE.search(low)
        if not m:
            return None
        ahead = {"today": 0, "tomorrow": 1}.get(m.group())
        day = today + timedelta(days=(_DAYS.index(m.group()) - today.weekday()) % 7 if ahead is None else ahead)
    before, after = low[:m.start()], low[m.end():]
    late = re.match(rf",?\s*(?:at\s|by\s|-\s)?\s*(?:{_CLOCK.pattern})", after, re.I)
    times = _clocks(before) | (_clocks(late.group()) if late else set())
    after = after[late.end():] if late else after
    if after.strip(" .!") and (not _ASKS.match(after) or _PRESSURE.search(after)):
        return None
    got = _deadline(before, _SMALL_CLAIM)
    if got is None or "," in before or _RELATIVE.search(before) or _DATE.search(before):      # "Leo, your passport"
        return None
    return day, got[0], _key(got[1], _SMALL_CLAIM) + (("back",) if got[2] else ()), times


def supports(claim, item, today: date | None) -> bool:
    """Does the cited item's own text state exactly the deadline ``claim`` gives?"""
    source = item.get("source")
    if (today is None or item.get("lane") not in LANES or item.get("local_only") or item.get("pointer_only")
            or item.get("due") or item.get("next_due") or item.get("body_truncated")):
        return False
    claim, title, body, near = _flat(claim), _flat(item.get("title")), "", today
    if is_note(source):
        try:
            near = datetime.fromisoformat(item["modified"]).date()
        except (KeyError, TypeError, ValueError):
            return False
        body = _flat(item.get("body"))
    elif source not in TASKS:
        return False
    if not claim or len(claim) > MAX_CLAIM:
        return False
    got = _claimed(claim, today)
    if got is None or got[0] < today:
        return False
    stated = _stated(title, body, near, is_note(source))
    if stated is None:
        return False
    day, kind, words, times = got
    return stated[0] == day and stated[1] == kind and words in stated[2] and times <= stated[3]
