"""Does a later message of the person say that an earlier open item is done or given up? (issue #36)

The scan's model proposes; this module decides, from the words alone. A wrong close silently loses something the person
still wants, so this is an allow-list: a sentence counts only when every word in it is understood, as one of a few plain
statements about exactly the item ("I booked the plumber", "the plumber has been booked", "never mind the plumber"). A
plan, a wish, a question, a doubt, a quote, another person's doing, a different plumber or an unknown word makes it not
understood, and the item stays open. English only: other languages settle nothing.

- **The item** must be something to do: "(Wants to) <verb> <object>". Its verb decides which statement completes it
  (a plumber who is booked is not a plumber who is paid).
- **Every word of the item must be said**, and no word may be added. In the conversation the item came from, words after
  "for / in / at / on / from" may be missing ("the plumber is booked" for "book a plumber for the kitchen"), except names,
  numbers and days, and never for a call or a message, where they are the point.
- **One item only**: when another open item could be meant as well, nothing is settled. Items with the same words and the
  same date are one item said twice.
- **What follows** must be understood too: after a "done" only one plain request about an everyday subject may follow,
  after a "dropped" nothing ("never mind the report, open the budget" may only change the subject). A later message about
  the item that is not understood keeps it open, and so does the next message of the conversation unless it asks for
  something else (:func:`taken_back`). After a message that asks for a text ("translate my next message") nothing counts.
- **All of it**: "some", or "a" where the item says "the", may be a part of it or another one.

Pure: no I/O, no clock, no stored state. Nothing here is logged.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

MAX_MESSAGE_CHARS = 600   # a longer message is mostly pasted text, and may be cut off by the scan's own cap

_BOOK = {"book", "schedule", "arrange", "reserve"}
_BUY = {"buy", "purchase", "get"}
_IRREGULAR = {
    "buy": "bought", "get": "got gotten", "pay": "paid", "send": "sent", "find": "found", "sell": "sold", "make": "made",
    "write": "wrote written", "choose": "chose chosen", "pick": "picked", "take": "took taken", "bring": "brought",
    "build": "built", "do": "did done", "ring": "rang", "tell": "told", "give": "gave given", "meet": "met", "hold": "held",
    "cancel": "cancelled canceled", "leave": "left", "draw": "drew drawn", "hang": "hung", "lend": "lent",
    "read": "read", "set": "set", "put": "put", "cut": "cut", "shut": "shut", "let": "let",
}
# What else completes a verb.
_ALSO = {
    "buy": "purchased got", "get": "bought purchased", "purchase": "bought got", "order": "bought",
    "find": "booked hired bought", "call": "phoned rang", "phone": "called rang", "ring": "called phoned",
    "send": "emailed mailed submitted", "submit": "sent filed", "file": "submitted", "fix": "repaired mended",
    "repair": "fixed mended", "mend": "fixed repaired", "finish": "completed done", "complete": "finished done",
    "write": "finished completed done", "prepare": "finished completed done", "pick": "collected", "collect": "picked",
}
_PROCESS = set("look search think consider try work plan keep continue start begin want need see avoid stop watch track "
               "monitor remember learn practice practise be discuss decide compare research explore check know have ask "
               "save wait hope help use go like prefer hate love".split())   # nothing that is ever simply done
_ONGOING = {"more", "less", "fewer", "better"}       # "get more sleep" is not over after one night
_MEDICINE = set("medication medications medicine medicines meds pill pills tablet tablets vitamin vitamins supplement "
                "supplements".split())
_TALK = set("call phone ring email text message send tell write reply answer contact give".split())
_TURNED = set("cancel return sell remove delete end leave close quit".split())   # not wanting the thing is the reason
_WANTED = _BOOK | _BUY | {"order", "hire", "find", "rent"}            # giving up the thing gives up the item
_CHOSEN = _BUY | {"find", "rent", "choose", "pick"}
_SORTABLE = _BOOK | {"hire", "rent", "fix", "repair", "renew", "pay", "cancel"}     # "the plumber is sorted"
_THINGS = _BOOK | _BUY | {"order", "renew", "fix", "repair", "submit", "sell", "finish", "install", "return"}
#   ^ "plumber booked": the word in front cannot be the one who did it ("the plumber called" is not "I called him")
_APPOINTMENT = {"appointment", "booking", "reservation"}

_ARTICLES = {"the", "a", "an", "my", "our", "some", "new"}
_THIS_ONE = {"the", "my", "our"}
_PREPS = {"for", "of", "to", "at", "in", "from", "with", "about", "on"}
_TAIL = {"for", "in", "at", "on", "from"}
_WHO = {"i", "we"}
_DAYS = "monday tuesday wednesday thursday friday saturday sunday".split()
_MONTHS = ("january february march april may june july august september october november december").split()
_LEAD = [p.split() for p in ("just so you know", "good news", "quick update", "by the way", "thank you", "ok", "okay",
                             "hey", "hi", "hello", "btw", "fyi", "update", "great", "yes", "yep", "yeah", "thanks", "so",
                             "done", "also", "and", "finally", "at last")]
_END = [p.split() for p in ("by the way", "thank you", "at last", "btw", "thanks")]
_PAST = [p.split() for p in ("earlier today", "this morning", "this afternoon", "this evening", "last night", "today",
                             "yesterday", "earlier")]
_NO_MORE = [p.split() for p in ("any more", "any longer", "after all", "anymore")]
_ADVERBS = {"already", "just", "finally", "now", "also"}
_GENERIC = {"sorted", "handled"}
_GENERIC_WITH = [p.split() for p in ("sorted out", "taken care of", "dealt with")]
_DID_GENERIC = [p.split() for p in ("sorted out", "took care of", "dealt with", "sorted", "handled")]

# What may follow a statement in the same message: one request or question made only of these words, at least one of the
# first ("Could you find a cafe near the office?"). "Can you check my account" may well be about the bill just paid.
_ELSEWHERE = set("calendar agenda weather forecast temperature news headlines sport sports score scores recipe recipes "
                 "breakfast lunch dinner cafe cafes restaurant restaurants film films movie movies song songs music playlist "
                 "podcast podcasts museum museums hike hikes".split())
_FILLER = set("me i my our the a an some any for on at in to of near nearby around here is are 's like good nice today "
              "tomorrow tonight this next week weekend month morning afternoon evening night office home station up "
              "please".split()) | set(_DAYS) | set(_MONTHS)
_ASKED = "add check find give list look open play put read remind search set show start suggest"
_REQUEST = re.compile(rf"(?:(?:(?:can|could|would|will) you (?:please )?|please )(?:{_ASKED.replace(' ', '|')})|"
                      r"(?:show|give|find|read|remind) me|(?:add|find|open|play|show) (?:a|an|the|my|our))\b"
                      r"([^.!?\n]+)[.!?\s]*$")
_QUESTION = re.compile(r"(?:what|where|which|who|how)\b([^.!?\n]+)[?\s]*$")
# The person's next message in the conversation may be any such request or question, but with none of these in it.
_JOINED = re.compile(r"[,;:–—]|\s-|\b(?:and|then|because|since|as|so|while)\b")   # a second part, not read
DOUBT = set("no not never nope wait actually but kidding joking joke jk wrong instead oops sorry correction maybe might "
            "should would could if unless until undo undid still again right true correct think thought hope wish guess "
            "suppose seems draft write rewrite reword translate translation proofread grammar spelling sentence phrase "
            "paragraph say says saying said tell reply quote example pretend imagine story fiction poem test only when "
            "once after before except although though however yet almost nearly fail fails failed failing broke broken "
            "fell through another other different else rebook reschedule rescheduled need needs forget tried try least "
            "lie lied false mistake mistaken error unsure sure doubt really subject cannot hold ignore according theory "
            "apparently supposedly more better cheaper new replace replacement alternative one ones somebody someone anyone "
            "half rest remaining second part missing lost late refund refunded money bounced declined dispute complain "
            "complaint resend redo why whether happened mess problem status cancel cancelled canceled".split())
_BACK = set("it this that these those he she they him her them there its his their".split())   # "The bank sent it back."
_CORRECTION = {"no", "nope", "wait", "actually", "sorry", "oops", "correction", "scratch", "kidding", "not", "undo"}

# The next message may be a text to work on or to send, not news.
_TEXT_NEXT = re.compile(r"\b(?:translat\w*|re-?writ\w*|re-?word\w*|re-?phras\w*|paraphras\w*|proof-?read\w*|grammar|spelling|"
                        r"sentences?|phrases?|paragraphs?|messages?|texts?|e-?mails?|mail|letter|notes?|draft\w*|wording|"
                        r"captions?|dictat\w*|transcri\w*|repl(?:y|ies)|paste\w*|forward\w*|quot\w*|write|wrote|formal\w*|"
                        r"sounds?|next (?:line|thing|one)|what i (?:say|send|type|write|tell)|repeat|pretend|story|role-?play)\b")

_CLOCK = re.compile(r"^\d{1,2}(:\d{2})?(am|pm)?$")
_WORD = re.compile(r"\d{1,2}:\d{2}(?:am|pm)?|[^\W_]+|'s\b")
_ODD = re.compile(r"[^\w\s',;:&\-–—✅✔️👍🎉]|_|(?<!\w)'|'(?!\w)")     # quotes, brackets, code, other signs
_SENTENCE = re.compile(r"([^.!?\n]+)([.!?\n]*)")
_DATE = (r"(?:the|end|of|next|this|week|weekend|month|year|today|tomorrow|tonight|noon|midnight|\d[\w:]*|"
         + "|".join(_DAYS + _MONTHS) + r")")
_DUE_TAIL = re.compile(rf"\b(?:due|by|before|until|no later than)\b(?:\s+(?:on\s+)?{_DATE}\b)+")
_SOON = re.compile(r"\b(?:(?<!for )(?<!on )(?:today|tomorrow|tonight)|soon|asap|(?<!for )this (?:week|weekend|month)|"
                   r"(?<!for )next (?:week|weekend))\b")
_WHO_PREFIX = re.compile(r"^(?:the )?(?:user|person|owner|assistant|they|he|she|i|we)\s+(?=\w)")
_PREFIX = set("wants want wanted needs need would like likes to plans plan planning is are intends will must should still "
              "also promised agreed has going".split())
_SHORT = (("n't", " not"), ("i've", "i have"), ("we've", "we have"), ("i'm", "i am"), ("we're", "we are"))


def _plain(text: str) -> str:
    t = text.replace("’", "'").casefold()
    t = t.replace("won't", "will not").replace("can't", "cannot")
    for short, full in _SHORT:
        t = t.replace(short, full)
    return t


def _words(text: str) -> list[str]:
    return _WORD.findall(text)


def _stem(w: str) -> str:
    if len(w) > 4 and w.endswith("ies"):
        return w[:-3] + "y"
    return w[:-1] if len(w) > 3 and w.endswith("s") and not w.endswith("ss") else w


def _stems(words) -> set[str]:
    return {_stem(w) for w in words}


def _forms(base: str) -> set[str]:
    if base in _IRREGULAR:
        return set(_IRREGULAR[base].split())
    if base.endswith("e"):
        return {base + "d"}
    if base.endswith("y") and base[-2:-1] not in "aeiou":
        return {base[:-1] + "ied"}
    return {base + "ed", base + base[-1] + "ed"}


def _ing(base: str) -> set[str]:
    return {base + "ing", base + base[-1] + "ing"} | ({base[:-1] + "ing"} if base.endswith("e") else set())


_BASE_OF = {f: b for b in [*_IRREGULAR, *_ALSO, *_BOOK, "clean", "service", "renew", "install", "sign", "hire", "replace"]
            for f in _forms(b)}


@dataclass(frozen=True)
class Item:
    """An open item as the check sees it; ``verb`` is ``""`` when it is not something to do."""
    verb: str
    bases: frozenset
    done: frozenset
    particle: str
    words: frozenset     # everything the message must say
    loose: frozenset     # of these, what may be missing in the item's own conversation
    listed: bool         # "milk and eggs"
    any_one: bool        # "find an apartment": giving up "the apartment" may be about one of many
    lead: str            # "for" in "register for the marathon"
    links: frozenset     # each preposition with its next word: "from the shed" is not "to the shed"
    when: tuple          # its date: two items that differ only here are two items
    whole: frozenset     # words that "a" must not introduce: "I paid a bill" is not "pay the bill"
    this_one: frozenset  # of these, the ones the item calls "the", "my", "our" or "their"
    some: bool           # "buy some milk"


def parse_item(text: str, due: str | None = None) -> Item:
    raw = " ".join(text.replace("’", "'").split())
    names = {w.casefold() for w in re.findall(r"[^\W_]+", raw)[1:] if w[:1].isupper()}
    t = _plain(raw)
    dates = tuple(m.group(0) for m in _DUE_TAIL.finditer(t))
    t = _DUE_TAIL.sub(" ", t)
    listed = bool(re.search(r"[,;/&+]|\b(?:and|or|then)\b", t))
    toks = ["the" if w == "their" else w for w in _words(_WHO_PREFIX.sub("", t.strip()))]
    last = ""
    while toks and toks[0] in _PREFIX:
        last = toks.pop(0)
    everything = frozenset(w for w in toks if w not in _ARTICLES | _PREPS and w != "'s")
    nothing = Item("", frozenset(), frozenset(), "", everything, frozenset(), listed, False, "", frozenset(), (due, dates),
                   frozenset(), frozenset(), False)
    if not toks or _ONGOING & set(toks):
        return nothing
    if last in ("wants", "want", "wanted", "needs", "need") or (last == "like" and toks[0] in _ARTICLES):
        toks.insert(0, "get")                      # "Wants a used car", "Needs the boiler serviced"
    elif toks[0] in _ARTICLES:
        return nothing
    verb, rest = toks[0], toks[1:]
    done = form = None
    if verb in ("get", "have"):                    # "get the bike repaired": the verb is repair
        at = next((k for k, w in enumerate(rest) if k and (w in _BASE_OF or w.endswith("ed"))), None)
        if at is not None:
            form = rest.pop(at)
            verb, done = _BASE_OF.get(form, form[:-1]), {form}
    if verb in _PROCESS or not verb.isalpha() or (verb == "take" and _MEDICINE & set(rest)):
        return nothing
    if verb == "make" and _APPOINTMENT & set(rest):
        verb, done = "book", {"made"}
    if verb not in _BOOK:
        rest = _words(_SOON.sub(" ", " ".join(rest)))
    else:
        rest = _words(re.sub(r"\b(?:this (?:week|month)|next week)\b", " ", " ".join(rest)))
    particle = rest.pop(0) if rest and rest[0] in ("up", "off", "out", "back", "in") else ""
    lead = rest.pop(0) if rest and rest[0] in _PREPS else ""
    any_one = verb in _CHOSEN and bool(rest) and (rest[0] in ("a", "an") or not _THIS_ONE & set(rest))
    core, tail, in_tail = [], [], False
    for w in rest:
        if w in _TAIL and core:
            in_tail = True
        if w in _ARTICLES or w in _PREPS or w in ("'s", "and"):
            continue
        (tail if in_tail else core).append(w)
    if verb in _BOOK and set(core) - _APPOINTMENT:
        core, tail = [w for w in core if w not in _APPOINTMENT], [w for w in tail if w not in _APPOINTMENT]
    if not core:
        return nothing
    bases = _BOOK if verb in _BOOK else {verb, verb[:-1]} if form else {verb}         # "tuned": tune
    done = (done or set()) | set().union(*(_forms(b) for b in bases)) | set(_ALSO.get(verb, "").split())
    fixed = names | {w for w in tail if w[:1].isdigit() or w in _DAYS + _MONTHS}
    named = _nouns(rest)
    this_one = frozenset(w for det, ws in named if det in _THIS_ONE for w in ws)
    whole = this_one if verb in _WANTED | _CHOSEN else \
        frozenset(core + tail) - {w for det, ws in named if det in ("a", "an") for w in ws}
    loose = frozenset() if listed or verb in _TALK else frozenset(tail) - fixed - frozenset(core)
    return Item(verb, frozenset(bases), frozenset(done), particle, frozenset(core + tail), loose, listed, any_one, lead,
                _links(rest), (due, dates), whole, this_one, "some" in rest)


def _nouns(toks: list[str]) -> list[tuple[str, list[str]]]:
    """[(the word that introduces it or "", the words of one name)]: "mira the gas bill" -> mira; the: gas bill."""
    out: list[tuple[str, list[str]]] = [("", [])]
    for w in toks:
        if w in _PREPS or w in ("'s", "and") or (w in _ARTICLES and w != "new"):
            out.append((w if w in _ARTICLES else "", []))
        elif w != "new":
            out[-1][1].append(w)
    return [x for x in out if x[1]]


def _links(toks: list[str]) -> frozenset:
    rest = [w for w in toks if w not in _ARTICLES]
    return frozenset((a, b) for a, b in zip(rest, rest[1:]) if a in _PREPS)


# ---------- one clause ----------

def _strip(toks: list[str], phrases: list, *, end: bool = False) -> list[str]:
    """``toks`` without any of ``phrases`` at its start (or end)."""
    found = True
    while found and toks:
        found = False
        for p in phrases:
            if (toks[-len(p):] if end else toks[:len(p)]) == p:
                toks = toks[:-len(p)] if end else toks[len(p):]
                found = True
    return toks


def _booked_for(toks: list[str]) -> tuple[list[str], list[str]]:
    """Cut a trailing day or time off a statement about a booking -> (rest, the words cut off)."""
    n = len(toks)
    while n and (toks[n - 1] in _DAYS or toks[n - 1] in ("today", "tomorrow", "tonight", "week")
                 or _CLOCK.match(toks[n - 1])):
        n -= 1
        while n and toks[n - 1] in ("for", "on", "at", "next"):
            n -= 1
    return toks[:n], toks[n:]


def _said(toks: list[str], item: Item) -> frozenset | None:
    """The item's words in an object phrase; ``None`` when it holds anything else."""
    if item.any_one and {"my", "our"} & set(toks):          # "rent a van" is not "I rented my van"
        return None
    if not toks or toks[0] in _PREPS or toks[-1] in _PREPS or toks[-1] in _ARTICLES or toks[-1] == "'s":
        return None
    if not _links(toks) <= item.links or ("some" in toks and not item.some):
        return None
    if any(det in ("a", "an") and ws[-1] in item.whole for det, ws in _nouns(toks)):
        return None
    out = set()
    for w in toks:
        if w in _ARTICLES or w in _PREPS or w == "'s" or (w == "and" and item.listed):
            continue
        if w in item.words:                         # exactly: "the rooms are booked" is not "I booked a room"
            out.add(w)
        elif not (w in _APPOINTMENT and item.verb in _BOOK):
            return None
    return frozenset(out) or None


