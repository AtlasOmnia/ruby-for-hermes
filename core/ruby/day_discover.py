"""Pure discovery of interest-to-resource leads over one admitted synthetic day snapshot.

``discover(snapshot, gaps, freed)`` returns up to three distinct, non-overlapping leads
``{'interest', 'resource', 'start', 'end', 'reason'}`` pairing a current explicit interest with an
independently named, available local resource. It is evidence only: it never writes, schedules, sends,
looks anything up or generates facts, and it returns ids and integers, never record text.

Conservative by construction (abstain when unsure):
- An interest counts only when it is ``explicit`` and current (``start <= now < end``), carries no
  negation/disowning, uncertainty or third-party wording, has no duplicate among other current interests,
  and is not contradicted by a withdrawn or negated/uncertain statement on the same topic.
- A pair matches only on strong lexical overlap of content terms: at least two shared distinguishing
  terms covering at least two thirds of the interest's terms, after removing function words, generic
  format/request words and terms present in more than half of the snapshot's current resources.
  Competing reference codes (both titles carry codes, none shared) veto the pair.
- A pair is dropped when an open task already covers the interest or the resource.
- Placement fits the resource duration inside the given gaps minus every active event, the resource
  window, the interest window and ``[now, until)``; a fit wholly inside a freed window wins and is the only
  case labelled ``new_window``. Leads never overlap and each interest/resource is used at most once.
The result does not depend on input order. Inputs are never mutated.
"""
import re
from fractions import Fraction

__all__ = ["discover"]

MAX_LEADS = 3
_MAX_ITEMS = 64
_MAX_WINDOWS = 256
_STATUSES = {"task": {"open", "done", "dropped"}, "event": {"active", "cancelled"},
             "interest": {"explicit", "withdrawn"}, "resource": {"available", "withdrawn"}}
_ITEM_KEYS = frozenset("id kind title status start end minutes rev owner".split())
_ID = re.compile(r"[a-z0-9_]{1,32}")
_WORD = re.compile(r"[^\W_]+(?:['-][^\W_]+)*")

# Grammar-level cues only; no topic vocabulary.
_NEGATION = frozenset("""not no never nor none cannot cant dont doesnt didnt wont isnt arent wasnt without anymore
stop stops stopped stopping quit quitting avoid avoiding dislike dislikes hate hates decline declined
unsubscribe instead""".split())
_NEGATION_PHRASES = (("no", "longer"), ("used", "to"), ("rather", "not"), ("tired", "of"), ("done", "with"),
                     ("over", "it"), ("gave", "up"), ("give", "up"))
_UNCERTAIN = frozenset("""maybe might perhaps possibly probably unsure undecided someday sometime considering
wondering whether if unless tentative tbd""".split())
_THIRD = frozenset("he she they him her his hers their theirs them someone somebody".split())
_THIRD_PHRASES = (("for", "my"), ("for", "our"), ("on", "behalf"))
_TIME_POSSESSIVE = frozenset("today tomorrow tonight week weekend month year day night morning evening season".split())

_STOP = frozenset("""a an and are as at be been being by can could do does doing for from get getting go going got
has have i im in into is it its just me more most my of on or our out so some than that the then this to too try
trying up us want wants wanted we what when where which who why will with would you your about again also any
anything something around back best better big each every few find good great lot lots many much near nearby
new next nice now old one other own really same see set start started still such take thing things way well very
like love enjoy enjoying keen curious interest interested interests learn learning explore exploring discover
practice practise class classes session sessions course workshop event events group meetup meeting open free
local available resource resources guide intro introduction beginner beginners basics time times day today
tomorrow week weekend morning afternoon evening night hour hours minute minutes am pm""".split())


def _require(condition):
    if not condition:
        raise ValueError("invalid discovery input")


def _int(value):
    return type(value) is int


