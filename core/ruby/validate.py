"""Output validator (spec §4 lanes, §6). Runs in code on every offer and question before caps or storage; the
prompt asks for the same things but this module is what enforces them. First failing rule wins; the rule name is
counted (``ticks.validator_rule``, rollup ``validator_rejections_by_rule``).

Rules (all lanes unless noted):
- ``secret``                 no detected credential (``ruby.secrets``: API keys, tokens, JWTs, auth headers,
                             ``password=``-style pairs, PEM blocks, long high-entropy tokens) in any outgoing text.
- ``pointer_only_question``  pointer-only items (lane ``work``, ``local_only`` or ``pointer_only``) never get a question.
- ``pointer_only_template``  ``local_only`` items and items flagged ``pointer_only`` outside the WORK lane: the text
                             must fully match the fixed pointer template family, e.g. "A WORK item needs you before
                             3 PM — check WORK mail." R6: WORK-lane items are no longer held to it (see below).
- ``work_location``           R6 r2/r3: the place of a WORK-lane record (a WORK calendar event's ``location``, or any
                             ``PLACE_FIELDS``) never appears in ANY text -- compared with every WORK-lane record passed
                             in, not only the item (:func:`work_place_hit`: whole multi-word place phrases, distinctive
                             single tokens such as "ED" / "4B" / "214" / "Lakeside", acronyms case-sensitive,
                             words of that record's own title allowed, generic place words alone ignored except in a
                             text about the event or its leave-by record). Defense in depth: the model never sees these
                             fields (:func:`model_view`, used by every prompt). Nothing new is collected.
                             R6 r4 (review R3 findings 2, 3): also the labelled place values of WORK mail /
                             note bodies ("Where:", "Location:", ICS LOCATION ...; removed from every prompt too) and
                             the place denylist (:func:`place_denylist`: WORK calendar places 7 days back to 30 days
                             ahead from a place-only pass, plus remembered body places); a single ordinary word counts
                             only where the text writes it with a capital; "OR2" / "O.R. 2" / "icu" / "4-B" match.
                             R6 r8 (review R7): the first 12 tokens after every label refuse their leading parts,
                             every 2-4 token run with a distinctive token, and "Room: 12" as "Room 12"
                             (:func:`window_phrases`).
                             Accepted residual (owner decision 2c, the owner 2026-12-05): a place written only in the
                             free text of a WORK mail / note (no label) and on no WORK calendar event in that window can
                             appear in a text, like other WORK mail content.
- ``employee_name``          no person names from Business records marked employee/shift (explicit ``employee(s)``/
                             ``staff``/``assignee`` fields, or capitalized title words of shift-calendar entries,
                             minus the record's own location words), plus configured ``employee_names``.
- ``street_address``         no street address (number + name + street suffix), no street line of any record
                             location/address and no configured home address; a city name alone is allowed.
- ``completed_action_claim`` no claim that Ruby did something ("I booked…", "I've already emailed…", "done for you").
Personal lane: otherwise normal text.

Removed 2026-12-04 by the owner's explicit decision (Ruby runs on a local model; chosen option: remove the check
entirely, so work details may appear in Ruby's messages): the former
``work_content_overlap`` rule (no shared content word with any WORK-lane / ``local_only`` record or fact) no longer
gates any outgoing text (tick offers/questions, rhythm, day plan, follow-ups, digest, dream proposals). Work
(WORK) details may now appear in Ruby's iMessage/Telegram text. Every other rule above is unchanged.

R6 (2026-12-05, approved by the owner, following the 2026-12-04 decision; confirmed by the owner on 2026-12-05 after
a review showed the full reach): WORK-lane items are no longer held to the
fixed pointer template. That covers EVERY record in the WORK lane: WORK Todoist tasks and calendar events, WORK mail
(subject and body text), WORK notes, and every record that is in the WORK lane only because its source has no lane
mapping (``collectors.base.STRICT_LANE``). Their texts may carry that content, names included, and pass every other
rule here (secret, ``work_location``, employee names, street address, completed-action claims; questions stay refused by
``pointer_only_question``). ``local_only`` items and items flagged ``pointer_only`` outside the WORK lane keep the
template (:func:`template_only`). No collection changes. When the model's wording of a WORK-lane offer fails this
validator, the tick falls back to ``saferender.offer_ladder`` (title + due / time, then the fixed pointer template)
instead of dropping it. Owner decision 3 (2026-12-05): texts derived from WORK-lane records go by iMessage only
(``sender.send_text(imessage_only=True)``), never the Telegram fallback.
"""
from __future__ import annotations

import functools
import locale
import json
import os
import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

from . import schedule_evidence, secrets, verbatim

RULES = ("secret", "pointer_only_question", "pointer_only_template", "work_location", "employee_name",
         "street_address", "completed_action_claim")
POINTER_LANES = ("work",)
# W5: provider-neutral task records (``ruby.task_sources.CONTRACT``; kept literal: task_sources imports this module)
TASK_CONTRACT = "ruby-task-sources/v1"
TASK_BOOKKEEPING = ("account_ref", "item_id", "task_contract")
DEFAULT_LANE_LABEL = "WORK"  # S13 seam: ``collectors.json`` ``lane_labels.work`` replaces it (see docs/seams.md)
LABEL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 &-]{0,23}$")


def pointer_examples(label: str = DEFAULT_LANE_LABEL) -> tuple[str, str]:
    """The pointer-only template family's examples, built from the configured lane label."""
    return (f"A {label} item needs you before 3 PM — check {label} mail.",
            f"A {label} item needs you today — check {label} calendar.")


POINTER_EXAMPLES = pointer_examples()

_TIME = r"(?:\d{1,2}(?::\d{2})?\s?(?:am|pm|a\.m\.|p\.m\.)|noon|midnight)"
_WHERE = r"(?:mail|calendar|tasks|todoist|notes|mail/calendar|mail and calendar|calendar/mail)"


def pointer_re(label: str = DEFAULT_LANE_LABEL) -> re.Pattern:
    lab = r"\s+".join(re.escape(w) for w in label.split())
    return re.compile(
        r"^a " + lab + r" item needs (?:you|attention) (?:(?:before|by|at) " + _TIME + r"(?: today| tomorrow)?|today|"
        r"tomorrow|now|soon|this (?:morning|afternoon|evening))\s*[—–-]\s*check " + lab + " " + _WHERE + r"\.?$",
        re.I)


POINTER_RE = pointer_re()
_LABEL_CACHE: dict = {}


def lane_label(data_dir=None) -> str:
    """The configured pointer lane label (``collectors.json`` ``lane_labels.work`` in the data dir), else the default.
    Cached by file mtime. Any problem reading the file yields the default label (the strict built-in template)."""
    try:
        if data_dir is None:
            from . import paths
            data_dir = paths.data_dir()
        path = Path(data_dir) / "collectors.json"
        mtime = path.stat().st_mtime_ns if path.exists() else None
        hit = _LABEL_CACHE.get(str(path))
        if hit is not None and hit[0] == mtime:
            return hit[1]
        label = DEFAULT_LANE_LABEL
        if mtime is not None:
            doc = json.loads(path.read_text())
            v = ((doc.get("lane_labels") or {}) if isinstance(doc, dict) else {}).get("work")
            if isinstance(v, str) and LABEL_RE.match(v):
                label = v
        _LABEL_CACHE[str(path)] = (mtime, label)
        return label
    except Exception:  # noqa: BLE001
        return DEFAULT_LANE_LABEL

TEMPLATE_WORDS = {"work", "item", "items", "need", "needs", "you", "attention", "before", "by", "at", "today",
                  "tomorrow", "now", "soon", "this", "morning", "afternoon", "evening", "check", "mail", "calendar",
                  "task", "tasks", "todoist", "and", "am", "pm", "noon", "midnight", "a"}
STOPWORDS = {
    "the", "and", "for", "you", "your", "with", "this", "that", "are", "was", "will", "can", "not", "but", "have",
    "has", "had", "from", "into", "out", "about", "need", "needs", "please", "today", "tomorrow", "tonight", "now",
    "soon", "time", "before", "after", "due", "don", "dont", "forget", "reminder", "remind", "heads", "up", "get",
    "got", "let", "know", "want", "may", "might", "could", "would", "should", "there", "here", "its", "it's", "our",
    "their", "they", "them", "what", "when", "where", "which", "who", "how", "all", "any", "some", "one", "two",
    "new", "also", "just", "still", "check", "look", "next", "last", "week", "day", "days", "hour", "hours",
    "minute", "minutes", "morning", "afternoon", "evening", "night", "am", "pm", "item", "items", "thing", "things",
    "monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday", "january", "february", "march",
    "april", "june", "july", "august", "september", "october", "november", "december", "start", "starts", "end",
    "ends", "make", "sure", "like", "help", "draft", "reply", "message", "send", "see", "set", "work", "meeting",
    "call", "email", "note", "notes", "update", "list", "back", "than", "then", "very", "much", "more", "less",
}
WORK_TEXT_FIELDS = ("title", "subject", "body", "location", "text", "attachments", "project", "list", "calendar")
EMPLOYEE_FIELDS = ("employee", "employees", "staff", "assignee", "assignees", "people", "worker", "workers")
TITLE_GENERIC = {"shift", "shifts", "schedule", "office", "clean", "cleaning", "deep", "move", "out", "in", "crew",
                 "team", "job", "site", "visit", "am", "pm", "and", "the", "with", "at", "on", "for", "to", "of",
                 "a", "an", "open", "close", "opening", "closing", "morning", "evening", "afternoon", "night",
                 "weekly", "monthly", "daily", "commercial", "residential", "walkthrough", "inspection", "training",
                 "monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"}