def _after_verb(toks: list[str], item: Item) -> list[str] | None:
    """The object behind the verb: takes the particle off ("picked up the parcel", "picked the parcel up")."""
    if item.particle:
        if toks[:1] == [item.particle]:
            toks = toks[1:]
        elif toks[-1:] == [item.particle]:
            toks = toks[:-1]
        else:
            return None
    return toks[1:] if item.lead and toks[:1] == [item.lead] else toks


def _done(toks: list[str], item: Item) -> tuple[frozenset, bool, list] | None:
    """-> (the item's words it names, whether it names the verb, the day or time cut off)."""
    toks = [w for w in toks if w not in _ADVERBS]
    when: list[str] = []
    if item.verb in _BOOK:
        toks, when = _booked_for(toks)
        if when[:1] != ["for"] and when and {"is", "are"} & set(toks):
            return None                                          # "is booked today": he has no time
    else:
        short = _strip(toks, _PAST, end=True)
        if short != toks and not {"is", "are"} & set(toks):      # "is paid today" may be a plan
            toks, when = short, toks[len(short):]
    ends = [[f, item.particle] if item.particle else [f] for f in item.done]
    generic = [[g] for g in _GENERIC] + _GENERIC_WITH if item.verb in _SORTABLE else []

    def split_end(t):
        for p in ends:
            if t[-len(p):] == p:
                return t[:-len(p)], True
        for p in generic:
            if t[-len(p):] == p:
                return t[:-len(p)], False
        return None

    def result(obj, named):
        said = _said(obj, item) if obj else None
        return None if said is None else (said, named, when)

    who = toks[:1] and toks[0] in _WHO
    rest = toks[1:] if who else toks
    have = who and rest[:1] == ["have"]
    if have:
        rest = rest[1:]
    if rest and rest[0] in item.done and (have or rest[0] != item.verb):       # I (have) booked the plumber
        obj = _after_verb(rest[1:], item)
        found = result(obj, True) if obj else None
        if found:                                                              # "I packed boxes" is not all "the boxes"
            return None if any(not det and ws[-1] in item.this_one and _stem(ws[-1]) != ws[-1]
                               for det, ws in _nouns(obj)) else found
    if generic:                                                                # I sorted out the plumber
        for p in _DID_GENERIC:
            if rest[:len(p)] == p:
                return result(rest[len(p):], False)
    if (rest[:1] == ["got"] or have) and len(rest) > 1:                        # I got / have the plumber booked
        cut = split_end(rest[1:] if rest[0] == "got" else rest)
        if cut:
            return result(*cut)
    if who and rest[:1] == ["am"]:
        rest = rest[1:]
    if rest[:1] in (["finished"], ["done"]) and rest[1:2] and any(rest[1] in _ing(b) for b in item.bases):
        obj = _after_verb(rest[2:], item)                                      # I finished cleaning the gutters
        return result(obj, True) if obj else None
    if who:
        return None
    if toks and toks[-1] == "all":
        return None
    cut = split_end([w for k, w in enumerate(toks) if not (w == "all" and k)])
    if not cut or not cut[0]:
        return None
    subject, named = cut
    if subject[-2:] in (["has", "been"], ["have", "been"]):                    # the plumber has been booked
        return result(subject[:-2], named)
    if subject[-1] in ("is", "are"):                                           # the plumber is booked
        return result(subject[:-1], named)
    if item.verb not in _THINGS:
        return None
    return result(subject[:-1] if subject[-1] == "'s" else subject, named)     # plumber's booked, plumber booked


