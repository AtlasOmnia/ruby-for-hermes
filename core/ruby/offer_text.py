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


def untitled_reminder(item, now, *, clock=True) -> str | None:
    """Issue #28: the code-built reminder for an item without a title: a bill by its payee and due, a leave-by by its
    time, an email (or a check-in promised on one) as a fixed line, because its subject is the sender's. None for
    anything else, and for an item no wording may name. ``clock=False``: no time in it, for a check-in, whose
    wording guard takes a leave-by time for pressure."""
    if item.get("lane") == "work" or item.get("local_only") or item.get("pointer_only"):
        return None
    if item.get("source") == "mail":
        return "An email needs a look."
    if item.get("source") == "commitment" and any(str(r).startswith("mail:") for r in item.get("cited_refs") or ()):
        return "You planned to get back to an email."
    if item.get("event_ref") and item.get("depart_by"):
        if not clock:
            return "Check when you need to leave for your next event."
        try:
            at = datetime.fromisoformat(item["depart_by"]).astimezone(now.tzinfo)
        except (TypeError, ValueError, OverflowError):
            return None
        return f"Leave by {at.hour % 12 or 12}:{at.minute:02d} {'AM' if at.hour < 12 else 'PM'} for your next event."
    text, named = _reminder(_name(item), _due_text(item, now), _MAX) if item.get("source") == "bills" else ("", False)
    return text if named else None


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

    Issue #30: a deadline the cited note or undated task itself states with a full date is not pressure either
    (``stated_deadline``, which decides alone what counts).
    """
    from . import stated_deadline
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
        elif not _supported(sentence, source, today, event_clock, dates, grounded, undated) and not (
                stated_deadline.supports(sentence, item, now.date())):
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


# Every check above reads English. ``recognised_english`` decides whether the model's wording is English at all, so
# that wording those checks cannot read is not trusted (``judge_tick``). One English list, no list per language: common
# words that are distinctly English count for it, other lower-case words count against it, and words that also belong
# to other languages, names, numbers and the records' own titles count neither way. A short English fragment
# ("Cello strings, rosin, tuner.") may hold no common word, but it has no unknown little words either, while other
# languages are full of them ("ich", "que", "het"): a few unknown words need one such sign (or an accent or another
# script) to be refused, ``_FOREIGN_SURE`` do not.
_ENGLISH = frozenset((
    "about above across add added address after afternoon again against aid aim air almost along already although "
    "always and another answer answers any anyone anything apply appointment appointments approve approved are around "
    "ask asked asks at attached attachment aunt away axe back bag bags bat be because beds before beg began begin "
    "begins behind being below beside better between bib bid big bike bill bills bin birthday book booked books both "
    "bottom bought bow boxes boy bread breakfast brings brother brought bud bug bun busy but buy buys by cab call "
    "called calls can can't cancel canceled cancelled cannot car cat change changed changes charge charged check "
    "checked checks child children chore chores church class clean cleaner cleaning clear clinic close closed closes "
    "coffee cold confirm confirmed cop cost costs cot could couple cow cry cub cue cup cut dad day days december "
    "dentist did dig dim dinner dip dishes doctor does dog doing done dot down draft drafts drive drop drop-off "
    "dropped drops dry due during dye each ear earlier early easy eat egg eggs eight either elm empty end ends enough "
    "errand errands evening ever every everyone everything expired expires expiring eye family february feed few fig "
    "file files filing find finds finish finished first five fix fixed flight floor flowers flu fly fog folder follow "
    "follow-up food for forms found four fox free friday friend friends from front gap garage garden gave get gets "
    "gig girl give given gives goes going gone good got grass great groceries guy gym ham hard has have having "
    "heading heads heads-up hello help hen here high him hip his hoe hold holds holiday home hot hour hours house how "
    "husband hut ice if inbox instead into invoice it's its ivy jam january jar jaw jet july june just keep keeps "
    "kept key keys kids kitchen knew know known knows lap laptop large last later laundry lawn lay leave leaves left "
    "leg lesson let lets letter letters lid like liked likes lip lists little loan look looked looks lunch made make "
    "makes many march may maybe meetings midnight might milk missing mom monday money month months mop morning move "
    "moved moves much mud mug mum must my nap near need needed needs neighbor neighbour neither never new next night "
    "nine nobody none noon not nothing now number nut oak october odd off office often oil okay old one only onto "
    "opens order ordered orders other our ours out outstanding overdue owl own pack packed pad paid pair paper papers "
    "paperwork party pay payment payments pays pea peg pen pending people perhaps phone pick pick-up picked picks "
    "pickup picture pictures piece pig pill pit planned please prepare printer probably put puts quick quite rag rake "
    "read reads ready receipt recycling refill reminder reminders renew renewal renews rent repair replace replied "
    "replies reply reports return returned returns review reviews rib right road roof room rug run running runs rye "
    "said same saturday saw say says schedule scheduled second see seen sees sell send sends sent seven several sew "
    "shall she shelf shelves shop short shot should show showing shows shy sign signature signed since sip sister "
    "sitting sky small snow sold some someone something sometimes soon sorry soy spy started starts store street "
    "stuff submit submitted such sun sunday sunny supplies sure take taken takes tap task tasks taxes tea tell tells "
    "ten than thank thanks that the their theirs them then there these they thin thing things think thinks third this "
    "those though thought thread three through thursday tie time times to today toe together told tomorrow tonight "
    "too took tow toward towards toy trash travel trip try tub tuesday tug turn two uncle unfinished unpaid unread "
    "until up upcoming updated upon use very visit vow wait waiting waits walk wanted wants wash washed watering wax "
    "weather wednesday weeks were wet what when where whether which while who whole whom whose why wife wifi wig "
    "window windy with within without won work worked working works worse would write writes written wrong wrote yam "
    "yard year years yes yesterday yet you your yours zip zoo").split())
_SHARED = frozenset((
    "a account act all also am an ant application april arm arrive arts as ash august bad ban bank bar bay bed bee "
    "been best bet bit boot box bring budget bus cap code come dan date dates deadline den der des die dies do door "
    "eens elf email even fan fast fat fee fees form full gas general gift go gum had half hand hat he her hotel i "
    "important in inn is item items job kind kit late list log long lot low mad mail man map mat material me meeting "
    "men message messages mine minutes moment more name net no normal note notes november of on once online open or "
    "over page pan park part person photo photos pie pin place plan plant plants post pot prep price pro pub public "
    "question questions rain ran rat rather raw real report rest ring rod row sad sale school september set side sit "
    "six ski slot slots so son spa stand start still stop stops sum tab table tag tax taxi team test text texts "
    "ticket tickets tin tip top tot total tour train under update us van vast vet via video want war warm was water "
    "we week weekend wild will win winter").split())
_ENGLISH_FORM = re.compile(r"(?:.{2}ing|.{3}ed|.{3}ly|'(?:s|ll|re|ve|d|m|t))$")
_LETTERS = re.compile(r"[^\W\d_]+(?:'[^\W\d_]+)*(?!\w)")
_OTHER_SCRIPT = re.compile(r"[^\W\d_A-Za-z\u00aa\u00ba\u00c0-\u024f\u1e00-\u1eff]")
_SEGMENT = re.compile(r"(?<=[.!?])\s+|[。！？؟\r\n]+|\s*[—–;:()（）؛،,、]\s*|\s-\s")
_ACCENT = re.compile(r"[^\W\d_A-Za-z]")
_FOREIGN_MIN = 3        # this many words against, before a segment (or the whole text) can be refused
_FOREIGN_SURE = 6
_ENGLISH_SHARE = 0.25   # ... and fewer than this share of its counted words are English


def recognised_english(text, item, records=()) -> bool:
    """Can the model's ``text`` be read as English? False when any segment of it, or all of it together, has at least
    ``_FOREIGN_MIN`` words that are not known English and hardly any that are. Titles of the shown records may be in
    any language. A text with too few words to tell is True (it is treated as before)."""
    text = " ".join(str(text or "").replace("’", "'").split())
    fields = ("title", "subject", "payee", "location")
    titles = {" ".join(str(rec.get(key) or "").replace("’", "'").split())
              for rec in (item, *records) for key in fields}
    for title in sorted(titles, key=len, reverse=True):
        if len(title) >= 4:
            text = re.sub(r"(?<!\w)" + re.escape(title) + r"(?!\w)", " ", text, flags=re.I)
    own = {w for key in fields for w in _LETTERS.findall(str(item.get(key) or "").replace("’", "'").casefold())
           if len(w) > 3}

    def count(segment):
        words = _LETTERS.findall(segment)
        capitals = sum(w[0].isupper() for w in words)
        english = against = names = signs = 0
        for n, word in enumerate(words):
            low, other = word.casefold(), len(_OTHER_SCRIPT.findall(word))
            if word == "I" or low in _ENGLISH or _ENGLISH_FORM.search(low):
                english += 1
            elif (len(low) < 2 and not other) or low in _SHARED or low in own:   # vowel signs split some scripts
                continue
            elif other:   # another script, perhaps without spaces: about two characters a word
                against += (other + 1) // 2
                signs += 1
            elif n and word[0].isupper() and capitals * 2 <= len(words):
                names += 1
            else:
                against += 1
                signs += len(word) <= 3 or "'" in word[:3] or bool(_ACCENT.search(word.replace("'", "")))
        against += segment.count("¿") + segment.count("¡")
        if not english and against > 1:   # with no English word around them, capitalised words are not just names
            against += names
        return english, against, signs

    counts = [count(segment) for segment in _SEGMENT.split(text)]
    counts.append(tuple(map(sum, zip(*counts))))
    return not any(against >= (_FOREIGN_MIN if signs else _FOREIGN_SURE)
                   and english < _ENGLISH_SHARE * (english + against) for english, against, signs in counts)