_SUFFIX = (r"(?:St|Street|Ave|Avenue|Rd|Road|Blvd|Boulevard|Dr|Drive|Ln|Lane|Ct|Court|Way|Pl|Place|Pkwy|Parkway|"
           r"Hwy|Highway|Ter|Terrace|Cir|Circle|Trl|Trail|Loop|Sq|Square)")
STREET_RE = re.compile(r"\b\d{1,6}\s+(?:[NSEW]\.?\s+)?(?:[A-Z][\w'’.-]*\s+){0,4}" + _SUFFIX + r"\b")
CLAIM_RE = re.compile(
    r"\b(?:i|we)(?:\s+have|'ve|’ve)?\s+(?:already\s+|just\s+|now\s+)?(?:booked|scheduled|rescheduled|sent|paid|"
    r"emailed|e-mailed|ordered|added|created|reserved|called|texted|messaged|prepared|researched|drafted|set up|"
    r"cancell?ed|moved|confirmed|submitted|renewed|bought|purchased|filed|replied|responded|completed|finished|"
    r"handled|arranged|signed|registered|taken care of|put together|done)\b|\bdone for you\b|\btook care of\b|"
    r"\ball taken care of\b", re.I)
_CAP_WORD = re.compile(r"\b[A-Z][a-z][\w'’-]*")


@dataclass
class Verdict:
    ok: bool
    rule: str | None = None


def pointer_only(rec: dict | None) -> bool:
    rec = rec or {}
    return rec.get("lane") in POINTER_LANES or bool(rec.get("local_only")) or bool(rec.get("pointer_only"))


def template_only(rec: dict | None) -> bool:
    """R6: items still held to the fixed pointer template: ``local_only``, or ``pointer_only`` outside the WORK lane."""
    rec = rec or {}
    if rec.get("local_only"):
        return True
    return bool(rec.get("pointer_only")) and rec.get("lane") not in POINTER_LANES


_TIME_WORDS = {"overdue", "due", "reminder", "mon", "tue", "wed", "thu", "fri", "sat", "sun", "jan", "feb", "mar",
               "apr", "may", "jun", "jul", "aug", "sep", "sept", "oct", "nov", "dec", "noon", "midnight", "today",
               "tomorrow"}


# ---------- R6 r3: a WORK calendar event's place (review R2 finding 1) ----------
# Owner decision 2: a WORK calendar event's LOCATION never leaves. Primary control: the model never sees it
# (:func:`model_view` strips every place field from every WORK-lane record before any prompt serializes it; travel time
# is computed in code from the collector's own copy). Defense in depth: ``work_location`` compares EVERY outgoing text
# with the places of ALL WORK-lane records passed to :func:`validate` (not only the item it is filed under).
PLACE_FIELDS = ("location", "address", "place", "venue", "room", "where", "geo", "coords", "lat", "lon", "latitude",
                "longitude", "origin_query", "destination", "structured_location")
# Words that name a kind of place, not a particular one. Alone they never refuse a text about another item ("make room
# for it", "in the office"); inside a multi-word place ("Meeting Room", "5 West") the whole phrase still refuses, and a
# text filed under the event itself (or its leave-by record) is still refused for them.
GENERIC_PLACE = {
    "room", "rooms", "rm", "floor", "fl", "flr", "building", "bldg", "wing", "suite", "ste", "office", "offices", "hall",
    "center", "centre", "conference", "meeting", "lobby", "unit", "level", "east", "west", "north", "south", "main",
    "campus", "clinic", "hospital", "tower", "annex", "entrance", "auditorium", "cafeteria", "lab", "home", "house",
    "online", "virtual", "zoom", "teams", "webex", "meet", "google", "microsoft", "call", "phone", "video", "remote",
    "hybrid", "tbd", "https", "http", "www", "com", "org", "net", "us", "the", "of", "and", "at", "in", "on", "to",
    "by", "for", "a", "an"}
# Upper-case words that are ordinary English when written in capitals; they count only inside a multi-word place
# ("OR 2"), never alone.
_COMMON_CAPS = {"OR", "AND", "AT", "IN", "ON", "TO", "THE", "OF", "A", "AN", "AM", "PM", "IS", "IT", "BY", "NO", "UP",
                "OK", "US", "ID"}
_PLACE_TOK = re.compile(r"[A-Za-z0-9]+")
_PLACE_SPLIT = re.compile(r"[,;/|()\[\]–—]+|\s-\s")


# ---------- R6 r4/r5: a place written in a WORK mail / note body (review R3 finding 2, review R4 2-3) ----------
# WORK mail and note bodies may appear in texts (owner decision 2), but a meeting's place written in them must not: the
# labelled place lines of an invitation ("Where: ...", "Location: ...", "Room: ...", "Building: ...", "Venue: ...",
# "Address: ...", an ICS ``LOCATION:`` / ``X-MICROSOFT-LOCATIONS:`` property, Google's "Location ... View map") are
# replaced by ``PLACE_WITHHELD`` in the copy the model sees (:func:`model_view`), and their values are compared with
# every text (:func:`work_place_hit`) and kept in the place denylist (:func:`remember_body_places`). A place in the free
# text of a body (no label) is not recognised (README / READY: the residual, owner decision 2c).
# R6 r5 (review R4 findings 2, 3): no guess where a value ends. The value is the WHOLE rest of the labelled line: up to
# the next line break that does not start a continuation line (a line starting with a space or tab: an unfolded ICS
# value). A label whose line is empty after it ("Where:" then a line break; or a line holding only "Where" /
# "Location") takes the next non-empty line. Collected mail and note bodies have their line breaks removed
# (``collectors.mailbody.clean_text``, ``collectors.notes``), so there everything after the label to the end of the
# body is withheld. Google's "Location <value> View map" ends at "View map" (or a Google Maps link, withheld with it).
BODY_FIELDS = ("body", "text", "notes", "description")
PLACE_WITHHELD = "(place withheld)"
_LABEL_RE = re.compile(r"(?<![A-Za-z0-9])(?:where|location|meeting\s+room|conference\s+room|room|building|bldg|venue|"
                       r"place|address)\s*:[ \t]*", re.I)
_BARE_LABEL_RE = re.compile(r"(?im)^[ \t]*(?:where|location)[ \t]*\r?\n")      # a line holding only the label word
_ICS_RE = re.compile(r"(?<![A-Za-z0-9-])(?:X-MICROSOFT-LOCATIONS|LOCATION)(?:;[^:\r\n]{0,80})?:")
_GOOGLE_RE = re.compile(r"(?<![A-Za-z0-9])Location\s+(?=\S)(.{1,400}?)\s*"
                        r"(?:View map\b|(https?://(?:www\.)?google\.[a-z.]+/maps\S*))")
_MAPS_URL_RE = re.compile(r"\s*https?://(?:www\.)?google\.[a-z.]+/maps\S*$")
_LINE_END_RE = re.compile(r"\r?\n(?![ \t])")
# R6 r5 (review R4 finding 3): what is compared with texts and stored. A labelled value is cut to ``PLACE_STORE_MAX``
# characters (at a word boundary) for matching and for the denylist; the prompt loses the whole value regardless. A
# value of more than ``LONG_PLACE_TOKENS`` tokens is "long" (a run-on line): there a plain word (letters only, not an
# acronym) refuses a text on its own only when it is among the first ``LONG_PLACE_TOKENS`` tokens of its segment and
# is not a common word (``COMMON_WORDS``); acronyms, codes with a digit, 3+ digit numbers and whole segments count as
# for any place, and so does the start of a segment of 3 to ``LONG_PLACE_TOKENS`` tokens with at least one word that
# is not common ("Conference Room B" of "Conference Room B Please review ..."). Calendar places (a record's location
# field, the calendar part of the denylist) are never shortened or relaxed this way.
PLACE_STORE_MAX = 120
LONG_PLACE_TOKENS = 6
EVERYDAY_WORDS = {
    "hi", "hello", "hey", "dear", "thanks", "thank", "thx", "regards", "best", "cheers", "sincerely", "kind",
    "warm", "fyi", "rsvp", "bring", "review", "join", "joining", "attached", "attachment", "attachments",
    "agenda", "update", "updates", "invite", "invited", "invitation", "accept", "decline", "tentative",
    "organizer", "organiser", "required", "optional", "attendees", "guests", "lunch", "dinner", "breakfast",
    "coffee", "provided", "dial", "passcode", "password", "link", "click", "everyone", "team", "staff", "ask",
    "arrive", "arrival", "parking", "park", "use", "go", "come", "meet", "talk", "discuss", "confirm",
    "questions", "question", "let", "us", "me", "we", "if", "is", "be", "so", "as", "it", "no", "yes", "ok",
    "okay", "good", "great"}