def _dropped(toks: list[str], item: Item) -> tuple[frozenset, bool, list] | None:
    ended = _strip(toks, _NO_MORE, end=True)
    marked, toks = ended != toks, ended

    def result(obj, named):
        obj = _after_verb(obj, item) if named else obj
        said = _said(obj, item) if obj else None
        return None if said is None else (said, named, [])

    def doing(rest):
        """``booking the plumber``"""
        return result(rest[1:], True) if rest and any(rest[0] in _ing(b) for b in item.bases) else None

    def one_of_many(rest):
        return item.any_one and rest[:1] and rest[0] in ("the", "my", "our")

    def to_do(rest):
        return result(rest[2:], True) if rest[:1] == ["to"] and rest[1:2] and rest[1] in item.bases else None

    for p in (["never", "mind", "about"], ["never", "mind"], ["nevermind"], ["forget", "about"], ["forget"]):
        if toks[:len(p)] == p:
            rest = toks[len(p):]
            return doing(rest) or (None if item.verb in _TURNED or one_of_many(rest) else result(rest, False))
    if toks[:1] and toks[0] in _WHO:
        toks = toks[1:]
    else:
        return None
    if toks[:2] == ["no", "longer"]:
        marked, toks = True, ["do", "not", *toks[2:]]
    if marked and toks[:2] == ["do", "not"] and toks[2:3] in (["need"], ["want"]):
        loose = item.verb in _WANTED and (toks[2] == "need" or not one_of_many(toks[3:]))
        return to_do(toks[3:]) or (result(toks[3:], False) if loose else None)
    if marked and toks[:2] in (["am", "not"], ["are", "not"]):
        return to_do(toks[3:]) if toks[2:3] == ["going"] else doing(toks[2:])
    if marked and toks[:2] == ["will", "not"]:
        return to_do(["to", *toks[2:]])
    if toks[:1] == ["have"]:
        toks = toks[1:]
    if toks[:1] == ["changed"] and toks[1:2] in (["my"], ["our"]) and toks[2:4] == ["mind", "about"]:
        return doing(toks[4:])
    if toks[:2] == ["decided", "not"]:
        return to_do(toks[2:])
    return doing(toks[2:]) if toks[:2] == ["decided", "against"] else None


