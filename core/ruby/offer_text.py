"""Deterministic offer wording only. No inference, permission, or delivery decisions."""
import re
from datetime import datetime

# Mirror prompt.MAX_TEXT without importing the judge's dependency graph.
_MAX = 320
_QUESTIONS = re.compile(r"[?？؟⁇⁈⁉]")
_BREAK = re.compile(r'(?<=[.!?。！？؟])\s+|[\r\n]+')
# Commitments are unsafe even if the particular operation isn't in our vocabulary.
_PROMISE = re.compile(
    r"\b(?:(?:I|we)(?:['’]ll|\s+(?:will|shall|promise|can|could|would))|"
    r"(?:I(?:['’]m| am)|we(?:['’]re| are))\s+(?:\w+\s+){0,4}to|"
    r"(?:leave|entrust)\b.*\bto (?:me|us)|let (?:me|us)|consider it done|"
    r"(?:I|we)(?:['’]ve| have) got (?:this|it))\b", re.I)
_OFFER = re.compile(r"\b(?:(?:want|like|need)\s+(?:me|us)\s+to|"
                    r"(?:shall|should|can|could|may)\s+(?:I|we)|for you|on your behalf)\b", re.I)
_ACTION = re.compile(r"\b(?:bump|set|move|reschedule|schedule|book|cancel|send|pay|order|buy|"
                     r"change|update|edit|create|raise|increase|lower|prioriti[sz]e|reprioriti[sz]e|"
                     r"add|remove|delete|complete|mark|postpone|defer|push|shift|snooze|remind|"
                     r"handle|take care|do that|draft|reply|email|forward|call|text|submit|reserve|renew|transfer|"
                     # F11 (G3-7): an offer to produce text for the user ("write up the note", "put together a
                     # summary"); never "write-up" / "write-off". English only.
                     r"write(?![\w-])|put\s+(?:\w+\s+)?together|prepare|summari[sz]e|compose)\b", re.I)
_PRESSURE = re.compile(
    r"\b(?:urgent(?:ly)?|asap|right now|last chance|deadlines?|immediately|soon|now|"
    r"overdue|due|expires?|expiring|time.s up|running out of time|time[- ]sensitive|"
    r"(?:by|before|until|within|in) (?:\d+|noon|midnight|end of|close of|eod|cob)|"
    r"today|tonight|tomorrow|(?:mon|tues|wednes|thurs|fri|satur|sun)day|"
    r"\d{4}-\d\d-\d\d|\d{1,2}:\d\d|\d{1,2}\s*[ap]m)\b", re.I)
_STALE = re.compile(r"\b(?:no|not|never|was|yesterday|last|postponed|cancelled|canceled|"
                    r"extended|rescheduled|delayed|tomorrow|next|later)\b", re.I)
_CLOCK = re.compile(r"\b(?:by|before|at) (?:noon|midnight|\d{1,2}(?::\d\d)?\s*[ap]m)\b", re.I)
# F8: an offer or promise of Ruby doing a web lookup (look up / search / check or find dates, tickets or listings /
# keep track of them). Only sentences where Ruby is the one offering count: the lookup verb follows an offer or
# promise form within three words, so "Check the mail for the dates." or "... instead of an open-ended search" is
# not one. Such a sentence is removed unless a code-bound ``event_lookup`` goes with the message.
_AGENT = (r"(?:(?:want|like|need)\s+(?:me|us)\s+to|(?:shall|should|can|could|may)\s+(?:I|we)|"
          r"(?:I|we)(?:['’]ll|\s+(?:will|shall|can|could|would))|let\s+(?:me|us)|(?:I|we)(?:['’]m|['’]re|\s+am|\s+are)\s+"
          r"(?:happy|glad)\s+to)")
_LOOKUP_VERB = (r"(?:look(?:ing)?\s+(?:\w+\s+){0,2}?up|look\s+online|search(?:ing)?|google|browse|"
                r"(?:check|find)(?:ing)?\s+(?:out\s+)?(?:\w+\s+){0,3}?(?:online|on\s+the\s+(?:web|internet)|"
                r"dates|tickets|listings)|"
                r"(?:keep(?:ing)?\s+(?:track|an\s+eye)|watch(?:ing)?|track(?:ing)?|monitor(?:ing)?)\s+(?:\w+\s+){0,4}?"
                r"(?:dates|tickets|tour|shows?|listings|announcements?))")