COMMON_WORDS = frozenset(EVERYDAY_WORDS | STOPWORDS | TEMPLATE_WORDS | _TIME_WORDS | GENERIC_PLACE)
# R6 r6 (review R5 finding 1): the HEAD of a labelled value -- the text after the label up to the first
# sentence / clause boundary, at most ``HEAD_MAX`` characters -- is compared as a WHOLE PHRASE with every text,
# however common its words are ("OR 2", "5 West", "Suite B", "East tower", "Great Hall", "Team Room"), so a short room
# is refused although the stored value runs on to the end of the body ("OR 2. See you there"). Withholding is
# unchanged (the whole rest of the line). Boundaries: a full stop followed by a capital or the end (not after an
# abbreviation such as "Conf." / "Bldg." or an initial as in "O.R."), "!", "?", ";", " - " (and en / em dashes), " | ",
# Outlook's "*~*~*", a line break, the next label or ICS property, a comma followed by a lower-case word that is not a
# place word or by a clause word, and a clause word with no punctuation before it ("Team Room Please bring ...").
# R6 r7 (review R6 finding 1): the collectors join every line, so a room on its own line runs on into the
# next line ("Location: OR 2" / "Lunch will be provided." -> head "OR 2 Lunch will be provided"). Every LEADING PREFIX
# of 2+ tokens of a head and of each of its comma parts is therefore refused too ("OR 2", "OR 2 Lunch", ...), whatever
# follows the room (:func:`_head_prefixes`); a one-token head keeps the single-word rules. Clock times and dates are
# not part of a head (finding 2, :func:`_drop_datetime`).
HEAD_MAX = 60
_HEAD_ABBREV = {"rm", "bldg", "bld", "fl", "flr", "ste", "st", "ave", "rd", "dr", "no", "ctr", "dept", "apt", "blvd",
                "hwy", "ln", "mt", "ft", "conf", "admin", "hosp", "univ", "med", "rehab", "mr", "mrs", "ms", "prof"}
_CLAUSE_WORDS = {"please", "pls", "plz", "thanks", "thank", "thx", "see", "bring", "join", "note", "let", "we", "you",
                 "regards", "cheers", "hi", "hello", "hey", "dear", "fyi", "rsvp", "agenda", "dial", "click"}
_HEAD_EDGE = {"the", "a", "an", "at", "in", "on", "by", "to", "of", "and", "for", "near", "with", "our", "your", "my"}
_HEAD_END_RE = re.compile(r"[!?;\r\n]|\s[-–—]\s|\s\|\s|\*~|\bView map\b|https?://")
# the next label / ICS property ("Building:", "SEQUENCE:"); R6 r7 (review R6 finding 1): a sentence-case label of 2-3
# words ends the head at its first word ("OR 2 Dress code: scrubs" -> "OR 2", not "OR 2 Dress")
_HEAD_LABEL_RE = re.compile(r"\s(?:[A-Z][a-z]+(?:[ -][a-z][a-z-]*){1,2}|[A-Za-z][A-Za-z-]+)\s*:")
# R6 r7 (review R6 finding 2): a clock time or a date is not part of a head. A head starting with one skips it (and
# the words joining it: "Thursday, Dec 10 at 9:45 in Room 214" -> "Room 214"); one later in the head ends the head
# ("OR 2 at 9:45 AM" -> "OR 2"), so no time or date is refused as a phrase of a head or of its leading prefix.
_MONTHS = (r"(?:January|February|March|April|May|June|July|August|September|October|November|December|Jan|Feb|Mar|"
           r"Apr|Jun|Jul|Aug|Sept|Sep|Oct|Nov|Dec)")
_DT_RE = re.compile(
    r"\b\d{1,2}(?::\d{2})?\s?[AaPp]\.?[Mm]\b\.?"                                  # 9 AM, 9:45 p.m.
    r"|\b\d{1,2}:\d{2}\b"                                                          # 9:45
    r"|\b(?:[Nn]oon|[Mm]idnight)\b"
    r"|\b(?:[Mm]on|[Tt]ues|[Ww]ednes|[Tt]hurs|[Ff]ri|[Ss]atur|[Ss]un)days?\b"      # Thursday
    r"|\b(?:Mon|Tue|Tues|Wed|Thu|Thur|Thurs|Fri|Sat|Sun)\b\.?(?=,?\s*(?:\d|" + _MONTHS + r"\b))"   # Thu 9:45
    r"|\b" + _MONTHS + r"\b\.?\s*\d{1,2}(?:st|nd|rd|th)?\b(?:,?\s*\d{4}\b)?"      # Dec 10, December 10th, 2026
    r"|\b\d{1,2}(?:st|nd|rd|th)?\s+" + _MONTHS + r"\b\.?(?:,?\s*\d{4}\b)?"         # 10 December
    r"|\b\d{1,2}/\d{1,2}(?:/\d{2,4})?\b|\b\d{4}-\d{2}-\d{2}\b")                     # 12/10, 12/10/2026, 2026-12-10
_DT_JOIN = {"from", "until", "till", "to", "and"}


def _drop_datetime(head: str) -> str:
    """R6 r7 (review R6 finding 2): ``head`` without clock times and dates: leading ones (and the edge / joining words
    before them) are skipped, the first later one ends it."""
    words = head.split()
    while True:
        i = 0
        while i < len(words) and words[i].strip(",.").lower() in _HEAD_EDGE | _DT_JOIN:
            i += 1
        rest = " ".join(words[i:])
        m = _DT_RE.match(rest)
        if not m:
            break
        words = rest[m.end():].strip(" \t-–—:;,.|*").split()
    head = " ".join(words)
    m = _DT_RE.search(head)
    return head[:m.start()] if m else head


def _value_end(text: str, i: int) -> int:
    """End of a labelled value starting at ``i``: the next line break that does not start a continuation line, else
    the end of the text (R6 r5: nothing else ends it)."""
    m = _LINE_END_RE.search(text, i)
    return m.start() if m else len(text)


def _label_value(text: str, start: int) -> tuple[int, int] | None:
    """The value of a label ending at ``start``: the rest of its line, or (empty there) the next non-empty line."""
    end = _value_end(text, start)
    while not _PLACE_TOK.search(text[start:end]):
        nl = text.find("\n", end)
        if nl < 0:
            return None
        start = nl + 1
        end = _value_end(text, start)
    return start, end


def _body_spans(text: str) -> list[tuple[int, int]]:
    spans = []
    if not isinstance(text, str) or not text:
        return spans
    for rx in (_LABEL_RE, _ICS_RE, _BARE_LABEL_RE):
        for m in rx.finditer(text):
            span = _label_value(text, m.end())
            if span:
                spans.append(span)
    for m in _GOOGLE_RE.finditer(text):     # a Google Maps link after the value names the place too: withheld with it
        spans.append((m.start(1), m.end(2) if m.group(2) else m.end(1)))
    spans.sort()
    merged = []
    for s, e in spans:
        if merged and s <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(e, merged[-1][1]))
        else:
            merged.append((s, e))
    return merged


def _cap_value(v: str) -> str:
    if len(v) <= PLACE_STORE_MAX:
        return v
    cut = v[:PLACE_STORE_MAX]
    if not v[PLACE_STORE_MAX].isspace() and " " in cut:
        cut = cut.rsplit(" ", 1)[0]
    return cut.strip(" \t-–—:;,.|*")


def _clean_value(raw: str) -> str:
    v = re.sub(r"\r?\n[ \t]", "", raw).replace("\\,", ",").replace("\\;", ";")
    v = v.replace("\\n", " ").replace("\\N", " ")
    return _MAPS_URL_RE.sub("", " ".join(v.split())).strip(" \t-–—:;,.|*")


def body_places(text) -> list[str]:
    """The labelled place values written in a body (see the section comment), cleaned and cut to
    ``PLACE_STORE_MAX`` characters; [] when none."""
    out = []
    for s, e in _body_spans(text):
        v = _cap_value(_clean_value(text[s:e]))
        if v and v != PLACE_WITHHELD and _PLACE_TOK.search(v):
            out.append(v)
    return out