def _validate(snapshot):
    _require(type(snapshot) is dict and snapshot.keys() == {"now", "until", "items"})
    now, until, items = snapshot["now"], snapshot["until"], snapshot["items"]
    _require(_int(now) and _int(until) and now < until <= now + 86400)
    _require(type(items) is list and len(items) <= _MAX_ITEMS)
    seen, owners = set(), set()
    for it in items:
        _require(type(it) is dict and it.keys() == _ITEM_KEYS)
        _require(type(it["id"]) is str and _ID.fullmatch(it["id"]) and it["id"] not in seen)
        seen.add(it["id"])
        _require(it["kind"] in _STATUSES and it["status"] in _STATUSES[it["kind"]])
        title = it["title"]
        _require(type(title) is str and 1 <= len(title) <= 160 and title.isprintable())
        _require(_int(it["start"]) and _int(it["end"]) and it["start"] < it["end"])
        minutes = it["minutes"]
        if it["kind"] in ("task", "resource"):
            _require(_int(minutes) and 1 <= minutes <= 480)
        else:
            _require(_int(minutes) and minutes == 0)
        _require(_int(it["rev"]) and it["rev"] > 0)
        _require(type(it["owner"]) is str and it["owner"])
        owners.add(it["owner"])
    _require(len(owners) <= 1)
    return now, until, items


def _windows(value):
    _require(type(value) is list and len(value) <= _MAX_WINDOWS)
    out = []
    for w in value:
        _require(type(w) in (list, tuple) and len(w) == 2 and _int(w[0]) and _int(w[1]) and w[0] < w[1])
        out.append((w[0], w[1]))
    return out


def _normalize(windows, lo, hi):
    """Sorted, merged half-open windows clipped to [lo, hi)."""
    merged = []
    for s, e in sorted((max(s, lo), min(e, hi)) for s, e in windows):
        if s >= e:
            continue
        if merged and s <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], e))
        else:
            merged.append((s, e))
    return merged


def _subtract(windows, blocks):
    out = []
    for s, e in windows:
        cur = s
        for bs, be in blocks:
            if be <= cur or bs >= e:
                continue
            if bs > cur:
                out.append((cur, bs))
            cur = max(cur, be)
        if cur < e:
            out.append((cur, e))
    return out


def _intersect(a, b):
    out = []
    for s, e in a:
        for t, u in b:
            lo, hi = max(s, t), min(e, u)
            if lo < hi:
                out.append((lo, hi))
    return sorted(out)


def _words(title):
    return _WORD.findall(title.casefold().replace("\u2019", "'"))


def _stem(word):
    if word.endswith("ies") and len(word) > 4:
        word = word[:-3] + "y"
    elif word.endswith("sses"):
        word = word[:-2]
    elif word.endswith("s") and not word.endswith(("ss", "us", "is")) and len(word) > 3:
        word = word[:-1]
    for suffix in ("ing", "ed"):
        root = word[:-len(suffix)]
        if word.endswith(suffix) and len(root) >= 3 and re.search(r"[aeiouy]", root):
            word = root
            break
    if word.endswith("e") and len(word) >= 4:
        word = word[:-1]
    return word


def _terms(title):
    """Content terms and reference codes (letters+digits) of one title."""
    terms, codes = set(), set()
    for raw in _words(title):
        for part in re.split(r"['-]", raw):
            if not part or part in _STOP or part.isdigit():
                continue
            if any(ch.isdigit() for ch in part):
                codes.add(part)
                terms.add(part)
                continue
            stem = _stem(part)
            if len(stem) >= 3 and stem not in _STOP:
                terms.add(stem)
    return terms, codes


def _cues(title):
    """(negated, uncertain, third_party) from grammar-level wording."""
    words = _words(title)
    flat = [w.replace("'", "") for w in words]
    pairs = set(zip(flat, flat[1:]))
    negated = any(w in _NEGATION or w.endswith("n't") for w in words + flat) or any(
        p in pairs for p in _NEGATION_PHRASES)
    uncertain = "?" in title or any(w in _UNCERTAIN for w in flat) or ("not", "sure") in pairs
    third = any(w in _THIRD for w in flat) or any(p in pairs for p in _THIRD_PHRASES) or any(
        w.endswith("'s") and w[:-2] not in _TIME_POSSESSIVE for w in words)
    third = third or any(w in flat for w in ("wants", "likes", "needs", "prefers"))
    return negated, uncertain, third


def _related(a, b):
    shared = len(a & b)
    return shared >= 2 and 3 * shared >= 2 * min(len(a), len(b))