_LOOKUP = re.compile(r"\b" + _AGENT + r"\s+(?:\w+\s+){0,3}?" + _LOOKUP_VERB + r"\b", re.I)
# F8: "has no due date" is the record's own fact for an undated item, not pressure (it was the most common reason a
# specific sentence was rewritten to "Reminder:" in the first real-model run). Removed only for the pressure check.
_NO_DUE = re.compile(r"\bno\s+(?:due\s+)?(?:date|deadline)s?\b(?:\s+(?:yet|set|on\s+it))?", re.I)
_NORM = re.compile(r"\s+")
# F9: the words that count when testing whether a text still names its item (``names_item``)
_WORD = re.compile(r"[a-z0-9]+")
_NAME_STOP = frozenset("the and for with from your you this that its are was not have has about into out".split())


def _promise(sentence):
    return _PROMISE.search(sentence) or (_OFFER.search(sentence) and _ACTION.search(sentence))


def _lookup(sentence):
    return _LOOKUP.search(sentence)


def lookup_offer(text) -> bool:
    """F8: does ``text`` offer or promise that Ruby looks something up on the web (any sentence)?"""
    return any(_lookup(s) for s in _BREAK.split(str(text or "")))


def _key(term: str) -> str:
    return _NORM.sub("", term.casefold())


def _event_terms(item, now) -> frozenset:
    """F8: the time words a calendar record itself grounds: the relative day of its start (today / tomorrow / its
    weekday, ``tonight`` for an evening start today) and, for a timed event, its start and end clock times. A sentence
    whose every pressure word is one of these states the event, it does not invent urgency."""
    if item.get("source") != "calendar":
        return frozenset()
    out = set()
    try:
        start = datetime.fromisoformat(item.get("start"))
    except (TypeError, ValueError, OverflowError):
        return frozenset()
    if start.tzinfo is None or now.tzinfo is None:
        return frozenset()
    start = start.astimezone(now.tzinfo)
    days = (start.date() - now.date()).days
    if not 0 <= days <= 6:
        return frozenset()
    out.add(("today", "tomorrow")[days] if days < 2 else start.strftime("%A").lower())
    if days < 2:
        out.add(start.strftime("%A").lower())
    if item.get("all_day"):
        return frozenset(out)
    if days == 0 and start.hour >= 17:
        out.add("tonight")
    for key in ("start", "end"):
        try:
            t = datetime.fromisoformat(item.get(key)).astimezone(now.tzinfo)
        except (TypeError, ValueError, OverflowError):
            return frozenset()
        h12, ampm = t.hour % 12 or 12, "am" if t.hour < 12 else "pm"
        out.update({f"{h12}:{t.minute:02d}", f"{t.hour}:{t.minute:02d}", f"{t.hour:02d}:{t.minute:02d}",
                    f"{h12}:{t.minute:02d}{ampm}"})
        if t.minute == 0:
            out.add(f"{h12}{ampm}")
    return frozenset(out)