def place_head(value) -> str:
    """R6 r6 (review R5 finding 1): the head of one labelled value -- from its start to the first sentence / clause
    boundary, at most ``HEAD_MAX`` characters (section comment above); '' when none."""
    if not isinstance(value, str):
        return ""
    v = " ".join(value.split())
    end = len(v)
    for rx in (_HEAD_END_RE, _HEAD_LABEL_RE):
        m = rx.search(v)
        if m and m.start() < end:
            end = m.start()
    # a sentence end, not "Conf." / "Bldg." / "O.R."; r7: also with no space before a capitalised word ("OR 2.See")
    for m in re.finditer(r"\.(?=\s+[A-Z]|\s*$|[A-Z][a-z])", v[:end]):
        w = re.search(r"([A-Za-z]+)$", v[:m.start()])
        if not w or not (w.group(1).lower() in _HEAD_ABBREV
                         or (len(w.group(1)) == 1 and v[:w.start()].endswith("."))):
            end = m.start()
            break
    for m in re.finditer(r",\s*([A-Za-z0-9'’]+)", v[:end]):   # a comma that starts a new clause
        w = m.group(1)
        if w.lower() in _CLAUSE_WORDS or (w[:1].islower() and w.lower() not in GENERIC_PLACE
                                          and not any(c.isdigit() for c in w)):
            end = m.start()
            break
    words = v[:end].split(" ")
    for i, w in enumerate(words[1:], 1):                       # "Team Room Please bring ...": a clause word
        if w.strip(".,:'’\"()").lower() in _CLAUSE_WORDS:
            words = words[:i]
            break
    head = _drop_datetime(" ".join(words))      # r7: no clock time or date in a head
    if len(head) > HEAD_MAX:
        head = head[:HEAD_MAX + 1].rsplit(" ", 1)[0] if " " in head[:HEAD_MAX + 1] else head[:HEAD_MAX]
    words = head.strip(" \t-–—:;,.|*").split()
    while words and words[0].lower() in _HEAD_EDGE:
        words = words[1:]
    while words and words[-1].strip(".,").lower() in _HEAD_EDGE:
        words = words[:-1]
    return " ".join(words).strip(" \t-–—:;,.|*")


def body_heads(text) -> list[str]:
    """R6 r6: the head (:func:`place_head`) of every labelled value in a body or in a stored value (one per label,
    also a label inside another label's value: \"Room: 4B. Building: East tower.\" -> \"4B\", \"East tower\"), kept
    when it has 2+ tokens (a one-word head is matched by the single-word rules); [] when none."""
    out = []
    if not isinstance(text, str) or not text:
        return out
    raws = []
    for rx in (_LABEL_RE, _ICS_RE, _BARE_LABEL_RE):
        for m in rx.finditer(text):
            span = _label_value(text, m.end())
            if span:
                raws.append((span[0], text[span[0]:span[1]], m.group(0)))
    raws += [(m.start(1), m.group(1), "") for m in _GOOGLE_RE.finditer(text)]
    for _, raw, label in sorted(raws):
        h = place_head(_clean_value(raw))
        word = " ".join(label.replace(":", " ").split())
        if len(_ptoks(h)) == 1 and word.lower() in ("room", "meeting room", "conference room"):
            h = word + " " + h          # "Room: 12 Thanks all" -> "Room 12"
        if len(_ptoks(h)) >= 2 and h != PLACE_WITHHELD and h not in out:
            out.append(h)
    return out


def place_heads(value) -> list[str]:
    """R6 r6: the heads of one stored labelled value: its own head and the head of any label inside it."""
    out = []
    for h in [place_head(value)] + body_heads(value):
        if len(_ptoks(h)) >= 2 and h != PLACE_WITHHELD and h not in out:
            out.append(h)
    return out


def strip_body_places(text):
    """``text`` with every labelled place value replaced by ``PLACE_WITHHELD`` (the label itself stays)."""
    spans = _body_spans(text)
    if not spans:
        return text
    parts, last = [], 0
    for s, e in spans:
        parts += [text[last:s], PLACE_WITHHELD]
        last = e
    return "".join(parts + [text[last:]])


def model_view(rec):
    """R6 r3 (finding 1): the copy of a record a model prompt may serialize -- a WORK-lane record without any place field
    (``PLACE_FIELDS``); every other record unchanged. Code keeps the full record (travel time, validator, wake gate).
    R6 r4 (review R3 finding 2): a WORK-lane record's body / text also loses its labelled place values
    (:func:`strip_body_places`); the rest of the body stays (owner decision 2).
    W5: a provider-neutral task record (``ruby.task_sources``) also loses its bookkeeping (account digest, item id,
    contract tag); the ref already names the item."""
    if isinstance(rec, dict) and rec.get("task_contract") == TASK_CONTRACT:
        rec = {k: v for k, v in rec.items() if k not in TASK_BOOKKEEPING}
    if not (isinstance(rec, dict) and rec.get("lane") in POINTER_LANES):
        return rec
    out = None
    if any(k in rec for k in PLACE_FIELDS):
        out = {k: v for k, v in rec.items() if k not in PLACE_FIELDS}
    for k in BODY_FIELDS:
        v = rec.get(k)
        if isinstance(v, str) and v:
            s = strip_body_places(v)
            if s != v:
                out = dict(out if out is not None else rec)
                out[k] = s
    return out if out is not None else rec


def work_tainted(records=(), facts=()) -> bool:
    """R6 r3 (finding 2, owner decision 3): did a model call see WORK content? True when any record or learned fact it was
    shown is in the WORK lane or ``local_only``. Callers decide from what was rendered (fail closed when unknown).
    R6 r4 (review R3 finding 4): a learned fact with no lane (a row from before the lane column; what it was learned
    from is not recorded) counts as WORK here, as the dream already treats it."""
    for r in list(records or ()):
        d = dict(r) if not isinstance(r, dict) else r
        if d.get("lane") in POINTER_LANES or d.get("local_only"):
            return True
    for f in list(facts or ()):
        d = dict(f) if not isinstance(f, dict) else f
        if d.get("lane") in POINTER_LANES or d.get("local_only") or d.get("lane") is None:
            return True
    return False


def _acronym(tok: str) -> bool:
    return len(tok) >= 2 and tok.isalpha() and tok.isupper()


def _norm(tok: str) -> str:
    """Compare form: acronyms keep their case ("ED" is not "Ed", "OR" is not "or"); everything else lower case."""
    return tok if _acronym(tok) else tok.lower()


def _work_places(records) -> list[dict]:
    """Every place string of every WORK-lane record, with that record's ref: its place fields (``PLACE_FIELDS``) and,
    R6 r4, the labelled place values written in its body (:func:`body_places`; ``body`` marks them). R6 r5
    (review R4 finding 1): no title or subject travels with a place any more (see :func:`work_place_hit`)."""
    out = []
    for r in records or []:
        if not isinstance(r, dict) or r.get("lane") not in POINTER_LANES:
            continue
        for k in PLACE_FIELDS:
            v = r.get(k)
            if isinstance(v, str) and v.strip():
                out.append({"place": v, "ref": r.get("ref")})
        for k in BODY_FIELDS:
            for v in body_places(r.get(k)):
                out.append({"place": v, "ref": r.get("ref"), "body": True})
            for h in body_heads(r.get(k)):      # R6 r6: each labelled value's head, matched as a whole phrase
                out.append({"place": h, "ref": r.get("ref"), "body": True, "head": True})
            for w in label_windows(r.get(k)):   # R6 r8: each labelled value's token window
                out.append({"place": w, "ref": r.get("ref"), "body": True, "window": True})
    return out


def _contains(seq: list[str], sub: list[str]) -> bool:
    n = len(sub)
    return n > 0 and any(seq[i:i + n] == sub for i in range(len(seq) - n + 1))


def _distinctive(tok: str) -> bool:
    """A single place token that names a particular place on its own: an acronym ("ED", "ICU"; not "OR"), a code with
    a digit ("4B", "B12"), a number of 3+ digits ("214"), or a word of 3+ letters that is not a generic place word,
    stopword, template or time word ("Lakeside")."""
    if _acronym(tok):
        return tok not in _COMMON_CAPS
    low = tok.lower()
    if low.isdigit():
        return len(low) >= 3
    if any(ch.isdigit() for ch in low):
        return len(low) >= 2
    return (len(low) >= 3 and low not in GENERIC_PLACE and low not in STOPWORDS and low not in TEMPLATE_WORDS
            and low not in _TIME_WORDS)


# R6 r4 (review R3 finding 2, probe F4): dots and hyphens inside a token are joined before comparing, so "O.R. 2" is
# "OR 2", "4-B" is "4B" and "2-14" is "214"
_INNER = re.compile(r"(?<=[A-Za-z0-9])[.\-‐‑](?=[A-Za-z0-9])")


def _ptoks(text) -> list[str]:
    return _PLACE_TOK.findall(_INNER.sub("", str(text or "")))


def _cmp(tok: str) -> str:
    """R6 r4 compare form: two-letter acronyms keep their case ("ED" is not "Ed", "OR" is not "or"); everything else
    is compared in lower case ("icu" is "ICU", probe F4)."""
    return tok if (_acronym(tok) and len(tok) == 2) else tok.lower()


def _same_place(a: str, b: str) -> bool:
    return [t.lower() for t in _ptoks(a)] == [t.lower() for t in _ptoks(b)]


