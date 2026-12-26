"""Day retrieve lane: conservative task -> event evidence links over one admitted synthetic snapshot.

``links(snapshot)`` maps every currently eligible open task (``start <= now``, overdue included) to
``{'reason': 'reference'|'similarity'|'ambiguous'|'none', 'event': event_id or None}``.

Pure and stdlib-only: no disk, clock, network, model or other-lane import. Reads the caller's dicts without
mutating them, returns only ids and fixed reason labels (never title text), and is independent of item order.
A link is evidence that one event may be context for the task; it never confirms, settles or closes anything.
Cancelled events stay eligible as evidence. The parent owns validation, freshness, rendering and retraction;
this module only rejects snapshots outside the frozen ABI shape with ``ValueError``.

Matching, per task (only events of the same owner are considered):
1. Reference: titles share a normalized reference code (a token mixing letters and digits, e.g. ``ab-12`` ==
   ``AB12``; clock times, dates, units, ordinals, quarters and versions are not codes). Exactly one
   code-sharing event with timing support -> ``reference``. Code-sharing events that tie, or that all lack
   timing support, are conflicting evidence -> ``ambiguous`` (no fallback to similarity).
2. Similarity: shared distinguishing terms (lowercased words of 3+ letters, simple plural folding, minus a
   generic function/scheduling stoplist and minus terms present in at least 3 and over a third of the event
   titles). An event qualifies with >= 2 shared terms covering >= half of the shorter title's terms and timing
   support. An event whose codes all differ from the task's codes is vetoed; a vetoed qualifier makes the task
   ``ambiguous``. With several qualifiers, one is chosen only if its shared terms strictly contain every
   other qualifier's; otherwise ``ambiguous``.
3. Timing support: the event interval ``[start, end)`` touches the task window ``[start, deadline]``.
4. Reuse: an event claimed by more than one open task (eligible or not yet eligible) stays only with a sole
   reference-level claimant; every other claimant becomes ``ambiguous``.
Anything else is ``none``.
"""
import math
import re

__all__ = ("links",)

MAX_ITEMS = 64
MAX_HORIZON = 86400
_ITEM_KEYS = frozenset(("id", "kind", "title", "status", "start", "end", "minutes", "rev", "owner"))
_KINDS = frozenset(("task", "event", "interest", "resource"))
_ID = re.compile(r"[a-z0-9_]{1,32}\Z")
_TOKEN = re.compile(r"#?[A-Za-z0-9]+(?:[-_./][A-Za-z0-9]+)*")
_WORD = re.compile(r"[a-z]+")
_MONTH = r"(?:JAN|FEB|MAR|APR|MAY|JUN|JUL|AUG|SEP|SEPT|OCT|NOV|DEC)"
_NOT_CODE = re.compile(
    r"\d+(?:AM|PM|H|HR|HRS|M|MIN|MINS|S|SEC|D|W|K|X|ST|ND|RD|TH)"
    r"|(?:Q|H|FY|CY|V|W|WK)\d+|Q\dFY\d+|\d+ON\d+"
    r"|" + _MONTH + r"\d{1,4}|\d{1,2}" + _MONTH + r"\d{0,4}")
_GENERIC = frozenset("""
a an the and or but nor of for to in on at by with from into onto about over under via per vs re fw fwd
my our your their his her its we you me us it this that these those there here what when where which who
is are be been was were will would can could should shall may might must do does did done not no yes
up out off new old next last all any each some more most get got make made set go need needs please
asap today tomorrow tonight yesterday week weeks weekly daily monthly yearly annual day days morning
afternoon evening night noon hour hours minute minutes time times monday tuesday wednesday thursday
friday saturday sunday january february march april june july august september october november december
meeting meetings meet call calls sync chat check checkin review reviews prep prepare draft send email
emails reply follow followup update updates note notes task tasks todo item items thing things work
session sessions quick final first second third plan plans discuss discussion talk catch catchup touch
base agenda event events appointment reminder team group before after during again also just
""".split())


def _int(value):
    return type(value) is int


def _check(snapshot):
    if type(snapshot) is not dict or set(snapshot) != {"now", "until", "items"}:
        raise ValueError("snapshot must be exactly {now, until, items}")
    now, until, items = snapshot["now"], snapshot["until"], snapshot["items"]
    if not (_int(now) and _int(until) and now < until <= now + MAX_HORIZON):
        raise ValueError("snapshot horizon out of contract")
    if type(items) is not list or len(items) > MAX_ITEMS:
        raise ValueError("snapshot items out of contract")
    seen = set()
    for item in items:
        if type(item) is not dict or set(item) != _ITEM_KEYS or item["kind"] not in _KINDS:
            raise ValueError("item shape out of contract")
        if type(item["id"]) is not str or not _ID.match(item["id"]) or item["id"] in seen:
            raise ValueError("item id out of contract")
        if type(item["title"]) is not str or not (_int(item["start"]) and _int(item["end"])):
            raise ValueError("item fields out of contract")
        seen.add(item["id"])