def _due_terms(item, now) -> frozenset:
    """F9: the time words a dated task or bill itself grounds, as ``_event_terms`` does for a calendar event: ``due``,
    the relative day of its due date (today / tomorrow / its weekday, within 6 days), ``overdue`` once it is past
    due, and for a timed due its clock time (``tonight`` for an evening time today). A sentence whose every pressure
    word is one of these states the record's own due; any other time, day or urgency word is still pressure."""
    if item.get("source") == "calendar":
        return frozenset()
    raw = item.get("due") or item.get("next_due")
    try:
        parsed = datetime.fromisoformat(raw)
    except (TypeError, ValueError, OverflowError):
        return frozenset()
    timed = "T" in raw or " " in raw
    if parsed.tzinfo is not None:
        if now.tzinfo is None:
            return frozenset()
        parsed = parsed.astimezone(now.tzinfo).replace(tzinfo=None)
    here = now.replace(tzinfo=None)
    days = (parsed.date() - here.date()).days
    out = {"due"}
    if days < 0 or (timed and parsed < here) or item.get("overdue") is True:
        out.add("overdue")
    if 0 <= days <= 6:
        out.add(parsed.strftime("%A").lower())
        if days < 2:
            out.add(("today", "tomorrow")[days])
    if timed:
        if days == 0 and parsed.hour >= 17:
            out.add("tonight")
        h12, ampm = parsed.hour % 12 or 12, "am" if parsed.hour < 12 else "pm"
        out.update({f"{h12}:{parsed.minute:02d}", f"{parsed.hour}:{parsed.minute:02d}",
                    f"{parsed.hour:02d}:{parsed.minute:02d}", f"{h12}:{parsed.minute:02d}{ampm}"})
        if parsed.minute == 0:
            out.add(f"{h12}{ampm}")
    return frozenset(out)


def _name(item) -> str:
    """The item's own name: its title (or text), for a bill its payee."""
    name = item.get("title") or item.get("text") or (item.get("payee") if item.get("source") == "bills" else "")
    return " ".join(str(name or "").split())


def _name_words(text) -> set:
    return {w[:-1] if len(w) > 3 and w.endswith("s") else w
            for w in _WORD.findall(str(text or "").casefold()) if len(w) >= 3 and w not in _NAME_STOP}


def names_item(text, item) -> bool:
    """F9: does ``text`` name the item it is about? True when it contains the item's own title, or for a bill its
    payee (the guard's own normalisation: case and whitespace ignored), or at least two of that name's words (one for
    a one-word name). An item with neither (mail has only a subject, a scan candidate only its text) cannot be
    tested: True."""
    name = " ".join(str(item.get("title") or (item.get("payee") if item.get("source") == "bills" else "")
                        or "").split())
    if not name or _key(name) in _key(str(text or "")):
        return True
    want = _name_words(name)
    if not want:
        return True
    return len(want & _name_words(text)) >= min(2, len(want))


def _reminder(source, due, limit):
    """The deterministic wording that names the item -> (text, named)."""
    # Don't echo the very claim we removed, even if copied from the record.
    if _promise(source) or _QUESTIONS.search(source) or _PRESSURE.search(source):
        source = ""
    suffix = f" — {due}." if due else "."
    room = limit - len("Reminder: ") - len(suffix)
    if len(source) > room:
        source = ""
    return "Reminder: " + (source.rstrip(".") or "check this item") + suffix, bool(source.rstrip("."))


def _due_text(item, now):
    """F13: the record's due written for a person, from the record and ``now`` (the check's local time) alone -> str
    or None: ``due today at 8:15 AM``, ``was due yesterday at 11:30 AM``, ``was due Wed Dec 16``, ``due tomorrow``,
    ``due Fri Dec 25 at 3:00 PM``. A timed due with an offset is read on ``now``'s clock (the user's zone, as the
    caller's ``to_local`` derives it), one without as local wall time. A date-only due, or one whose record says
    ``due_has_time`` is not true (the evidence check's own rule), has no time. A past due says ``was due``. Days other
    than yesterday / today / tomorrow use the day suggestions' format (``actions._day``)."""
    from .actions import _day
    due = item.get("due") or item.get("next_due")
    try:
        parsed = datetime.fromisoformat(due)
    except (TypeError, ValueError, OverflowError):
        return None
    timed = ("T" in due or " " in due) and item.get("due_has_time", True) is True
    if timed and parsed.tzinfo is not None:
        if now.tzinfo is None:
            return None
        parsed = parsed.astimezone(now.tzinfo)
    here, local = now.replace(tzinfo=None), parsed.replace(tzinfo=None)
    days = (local.date() - here.date()).days
    past = local < here if timed else days < 0
    day = {-1: "yesterday", 0: "today", 1: "tomorrow"}.get(days) or _day(local.date().isoformat())
    clock = f" at {local.hour % 12 or 12}:{local.minute:02d} {'AM' if local.hour < 12 else 'PM'}" if timed else ""
    return ("was due " if past else "due ") + day + clock