# ---------- a whole message ----------

def _clause(toks: list[str], items: list[Item], own: set[int]) -> dict[int, str] | None:
    """What one clause settles: {item index: status}; ``{}`` when it is about items here but not clear which, ``None``
    when it is not understood."""
    about, out = False, {}
    said_of = {}
    for k, item in enumerate(items):
        if not item.verb:
            continue
        for status, read in (("done", _done), ("dropped", _dropped)):
            found = read(toks, item)
            if found is not None:
                about = True
                said_of[k] = (status, *found)
                break
    if not about:
        return None
    for k, (status, said, named, when) in said_of.items():
        item = items[k]
        missing = item.words - said - set(when)
        if missing and not (k in own and missing <= item.loose):
            continue
        if any(not same(item, o) and _stems(said) <= _stems(o.words) and (not named or not o.verb or item.done & o.done)
               for j, o in enumerate(items) if j != k):
            continue                                            # another open item could be meant
        out[k] = status
    return out


def same(a: Item, b: Item) -> bool:
    return (a.bases, a.words, a.when, a.particle, a.links) == (b.bases, b.words, b.when, b.particle, b.links)


def _sentence(text: str, items: list[Item], own: set[int]) -> dict[int, str] | None:
    """Like :func:`_clause` for one sentence; ``{}`` also for one that only opens the message ("Good news!")."""
    if _ODD.search(text):
        return None
    *leads, text = re.split(r":(?!\d)", text)
    if any(_strip(_words(p), _LEAD) for p in leads):             # "Translate this: ..."
        return None
    text = re.sub(r"\s[-–—]+\s|[–—]", " , ", text)
    text = re.sub(r"^\s*-\s*", "", text).replace("-", " ")

    def read(part):
        toks = _strip(_strip(_words(part), _LEAD), _END, end=True)
        return {} if not toks else _clause(toks, items, own)

    whole = read(re.sub(r"[,;]", " , ", text)) if not re.search(r"[,;]", text) else None
    if whole is not None:
        return whole
    out: dict[int, str] = {}
    parts = re.split(r"[,;&]|\band\b", text)
    if len(parts) == 1:
        return None
    for part in parts:
        found = read(part)
        if found is None:
            return None
        out.update(found)
    return out