def _head_phrases(head: str) -> list[list[str]]:
    """R6 r6: the phrases a labelled value's head refuses: the whole head, each comma / semicolon part of it, and each
    run of 2+ capitalised or numbered tokens in a part (\"Magnolia Room\" of \"Main Campus 2nd Floor East Wing by the
    Magnolia Room\"); each of 2+ tokens."""
    out = [_ptoks(head)]
    for seg in _PLACE_SPLIT.split(head):
        toks = _ptoks(seg)
        out.append(toks)
        run = []
        for t in toks + [""]:
            if t and (t[:1].isupper() or any(c.isdigit() for c in t)):
                run.append(t)
                continue
            if len(run) >= 2:
                out.append(run)
            run = []
    uniq = []
    for c in out:
        if len(c) >= 2 and c not in uniq:
            uniq.append(c)
    return uniq


def _head_prefixes(head: str) -> list[list[str]]:
    """R6 r7 (review R6 finding 1): every leading prefix of 2 or more tokens of a head (up to the whole head, at most
    ``HEAD_MAX`` characters) and of each comma / semicolon part of it: "OR 2", "OR 2 Lunch", ... of "OR 2 Lunch will be
    provided" (also of "Building 4, OR 2 Lunch ..."). The room at the start of a labelled value is refused whatever
    follows it on the next line; a one-token head has none."""
    out = []
    for part in [head] + re.split(r"[,;]", head):
        toks = _ptoks(part)
        for k in range(2, len(toks) + 1):
            if toks[:k] not in out:
                out.append(toks[:k])
    return out


# ---------- R6 r8: the token window of a labelled value (review R7 findings 1-4) ----------
# r6 / r7 refused phrases of a *head*, and every round the rule for where a head ends leaked a room (a lower-case
# "word:" after it, a "Room:" label with the next line joined on, the room after " - " / ";" / " | ", a place named
# like a date). r8 adds a rule for the TEXT CHECK that does not depend on where the place ends. For each labelled value
# (every label :func:`body_heads` reads: ``_LABEL_RE``, ICS ``LOCATION`` / ``X-MICROSOFT-LOCATIONS``, a bare "Where" /
# "Location" line, Google's "Location ... View map"), as the collectors give it (lines joined), take the first
# ``WINDOW_TOKENS`` tokens after the label, with no boundary rule of any kind (a following "https:", "when:",
# "Time:", "Lunch ..." are just tokens). Source tokens are the r4 spelling forms (dots / hyphens inside a token
# joined: "O.R. 2" -> "OR 2", "4-B" -> "4B"); phrases are runs of COMPARE tokens, a source token split at letter /
# digit boundaries ("OR2" = "OR 2", "4B" = "4 B"), built once from the joined form and once with every inner dot /
# hyphen split ("5 West.See" -> "5 West See"); a text is compared in both forms too.
# Every text is refused that contains, as a whole phrase (compare forms as every place phrase: two-letter acronyms
# case-sensitive, everything else in lower case):
#   (a) any leading part of 2+ tokens of the window (as r7 for heads);
#   (b) any run of 2, 3 or 4 tokens with at least one DISTINCTIVE token: written with a capital, a number, a single
#       letter or an acronym -- never a function word (``FUNCTION_WORDS``) and never a token of a clock time or date
#       (``_DT_RE``; also a bare 1-2 digit hour after "at" / "by" / "from" / "until" / "to" ..., ``_HOUR_BEFORE``), so
#       "office at 3 PM" and "starts at 9" do not make "3" / "9" distinctive;
#   (c) for a place-noun label (``PLACE_NOUNS``; the labels read are "Room:", "Building:", "Bldg:", "Conference Room:",
#       "Meeting room:"): the label noun joined with the first 1..3 compare tokens ("Room: 12" -> "Room 12",
#       "Building: 4" -> "Building 4" / "Bldg 4", "Conference Room: B" -> "Conference Room B" and "Room B";
#       "Room: 4B" -> also "Room 4"), whatever follows.
#   A phrase is dropped only when each of its tokens is a time / date token or a function word ("at 9:45 AM", "we are",
#   "May 4"); times / dates are never cut out of a phrase ("May 4 Hall", "Friday Center" stay).
# Withholding is unchanged (everything after the label). Remembered values: each entry of ``work_places.json`` stores
# its body's windows (``windows``, "<label>: <window text>", at most ``WINDOW_STORE_MAX``); an entry written by r5-r7
# (no ``windows``) is re-derived from its stored value, and since its label is unknown, a value that starts with a
# 1-2 digit number or a single letter also refuses "Room" / "Building" / "Bldg" + its first 1..3 tokens.
# The r6 / r7 head phrases and the r4 / r5 single-word rules all stay (stricter is fine).
WINDOW_TOKENS = 12
WINDOW_STORE_MAX = 8
WINDOW_CHARS = 300
FUNCTION_WORDS = frozenset({"the", "a", "an", "and", "of", "to", "in", "on", "at", "for", "is", "are", "be", "will",
                            "we", "you", "i", "it", "this", "that", "with", "by", "see", "there", "your", "our"})
# + "or" written in lower case ("OR" is the operating room)
PLACE_NOUNS = frozenset({"room", "rooms", "rm", "building", "bldg", "suite", "floor", "unit", "wing", "ward", "bay",
                         "office", "clinic"})
_NOUN_ALIASES = {"building": "Bldg", "bldg": "Building"}
_UNKNOWN_LABEL_NOUNS = ("Room", "Building", "Bldg")
_WTOK_RE = re.compile(r"[A-Za-z0-9]+(?:[.\-\u2010\u2011][A-Za-z0-9]+)*")
_WSPLIT_RE = re.compile(r"[A-Za-z]+|[0-9]+")
_WUNKNOWN = "?"
_HOUR_BEFORE = {"at", "by", "from", "until", "till", "to", "before", "after", "around"}


def _function_word(tok: str) -> bool:
    return tok == "or" if tok.lower() == "or" else tok.lower() in FUNCTION_WORDS


def _wtoks(text: str, join: bool = True) -> list[tuple[list[str], bool, int]]:
    """R6 r8: the window tokens of ``text``: (compare parts, is a clock time / date token, end offset) per source token
    (r4 spelling: inner dots / hyphens joined -- ``join=False``: split there instead, so \"West.See\" is \"West\",
    \"See\"; parts split at letter / digit boundaries)."""
    dt = [m.span() for m in _DT_RE.finditer(text)]
    out = []
    for m in (_WTOK_RE if join else _PLACE_TOK).finditer(text):
        parts = _WSPLIT_RE.findall(re.sub(r"[.\-\u2010\u2011]", "", m.group(0)))
        if parts:
            is_dt = any(s < m.end() and m.start() < e for s, e in dt) or (     # a bare hour: "starts at 9"
                len(parts) == 1 and parts[0].isdigit() and len(parts[0]) <= 2 and bool(out)
                and "".join(out[-1][0]).lower() in _HOUR_BEFORE)
            out.append((parts, is_dt, m.end()))
    return out


def _wdistinctive(parts: list[str], is_dt: bool) -> bool:
    if is_dt:
        return False
    tok = "".join(parts)
    if _function_word(tok):
        return False
    return tok[:1].isupper() or any(c.isdigit() for c in tok) or len(tok) == 1 or _acronym(tok)


def _window_text(value: str) -> str:
    """The first ``WINDOW_TOKENS`` tokens of a labelled value (from the label on, lines joined), as text."""
    v = re.sub(r"\r?\n[ \t]", "", value[:4000]).replace("\\,", ",").replace("\\;", ";")
    v = " ".join(v.replace("\\n", " ").replace("\\N", " ").split())
    if v.startswith(PLACE_WITHHELD):
        return ""
    toks = _wtoks(v)
    if not toks:
        return ""
    return v[:toks[:WINDOW_TOKENS][-1][2]][:WINDOW_CHARS]


def label_windows(text) -> list[str]:
    """R6 r8: the token window of every labelled value in a body (or stored value), as "<label>: <window text>" (the
    label as written, its colon / ICS parameters dropped; "Location" for Google's block); [] when none."""
    out = []
    if not isinstance(text, str) or not text:
        return out
    found = []
    for rx in (_LABEL_RE, _ICS_RE, _BARE_LABEL_RE):
        for m in rx.finditer(text):
            span = _label_value(text, m.end())
            if span:
                found.append((span[0], " ".join(m.group(0).split(";")[0].replace(":", " ").split())))
    found += [(m.start(1), "Location") for m in _GOOGLE_RE.finditer(text)]
    for start, label in sorted(found):
        w = _window_text(text[start:])
        s = f"{label or 'Location'}: {w}"
        if w and s not in out:
            out.append(s)
    return out


@functools.lru_cache(maxsize=8192)
def window_phrases(window: str) -> frozenset:
    """R6 r8: the phrases (tuples of compare tokens, :func:`_cmp`) one window refuses (section comment above).
    ``window``: \"<label>: <window text>\"; label ``?`` = a value stored by r5-r7 (label unknown). Phrases are runs of
    compare tokens (a source token split at letter / digit boundaries: \"2.See\" -> \"2\", \"See\"), each with the
    time / date mark of its source token."""
    label, _, body = window.partition(": ")
    out = set()
    for join in (True, False):      # the r4 joined spelling (\"O.R. 2\" -> \"OR 2\") and split at every dot / hyphen
        _window_phrases(label, [(p, dt) for parts, dt, _ in _wtoks(body, join)[:WINDOW_TOKENS] for p in parts], out)
    return frozenset(out)