def name_item(wording, *, item, now, suggestion=None):
    """F9: make sure a guarded wording names its item -> (wording, code). ``None``: it already does. ``renamed``: it
    did not (the guard removed the sentence that named the item and kept one that says "it"), so the deterministic
    wording that names the item (F13: its due as of ``now``) now leads, followed by what the guard kept (its
    questions at least) and the bound ``suggestion`` unchanged. ``unnamed``: the item cannot be named in a
    deterministic wording; the wording is returned as it was and the caller does not send it."""
    body = wording[:-len(suggestion) - 1] if suggestion and wording.endswith(" " + suggestion) else wording
    if names_item(body, item):
        return wording, None
    limit = _MAX - len(suggestion) - 1 if suggestion else _MAX
    head, named = _reminder(_name(item), _due_text(item, now), limit)
    if not named:
        return wording, "unnamed"
    kept = [] if body.startswith("Reminder: ") else [s for s in _BREAK.split(body.strip()) if s]
    asked = [s for s in kept if _QUESTIONS.search(s)]
    out = next(c for c in (" ".join([head, *kept]), " ".join([head, *asked]), head) if len(c) <= limit or c == head)
    return (f"{out} {suggestion}" if suggestion else out), "renamed"


# F12: where a question or proposal can follow a claim inside one sentence, and a reason fragment after it
_PART = re.compile(r"\s+[—–]\s*|\s+-\s+|[,;:]\s+")
_REASON = re.compile(r"\s+(?:so(?:\s+that)?|because|since|as|before|until|or\s+else|otherwise)\b[^?!.]*(?=[?!.]*$)",
                     re.I)


def without_unsupported(text, *, item, records, related_refs=()):
    """F12: ``text`` without what the schedule evidence check refuses as an unconfirmed deadline -> str or None.

    The evidence module's own clause splitting and rules decide (``schedule_evidence._clauses`` /
    ``_claim_refusal``, as in ``refusal``). A sentence holding a refused clause is removed; only a question or
    proposal that follows the claim in that sentence (after a dash, comma, semicolon or colon) is kept, without a
    trailing reason fragment the check refuses ("... so it stops sitting overdue"). ``text`` is returned unchanged
    when nothing is refused, ``""`` when nothing is left. ``None``: not rewritable here (a reservation or conflict
    claim, or the remainder is still refused); the caller keeps the refusal."""
    from . import schedule_evidence

    def refused(part):
        return schedule_evidence.refusal(part, item, records, related_refs=related_refs)

    low = str(text or "").casefold().replace("’", "'")
    rules = {schedule_evidence._claim_refusal(" ".join(c.split()), item, records, related_refs)
             for c in schedule_evidence._clauses(low)} - {None}
    if not rules:
        return text
    if rules != {"unconfirmed_deadline"}:
        return None
    keep = []
    for sentence in _BREAK.split(str(text).strip()):
        if sentence and not refused(sentence):
            keep.append(sentence)
            continue
        for m in _PART.finditer(sentence):
            tail = sentence[m.end():].strip()
            if not asks_or_offers(tail):
                continue
            if refused(tail):
                tail = _REASON.sub("", tail)
                if refused(tail):
                    continue
            keep.append(tail[:1].upper() + tail[1:])
            break
    out = " ".join(keep)
    return None if refused(out) else out


def lead_question(kept, *, item, now):
    """F13: a question after ``without_unsupported`` removed its refused deadline clause (``kept``) -> (text, code).
    ``renamed``: the code-built lead names the item with its due as of ``now`` (``Reminder: <name> — <due>.``, a bill
    by its payee) and the model's kept sentences follow (only its questions if all do not fit). ``unsupported_only``:
    no question is left, so nothing of what was asked remains. ``unnamed``: the item cannot be named that way."""
    if not _QUESTIONS.search(str(kept or "")):
        return "", "unsupported_only"
    head, named = _reminder(_name(item), _due_text(item, now), _MAX)
    if not named:
        return "", "unnamed"
    kept = [s for s in _BREAK.split(kept.strip()) if s]
    asked = [s for s in kept if _QUESTIONS.search(s)]
    out = next((c for c in (" ".join([head, *kept]), " ".join([head, *asked])) if len(c) <= _MAX), "")
    return out, "renamed" if out else "unsupported_only"