def find(message: str, items: list[Item], own=()) -> dict[int, str]:
    """{index in ``items``: ``"done"`` | ``"dropped"``} for one message of the person. ``items``: every open item of the
    store the message could be about; ``own``: the indexes of those said in this message's conversation."""
    if not items or len(message) > MAX_MESSAGE_CHARS:
        return {}
    text = _plain(message)
    said = _stems(_words(text))
    near = [k for k, item in enumerate(items) if _stems(item.words) & said]
    found = _read(text, [items[k] for k in near], {n for n, k in enumerate(near) if k in own})
    return {near[n]: status for n, status in found.items()}


def _understood(text: str, items: list[Item], own: set[int]) -> tuple[dict[int, str], str]:
    """-> ({item index: status}, the rest of the text from the first sentence that is not understood)."""
    out: dict[int, str] = {}
    clash: set[int] = set()
    end = 0
    for m in _SENTENCE.finditer(text):
        if not m.group(1).strip():
            continue
        found = None if "?" in m.group(2) or ".." in m.group(2) else _sentence(m.group(1), items, own)
        if found is None:
            break
        for k, status in found.items():
            if out.setdefault(k, status) != status:
                clash.add(k)
        end = m.end()
    return {k: v for k, v in out.items() if k not in clash}, text[end:].strip()