def _window_phrases(label: str, toks: list[tuple[str, bool]], out: set) -> None:
    norm = [_cmp(p) for p, _ in toks]

    def add(i, j):
        if all(dt or _function_word(p) for p, dt in toks[i:j]):
            return                                  # only times / dates and function words: dropped
        if j - i >= 2:
            out.add(tuple(norm[i:j]))

    n = len(toks)
    for k in range(2, n + 1):                       # (a) every leading part of 2+ tokens
        add(0, k)
    for size in (2, 3, 4):                          # (b) runs of 2-4 tokens with a distinctive token
        for i in range(n - size + 1):
            if any(_wdistinctive([p], dt) for p, dt in toks[i:i + size]):
                add(i, i + size)
    words = label.split()
    nouns = []
    if words and words[-1].lower() in PLACE_NOUNS:  # (c) \"Room: 12\" -> \"Room 12\"
        nouns = [words, words[-1:]]
        alias = _NOUN_ALIASES.get(words[-1].lower())
        if alias:
            nouns.append([alias])
    elif label == _WUNKNOWN and toks:               # r5-r7 entry: label unknown, short first token
        first = toks[0][0]
        if (first.isdigit() and len(first) <= 2) or len(first) == 1:
            nouns = [[w] for w in _UNKNOWN_LABEL_NOUNS]
    for noun in nouns:
        head = tuple(_cmp(p) for w in noun for p in _WSPLIT_RE.findall(w))
        for k in range(1, min(3, n) + 1):
            out.add(head + tuple(norm[:k]))


def _window_hit(phrases, text_norms: list[list[str]], grams: dict, title: list[str]) -> bool:
    for ph in phrases:
        n = len(ph)
        if n not in grams:
            grams[n] = {tuple(tn[i:i + n]) for tn in text_norms for i in range(len(tn) - n + 1)}
        if ph in grams[n] and not (title and _contains(title, list(ph))):
            return True
    return False


def work_place_hit(text: str, records, item: dict | None = None, extra=(), extra_body=(), extra_heads=(),
                  extra_windows=()) -> bool:
    """R6 r3/r4/r5 ``work_location``: does ``text`` name the place of any WORK-lane record in ``records`` (place fields
    and, r4, labelled place values in a WORK body), or a place in ``extra`` (r4: the calendar part of the place
    denylist, :func:`place_denylist`: WORK calendar places from 7 days back to 30 days ahead) or ``extra_body`` (the
    labelled body places of the last 30 days)? Every place is checked on its own (r5: a labelled line only ever adds
    places). Exact tokens and phrases of the stored place, never a guess:
    - a whole place segment (the place split at commas / semicolons / slashes / dashes) of 2+ words, contiguous
      ("OR 2", "5 West", "Meeting Room", "Lakeside wing Room 214"), and a 2-3 word segment with a digit written
      without spaces ("OR2");
    - any distinctive single token of it (:func:`_distinctive`): an acronym ("ED", "ICU"), a code with a digit
      ("4B"), a 3+ digit number ("214"), and -- r4 (finding 3) -- a 3+ letter word only where the text writes it
      with a capital ("Lakeside", "Dallas"; "the pharmacy" / "safety minutes" pass);
    - for a text filed under the event itself or its leave-by record (``event_ref``), or under the mail / note whose
      body holds the place: any token of 2+ characters, whatever its case.
    Two-letter acronyms compare case-sensitively ("ED" never matches the name "Ed", "OR 2" never matches "1 or 2");
    everything else case-insensitively; dots / hyphens inside a token are joined ("O.R. 2", "4-B", "2-14"). Generic
    place words alone ("room", "office", "wing") and 1-2 digit numbers alone never refuse a text about another item;
    ``GENERIC_PLACE``. A long labelled value (``LONG_PLACE_TOKENS``) ignores common words (section comment above).
    R6 r5 (review R4 finding 1), the only title exemption: when the text is filed under a calendar event, words and
    phrases of THAT event's own title may be named, for any place except that event's own location (and its other
    own places). No other title and never a mail or note subject loosens the check.
    R6 r6 (review R5 finding 1): the head of every labelled value (:func:`place_head`; derived from the body, from a
    remembered value, or stored with it: ``extra_heads``) is matched as whole phrases (:func:`_head_phrases`), whatever
    its words and wherever the item is filed, with the same spelling forms ("OR2", "O.R. 2", "4-B").
    R6 r7 (review R6 finding 1): and every leading prefix of 2+ tokens of a head and of its comma parts
    (:func:`_head_prefixes`), so the room at the start of a labelled value is refused whatever the next line says.
    R6 r8 (review R7 findings 1-4): and the phrases of the token window of every labelled value
    (:func:`window_phrases`; from the body, from a remembered value -- ``extra_body`` --, or stored with it:
    ``extra_windows``), whatever its words and wherever the item is filed, with the same title exemption."""
    item = item or {}
    places = _work_places(records)
    if item.get("lane") in POINTER_LANES:     # the item's own place, even when the caller did not pass it in records
        places += [dict(p, mine=True) for p in _work_places([item])]
    seen = set()
    for x, body in [(x, False) for x in extra or ()] + [(x, True) for x in extra_body or ()]:
        if isinstance(x, str) and x.strip() and (x, body) not in seen:
            seen.add((x, body))
            places.append({"place": x, "ref": None, "body": body})
    # R6 r6 (review R5 finding 1): the heads of remembered labelled values (derived again from the value, plus any
    # head stored with it), matched as whole phrases
    heads = [h for x in extra_body or () if isinstance(x, str) for h in place_heads(x)]
    for h in heads + [h for h in extra_heads or () if isinstance(h, str)]:
        if len(_ptoks(h)) >= 2 and (h, "head") not in seen:
            seen.add((h, "head"))
            places.append({"place": h, "ref": None, "body": True, "head": True})
    # R6 r8 (review R7): the token windows of remembered labelled values (derived again from the value, plus the
    # windows stored with it; "?: <value>" = an entry written by r5-r7, label unknown)
    wins = ["Location: " + w for x in extra_body or () if isinstance(x, str) for w in [_window_text(x)] if w]
    for w in wins + [w for w in extra_windows or () if isinstance(w, str)]:
        if (w, "window") not in seen:
            seen.add((w, "window"))
            places.append({"place": w, "ref": None, "body": True, "window": True})
    if not places:
        return False
    ttoks = _ptoks(text)
    tnorm = [[_cmp(p) for t in toks for p in _WSPLIT_RE.findall(t)]      # r8: compare parts ("OR2" = "OR 2"), with
             for toks in (ttoks, _PLACE_TOK.findall(str(text or "")))]   # inner dots / hyphens joined, and split
    grams: dict = {}
    words = [_cmp(t) for t in ttoks]
    wset = set(words)
    lower = {t.lower() for t in ttoks}
    capset = {t.lower() for t in ttoks if t[:1].isupper()}
    own = {item.get("ref"), item.get("event_ref")} - {None}
    ex_title, own_loc = [], None
    if item.get("source") == "calendar":
        ex_title = [_cmp(t) for t in _ptoks(item.get("title"))]
        own_loc = item.get("location") if isinstance(item.get("location"), str) else None
    for p in places:
        mine = p.get("mine") or (p["ref"] is not None and p["ref"] in own)
        exempt = bool(ex_title) and not mine and not (own_loc and _same_place(p["place"], own_loc))
        title = ex_title if exempt else []
        tset = {t.lower() for t in title}
        if p.get("window"):   # r8: the token window of a labelled value -- whole phrases (window_phrases)
            wtitle = [_cmp(x) for t in _ptoks(item.get("title")) for x in _WSPLIT_RE.findall(t)] if title else []
            if own_loc and exempt:
                loc = [_cmp(x) for t in _ptoks(own_loc) for x in _WSPLIT_RE.findall(t)]
                if loc and _contains([_cmp(x) for t in _ptoks(p["place"]) for x in _WSPLIT_RE.findall(t)], loc):
                    wtitle = []      # the filed-under event's own place is in this window: no title exemption
            if _window_hit(window_phrases(p["place"]), tnorm, grams, wtitle):
                return True
            continue
        if p.get("head"):   # r6: the head of a labelled value -- whole phrases only, however common the words
            # r7 (review R6 finding 1): also every leading prefix of 2+ tokens of the head ("OR 2" of "OR 2 Lunch will
            # be provided": the collectors join the line after the room to it)
            for toks in _head_phrases(p["place"]) + _head_prefixes(p["place"]):
                norm = [_cmp(t) for t in toks]
                if not _contains(title, norm) and _contains(words, norm):
                    return True
                squash = "".join(toks).lower()
                if (len(toks) <= 3 and any(ch.isdigit() for ch in squash) and squash not in tset
                        and squash in lower):
                    return True
            continue
        long_value = bool(p.get("body")) and len(_ptoks(p["place"])) > LONG_PLACE_TOKENS
        for seg in _PLACE_SPLIT.split(p["place"]):
            toks = _ptoks(seg)
            if not toks:
                continue
            norm = [_cmp(t) for t in toks]
            if len(norm) >= 2 and not _contains(title, norm) and _contains(words, norm):
                return True
            if long_value:   # r5: the head of a run-on segment, 3+ tokens with one uncommon word ("Conference Room B")
                for k in range(3, min(len(norm), LONG_PLACE_TOKENS) + 1):
                    if (any(t.lower() not in COMMON_WORDS for t in toks[:k]) and not _contains(title, norm[:k])
                            and _contains(words, norm[:k])):
                        return True
            squash = "".join(toks).lower()
            if (2 <= len(toks) <= 3 and any(ch.isdigit() for ch in squash) and squash not in tset
                    and squash in lower):
                return True
            for idx, (raw, n) in enumerate(zip(toks, norm)):
                if raw.lower() in tset:
                    continue
                if (long_value and raw.isalpha() and not _acronym(raw)
                        and (idx >= LONG_PLACE_TOKENS or raw.lower() in COMMON_WORDS)):
                    continue
                if mine:
                    if (len(raw) >= 2 and raw.lower() not in STOPWORDS
                            and raw.lower() not in TEMPLATE_WORDS | _TIME_WORDS and n in wset):
                        return True
                elif _distinctive(raw):
                    if raw.isalpha() and not _acronym(raw):
                        if raw.lower() in capset:
                            return True
                    elif n in wset:
                        return True
    return False