def asks_or_offers(text) -> bool:
    """F9: does ``text`` ask a question, or offer or promise that Ruby does something (any sentence)?"""
    text = str(text or "")
    return bool(_QUESTIONS.search(text)) or any(_promise(s) or _lookup(s) for s in _BREAK.split(text))


# A text that only says nothing needs attention (``only_nothing_needed``): one clause says so, about nothing in
# particular or about its subject ("... on the garage shelves"), and the rest is filler. Anything beside it that names
# or dates the item, or that these lists do not know, makes the text a message.
_NOTHING = re.compile(
    r"\b(?:nothing(?:'s|\s+is)?"
    r"(?:\s+(?:here|really|too|very|currently|particularly|immediately|that's|that\s+is))*"
    r"(?:\s+is)?\s+(?:pressing|urgent|needed|required)|"
    r"nothing\s+(?:on|about|with|for|in|from)\s+(?:[\w'-]+\s+){1,6}?is\s+(?:pressing|urgent|needed|required)|"
    r"nothing\s+(?:here\s+)?(?:that\s+)?(?:needs|requires)\s+(?:you|doing|to\s+be\s+done|"
    r"(?:(?:your|any|immediate|urgent)\s+)*(?:attention|action))|"
    r"no\s+(?:urgent|pressing)\s+(?:items?|tasks?|things?|matters?)|"
    r"no\s+(?:(?:urgent|immediate|further)\s+)?(?:action|attention)\s+(?:is\s+)?(?:needed|required))\b", re.I)
_CLAUSE = re.compile(r"[,;:—–()]|\s-\s|\s+(?:and|so|as|since|because)\b", re.I)
_TURN = re.compile(r"\b(?:but|just|only|though|although|however|if|when|while|until|till|before|after|once)\b", re.I)
# "nothing else urgent", "nothing urgent except ...": something is
_EXCEPT = re.compile(r"\b(?:else|others?|otherwise|rest|except|besides|unless|beyond|excluding|(?:apart|aside)\s+from|"
                     r"more\s+than)\b", re.I)
_COURTESY = re.compile(r"\s*(?:good\s+(?:morning|afternoon|evening)|(?:have|enjoy)\s+(?:a|the|your)\s+"
                       r"(?:(?:good|great|nice|lovely|quiet)\s+)?(?:day|morning|afternoon|evening|weekend))[.!\s]*",
                       re.I)
_ABOUT = frozenset("on about with for in from at of regarding around".split())
_FINITE = frozenset("that which who is are was were be been has have had will would can could should must may might "
                    "needs need not due overdue late noon midnight despite behind missing or".split())
_DAYS = frozenset("today tonight tomorrow day morning afternoon evening week weekend month monday tuesday wednesday "
                  "thursday friday saturday sunday next later".split())
_CALM = frozenset("quiet calm clear".split())
_FILLER = _CALM | frozenset(
    "a an the this that there there's here it it's its is are all everything everything's looks seems for at right now "
    "yet currently moment really just quick heads up fyi note no rush can wait good fine ok okay".split())
_BEFORE = _FILLER | _DAYS | frozenset("i see you have you've got still".split())
_AFTER = _FILLER | _DAYS | frozenset("on in of to do as with still open left needs need you your attention action or "
                                     "pressing urgent needed required".split())
_TOKEN = re.compile(r"[^\W_]+(?:'[^\W_]+)?")