def _codes(title):
    out = set()
    for raw in _TOKEN.findall(title):
        parts = re.split(r"[-_./]", raw.lstrip("#").upper())
        # Reject temporal expressions as a whole. Never strip internal
        # segments: INV-77-Q3 and INV-77-Q4 must remain different keys.
        clock = any(re.fullmatch(r"\d{1,2}[HT]\d{2}M?|\d+Z|\d{1,2}[AP](?:M(?:[A-Z]{2,4})?)?", p)
                    for p in parts)
        named = {"NOON", "MIDNIGHT", "ISH", "AM", "PM", "MON", "TUE", "WED", "THU", "FRI", "SAT", "SUN",
                 "MONDAY", "TUESDAY", "WEDNESDAY", "THURSDAY", "FRIDAY", "SATURDAY", "SUNDAY",
                 "UTC", "GMT", "EST", "EDT", "ET", "CST", "CDT", "CT", "MST", "MDT", "MT", "PST", "PDT", "PT"}
        if (clock or not raw.startswith('#')) and all(
                part.isdigit() or _NOT_CODE.fullmatch(part) or (clock and
                (part in named or re.fullmatch(r"\d{1,2}[HT]\d{2}M?|\d+Z|\d{1,2}[AP](?:M(?:[A-Z]{2,4})?)?",part)))
                for part in parts):
            continue
        norm = re.sub(r"[^A-Za-z0-9]", "", raw).upper()
        if raw.startswith("#") and norm.isdigit() and len(norm) >= 2:
            out.add("#" + norm)
        elif (len(norm) >= 3 and any(c.isdigit() for c in norm) and any(c.isalpha() for c in norm)
              and not _NOT_CODE.fullmatch(norm)):
            out.add(norm)
    return frozenset(out)


def _fold(word):
    if len(word) > 4 and word.endswith("ies"):
        return word[:-3] + "y"
    if len(word) > 3 and word.endswith("s") and not word.endswith("ss"):
        return word[:-1]
    return word


def _terms(title):
    # Words with digits are codes or time/date tokens, never lexical terms.
    words = (w for w in re.split(r"[^a-z0-9]+", title.lower()) if w and _WORD.fullmatch(w))
    return frozenset(_fold(w) for w in words if len(w) >= 3 and w not in _GENERIC and _fold(w) not in _GENERIC)


def _timed(task, event):
    return event["start"] <= task["end"] and event["end"] > task["start"]


def _match(task, events, generic):
    """Return (reason, event_id) for one task before the cross-task reuse check."""
    t_codes, t_terms = _codes(task["title"]), _terms(task["title"]) - generic
    if t_codes:
        coded = [e for e in events if t_codes & e["codes"]]
        if coded:
            timed = [e for e in coded if _timed(task, e)]
            return ("reference", timed[0]["id"]) if len(timed) == 1 else ("ambiguous", None)
    qualifiers, vetoed = [], False
    for e in events:
        shared = t_terms & e["terms"]
        smaller = min(len(t_terms), len(e["terms"]))
        if len(shared) < 2 or 2 * len(shared) < smaller or not _timed(task, e):
            continue
        if t_codes and e["codes"]:
            vetoed = True  # competing codes: same words, different reference
            continue
        qualifiers.append((shared, e["id"]))
    if vetoed:
        return ("ambiguous", None)
    if not qualifiers:
        return ("none", None)
    qualifiers.sort(key=lambda q: (-len(q[0]), q[1]))
    best = qualifiers[0][0]
    if all(other < best for other, _ in qualifiers[1:]):
        return ("similarity", qualifiers[0][1])
    return ("ambiguous", None)


def links(snapshot):
    """Map each eligible open task id to {'reason', 'event'}; see module docstring for the rules."""
    _check(snapshot)
    now = snapshot["now"]
    items = sorted(snapshot["items"], key=lambda i: i["id"])
    events = [{"id": i["id"], "owner": i["owner"], "start": i["start"], "end": i["end"],
               "codes": _codes(i["title"]), "terms": _terms(i["title"])}
              for i in items if i["kind"] == "event" and i["status"] in ("active", "cancelled")]
    df = {}
    for e in events:
        for term in e["terms"]:
            df[term] = df.get(term, 0) + 1
    floor = max(3, math.floor(len(events) / 3) + 1)
    generic = frozenset(t for t, n in df.items() if n >= floor)
    events = [dict(e, terms=e["terms"] - generic) for e in events]

    open_tasks = [i for i in items if i["kind"] == "task" and i["status"] == "open"]
    found = {t["id"]: _match(t, [e for e in events if e["owner"] == t["owner"]], generic) for t in open_tasks}

    claims = {}
    for tid, (reason, eid) in found.items():
        if eid is not None:
            claims.setdefault(eid, []).append((tid, reason))
    for eid, claimants in claims.items():
        if len(claimants) < 2:
            continue
        refs = [tid for tid, reason in claimants if reason == "reference"]
        for tid, _ in claimants:
            if not (len(refs) == 1 and tid == refs[0]):
                found[tid] = ("ambiguous", None)

    return {t["id"]: {"reason": found[t["id"]][0], "event": found[t["id"]][1]}
            for t in open_tasks if t["start"] <= now}