# ---------- R6 r4: the place denylist (review R3 finding 2) ----------
# ``work_places.json`` in the data dir, never shown to any model: the places (location strings only; no title, time or
# any other field) of the WORK-lane calendar events from 7 days back to 30 days ahead -- a place-only calendar pass with
# the calendar collector's own permissions and lane mapping (``collectors.calendar.collect_places``, run by the tick at
# most every ``PLACES_REFRESH_H`` hours) -- and the labelled place values of WORK mail / note bodies seen in the last
# ``BODY_PLACE_DAYS`` days (:func:`remember_body_places`). :func:`validate` compares every text with it. Missing or
# unreadable file = no extra places (the collected records still apply); a failed pass keeps the last list. R6 r5
# (review R4 finding 4): each pass records its result (``fetched_at`` + ``count`` / ``failed_at`` + ``failures``),
# shown read-only by the Controls status as ``place_list`` (:func:`place_list_health`).
PLACES_FILE = "work_places.json"
PLACES_SCHEMA = "ruby-work-places/v1"
PLACES_REFRESH_H = 6
PLACES_RETRY_H = 1
BODY_PLACE_DAYS = 30
PLACES_MAX = 2000
_PLACES_CACHE: dict = {}
# Older Windows writers used the local ANSI code page. New writes are always UTF-8.
_WINDOWS_PLACE_CODEC = locale.getencoding() if os.name == "nt" else None


def _places_path(data_dir=None) -> Path:
    if data_dir is None:
        from . import paths
        data_dir = paths.data_dir()
    return Path(data_dir) / PLACES_FILE


def _places_doc(path: Path, *, snapshot: bytes | None = None) -> dict:
    try:
        raw = path.read_bytes() if snapshot is None else snapshot
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            if not _WINDOWS_PLACE_CODEC:
                return {}
            text = raw.decode(_WINDOWS_PLACE_CODEC)
        doc = json.loads(text)
    except (OSError, ValueError):
        return {}
    return doc if isinstance(doc, dict) and doc.get("schema") == PLACES_SCHEMA else {}


def _denylist_parts(data_dir=None) -> tuple[list[str], list[str], list[str], list[str]]:
    """(calendar places, remembered labelled body places, R6 r6: the heads stored with them, R6 r8: their token
    windows) of the denylist file, each de-duplicated. Cached by exact file contents. Missing / unreadable file: ([], [], [], []) --
    only the records passed in (the 24 h snapshot) are checked."""
    try:
        path = _places_path(data_dir)
        # A rewrite can retain both size and mtime. Parse the exact snapshot compared.
        snapshot = path.read_bytes()
        hit = _PLACES_CACHE.get(str(path))
        if hit is not None and hit[0] == snapshot:
            return hit[1]
        doc = _places_doc(path, snapshot=snapshot)
        parts = []
        for raw in (list((doc.get("calendar") or {}).get("places") or []),
                    [_cap_value(e.get("place")) if isinstance(e.get("place"), str) else None
                     for e in doc.get("body") or [] if isinstance(e, dict)]):
            out, seen = [], set()
            for p in raw:
                if isinstance(p, str) and p.strip() and p not in seen:
                    seen.add(p)
                    out.append(p)
            parts.append(out)
        heads, wins = [], []
        for e in doc.get("body") or []:
            for h in (e.get("heads") if isinstance(e, dict) and isinstance(e.get("heads"), list) else []):
                if isinstance(h, str) and h.strip() and h not in heads:
                    heads.append(h)
            if not isinstance(e, dict):
                continue
            # R6 r8: the windows stored with the value; an entry written by r5-r7 (no ``windows``): its value with the
            # label unknown ("?: <value>", :func:`window_phrases`)
            ws = e.get("windows") if isinstance(e.get("windows"), list) else (
                [_WUNKNOWN + ": " + _window_text(e["place"])] if isinstance(e.get("place"), str)
                and _window_text(e["place"]) else [])
            for w in ws[:WINDOW_STORE_MAX]:
                if isinstance(w, str) and w.strip() and w not in wins:
                    wins.append(w)
        res = (parts[0], parts[1], heads, wins)
        _PLACES_CACHE[str(path)] = (snapshot, res)
        return res
    except Exception:  # noqa: BLE001 — no extra places; the records passed in still apply
        return [], [], [], []


def place_denylist(data_dir=None) -> list[str]:
    """Every place in the denylist file (calendar pass + remembered body places), de-duplicated."""
    cal, body = _denylist_parts(data_dir)[:2]
    return cal + [p for p in body if p not in cal]


def _write_places(path: Path, doc: dict) -> None:
    doc = dict(doc, schema=PLACES_SCHEMA)
    tmp = path.with_name(f"{path.name}.tmp{os.getpid()}")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(doc, f, sort_keys=True, ensure_ascii=False)
    os.replace(tmp, path)


def _ts(text):
    try:
        return datetime.fromisoformat(str(text))
    except (TypeError, ValueError):
        return None


def places_due(data_dir, now: datetime) -> bool:
    """Is a place-only calendar pass due? No list yet, the last pass older than ``PLACES_REFRESH_H`` hours, and a
    failed attempt not retried within ``PLACES_RETRY_H``."""
    cal = _places_doc(_places_path(data_dir)).get("calendar") or {}
    last, tried = _ts(cal.get("fetched_at")), _ts(cal.get("attempted_at"))
    if tried is not None and now - tried < timedelta(hours=PLACES_RETRY_H):
        return False
    return last is None or now - last >= timedelta(hours=PLACES_REFRESH_H)


def save_calendar_places(data_dir, places, now: datetime, *, ok: bool, window=None, merge: bool = False) -> None:
    """Replace the calendar part of the denylist (``ok``; ``merge``: a truncated pass, added to the last list), or note
    a failed attempt and keep the last list."""
    path = _places_path(data_dir)
    doc = _places_doc(path)
    cal = dict(doc.get("calendar") or {})
    cal["attempted_at"] = now.isoformat()
    if ok:
        uniq = []
        for p in list(places or []) + (list(cal.get("places") or []) if merge else []):
            if isinstance(p, str) and p.strip() and p not in uniq:
                uniq.append(p)
        cal.update(places=uniq[:PLACES_MAX], fetched_at=now.isoformat(), window=list(window or ()), failures=0,
                   count=len(uniq[:PLACES_MAX]))
    else:   # R6 r5 (review R4 finding 4): the failure is recorded (status ``place_list``); the last list is kept
        n = cal.get("failures")
        cal.update(failed_at=now.isoformat(), failures=(n if isinstance(n, int) and n >= 0 else 0) + 1)
    doc["calendar"] = cal
    _write_places(path, doc)


def place_list_health(data_dir=None, now: datetime | None = None) -> dict:
    """R6 r5 (review R4 finding 4), read-only, for the Controls status (``place_list``): how the place-only calendar
    pass is doing. ``state``: ``ok`` (last pass succeeded), ``failing`` (the last ``failures`` passes in a row failed;
    the last good list is still used), ``never`` (no successful pass yet: only the 24 h snapshot's places and the
    remembered body places are checked), ``unreadable`` (the file exists but cannot be read: no extra places at all
    until the next pass rewrites it). Counts only; no place is ever returned."""
    path = _places_path(data_dir)
    out = {"state": "never", "fetched_at": None, "failed_at": None, "failures": 0, "calendar_places": 0,
           "body_places": 0, "refresh_hours": PLACES_REFRESH_H}
    try:
        if not path.exists():
            return out
        doc = _places_doc(path)
    except Exception:  # noqa: BLE001
        doc = {}
    if not doc:
        return dict(out, state="unreadable")
    cal = doc.get("calendar") if isinstance(doc.get("calendar"), dict) else {}
    cal_n, body_n = (len(x) for x in _denylist_parts(data_dir)[:2])
    n = cal.get("failures")
    fails = n if isinstance(n, int) and n >= 0 else 0
    out.update(fetched_at=cal.get("fetched_at"), failed_at=cal.get("failed_at"), failures=fails,
               calendar_places=cal_n, body_places=body_n)
    if fails:
        out["state"] = "failing"
    elif _ts(cal.get("fetched_at")) is not None:
        out["state"] = "ok"
    if now is not None and _ts(cal.get("fetched_at")) is not None:
        out["age_hours"] = round((now - _ts(cal.get("fetched_at"))).total_seconds() / 3600, 1)
    return out