def only_nothing_needed(text, item) -> bool:
    """Does the model's own ``text`` say nothing but that nothing is urgent, pressing or needed? An empty text (all of
    it was what only code may write) says nothing at all: True. A question, an exception ("nothing else urgent") or any
    clause beside the statement that names the item, gives a day or time, or cannot be placed makes it False: when in
    doubt it is a message. An offer or promise of the model's own that does neither is ignored (the guard removes it:
    only a proposal code has bound counts, and the caller knows that one)."""
    text = " ".join(str(text or "").replace("’", "'").split())
    if not text:
        return True
    title = " ".join((_name(item) or str(item.get("subject") or "")).split()).replace("’", "'").rstrip(".")
    names = _name_words(title)
    if title:   # the item's own title is one word here, whatever it contains
        text = re.sub(r"(?<!\w)" + re.escape(title) + r"(?!\w)", "itemtitle", text, flags=re.I)
        names |= {"itemtitle"}
    if _EXCEPT.search(text):
        return False
    text = _NO_DUE.sub(" ", text)

    def tokens(part):
        return _TOKEN.findall(part.casefold())

    def named(words):
        return any(_name_words(w) & names for w in words)

    label, colon, rest = text.partition(":")   # "Library card: nothing urgent" is about the card, as "... on the card"
    if colon and all(w in ("the", "your") or named([w]) for w in tokens(label)):
        text = rest.strip()

    def filler(words):
        return not named(words) and all(w in _FILLER or (w in _DAYS and _CALM & set(words)) for w in words)

    def can_wait(words):
        for i in range(len(words) - 1):
            if words[i] == "can" and words[i + 1] == "wait":
                head, tail = words[:i], words[i + 2:]
                return (
                    bool(head) and named(head)
                    and all(w in ("a", "an", "the", "this", "that", "your") or named([w]) for w in head)
                    and all(w in _FILLER for w in tail)
                )
        return False

    def statement(clause):
        m = _NOTHING.search(clause)
        if m is None:
            return False
        before, after = tokens(clause[:m.start()]), tokens(clause[m.end():])
        if named(before) or not all(w in _BEFORE for w in before):
            return False
        at = next((i for i, w in enumerate(after) if w in _ABOUT), len(after))
        if named(after[:at]) or not all(w in _AFTER for w in after[:at]):
            return False
        subject = after[at:]
        day = next((i for i, w in enumerate(subject) if w in _DAYS), len(subject))
        return not named(subject[day:]) and not any(
            w in _FINITE or any(c.isdigit() for c in w) or (w.endswith("ed") and not named([w])) for w in subject)

    said = False
    for sentence in _BREAK.split(text):
        own = _promise(sentence) or _lookup(sentence)
        if not own and _QUESTIONS.search(sentence):
            return False
        for clause in [sentence] if own and not _NOTHING.search(sentence) else _CLAUSE.split(sentence):
            words = tokens(clause)
            if own and (_promise(clause) or _lookup(clause)):
                if named(words) or any(w in _DAYS or any(c.isdigit() for c in w) for w in words):
                    return False
                continue
            if _COURTESY.fullmatch(clause) and not named(words):
                continue
            for part in _TURN.split(clause):
                if statement(part):
                    said = True
                elif not (filler(tokens(part)) or can_wait(tokens(part))):
                    return False
    return said


def _supported(sentence, source, today, event_clock, dates, grounded=frozenset(), undated=False):
    # A cue is not a license to invent another time. Keep literal current
    # claims, or the narrow 'today' wording backed by a structured due.
    probe = _NO_DUE.sub(" ", sentence) if undated else sentence
    if not _PRESSURE.search(probe):
        return True
    if grounded and (undated or not _NO_DUE.search(sentence)) and all(
            _key(m.group(0)) in grounded for m in _PRESSURE.finditer(probe)):
        return True
    claim = sentence.casefold().rstrip(".!?")
    if event_clock and claim.endswith(' at ' + event_clock):
        return not _PRESSURE.search(claim.removesuffix(' at ' + event_clock))
    for date in dates:
        if re.search(r'\b(?:due |by )?' + re.escape(date) + '$', claim):
            return not _PRESSURE.search(re.sub(r'\b(?:due |by )?' + re.escape(date) + '$', '', claim))
    if today and re.search(r"\btoday\b", claim):
        return not _PRESSURE.search(re.sub(r"\b(?:due )?today\b", "", claim, count=1))
    if _STALE.search(source):
        return False
    if claim in ("urgent", "asap"):
        return today or bool(_CLOCK.search(source) or re.search(r"\btoday\b", source, re.I))
    return any(claim == s.casefold().rstrip(".!?") for s in _BREAK.split(source))