def _fit(windows, lo, hi, duration):
    for s, e in windows:
        start = max(s, lo)
        if start + duration <= min(e, hi):
            return start
    return None


def discover(snapshot, gaps, freed):
    now, until, items = _validate(snapshot)
    gaps, freed = _windows(gaps), _windows(freed)

    terms = {it["id"]: _terms(it["title"]) for it in items}
    cues = {it["id"]: _cues(it["title"]) for it in items}
    by_kind = {k: sorted((it for it in items if it["kind"] == k), key=lambda it: it["id"]) for k in _STATUSES}

    # Interests: current explicit, clean wording; vetoed by duplicates and contradicting statements.
    positive, vetoes = [], []
    for it in by_kind["interest"]:
        negated, uncertain, third = cues[it["id"]]
        if it["status"] == "withdrawn":
            vetoes.append(it)
        elif it["end"] > now and (negated or uncertain):
            vetoes.append(it)
        elif it["start"] <= now < it["end"] and not third and not negated and not uncertain:
            positive.append(it)
    interests = []
    for it in positive:
        mine = terms[it["id"]][0]
        if len(mine) < 2:
            continue
        if any(o is not it and _related(mine, terms[o["id"]][0]) for o in positive):
            continue  # duplicate statement: unclear which is current
        if any(_related(mine, terms[v["id"]][0]) for v in vetoes):
            continue  # contradicted by a withdrawal, negation or uncertain statement
        interests.append(it)

    # Resources: available, still open within the horizon, clean wording.
    resources = [r for r in by_kind["resource"] if r["status"] == "available" and r["end"] > now
                 and r["start"] < until and not any(cues[r["id"]][:2])]
    generic = set()
    if len(resources) >= 3:
        counts = {}
        for r in resources:
            for t in terms[r["id"]][0]:
                counts[t] = counts.get(t, 0) + 1
        generic = {t for t, n in counts.items() if 2 * n > len(resources)}
    open_tasks = [terms[t["id"]][0] for t in by_kind["task"] if t["status"] == "open"]

    open_tasks.extend(terms[e["id"]][0] for e in by_kind["event"]
                      if e["status"] == "active" and e["end"] > now)
    pairs = []
    for i in interests:
        it_terms, it_codes = terms[i["id"]]
        it_terms = it_terms - generic
        if len(it_terms) < 2 or any(_related(it_terms, t) for t in open_tasks):
            continue
        for r in resources:
            r_terms, r_codes = terms[r["id"]]
            if it_codes and r_codes and not it_codes & r_codes:
                continue  # competing reference codes
            shared = it_terms & (r_terms - generic)
            if len(shared) < 2 or 3 * len(shared) < 2 * len(it_terms):
                continue
            if any(_related(r_terms, t) for t in open_tasks):
                continue
            lo, hi = max(now, i["start"], r["start"]), min(until, i["end"], r["end"])
            if lo + r["minutes"] * 60 <= hi:
                pairs.append((i["id"], r["id"], lo, hi, r["minutes"] * 60,
                              len(shared), Fraction(len(shared), len(it_terms))))

    busy = _normalize([(e["start"], e["end"]) for e in by_kind["event"] if e["status"] == "active"], now, until)
    free = _subtract(_normalize(gaps, now, until), busy)
    leads, used_i, used_r = [], set(), set()
    while len(leads) < MAX_LEADS:
        taken = _normalize([(x["start"], x["end"]) for x in leads], now, until)
        avail = _subtract(free, taken)
        released = _intersect(_normalize(freed, now, until), avail)
        best = None
        for iid, rid, lo, hi, duration, shared, cover in pairs:
            if iid in used_i or rid in used_r:
                continue
            start, reason = _fit(released, lo, hi, duration), "new_window"
            if start is None:
                start, reason = _fit(avail, lo, hi, duration), "available"
            if start is None:
                continue
            key = (reason != "new_window", -shared, -cover, start, iid, rid)
            if best is None or key < best[0]:
                best = (key, {"interest": iid, "resource": rid, "start": start, "end": start + duration,
                              "reason": reason})
        if best is None:
            break
        leads.append(best[1])
        used_i.add(best[1]["interest"])
        used_r.add(best[1]["resource"])
    return leads