def remember_body_places(data_dir, records, now: datetime) -> int:
    """Add the labelled place values of the WORK-lane records' bodies (:func:`body_places`) to the denylist, refresh
    their ``seen`` time and drop entries not seen for ``BODY_PLACE_DAYS`` days. Writes only on a change. -> new.
    R6 r6 (review R5 finding 1): each entry also stores the heads of the labelled values of its body (``heads``,
    :func:`body_heads` of the full body text, so a label past the 120-character cut keeps its head).
    R6 r8 (review R7): and the token windows of the labelled values of its body (``windows``, :func:`label_windows`,
    at most ``WINDOW_STORE_MAX``)."""
    found, heads, wins = [], {}, {}
    for r in records or []:
        if isinstance(r, dict) and r.get("lane") in POINTER_LANES:
            for k in BODY_FIELDS:
                text = r.get(k)
                for v in body_places(text):
                    if v not in found:
                        found.append(v)
                    hs = heads.setdefault(v, [])
                    for h in place_heads(v) + body_heads(text):
                        if h not in hs:
                            hs.append(h)
                    ws = wins.setdefault(v, [])
                    for w in label_windows(text):
                        if w not in ws and len(ws) < WINDOW_STORE_MAX:
                            ws.append(w)
    path = _places_path(data_dir)
    doc = _places_doc(path)
    old = [e for e in doc.get("body") or [] if isinstance(e, dict) and isinstance(e.get("place"), str)]
    cutoff = now - timedelta(days=BODY_PLACE_DAYS)
    keep = [e for e in old if (_ts(e.get("seen")) or now) >= cutoff and e["place"] not in found]
    day = now.date().isoformat()
    new = [p for p in found if p not in {e["place"] for e in old}]
    stale = [e for e in old if e["place"] in found and (str(e.get("seen", ""))[:10] != day
                                                          or e.get("heads") != heads.get(e["place"])
                                                          or e.get("windows") != wins.get(e["place"]))]
    if not new and not stale and len(keep) + len(found) == len(old):
        return 0
    doc["body"] = (keep + [{"place": p, "seen": now.isoformat(), "heads": heads.get(p, []), "windows": wins.get(p, [])}
                           for p in found])[-PLACES_MAX:]
    _write_places(path, doc)
    return len(new)


def location_words(item: dict) -> set[str]:
    """R6 r2 helper kept for callers: the content words of a WORK-lane calendar event's own location (minus its title's
    words and the fixed template / time words). R6 r3: the rule itself is :func:`work_place_hit` over all records."""
    item = item or {}
    if item.get("lane") not in POINTER_LANES or item.get("source") != "calendar":
        return set()
    return (content_tokens(item.get("location")) - content_tokens(item.get("title"))
            - {_stem(w) for w in TEMPLATE_WORDS | _TIME_WORDS})


def fact_records(facts) -> list[dict]:
    """S13.1 (G2): learned facts that are WORK-lane or ``local_only`` as validator-only pseudo-records (lane ``work``,
    ``local_only``), passed to :func:`validate` with the snapshot records. Since 2026-12-04 (the owner's explicit
    decision, see the module docstring) they no longer feed a content-overlap rule; the remaining record-driven rules
    (``employee_name``, ``street_address``) still see them. Never part of the prompt, the wake hash or a stored
    snapshot."""
    out = []
    for f in facts or []:
        d = dict(f)
        if not (d.get("lane") in POINTER_LANES or d.get("local_only")):
            continue
        text = " ".join(str(x) for x in (d.get("fact"), d.get("topic")) if x)
        if text.strip():
            out.append({"lane": "work", "local_only": True, "source": "learned_fact", "ref": f"fact:{d.get('id')}",
                        "text": text})
    return out


def _stem(tok: str) -> str:
    for suf in ("ings", "ing", "ers", "ies", "es", "ed", "er", "s"):
        if len(tok) > len(suf) + 3 and tok.endswith(suf):
            return tok[: -len(suf)]
    return tok


def content_tokens(text: str | None) -> set[str]:
    out = set()
    for t in verbatim.tokens(text):
        if t.isdigit() and len(t) < 3:
            continue
        if len(t) < 3 or t in STOPWORDS:
            continue
        out.add(_stem(t))
    return out


def _texts(rec: dict) -> list[str]:
    out = []
    for k in WORK_TEXT_FIELDS:
        v = rec.get(k)
        if isinstance(v, str):
            out.append(v)
        elif isinstance(v, list):
            out.extend(str(x.get("name") if isinstance(x, dict) else x) for x in v)
    return out


def _configured_label() -> str:
    return lane_label()


def _shift_marked(rec: dict) -> bool:
    if any(rec.get(k) for k in EMPLOYEE_FIELDS):
        return True
    return any("shift" in str(rec.get(k) or "").casefold() for k in ("calendar", "title", "project", "list"))


def employee_name_set(records: list, extra=()) -> set[str]:
    names = {t for n in extra for t in verbatim.tokens(n) if len(t) >= 2}
    for r in records:
        if r.get("lane") != "business" or not _shift_marked(r):
            continue
        for k in EMPLOYEE_FIELDS:
            v = r.get(k)
            for n in ([v] if isinstance(v, str) else v or []):
                names |= {t for t in verbatim.tokens(str(n)) if len(t) >= 2}
        place = set(verbatim.tokens(r.get("location")))
        for w in _CAP_WORD.findall(str(r.get("title") or "")):
            t = verbatim.tokens(w)
            if t and t[0] not in TITLE_GENERIC and t[0] not in place and len(t[0]) >= 2:
                names.add(t[0])
    return names


def _street_lines(records: list, home_addresses=()) -> list[list[str]]:
    lines = []
    for a in home_addresses or ():
        lines.append(verbatim.tokens(str(a).split(",", 1)[0]))
    for r in records:
        for k in ("location", "address"):
            v = r.get(k)
            m = STREET_RE.search(v) if isinstance(v, str) else None
            if m:
                lines.append(verbatim.tokens(m.group(0)))
    return [ln[:2] for ln in lines if len(ln) >= 2]


def _has_address(text: str, records: list, home_addresses=()) -> bool:
    if STREET_RE.search(text):
        return True
    toks = verbatim.tokens(text)
    pairs = set(zip(toks, toks[1:]))
    return any(tuple(ln) in pairs for ln in _street_lines(records, home_addresses))


def validate(text: str, *, kind: str, item: dict | None, records: list, home_addresses=(), employee_names=(),
             lane_label: str | None = None, places=None) -> Verdict:
    """``lane_label``: the pointer template's lane label; None = the data dir's configured one (default "WORK").
    ``places`` (R6 r4): the extra WORK places to refuse (checked as calendar places); None = the data dir's place
    denylist (:func:`place_denylist`; r5: its remembered body places keep the labelled-value rule)."""
    item = item or {}
    label = lane_label if lane_label is not None else _configured_label()
    if secrets.contains(text):
        return Verdict(False, "secret")
    if pointer_only(item) and kind == "question":
        return Verdict(False, "pointer_only_question")
    # work_content_overlap removed 2026-12-04 (the owner's explicit decision; see the module docstring).
    template = POINTER_RE if label == DEFAULT_LANE_LABEL else pointer_re(label)
    if template_only(item) and not template.match(" ".join(text.split())):   # R6: no longer every WORK-lane item
        return Verdict(False, "pointer_only_template")
    if places is None:   # R6 r4: + WORK places beyond the collected window (r5: body places with their own rule;
        deny, deny_body, deny_heads, deny_wins = _denylist_parts()   # r6: + their heads; r8: + their windows)
    else:
        deny, deny_body, deny_heads, deny_wins = places, (), (), ()
    if work_place_hit(text, records, item, deny, deny_body, deny_heads, deny_wins):   # R6 r3: never ANY WORK place
        return Verdict(False, "work_location")
    names = employee_name_set(records, employee_names)
    if names & set(verbatim.tokens(text)):
        return Verdict(False, "employee_name")
    if _has_address(text, records, home_addresses):
        return Verdict(False, "street_address")
    if CLAIM_RE.search(text):
        return Verdict(False, "completed_action_claim")
    rule = schedule_evidence.refusal(text, item, records)
    if rule:
        return Verdict(False, rule)
    return Verdict(True)