def review(text, *, item, annotation, action_bound, want_ask, now, suggestion=None, lookup_bound=False, due_at=None):
    """Return (wording, append_when, reason codes). Only the record can ground pressure.

    Keep the source offset on timed dues; neither model flags nor elapsed time
    confer urgency. The caller must use the existing privacy ladder instead of
    a reminder for restricted items and validate all output.

    Bound suggestion (PLAN-R3 T4): ``suggestion`` is a code-built sentence (its
    day and reply line) bound to a checked action. It is never reviewed,
    stripped or replaced: only the model text is, inside the room left for it,
    and the sentence is appended to the result unchanged.

    F8: a sentence offering a web lookup is removed (``unbound_lookup``) unless ``lookup_bound`` (a checked
    ``event_lookup`` goes with this message), the same way an unbound action offer is; an action bound to the message
    does not bind a lookup. "No due date" wording about an undated item, and the time words a calendar record itself
    grounds (``_event_terms``), are not pressure.

    F9: the same holds for a dated task or bill (``_due_terms``: its own due day, due time and ``overdue`` once it
    is), and the ``Reminder:`` fallback names a bill by its payee. ``name_item`` (the judge path calls it after this
    review) rebuilds a result that no longer names its item.

    F13: the ``Reminder:`` fallback writes the due for a person (``_due_text``) as of ``due_at`` (default ``now``).
    """
    limit = _MAX - len(suggestion) - 1 if suggestion else _MAX
    source = _name(item)   # F9: a bill is named by its payee
    due = item.get("due") or item.get("next_due")
    dates, today = [], False
    try:
        parsed = datetime.fromisoformat(due)
        local = parsed.astimezone(now.tzinfo) if parsed.tzinfo else parsed
        days = (local.date() - now.date()).days
        today = days == 0
        if days == 1:
            dates.append('tomorrow')
        if 0 <= days <= 7:
            weekday = local.strftime('%A').lower()
            dates.extend([weekday, f"{weekday}, {local.strftime('%b').lower()} {local.day}"])
    except (TypeError, ValueError, OverflowError):
        due = None
    event_clock = None
    if item.get("source") == "calendar" and not item.get("all_day"):
        try:
            start = datetime.fromisoformat(item.get("start"))
            if start.tzinfo:
                start = start.astimezone(now.tzinfo)
            if start.date() == now.date():
                event_clock = f"{start.hour}:{start.minute:02d}"
                if start.minute == 0:
                    dates.append('at ' + start.strftime('%I %p').lstrip('0').lower() + ' today')
        except (TypeError, ValueError, OverflowError):
            event_clock = None
    stacked = len(_QUESTIONS.findall(text)) > 1 or "⁇" in text
    undated = not (item.get("due") or item.get("next_due") or item.get("deadline"))
    grounded = _event_terms(item, now) or _due_terms(item, now)   # F9: a task's or bill's own due day and time
    codes, keep = [], []
    for sentence in _BREAK.split(text.strip()):
        if not action_bound and _promise(sentence):
            codes.append("unbound_action")
        elif not lookup_bound and _lookup(sentence):
            codes.append("unbound_lookup")
        elif not _supported(sentence, source, today, event_clock, dates, grounded, undated):
            codes.append("pressure")
        elif sentence:
            keep.append(sentence)
    result = " ".join(keep) if codes else text.strip()
    if stacked:
        codes.append("stacked_questions")
        result = ""
    if not result or len(result) > limit:
        codes.append("reminder")
        result, _ = _reminder(source, _due_text(item, due_at or now), limit)
    ask = bool(want_ask) and not stacked and not _QUESTIONS.search(result)
    if want_ask and not ask:
        codes.append("ask_skipped")
    if suggestion:
        result = f"{result} {suggestion}"
    return result, ask, tuple(dict.fromkeys(codes))