def _asked(rest: str) -> str | None:
    """What one plain request or question is about; ``None`` when ``rest`` is not exactly one."""
    m = _REQUEST.match(rest) or _QUESTION.match(rest)
    return m.group(1) if m and not _ODD.search(rest.rstrip("?!. \n")) else None


def _elsewhere(rest: str) -> bool:
    words = set(_words(_asked(rest) or ""))
    return bool(words & _ELSEWHERE) and words <= _ELSEWHERE | _FILLER


def _moves_on(rest: str, item: Item) -> bool:
    asked = _asked(rest) or ""
    words = set(_words(asked))
    return len(words) > 1 and not _JOINED.search(asked) and not words & (DOUBT | _BACK | item.done | item.bases)


def _read(text: str, items: list[Item], own: set[int]) -> dict[int, str]:
    out, rest = _understood(text, items, own)
    if not rest:
        return out
    if "dropped" in out.values():
        return {}
    if not _elsewhere(rest):
        return {}
    return {k: v for k, v in out.items() if not _stems(_words(rest)) & _stems(items[k].words)}


def asks_for_text(message: str) -> bool:
    """The person's next message may be a text to translate, correct or send ("translate my next message")."""
    return bool(_TEXT_NEXT.search(_plain(message)))


def taken_back(message: str, items: list[Item], k: int, says: dict, same_conversation: bool, follows: bool) -> bool:
    """A later message of the person that may take back that item ``k`` is settled. ``says``: what :func:`find` reads in it;
    ``follows``: it is the person's next message in the conversation of the statement."""
    text = _plain(message)
    words = _words(text)
    if same_conversation and words[:1] and words[0] in _CORRECTION:
        return True
    if _stems(words) & _stems(items[k].words):
        return k not in says
    if not follows:
        return False
    rest = _understood(text, items, set())[1]
    return bool(rest) and not _moves_on(rest, items[k])
