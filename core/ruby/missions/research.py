"""Mission research and packet preparation (Beta 5 E/F).

``prepare(event, catalog, *, fetch, gate, now) -> dict[str, str]`` turns one shared mission event and the operator-
approved catalog entry it names into inert text outputs keyed by logical name (no paths):

=============  ==========================================
kind           outputs
=============  ==========================================
conference     ``brief``, ``comparison``, ``intro1``, ``intro2``
meeting        ``brief``, ``checklist``
deadline       ``brief``, ``checklist``
comparison     ``brief``, ``comparison``
=============  ==========================================

Rules (Beta5.md "Research and documents", review-privacy 4, review-runtime 5):

- Only catalog URLs are read, through the injected ``fetch`` (production: :func:`ruby.missions.transport
  .production_fetch`). Event fields (title, goals, ids) are never put in a request; nothing found in a page (links,
  ``sameAs``, "next" instructions) is ever fetched. Explicit local catalog materials (``text``) need no network.
  ``fetch=None`` with a URL source refuses (``fetch_unavailable``); there is no implicit network.
- ``gate()`` (fresh zero-argument bool) is checked before every read (local or public) and before release; a closed
  gate refuses (``gate_closed``) and nothing is returned.
- Page text is data. Every fact in an output is a :class:`Claim` with a dated, typed :class:`Citation` whose
  character span in the source document is re-read and compared by :func:`verify` before release. Inference
  (relevance, overlap, choice, trade-offs), uncertainties / conflicts and missing evidence are separate, labelled
  sections. No padding: sparse material gives a partial packet that says how sparse it is (Missing evidence); too
  little evidence for a required output refuses (``insufficient_evidence``).
- Relevance ranks sessions by goals matched in their title, track or topics, then your goal order and start time.
  Abstract text is shown (cited) but never ranks, picks or chooses a draft recipient, so keyword stuffing in a
  description cannot steer the choice; :func:`verify` re-checks the basis (``choice:*``, ``sparse:undisclosed``).
- Drafts are built only from cited source values and fixed wording: the user's goals (private) are never quoted in a
  draft (``intros:private_text``), and no draft claims the user will attend.
- Outputs are inert UTF-8 (:mod:`ruby.missions.render`); drafts are plain text, unsent and marked as drafts.
- No file writes, no model, no log output; failures are :class:`ResearchRefused` with content-free codes only.
"""
from __future__ import annotations

import hashlib
import json
import re
import time
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Callable

from . import render as R
from .transport import FetchRefused, check_url

CATALOG_SCHEMA = "ruby.missions.catalog/1"
KINDS = ("conference", "meeting", "deadline", "comparison")
LANES = ("personal", "business")
ROLES = ("agenda", "speakers", "requirements", "options", "reference")
FORMATS = {"ruby_text/1": "text/plain", "schema_org_jsonld": "text/html"}
OUTPUTS = {
    "conference": ("brief", "comparison", "intro1", "intro2"),
    "meeting": ("brief", "checklist"),
    "deadline": ("brief", "checklist"),
    "comparison": ("brief", "comparison"),
}
MAX_PUBLIC_READS = 6
MAX_SOURCES = 8
MAX_LOCAL_TEXT = 256 * 1024
BUDGET_S = 30.0
MAX_RECORDS = 400
MAX_LINE = 4000
MAX_JSONLD_BLOCKS = 8
MAX_GOALS = 8
TOP_SESSIONS = 3

_KEY = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")
_SOURCE_ID = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")
_EVENT_KEYS = frozenset({"id", "revision", "lane", "kind", "title", "deadline", "goals", "catalog_id"})
_CATALOG_KEYS = frozenset({"schema", "catalog_id", "kind", "name", "allowed_hosts", "sources"})
_SOURCE_KEYS = frozenset({"id", "role", "format", "url", "text", "as_of", "label"})
_UNSAFE_CHARS = re.compile("[\u0000-\u001f\u007f-\u009f\u200b-\u200f\u202a-\u202e\u2060-\u2069\ufeff]")


class ResearchRefused(Exception):
    """Preparation did not produce a verified packet. ``code`` and ``details`` are content-free (catalog keys and
    reason codes only); ``retryable`` is True only when a safe transient read failed."""

    def __init__(self, code: str, details=(), *, retryable: bool = False):
        super().__init__(code)
        self.code = code
        self.details = tuple(str(d) for d in details)
        self.retryable = retryable


# ---------------------------------------------------------------- inputs

def _short_text(value, limit: int) -> bool:
    return (isinstance(value, str) and 0 < len(value) <= limit and value.strip() == value and value != ""
            and not _UNSAFE_CHARS.search(value))


def _aware(text) -> datetime | None:
    if not isinstance(text, str) or len(text) > 40:
        return None
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    return dt if dt.tzinfo is not None and dt.utcoffset() is not None else None


def _iso_date(text) -> date | None:
    if not isinstance(text, str) or len(text) != 10:
        return None
    try:
        return date.fromisoformat(text)
    except ValueError:
        return None


def validate_event(event) -> dict:
    """The shared mission event, exactly: ``id, revision, lane, kind, title, deadline, goals, catalog_id``."""
    bad: list[str] = []
    if not isinstance(event, dict) or set(event) != _EVENT_KEYS:
        raise ResearchRefused("event_invalid", ["keys"])
    if not isinstance(event["id"], str) or not _KEY.match(event["id"]):
        bad.append("id")
    rev = event["revision"]
    if not isinstance(rev, int) or isinstance(rev, bool) or rev < 1:
        bad.append("revision")
    if event["lane"] not in LANES:
        bad.append("lane")
    if event["kind"] not in KINDS:
        bad.append("kind")
    if not _short_text(event["title"], 120):
        bad.append("title")
    if _aware(event["deadline"]) is None:
        bad.append("deadline")
    goals = event["goals"]
    if (not isinstance(goals, list) or len(goals) > MAX_GOALS or not all(_short_text(g, 80) for g in goals)
            or len({g.casefold() for g in goals}) != len(goals)):
        bad.append("goals")
    if not isinstance(event["catalog_id"], str) or not _KEY.match(event["catalog_id"]):
        bad.append("catalog_id")
    if bad:
        raise ResearchRefused("event_invalid", bad)
    return event


def validate_catalog(catalog) -> dict:
    """Strict ``ruby.missions.catalog/1`` entry (see the module report for the schema). Unknown keys refuse."""
    bad: list[str] = []
    if not isinstance(catalog, dict) or set(catalog) != _CATALOG_KEYS:
        raise ResearchRefused("catalog_invalid", ["keys"])
    if catalog["schema"] != CATALOG_SCHEMA:
        bad.append("schema")
    if not isinstance(catalog["catalog_id"], str) or not _KEY.match(catalog["catalog_id"]):
        bad.append("catalog_id")
    if catalog["kind"] not in KINDS:
        bad.append("kind")
    if not _short_text(catalog["name"], 120):
        bad.append("name")
    hosts = catalog["allowed_hosts"]
    if not isinstance(hosts, list) or len(hosts) > MAX_PUBLIC_READS or not all(
            isinstance(h, str) and h == h.lower() and re.fullmatch(r"[a-z0-9.-]{1,253}", h) for h in hosts):
        bad.append("allowed_hosts")
        hosts = []
    sources = catalog["sources"]
    if not isinstance(sources, list) or not 1 <= len(sources) <= MAX_SOURCES:
        raise ResearchRefused("catalog_invalid", bad + ["sources"])
    seen, public = set(), 0
    for i, src in enumerate(sources):
        tag = f"sources[{i}]"
        if not isinstance(src, dict) or not {"id", "role", "format"} <= set(src) or not set(src) <= _SOURCE_KEYS:
            bad.append(tag)
            continue
        if not isinstance(src["id"], str) or not _SOURCE_ID.match(src["id"]) or src["id"] in seen:
            bad.append(f"{tag}.id")
        seen.add(src.get("id"))
        if src["role"] not in ROLES:
            bad.append(f"{tag}.role")
        if src["format"] not in FORMATS:
            bad.append(f"{tag}.format")
        if "label" in src and not _short_text(src["label"], 60):
            bad.append(f"{tag}.label")
        if ("url" in src) == ("text" in src):
            bad.append(f"{tag}.url_or_text")
            continue
        if "as_of" in src and _iso_date(src["as_of"]) is None:
            bad.append(f"{tag}.as_of")
        if "url" in src:
            public += 1
            try:
                check_url(src["url"], hosts)
            except FetchRefused as exc:
                bad.append(f"{tag}.url:{exc.reason}")
        else:
            if not isinstance(src["text"], str) or not 0 < len(src["text"]) <= MAX_LOCAL_TEXT:
                bad.append(f"{tag}.text")
            if "as_of" not in src:
                bad.append(f"{tag}.as_of")   # local material must be dated
    if public > MAX_PUBLIC_READS:
        bad.append("too_many_public_reads")
    if bad:
        raise ResearchRefused("catalog_invalid", bad)
    return catalog


# ---------------------------------------------------------------- documents, claims, citations

@dataclass(frozen=True)
class Document:
    source_id: str
    role: str
    format: str
    label: str
    kind: str                       # "public_url" | "local_material"
    locator: str                    # URL, or "local:<source id>"
    text: str
    sha256: str
    retrieved_at: str | None        # aware ISO (public reads)
    as_of: str | None               # catalog date (YYYY-MM-DD)


@dataclass(frozen=True)
class Claim:
    """One value read from a source: ``excerpt = document.text[start:end]``; ``value`` = cleaned decoded excerpt."""
    source_id: str
    field: str
    start: int
    end: int
    excerpt: str
    value: str
    encoding: str = "text"           # "text" | "json" (excerpt is the body of a JSON string literal)


@dataclass(frozen=True)
class Citation:
    id: str
    source_id: str
    kind: str
    label: str
    locator: str
    retrieved_at: str | None
    as_of: str | None
    field: str
    start: int
    end: int
    excerpt: str
    sha256: str

    def as_dict(self) -> dict:
        return dict(self.__dict__)


def decode_excerpt(excerpt: str, encoding: str) -> str:
    if encoding == "json":
        return json.loads('"' + excerpt + '"')
    return excerpt


def _claim(doc: Document, fieldname: str, start: int, end: int, encoding: str = "text") -> Claim | None:
    excerpt = doc.text[start:end]
    try:
        value = R.clean(decode_excerpt(excerpt, encoding))
    except ValueError:
        return None
    return Claim(doc.source_id, fieldname, start, end, excerpt, value, encoding) if value else None


# ---------------------------------------------------------------- parsers (sources are untrusted data)

_LIST_KEYS = frozenset({"topics", "speakers", "features"})
_RECORD_TYPES = frozenset({"event", "session", "speaker", "requirement", "option"})


def parse_ruby_text(doc: Document, notes: list[str]) -> list[tuple[str, dict]]:
    """``record: <type>`` blocks of ``key: value`` lines separated by blank lines; list keys split on ``;``."""
    records: list[tuple[str, dict]] = []
    current: tuple[str, dict] | None = None
    for m in re.finditer(r"[^\n]*(?:\n|$)", doc.text):
        line_start, raw = m.start(), m.group(0).rstrip("\n").rstrip("\r")
        if m.start() == m.end():
            break
        if not raw.strip():
            current = None
            continue
        if len(raw) > MAX_LINE:
            notes.append(f"{doc.source_id}: an overlong line was ignored")
            continue
        km = re.match(r"([a-z_]{1,24}):[ \t]*", raw)
        if not km:
            continue
        key, vstart = km.group(1), line_start + km.end()
        vend = line_start + len(raw.rstrip())
        if key == "record":
            rtype = doc.text[vstart:vend]
            if rtype in _RECORD_TYPES and len(records) < MAX_RECORDS:
                current = (rtype, {})
                records.append(current)
            else:
                current = None
            continue
        if current is None or vend <= vstart or key in current[1]:
            continue
        if key in _LIST_KEYS:
            items, pos = [], vstart
            for part in doc.text[vstart:vend].split(";"):
                lead = len(part) - len(part.lstrip())
                s, e = pos + lead, pos + len(part.rstrip())
                c = _claim(doc, key, s, e) if e > s else None
                if c:
                    items.append(c)
                pos += len(part) + 1
            current[1][key] = items[:24]
        elif key == "id":
            ident = doc.text[vstart:vend]
            if _KEY.match(ident):
                current[1]["id"] = ident
        else:
            c = _claim(doc, key, vstart, vend)
            if c:
                current[1][key] = c
    return records


_LD_BLOCK = re.compile(r"<script\b[^>]*\btype\s*=\s*[\"']?application/ld\+json[\"']?[^>]*>(.*?)</script\s*>",
                       re.IGNORECASE | re.DOTALL)
_EVENT_TYPES = frozenset({"Event", "BusinessEvent", "EducationEvent", "SocialEvent", "ExhibitionEvent",
                          "Hackathon", "Festival"})


def _types(node: dict) -> set[str]:
    t = node.get("@type")
    return {t} if isinstance(t, str) else {x for x in t if isinstance(x, str)} if isinstance(t, list) else set()


def parse_jsonld(doc: Document, notes: list[str]) -> list[tuple[str, dict]]:
    """schema.org ``Event`` / ``subEvent`` / ``Person`` data from ``application/ld+json`` blocks. Values are read as
    data only; a value counts as a claim only when its JSON string literal is located in the block (span)."""
    records: list[tuple[str, dict]] = []
    for n, bm in enumerate(_LD_BLOCK.finditer(doc.text)):
        if n >= MAX_JSONLD_BLOCKS:
            notes.append(f"{doc.source_id}: extra structured-data blocks were ignored")
            break
        block, base = bm.group(1), bm.start(1)
        try:
            data = json.loads(block)
        except (ValueError, RecursionError):
            notes.append(f"{doc.source_id}: an unreadable structured-data block was ignored")
            continue

        def locate(value, fieldname):
            if not isinstance(value, str) or not value.strip():
                return None
            forms = (json.dumps(value, ensure_ascii=False)[1:-1], json.dumps(value)[1:-1])
            for literal in dict.fromkeys(forms + tuple(x.replace("</", "<\\/") for x in forms)):
                i = block.find('"' + literal + '"')
                if i >= 0:
                    return _claim(doc, fieldname, base + i + 1, base + i + 1 + len(literal), "json")
            return None

        def org_name(v):
            if isinstance(v, list):
                v = v[0] if v else None
            return v.get("name") if isinstance(v, dict) else v

        def person(node: dict) -> dict:
            rec = {"name": locate(node.get("name"), "name"), "role": locate(node.get("jobTitle"), "role"),
                   "org": locate(org_name(node.get("affiliation") or node.get("worksFor")), "org"),
                   "bio": locate(node.get("description"), "bio")}
            return {k: v for k, v in rec.items() if v}

        def session(node: dict) -> dict:
            rec: dict = {"title": locate(node.get("name"), "title"), "start": locate(node.get("startDate"), "start"),
                         "end": locate(node.get("endDate"), "end"), "abstract": locate(node.get("description"),
                                                                                         "abstract")}
            ident = node.get("identifier")
            if isinstance(ident, str) and _KEY.match(ident):
                rec["id"] = ident
            kw = node.get("keywords")
            kws = kw if isinstance(kw, list) else [k.strip() for k in kw.split(",")] if isinstance(kw, str) else []
            rec["topics"] = [c for c in (locate(k, "topics") for k in kws[:24]) if c]
            if not rec["topics"] and isinstance(kw, str):
                c = locate(kw, "topics")       # one literal "a, b, c": cite each keyword as its own sub-span
                parts, pos = [], c.start if c else 0
                for piece in (c.excerpt.split(",") if c else []):
                    lead = len(piece) - len(piece.lstrip())
                    s, e = pos + lead, pos + len(piece.rstrip())
                    part = _claim(doc, "topics", s, e, "json") if e > s else None
                    if part:
                        parts.append(part)
                    pos += len(piece) + 1
                rec["topics"] = parts[:24] or ([c] if c else [])
            people = node.get("performer") or node.get("speaker") or []
            people = people if isinstance(people, list) else [people]
            rec["speakers"] = []
            for p in people[:12]:
                if isinstance(p, dict):
                    pr = person(p)
                    if "name" in pr:
                        rec["speakers"].append(pr["name"])
                        records.append(("speaker", pr))
            return {k: v for k, v in rec.items() if v}

        nodes: list = []
        stack = [data]
        while stack and len(nodes) < MAX_RECORDS:
            item = stack.pop(0)
            if isinstance(item, list):
                stack[0:0] = item[:MAX_RECORDS]
            elif isinstance(item, dict):
                if "@graph" in item:
                    stack[0:0] = item["@graph"] if isinstance(item["@graph"], list) else [item["@graph"]]
                nodes.append(item)
        for node in nodes:
            types = _types(node)
            if types & _EVENT_TYPES:
                subs = node.get("subEvent")
                if subs is not None:
                    loc = node.get("location")
                    loc = loc.get("name") if isinstance(loc, dict) else loc
                    ev = {"name": locate(node.get("name"), "name"), "start": locate(node.get("startDate"), "start"),
                          "end": locate(node.get("endDate"), "end"), "location": locate(loc, "location")}
                    records.append(("event", {k: v for k, v in ev.items() if v}))
                    for sub in (subs if isinstance(subs, list) else [subs])[:MAX_RECORDS]:
                        if isinstance(sub, dict) and _types(sub) & _EVENT_TYPES:
                            records.append(("session", session(sub)))
                else:
                    records.append(("session", session(node)))
            elif "Person" in types:
                pr = person(node)
                if "name" in pr:
                    records.append(("speaker", pr))
    return records


# ---------------------------------------------------------------- model

def slug(text: str) -> str:
    return "-".join(re.findall(r"[a-z0-9]+", text.casefold()))[:64] or "x"


@dataclass
class Session:
    id: str
    title: Claim
    start: Claim | None = None
    end: Claim | None = None
    track: Claim | None = None
    abstract: Claim | None = None
    topics: list[Claim] = field(default_factory=list)
    speakers: list[Claim] = field(default_factory=list)
    conflicts: list[tuple[str, Claim, Claim]] = field(default_factory=list)

    def when(self) -> tuple[datetime | None, datetime | None]:
        s = _aware(self.start.value) if self.start else None
        e = _aware(self.end.value) if self.end else None
        return s, (e if s and e and e > s else None)


@dataclass
class Speaker:
    id: str
    name: Claim
    role: Claim | None = None
    org: Claim | None = None
    conflicts: list[tuple[str, Claim, Claim]] = field(default_factory=list)


@dataclass
class Model:
    event: dict = field(default_factory=dict)          # name/start/end/location -> Claim
    sessions: dict[str, Session] = field(default_factory=dict)
    speakers: dict[str, Speaker] = field(default_factory=dict)
    requirements: list[dict] = field(default_factory=list)
    options: dict[str, dict] = field(default_factory=dict)
    uncertain: list[str] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)


def _merge(slot: dict, key: str, claim: Claim | None, conflicts: list, label: str):
    if claim is None:
        return
    have = slot.get(key)
    if have is None:
        slot[key] = claim
    elif have.value.casefold() != claim.value.casefold():
        conflicts.append((label, have, claim))


def build_model(records: list[tuple[str, dict]]) -> Model:
    m = Model()
    for rtype, rec in records:
        if rtype == "event":
            for k in ("name", "start", "end", "location"):
                if k in rec and k not in m.event:
                    m.event[k] = rec[k]
        elif rtype == "session" and "title" in rec:
            sid = rec.get("id") or slug(rec["title"].value)
            s = m.sessions.get(sid)
            if s is None:
                s = m.sessions[sid] = Session(sid, rec["title"])
            else:
                if s.title.value.casefold() != rec["title"].value.casefold():
                    s.conflicts.append(("title", s.title, rec["title"]))
            for k in ("start", "end", "track", "abstract"):
                c = rec.get(k)
                if c is None:
                    continue
                if getattr(s, k) is None:
                    setattr(s, k, c)
                elif k in ("start", "end") and getattr(s, k).value != c.value:
                    s.conflicts.append((k, getattr(s, k), c))
            known = {t.value.casefold() for t in s.topics}
            s.topics += [t for t in rec.get("topics", []) if t.value.casefold() not in known][:24]
            names = {slug(x.value) for x in s.speakers}
            s.speakers += [x for x in rec.get("speakers", []) if slug(x.value) not in names][:12]
        elif rtype == "speaker" and "name" in rec:
            pid = slug(rec["name"].value)
            p = m.speakers.get(pid)
            if p is None:
                p = m.speakers[pid] = Speaker(pid, rec["name"])
            for k in ("role", "org"):
                c = rec.get(k)
                if c is not None:
                    if getattr(p, k) is None:
                        setattr(p, k, c)
                    elif getattr(p, k).value.casefold() != c.value.casefold():
                        p.conflicts.append((k, getattr(p, k), c))
        elif rtype == "requirement" and "text" in rec:
            m.requirements.append(rec)
        elif rtype == "option" and "name" in rec:
            oid = rec.get("id") or slug(rec["name"].value)
            m.options.setdefault(oid, dict(rec, id=oid))
    return m


# ---------------------------------------------------------------- relevance

_STOP = frozenset("""a an and are as at be best better by can do for from get how in into is it its learn make meet
more my need new of on or our see session sessions talk talks that the this to use using want we what who why with
you your about conference event find attend""".split())


def tokens(text: str) -> set[str]:
    out: set[str] = set()
    for w in re.findall(r"[a-z0-9]+(?:[-+#][a-z0-9]+)*", text.casefold()):
        for t in {w, *re.split(r"[-+#]", w)}:
            if len(t) >= 3 and t not in _STOP:
                out.add(t[:-1] if len(t) > 4 and t.endswith("s") and not t.endswith("ss") else t)
    return out


def _terms(hits: set[str]) -> list[str]:
    """Matched terms without the parts of a matched compound (``local-first`` hides ``local`` and ``first``)."""
    parts = {p for h in hits for p in re.split(r"[-+#]", h) if p != h}
    return sorted(h for h in hits if h not in parts)


@dataclass
class Match:
    """How one session meets the goals. ``goals`` holds ``(goal, "strong"|"weak", matched terms, claims)``: strong =
    the session's title, track or topics share a word with the goal; weak = only its abstract does. Ranking uses strong
    fits alone (then your goal order and the start time), so abstract text can never steer a choice or a draft."""
    session: Session
    goals: list[tuple[str, str, list[str], list[Claim]]]
    order: tuple[int, ...] = ()                   # goal-list positions of the strong fits

    @property
    def strong(self) -> list[str]:
        return [g for g, k, _, _ in self.goals if k == "strong"]

    @property
    def weak(self) -> list[str]:
        return [g for g, k, _, _ in self.goals if k == "weak"]


def match_session(s: Session, goals: list[str]) -> Match:
    named = [c for c in [s.title, s.track] + list(s.topics) if c is not None]
    out, order = [], []
    for i, g in enumerate(goals):
        gt = tokens(g)
        hits = [c for c in named if gt & tokens(c.value)]
        if hits:
            out.append((g, "strong", _terms(gt & tokens(" ".join(c.value for c in hits))), hits[:4]))
            order.append(i)
        elif s.abstract is not None and gt & tokens(s.abstract.value):
            out.append((g, "weak", _terms(gt & tokens(s.abstract.value)), [s.abstract]))
    return Match(s, out, tuple(order))


def _rank_key(x: Match, tz) -> tuple:
    """More goals matched by title or topic first; then a session with a stated time (one you can plan around); then
    your goal order (goals are listed in priority order); then the earlier start. Abstracts never count."""
    start = x.session.when()[0]
    return (-len(x.strong), start is None, x.order, start or datetime.max.replace(tzinfo=tz), x.session.id)


def overlaps(a: Session, b: Session) -> bool | None:
    (a0, a1), (b0, b1) = a.when(), b.when()
    if not (a0 and a1 and b0 and b1):
        return None
    return a0 < b1 and b0 < a1


# ---------------------------------------------------------------- packet

@dataclass
class Packet:
    outputs: dict[str, str]
    citations: dict[str, Citation]
    claims: dict[str, Claim]                      # citation id -> claim it supports
    choice: str | None = None                     # chosen session / option id (inference)
    compared: tuple[str, ...] = ()
    recipients: tuple[tuple[str, str], ...] = ()  # (intro name, speaker id) for drafts
    notes: dict[str, list[str]] = field(default_factory=dict)
    drafts: tuple[dict, ...] = ()                 # per intro: session id/title, topics, greeting, substituted values
    basis: dict[str, tuple] = field(default_factory=dict)   # session id -> ((goal, strong|weak, citation ids), ...)
    goals: tuple[str, ...] = ()                   # the event's local goals (in memory only; checked against drafts)

    def summary(self) -> dict:
        """Content-free facts for status views: counts and ids only."""
        return {"outputs": sorted(self.outputs), "citations": len(self.citations),
                "sources": sorted({c.source_id for c in self.citations.values()}), "choice": self.choice,
                "compared": list(self.compared), "uncertain": len(self.notes.get("uncertain", [])),
                "missing": len(self.notes.get("missing", []))}


class _Cites:
    def __init__(self, docs: dict[str, Document]):
        self.docs, self.by_key, self.citations, self.claims = docs, {}, {}, {}

    def __call__(self, *claims: Claim | None) -> list[str]:
        ids = []
        for c in claims:
            if c is None:
                continue
            key = (c.source_id, c.start, c.end)
            cid = self.by_key.get(key)
            if cid is None:
                d = self.docs[c.source_id]
                cid = f"C{len(self.citations) + 1}"
                self.by_key[key] = cid
                self.citations[cid] = Citation(cid, d.source_id, d.kind, d.label, d.locator, d.retrieved_at,
                                               d.as_of, c.field, c.start, c.end, c.excerpt, d.sha256)
                self.claims[cid] = c
            ids.append(cid)
        return ids


def _fmt_dt(dt: datetime) -> str:
    off = dt.utcoffset()
    mins = int(off.total_seconds() // 60) if off is not None else 0
    sign = "+" if mins >= 0 else "-"
    return f"{dt.strftime('%a %d %b %Y %H:%M')} (UTC{sign}{abs(mins) // 60:02d}:{abs(mins) % 60:02d})"


def _when_text(s: Session) -> str | None:
    a, b = s.when()
    if not a:
        return None
    return _fmt_dt(a) + (f"–{b.strftime('%H:%M')}" if b and b.date() == a.date() else f" – {_fmt_dt(b)}" if b
                         else "")


def _span(s: Session) -> str:
    """Short in-text time for a session: ``Tue 09 Mar 10:00–10:45`` (full date and offset are in the cited lines)."""
    a, b = s.when()
    if not a:
        return "time not stated"
    out = a.strftime("%a %d %b %H:%M")
    if b:
        out += "–" + (b.strftime("%H:%M") if b.date() == a.date() else b.strftime("%a %d %b %H:%M"))
    return out


def _all(n: int) -> str:
    return "both" if n == 2 else f"all {n}"


def _plural(n: int, word: str) -> str:
    return f"{n} {word}" + ("" if n == 1 else "s")


def _quoted(items, esc=None) -> str:
    """``“a”``, ``“a” and “b”``, ``“a”, “b” and “c”`` (``esc`` = R.md or R.plain)."""
    esc = esc or R.md
    q = [f"“{esc(x)}”" for x in items]
    return q[0] if len(q) == 1 else ", ".join(q[:-1]) + " and " + q[-1] if q else ""


_READ_FAILURE = {
    "timeout": "the read timed out", "dns_timeout": "the host name lookup timed out",
    "dns_failed": "the host name could not be resolved", "dns_changed": "the host address changed during the run",
    "non_public_address": "the host does not resolve to a public internet address",
    "tls_failed": "the secure connection failed", "tls_verify_failed": "the certificate did not verify",
    "network_failed": "the connection failed", "http_status": "the server did not return the page",
    "redirect_refused": "the server redirected elsewhere and redirects are never followed",
    "content_type_refused": "it was not a text or HTML page", "content_encoding_refused": "it was compressed",
    "charset_refused": "it was not UTF-8 text", "bad_encoding": "it was not valid UTF-8 text",
    "too_large": "it was larger than the size limit", "unexpected_document": "it was not the expected document type",
    "fetch_error": "the reader failed", "read_budget_exhausted": "this mission's public read limit was used up",
}


def _sources_section(cites: _Cites, body: list[str]) -> list[str]:
    """The citations this output actually uses, grouped by source document (label, kind, date and digest once)."""
    used = [cid for cid in dict.fromkeys(_MARKER.findall("\n".join(body))) if cid in cites.citations]
    groups: dict[str, list[str]] = {}
    for cid in used:
        groups.setdefault(cites.citations[cid].source_id, []).append(cid)
    lines = ["## Sources", ""]
    for cids in groups.values():
        c = cites.citations[cids[0]]
        dated = "; ".join(x for x in (f"retrieved {c.retrieved_at}" if c.retrieved_at else "",
                                      f"as of {c.as_of}" if c.as_of else "") if x)
        where = f"public url {R.locator(c.locator)}" if c.kind == "public_url" else "local material"
        lines.append(f"- **{R.md(c.label)}** — {where} · {dated} · sha256 {c.sha256[:16]}")
        for cid in sorted(cids, key=lambda x: int(x[1:])):
            k = cites.citations[cid]
            lines.append(f"  - {R.cites([cid])} {k.field}, characters {k.start}–{k.end}: "
                         f"“{R.md(decode_excerpt(k.excerpt, cites.claims[cid].encoding), 140)}”")
    if not groups:
        lines.append("- none")
    return lines


NOTHING_MISSING = "none noticed; Ruby checks only the sources listed under Sources."
_DUE_LABEL = {"conference": "Decision due", "comparison": "Decision due", "meeting": "Prepare by",
              "deadline": "Your deadline"}


def _notes(title: str, items: list[str], empty: str) -> list[str]:
    return ["", f"## {title}", ""] + ([f"- {R.md(x, 300)}" for x in dict.fromkeys(items)] or [f"- {empty}"])


def _header(kind_title: str, event: dict, now: datetime, catalog_name: str, m: Model | None = None) -> list[str]:
    meta = (f"{_DUE_LABEL[event['kind']]} {_fmt_dt(_aware(event['deadline']))} · prepared {_fmt_dt(now)} · "
            f"{event['lane']} lane · revision {event['revision']}")
    shown = m.event["name"].value if m is not None and "name" in m.event else None
    if shown is None or shown.casefold() != catalog_name.casefold():
        meta += f" · catalog entry “{R.md(catalog_name)}”"
    return [f"# {kind_title}: {R.md(event['title'], 120)}", "", meta + ".",
            "Local preparation only: nothing was sent, scheduled or changed.", ""]


def _goals_section(goals: list[str]) -> list[str]:
    return ["## Your goals (local)", ""] + ([f"{i}. {R.md(g)}" for i, g in enumerate(goals, 1)] or ["- none set"]) + [""]


def _event_section(m: Model, cites: _Cites, catalog_name: str) -> list[str]:
    lines = ["## Event", ""]
    if "name" in m.event:
        lines.append(f"- Name: {R.md(m.event['name'].value)} {R.cites(cites(m.event['name']))}")
    a = _aware(m.event["start"].value) if "start" in m.event else None
    b = _aware(m.event["end"].value) if "end" in m.event else None
    if a:
        lines.append(f"- When: {_fmt_dt(a)}" + (f" – {_fmt_dt(b)}" if b else "") + " "
                     + R.cites(cites(m.event["start"], m.event.get("end") if b else None)))
    if "location" in m.event:
        lines.append(f"- Where: {R.md(m.event['location'].value)} {R.cites(cites(m.event['location']))}")
    if len(lines) == 2:
        m.missing.append(f"No event name, dates or venue in the approved sources; using the catalog name "
                         f"“{catalog_name}”.")
        lines.append("- Not found in the approved sources (see Missing evidence).")
    return lines + [""]


def _session_line(i: int, mt: Match, cites: _Cites) -> str:
    s = mt.session
    parts = [f"{i}. **{R.md(s.title.value)}** {R.cites(cites(s.title))}"]
    when = _when_text(s)
    parts.append(f"{when} {R.cites(cites(s.start, s.end if s.when()[1] else None))}" if when
                 else "time not stated")
    if s.speakers:
        parts.append("with " + ", ".join(R.md(x.value) for x in s.speakers) + " " + R.cites(cites(*s.speakers)))
    if s.track:
        parts.append(f"track {R.md(s.track.value)} {R.cites(cites(s.track))}")
    if s.topics:
        parts.append("topics " + ", ".join(R.md(t.value) for t in s.topics[:6]) + " " + R.cites(cites(*s.topics[:6])))
    return " — ".join(parts)


def _fit(mt: Match, cites: _Cites) -> str:
    """How a session meets the goals, without scores: ``“a” (topic), “b” (abstract only ⟦C9⟧)``. An abstract-only
    fit always carries the citation of the abstract it rests on."""
    return ", ".join(f"“{R.md(g)}” (topic)" if k == "strong" else
                     f"“{R.md(g)}” (abstract only {R.cites(cites(*cl))})" for g, k, _, cl in mt.goals) \
        or "none of your goals"


def _overlap_minutes(a: Session, b: Session) -> int | None:
    (a0, a1), (b0, b1) = a.when(), b.when()
    if not (a0 and a1 and b0 and b1):
        return None
    return max(0, int((min(a1, b1) - max(a0, b0)).total_seconds() // 60))


def _pick_reason(pick: Match, relevant: list[Match], goals: list[str], cites: _Cites) -> str:
    k, n = len(pick.strong), len(goals)
    fit = _quoted(pick.strong)
    rivals = [x for x in relevant if x is not pick and len(x.strong) == k]
    if not rivals:
        if n == 1:
            out = f"its title or topics match your goal {fit}"
        elif k == n:
            out = (f"it is the only session in the approved sources whose title or topics match {_all(n)} of your "
                   f"goals")
        else:
            out = (f"its title or topics match {k} of your {n} goals ({fit}), more than any other session in the "
                   "approved sources")
    else:
        t = rivals[0]
        who = f"**{R.md(t.session.title.value)}**" + (
            f" and {_plural(len(rivals) - 1, 'other session')} match" if len(rivals) > 1 else " matches")
        tied = f"{who} as many of your goals by title or topic"
        a, b = pick.session.when()[0], t.session.when()[0]
        if a and b is None:
            out = f"its title or topics match {fit}; {tied}, but only the pick has a stated time"
        elif (a is None) == (b is None) and pick.order < t.order:
            rank = "your first goal" if pick.order[0] == 0 else "higher on your goal list"
            out = f"its title or topics match {fit}, {rank}; {who} as many goals, but only ones lower on your list"
        elif a and b and a < b:
            out = f"its title or topics match {fit}; {tied}, and the pick starts earlier"
        else:
            out = f"its title or topics match {fit}; {tied} (a tie: either is a reasonable choice)"
    weak = [(g, cl) for g, kind, _, cl in pick.goals if kind == "weak"]
    if weak:
        out += (f"; its abstract also mentions {_quoted([g for g, _ in weak])} "
                f"{R.cites(cites(*[c for _, cl in weak for c in cl]))}, a weaker signal that did not decide the choice")
    return out


def _event_days(m: Model) -> list[date]:
    """Event days (from the cited event dates, at most 14) on which the sources list no session at all."""
    a = _aware(m.event["start"].value) if "start" in m.event else None
    b = _aware(m.event["end"].value) if "end" in m.event else None
    if not (a and b and b > a) or (b.date() - a.date()).days > 13:
        return []
    days = {s.when()[0].astimezone(a.tzinfo).date() for s in m.sessions.values() if s.when()[0]}
    if not days:
        return []
    out, d = [], a.date()
    while d <= b.astimezone(a.tzinfo).date():
        if d not in days:
            out.append(d)
        d = date.fromordinal(d.toordinal() + 1)
    return out


_HONORIFICS = frozenset("dr dr. prof prof. mr mr. ms ms. mrs mrs. mx mx. sir dame".split())


def _greeting(name: str) -> str:
    """First name for the salutation; the full name when the first word is a title or the name is one word."""
    parts = name.split()
    if len(parts) < 2 or parts[0].casefold() in _HONORIFICS or not parts[0][:1].isalpha():
        return name
    return parts[0]


def _with_article(role: str) -> str:
    """``Engineering director`` -> ``an engineering director``; acronyms keep their case (``a CTO``, ``an SRE``)."""
    first = role.split()[0] if role.split() else role
    acronym = len(first) > 1 and first.isupper()
    if acronym:
        article = "an" if first[0] in "AEFHILMNORSX" else "a"
        return f"{article} {role}"
    if first[:1].isupper() and first[1:2].islower():
        role = role[0].lower() + role[1:]
    low = role.casefold()
    article = "an" if low[:1] in "aeio" or (low[:1] == "u" and not low.startswith(("uni", "use", "usu"))) else "a"
    return f"{article} {role}"


def _topic_text(topic: Claim, title: Claim) -> str:
    """A keyword as the session title writes it (``rust`` -> ``Rust``) unless that is only the title's first word."""
    v = topic.value
    for mm in re.finditer(r"(?<![\w-])" + re.escape(v) + r"(?![\w-])", title.value, re.IGNORECASE):
        form = mm.group(0)
        if form != v and v.islower() and mm.start() > 0:
            return form
    return v


def _join(items: list[str]) -> str:
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1] if items else ""


# Draft wording. Kept here as data so the verifier can tell template words from substituted or leaked text.
DRAFT_HEAD = ("DRAFT - not sent. Ruby prepared this locally; review and edit before using it.",
              "Your goals are not quoted in this draft. Replace the bracketed line with your own reason, or delete "
              "it.")
REASON_SLOT = "[your reason: one sentence on why this matters to you]"
_INTRO = (
    {"subject": 'Your session "{title}" at {event}', "signoff": "Thank you,",
     "open": 'Your session "{title}" ({when}) at {event} stood out to me for the topics it lists: {topics}.',
     "open_clash": 'Your session "{title}" ({when}) at {event} clashes with another session I am considering, '
                   'which is a pity, because the topics it lists ({topics}) are directly relevant to me.',
     "role_org": "Your work as {role} at {org} is the practical perspective I am looking for.",
     "role": "Your experience as {role} is the practical perspective I am looking for.",
     "org": "The work at {org} is the practical perspective I am looking for.",
     "none": "",
     "ask": "If I can make your session, could we talk for ten minutes afterwards? Another time during the event "
            "that suits you would work just as well.",
     "ask_clash": "Would you be open to a short conversation at another point during {event}?"},
    {"subject": 'Introduction ahead of {event}: "{title}"', "signoff": "Best regards,",
     "open": 'I am looking at the programme for {event}, and your talk "{title}" ({when}) is on my shortlist.',
     "open_clash": 'Your talk "{title}" ({when}) clashes with another session on my shortlist for {event}, but its '
                   "subject matters to me.",
     "role_org": "I would like to hear your view as {role} at {org} on the topics your talk covers: {topics}.",
     "role": "I would like to hear your view as {role} on the topics your talk covers: {topics}.",
     "org": "I would like to hear how the team at {org} approaches the topics your talk covers: {topics}.",
     "none": "I would like to hear your view on the topics your talk covers: {topics}.",
     "ask": "If you have a few minutes around the talk, I would be glad to introduce myself.",
     "ask_clash": "Could I find you for a few minutes another time during the event?"},
)
_DRAFT_WORDS = frozenset(w for t in (*DRAFT_HEAD, REASON_SLOT, "To Subject Hi your name Grounding see the brief's "
                                                               "Sources", *(v for d in _INTRO for v in d.values()))
                         for w in re.findall(r"\w+", t.casefold()))


def _conference(event, catalog, m: Model, cites: _Cites, now: datetime) -> Packet:
    goals = event["goals"]
    if not goals:
        raise ResearchRefused("insufficient_evidence", ["goals:0"])
    eligible: list[Session] = []
    ev_start = _aware(m.event["start"].value) if "start" in m.event else None
    ev_end = _aware(m.event["end"].value) if "end" in m.event else None
    for s in m.sessions.values():
        a, _ = s.when()
        for what, first, other in s.conflicts:
            m.uncertain.append(f"Sources disagree on the {what} of “{s.title.value}”: “{first.value}” "
                               f"({first.source_id}) vs “{other.value}” ({other.source_id}); the first is shown.")
        if s.start and not a:
            m.uncertain.append(f"“{s.title.value}” has a time without a usable timezone; treated as unknown.")
        if a and a < now:
            m.uncertain.append(f"“{s.title.value}” already started; excluded.")
            continue
        if a and ev_start and (a.date() < ev_start.date() or (ev_end and a.date() > ev_end.date())):
            m.uncertain.append(f"“{s.title.value}” is dated outside the event's dates; excluded.")
            continue
        eligible.append(s)
    matches = [match_session(s, goals) for s in eligible]
    strong = sorted((x for x in matches if x.strong), key=lambda x: _rank_key(x, now.tzinfo))
    weak_only = sorted((x for x in matches if x.goals and not x.strong), key=lambda x: _rank_key(x, now.tzinfo))
    if not strong:
        raise ResearchRefused("insufficient_evidence", ["relevant_sessions:0"])
    relevant = strong + weak_only
    top = relevant[:TOP_SESSIONS]
    if len(strong) < TOP_SESSIONS:
        m.missing.append(f"Only {_plural(len(strong), 'session')} "
                         f"{'matches' if len(strong) == 1 else 'match'} your goals by title or topic; "
                         f"Ruby looks for {TOP_SESSIONS}.")
    for g in goals:
        if not any(g in x.strong for x in relevant):
            m.missing.append(f"Only an abstract mentions the goal “{g}”; no session title or topic matches it."
                             if any(g in x.weak for x in relevant) else
                             f"No session in the approved sources matches the goal “{g}”.")
    for d in _event_days(m):
        m.missing.append(f"No sessions are listed for {d.strftime('%a %d %b %Y')}, so the agenda may be incomplete.")
    pick = strong[0]
    plan: list[Match] = []
    for x in strong:
        if all(overlaps(x.session, p.session) is False for p in plan):
            plan.append(x)
        if len(plan) == TOP_SESSIONS:
            break
    in_plan = {x.session.id for x in plan}
    pick_goals = set(pick.strong)
    pick_weak = {g: cl for g, k, _, cl in pick.goals if k == "weak"}
    # ---- intros: two distinct grounded speakers of sessions with a title/topic fit (never abstract-only), from
    # sessions in the plan first; speakers with a speaker record before those without one
    pool = plan + [x for x in strong[:TOP_SESSIONS] if x.session.id not in in_plan]
    chosen: list[tuple[Claim, Speaker | None, Match]] = []
    for need_record in (True, False):
        for prefer_new_session in (True, False):
            for x in pool:
                for nm in x.session.speakers:
                    pid = slug(nm.value)
                    if len(chosen) == 2 or any(slug(c[0].value) == pid for c in chosen):
                        continue
                    rec = m.speakers.get(pid)
                    if need_record and not (rec and (rec.role or rec.org)):
                        continue
                    if prefer_new_session and any(c[2] is x for c in chosen):
                        continue
                    chosen.append((nm, m.speakers.get(pid), x))
    if len(chosen) < 2:
        raise ResearchRefused("insufficient_evidence", [f"grounded_speakers:{len(chosen)}"])

    event_name = m.event["name"].value if "name" in m.event else catalog["name"]
    shown_sessions = top + [x for x in plan if x not in top]

    # ---- brief
    brief = _header("Conference brief", event, now, catalog["name"], m)
    brief += _event_section(m, cites, catalog["name"]) + _goals_section(goals)
    brief += ["## Most relevant sessions", ""] + [_session_line(i, x, cites) + f" — fits {_fit(x, cites)}"
                                                  for i, x in enumerate(top, 1)] + [""]
    brief += ["## Speakers", ""]
    seen = set()
    for x in shown_sessions:
        for nm in x.session.speakers:
            pid = slug(nm.value)
            if pid in seen:
                continue
            seen.add(pid)
            p = m.speakers.get(pid)
            bits = [f"- **{R.md(nm.value)}** {R.cites(cites(nm))}"]
            if p and p.role:
                bits.append(f"{R.md(p.role.value)} {R.cites(cites(p.role))}")
            if p and p.org:
                bits.append(f"{R.md(p.org.value)} {R.cites(cites(p.org))}")
            if p:
                for what, a, b in p.conflicts:
                    m.uncertain.append(f"Sources disagree on the {what} of {nm.value}: “{a.value}” vs “{b.value}”.")
            if p is None or not (p.role or p.org):
                m.missing.append(f"No speaker record for {nm.value}, so their role and organisation are unknown.")
            elif not (p.role and p.org):
                m.missing.append(f"No {'role' if not p.role else 'organisation'} is given for {nm.value}.")
            brief.append(" — ".join(bits))
    reason = _pick_reason(pick, relevant, goals, cites)
    if pick.session.conflicts:
        reason += "; note that its sources disagree (see Uncertainties)"
    if not any(c is pick.session.title or c is pick.session.track for _, k, _, cl in pick.goals if k == "strong"
               for c in cl):
        m.uncertain.append(f"“{pick.session.title.value}” matches your goals only through its listed keywords, not "
                           "its title; check the session description before relying on the recommendation.")

    # ---- trade-offs (inference): what each alternative costs or adds, in terms of the user's goals
    trade: list[str] = []
    skipped: list[tuple[Match, str]] = []          # (overlapping alternative, short cost) for the brief
    for other in top[1:]:
        name = f"**{R.md(other.session.title.value)}** ({_span(other.session)})"
        if not other.strong:
            trade.append(f"{name} mentions your goals only in its abstract "
                         f"{R.cites(cites(*[c for _, _, _, cl in other.goals for c in cl]))}, so it was not considered "
                         "for the choice or the drafts.")
            continue
        ov = overlaps(pick.session, other.session)
        other_goals = set(other.strong)
        deeper = [g for g in other.strong if g in pick_weak]
        only_other = [g for g in sorted(other_goals - pick_goals, key=goals.index) if g not in pick_weak]
        pick_only = sorted(pick_goals - other_goals, key=goals.index)
        if ov:
            mins = _overlap_minutes(pick.session, other.session)
            costs = ([f"coverage of {_quoted(only_other)}"] if only_other else []) + (
                [f"a session centred on {_quoted(deeper)}, which the pick touches only in its abstract "
                 f"{R.cites(cites(*[c for g in deeper for c in pick_weak[g]]))}"] if deeper else [])
            if costs:
                line = f"{name} clashes with the pick for {mins} minutes. Skipping it costs {' and '.join(costs)}."
                gain = only_other + deeper
                line += (f" Choose it instead if {_quoted(gain)} matters more to you than {_quoted(pick_only)}."
                         if pick_only else " It covers everything the pick does, so it is a close alternative.")
                skipped.append((other, " and ".join(costs)))
            else:
                line = (f"{name} clashes with the pick for {mins} minutes but adds nothing the pick does not "
                        "already cover; skipping it costs little.")
        elif ov is None:
            line = (f"{name}: whether it clashes with the pick is unknown (a time is missing); check the agenda "
                    "before committing.")
        else:
            adds = only_other + deeper
            line = f"{name} does not clash with the pick" + (
                f"; attending both adds {_quoted(adds)}." if adds else "; it adds depth on the same goals.")
            if other.session.id not in in_plan:
                line += " It clashes with another session in the plan, so the plan leaves it out."
        trade.append(line)
    if not trade:
        trade.append("No other session matches your goals in the approved sources, so there is nothing to trade off.")

    rec = [f"- Attend **{R.md(pick.session.title.value)}** ({_span(pick.session)}): {reason}."]
    for other, cost in skipped:
        rec.append(f"- Main trade-off: it clashes with **{R.md(other.session.title.value)}**, so you give up "
                   f"{cost}. The comparison says when to choose that one instead.")
    rec.append("- Day plan without overlaps: " + "; ".join(
        f"{_span(x.session)} {R.md(x.session.title.value)}" for x in plan) + ".")
    rec.append("- Unsent drafts: " + " and ".join(
        f"an introduction to {R.md(c[0].value)} ({R.md(c[2].session.title.value)})" for c in chosen) + ".")
    brief += ["", "## Recommendation (inference from the cited facts above)", ""] + rec
    brief += _notes("Uncertainties and conflicts", m.uncertain, "none found")
    brief += _notes("Missing evidence", m.missing, NOTHING_MISSING)

    # ---- comparison
    comp = [f"# Session comparison: {R.md(event['title'], 120)}", "",
            "Goals, in your order: " + "; ".join(f"{i}. {R.md(g)}" for i, g in enumerate(goals, 1)), ""]
    rows = []
    for x in top:
        s = x.session
        ov = [R.md(o.session.title.value, 60) for o in top if o is not x and overlaps(s, o.session)]
        unknown = any(overlaps(s, o.session) is None for o in top if o is not x)
        rows.append([f"{R.md(s.title.value, 80)} {R.cites(cites(s.title))}",
                     (f"{_when_text(s)} {R.cites(cites(s.start, s.end if s.when()[1] else None))}"
                      if _when_text(s) else "not stated"),
                     (", ".join(R.md(n.value) for n in s.speakers) + " " + R.cites(cites(*s.speakers)))
                     if s.speakers else "not stated",
                     _fit(x, cites), ", ".join(ov) or ("unknown" if unknown else "none")])
    overlap_note = [f"It overlaps **{R.md(o.session.title.value)}** by "
                    f"{_plural(_overlap_minutes(pick.session, o.session) or 0, 'minute')}, so you cannot attend both."
                    for o in top[1:] if overlaps(pick.session, o.session)]
    comp += [R.table(["Session", "When", "Speakers", "Fits your goals", "Overlaps"], rows), "",
             "## Choice (inference)", "",
             " ".join([f"**Attend {R.md(pick.session.title.value)}** because {reason}."] + overlap_note), "",
             "## Trade-offs (inference)", ""] + [f"- {t}" for t in trade] + [
             "", "## Plan without overlaps", ""] + [
             f"- {_when_text(x.session) or 'time not stated'} — {R.md(x.session.title.value)} "
             f"{R.cites(cites(x.session.title))}" for x in plan]
    comp += _notes("Uncertainties and conflicts", m.uncertain, "none found")

    # ---- intros (plain text, unsent). Built only from cited source values and the fixed wording above: the user's
    # goals never appear in a draft (they are private); a bracketed slot invites the user's own reason instead.
    drafted, recipients, drafts = {}, [], []
    for n, (nm, person, x) in enumerate(chosen, 1):
        s = x.session
        t = _INTRO[n - 1]
        topic_claims = s.topics[:3]
        name_p, title_p = R.plain(nm.value, 120), R.plain(s.title.value, 160)
        event_p, when_p = R.plain(event_name, 120), _span(s)
        topic_words = [R.plain(_topic_text(c, s.title), 60) for c in topic_claims]
        topics_p = _join(topic_words) or "this topic"
        role_p = R.plain(_with_article(person.role.value), 124) if person and person.role else None
        org_p = R.plain(person.org.value, 120) if person and person.org else None
        greet = R.plain(_greeting(nm.value), 120)
        planned = s.id in in_plan
        used = [nm, s.title] + ([s.start] if _when_text(s) else []) + ([s.end] if s.when()[1] else []) \
            + topic_claims + ([c for c in (person.role, person.org) if c] if person else [])
        fill = {"title": title_p, "when": when_p, "event": event_p, "topics": topics_p, "role": role_p or "",
                "org": org_p or ""}
        role_key = "role_org" if role_p and org_p else "role" if role_p else "org" if org_p else "none"
        lines = [t["open" if planned else "open_clash"].format(**fill), REASON_SLOT]
        if t[role_key]:
            lines.append(t[role_key].format(**fill))
        lines.append(t["ask" if planned else "ask_clash"].format(**fill))
        who = name_p + (" (" + ", ".join(R.plain(c.value, 120) for c in (person.role, person.org) if c) + ")"
                        if person and (person.role or person.org) else "")
        body = [*DRAFT_HEAD, f"To: {who}", f"Subject: {t['subject'].format(**fill)}", "", f"Hi {greet},", ""]
        body += lines + ["", t["signoff"], "[your name]", "",
                         "Grounding: " + R.cites_plain(cites(*used)) + " (see the brief's Sources)."]
        drafted[f"intro{n}"] = "\n".join(body)
        recipients.append((name_p, slug(nm.value)))
        raw_role = R.plain(person.role.value, 120) if person and person.role else None
        drafts.append({"session": s.id, "title": title_p, "topics": topics_p, "greeting": greet,
                       "values": tuple(v for v in (name_p, title_p, event_p, when_p, topics_p, *topic_words, role_p,
                                                   raw_role, org_p, greet) if v)})

    basis = {x.session.id: tuple((g, k, tuple(cites(*cl))) for g, k, _, cl in x.goals) for x in shown_sessions}
    brief += [""] + _sources_section(cites, brief + [drafted[k] for k in sorted(drafted)])
    comp += [""] + _sources_section(cites, comp)
    return Packet({"brief": "\n".join(brief), "comparison": "\n".join(comp), **drafted}, cites.citations,
                  cites.claims, pick.session.id, tuple(x.session.id for x in top), tuple(recipients),
                  {"uncertain": list(m.uncertain), "missing": list(m.missing)}, tuple(drafts), basis, tuple(goals))


def _source_date(cites: _Cites, c: Claim) -> str:
    d = cites.docs[c.source_id]
    return f"as of {d.as_of}" if d.as_of else f"retrieved {d.retrieved_at[:10]}" if d.retrieved_at else "undated"


def _meeting(event, catalog, m: Model, cites: _Cites, now: datetime) -> Packet:
    goals = event["goals"]
    items = [match_session(s, goals) for s in m.sessions.values()]
    if not items:
        raise ResearchRefused("insufficient_evidence", ["agenda_items:0"])
    items.sort(key=lambda x: (x.session.when()[0] or datetime.max.replace(tzinfo=now.tzinfo), x.session.id))
    for s in m.sessions.values():
        for what, a, b in s.conflicts:
            m.uncertain.append(f"Sources disagree on the {what} of “{s.title.value}”: “{a.value}” vs “{b.value}”.")
    covered = [g for g in goals if any(g == mg for x in items for mg, _, _, _ in x.goals)]
    uncovered = [g for g in goals if g not in covered]
    for g in uncovered:
        m.missing.append(f"No agenda item matches the goal “{g}”.")
    brief = _header("Meeting brief", event, now, catalog["name"], m) + _event_section(m, cites, catalog["name"])
    brief += _goals_section(goals) + ["## Agenda", ""] + [
        _session_line(i, x, cites) + (f" — your goals: {_fit(x, cites)}" if x.goals else "")
        for i, x in enumerate(items, 1)] + [""]
    people = list(m.speakers.values())
    if people:
        brief += ["## Participants", ""] + [
            " — ".join([f"- **{R.md(p.name.value)}** {R.cites(cites(p.name))}"] +
                       [f"{R.md(c.value)} {R.cites(cites(c))}" for c in (p.role, p.org) if c]) for p in people] + [""]
    for p in people:
        if not (p.role and p.org):
            m.missing.append(f"No {'role' if not p.role else 'organisation'} is given for {p.name.value}." if p.role
                             or p.org else f"No role or organisation is given for {p.name.value}.")
    listed = {p.id for p in people}
    for x in items:
        for nm in x.session.speakers:
            if slug(nm.value) not in listed:
                m.missing.append(f"No participant record for {nm.value}, so their role and organisation are unknown.")
                listed.add(slug(nm.value))
    if goals:
        summary = (f"- {len(covered)} of your {_plural(len(goals), 'goal')} map to agenda items"
                   + (f"; the checklist says how to raise {_quoted(uncovered)}." if uncovered else "."))
    else:
        summary = "- No goals set: the checklist only lists the agenda checks."
    brief += ["## Preparation (inference)", "", summary]

    check = [f"# Meeting checklist: {R.md(event['title'], 120)}", "",
             f"Before {_fmt_dt(_aware(event['deadline']))}. Local checklist; nothing was sent.", ""]
    for x in items:
        if not x.goals:
            continue
        s = x.session
        lead = (" " + ", ".join(R.md(n.value) for n in s.speakers) + " " + R.cites(cites(*s.speakers))
                + " leads it.") if s.speakers else ""
        when = f"{_span(s)} " if s.when()[0] else ""
        check.append(f"- [ ] {when}**{R.md(s.title.value)}** {R.cites(cites(s.title))}: bring your position on "
                     f"{_quoted([g for g, _, _, _ in x.goals])}.{lead}")
    for g in uncovered:
        check.append(f"- [ ] “{R.md(g)}” is not on the agenda: ask for time at the start or raise it at the end "
                     "(inference).")
    first = items[0].session.title
    check.append(f"- [ ] Re-check the agenda ({_source_date(cites, first)}) for changes before the meeting.")
    brief += _notes("Uncertainties and conflicts", m.uncertain, "none found")
    brief += _notes("Missing evidence", m.missing, NOTHING_MISSING)
    brief += [""] + _sources_section(cites, brief)
    check += [""] + _sources_section(cites, check)
    return Packet({"brief": "\n".join(brief), "checklist": "\n".join(check)}, cites.citations, cites.claims,
                  None, tuple(x.session.id for x in items), (), {"uncertain": m.uncertain, "missing": m.missing},
                  goals=tuple(goals))


def _due(c: Claim | None) -> tuple[date | None, str | None]:
    if c is None:
        return None, None
    v = c.value
    dt = _aware(v)
    if dt:
        return dt.date(), _fmt_dt(dt)
    try:
        d = date.fromisoformat(v) if len(v) == 10 else None
    except ValueError:
        d = None
    return (d, d.strftime("%a %d %b %Y")) if d else (None, None)


def _deadline(event, catalog, m: Model, cites: _Cites, now: datetime) -> Packet:
    if not m.requirements:
        raise ResearchRefused("insufficient_evidence", ["requirements:0"])
    deadline = _aware(event["deadline"])
    today = now.date()
    rows = []
    for r in m.requirements:
        d, shown = _due(r.get("due"))
        if r.get("due") is not None and d is None:
            m.uncertain.append(f"The due date “{r['due'].value}” could not be read; treated as the mission deadline.")
        rows.append((d, shown, r))
    rows.sort(key=lambda x: (x[0] or date.max, x[2]["text"].start))
    counts = {"overdue": 0, "before": 0, "after": 0, "undated": 0}
    check = [f"# Deadline checklist: {R.md(event['title'], 120)}", "",
             f"Your deadline: {_fmt_dt(deadline)}. Local checklist; nothing was changed. Overdue items come first.",
             ""]
    for d, shown, r in rows:
        if d is None:
            counts["undated"] += 1
            status = "no date in the source; finish it before your deadline"
        elif d < today:
            counts["overdue"] += 1
            status = f"overdue by {_plural((today - d).days, 'day')} (due {shown})"
        elif d > deadline.date():
            counts["after"] += 1
            status = f"due {shown}, after your deadline"
        else:
            counts["before"] += 1
            status = "due today" if d == today else f"due {shown}, in {_plural((d - today).days, 'day')}"
        check.append(f"- [ ] {R.md(r['text'].value)} {R.cites(cites(r['text']))} — {status}"
                     + (f" {R.cites(cites(r['due']))}" if d is not None else ""))
    left = (deadline.date() - today).days
    status = [f"- {_plural(len(rows), 'requirement')}: {counts['overdue']} overdue, {counts['before']} due before "
              f"your deadline, {counts['after']} due after it, {counts['undated']} undated.",
              f"- Your deadline is {'today' if left <= 0 else 'in ' + _plural(left, 'day')}."]
    for d, shown, r in [x for x in rows if x[0] is not None and x[0] < today][:3]:
        status.append(f"- Do first: **{R.md(r['text'].value)}** {R.cites(cites(r['text'], r['due']))} — overdue by "
                      f"{_plural((today - d).days, 'day')}.")
    nxt = next(((d, shown, r) for d, shown, r in rows if d is not None and d >= today), None)
    if nxt:
        status.append(f"- Next due: **{R.md(nxt[2]['text'].value)}** on {nxt[1]} "
                      f"{R.cites(cites(nxt[2]['text'], nxt[2]['due']))}.")
    for _, _, r in [x for x in rows if x[0] is None]:
        m.missing.append(f"“{cites.docs[r['text'].source_id].label}” gives no due date for “{r['text'].value}”.")
    for _, _, r in [x for x in rows if x[0] is None][:3]:
        status.append(f"- Undated: **{R.md(r['text'].value)}** {R.cites(cites(r['text']))} — the source gives no "
                      "date, so plan it before your deadline.")
    brief = _header("Deadline brief", event, now, catalog["name"]) + (_goals_section(event["goals"])
                                                                       if event["goals"] else [])
    brief += ["## Status (inference from the cited dates and the preparation time)", ""] + status
    brief += _notes("Uncertainties and conflicts", m.uncertain, "none found")
    brief += _notes("Missing evidence", m.missing, NOTHING_MISSING)
    brief += [""] + _sources_section(cites, brief)
    check += [""] + _sources_section(cites, check)
    return Packet({"brief": "\n".join(brief), "checklist": "\n".join(check)}, cites.citations, cites.claims,
                  None, (), (), {"uncertain": m.uncertain, "missing": m.missing}, goals=tuple(event["goals"]))


def _cost(c: Claim | None) -> tuple[float, str] | None:
    """(amount, unit text) of a stated cost, e.g. ``120 USD/year`` -> (120.0, "usd/year")."""
    if c is None:
        return None
    mm = re.search(r"\d+(?:[.,]\d+)?", c.value)
    if not mm:
        return None
    unit = " ".join((c.value[:mm.start()] + " " + c.value[mm.end():]).casefold().split())
    return float(mm.group(0).replace(",", ".")), unit


def _comparison(event, catalog, m: Model, cites: _Cites, now: datetime) -> Packet:
    goals = event["goals"]
    opts = list(m.options.values())
    if len(opts) < 2 or not goals:
        raise ResearchRefused("insufficient_evidence", [f"options:{len(opts)}", f"goals:{len(goals)}"])
    scored = []
    for o in opts:
        support = [o.get("summary")] + list(o.get("features", []))
        cover = {}
        for g in goals:
            gt = tokens(g)
            hit = [c for c in support if c is not None and gt & tokens(c.value)]
            if hit:
                cover[g] = hit
        scored.append((o, cover))
    if not any(cover for _, cover in scored):
        raise ResearchRefused("insufficient_evidence", ["goal_support:0"])
    scored.sort(key=lambda x: (-len(x[1]), _cost(x[0].get("cost"))[0] if _cost(x[0].get("cost")) else float("inf")))
    pick, pick_cover = scored[0]
    rows = []
    for o, cover in scored:
        cells = [f"{R.md(o['name'].value, 60)} {R.cites(cites(o['name']))}"]
        for g in goals:
            cells.append(f"yes {R.cites(cites(*cover[g][:2]))}" if g in cover else "no evidence")
        cells.append(f"{R.md(o['cost'].value, 40)} {R.cites(cites(o['cost']))}" if o.get("cost") else "not stated")
        cells.append(f"{R.md(o['limits'].value, 80)} {R.cites(cites(o['limits']))}" if o.get("limits") else "none stated")
        rows.append(cells)
    k, n = len(pick_cover), len(goals)
    equals = [o for o, c in scored[1:] if len(c) == k]
    pc = _cost(pick.get("cost"))
    if not equals:
        reason = (f"it is the only option with cited support for {_all(n)} of your goals" if k == n else
                  f"it has cited support for {k} of your {n} goals, more than any other option")
    elif pc and all(_cost(o.get("cost")) and _cost(o.get("cost"))[1] == pc[1] and _cost(o.get("cost"))[0] > pc[0]
                    for o in equals):
        reason = f"it has cited support for {k} of your {n} goals, like {_quoted([o['name'].value for o in equals])}, " \
                 "at a lower stated cost"
    else:
        reason = (f"it has cited support for {k} of your {n} goals, tied with "
                  f"{_quoted([o['name'].value for o in equals])} (a tie on the cited evidence; listed first)")
    trade = []
    for o, cover in scored[1:]:
        extra = [g for g in goals if g in cover and g not in pick_cover]
        lacks = [g for g in goals if g in pick_cover and g not in cover]
        parts = []
        if extra:
            parts.append(f"covers {_quoted(extra)}, which the pick lacks")
        if lacks:
            parts.append(f"has no cited support for {_quoted(lacks)}")
        oc = _cost(o.get("cost"))
        cheaper = bool(oc and pc and oc[1] == pc[1] and oc[0] < pc[0])
        if o.get("cost") and pick.get("cost"):
            parts.append(f"costs {R.md(o['cost'].value, 40)} {R.cites(cites(o['cost']))} against "
                         f"{R.md(pick['cost'].value, 40)} {R.cites(cites(pick['cost']))}")
        if o.get("limits"):
            parts.append(f"limit: {R.md(o['limits'].value, 80)} {R.cites(cites(o['limits']))}")
        line = f"- **{R.md(o['name'].value)}**: " + ("; ".join(parts) or "no difference in the cited evidence") + "."
        if extra and lacks:
            line += f" Choose it instead if {_quoted(extra)} matters more to you than {_quoted(lacks)}."
        elif cheaper and lacks:
            line += f" Choose it instead if the lower cost matters more to you than {_quoted(lacks)}."
        elif cheaper or extra:
            line += " It is a strong alternative."
        trade.append(line)
    if pick.get("limits"):
        trade.append(f"- The pick's stated limits: {R.md(pick['limits'].value)} {R.cites(cites(pick['limits']))}")
    for g in goals:
        if not any(g in c for _, c in scored):
            m.missing.append(f"No option has cited support for the goal “{g}”.")
    for o, cover in scored:
        label = cites.docs[o["name"].source_id].label
        for g in goals:
            if g not in cover and any(g in c for _, c in scored):
                m.missing.append(f"“{label}” does not state whether {o['name'].value} supports “{g}”; confirm with "
                                 "the vendor.")
        if not o.get("cost"):
            m.missing.append(f"“{label}” states no cost for {o['name'].value}.")
    comp = [f"# Options comparison: {R.md(event['title'], 120)}", "",
            R.table(["Option"] + [R.md(g, 40) for g in goals] + ["Cost", "Limits"], rows), "",
            "## Choice (inference)", "", f"**Choose {R.md(pick['name'].value)}** because {reason}.", "",
            "## Trade-offs (inference)", ""] + trade
    brief = _header("Decision brief", event, now, catalog["name"]) + _goals_section(goals)
    brief += ["## Options found", ""] + [
        f"- **{R.md(o['name'].value)}** {R.cites(cites(o['name']))}"
        + (f" — {R.md(o['summary'].value)} {R.cites(cites(o['summary']))}" if o.get("summary") else "")
        for o, _ in scored] + ["", "## Recommendation (inference from the cited facts above)", "",
                               f"- Choose **{R.md(pick['name'].value)}**. The comparison shows the goal-by-goal "
                               "evidence and what each alternative trades away."]
    brief += _notes("Uncertainties and conflicts", m.uncertain, "none found")
    brief += _notes("Missing evidence", m.missing, NOTHING_MISSING)
    brief += [""] + _sources_section(cites, brief)
    comp += [""] + _sources_section(cites, comp)
    return Packet({"brief": "\n".join(brief), "comparison": "\n".join(comp)}, cites.citations, cites.claims,
                  pick["id"], tuple(o["id"] for o, _ in scored), (), {"uncertain": m.uncertain, "missing": m.missing},
                  goals=tuple(goals))


_ASSEMBLERS = {"conference": _conference, "meeting": _meeting, "deadline": _deadline, "comparison": _comparison}


# ---------------------------------------------------------------- verification

_MARKER = re.compile(r"⟦(C\d+)⟧")
_FACTUAL = {"## Event", "## Most relevant sessions", "## Speakers", "## Agenda", "## Participants",
            "## Options found", "## Plan without overlaps"}


def _draft_skeleton(text: str, values) -> set[str]:
    """Sentences of a draft body with every substituted value masked: two drafts must share none."""
    lines = text.split("\n")
    try:
        start = next(i for i, x in enumerate(lines) if x.startswith("Hi ")) + 1
    except StopIteration:
        return set()
    body = " ".join(x for x in lines[start:] if x and not x.startswith(("Grounding:", "[")))
    for v in sorted(values, key=len, reverse=True):
        body = body.replace(v, "§")
    return {s for s in re.split(r"(?<=[.?!])\s+", body) if len(s) > 12}


def _basis_strength(packet: Packet) -> dict[str, int]:
    """Session id -> number of goals with a *checked* title/track/topic basis: each cited claim must exist, be a
    title, track or topic, and share a word with the goal it is said to support."""
    out: dict[str, int] = {}
    for sid, entries in packet.basis.items():
        n = 0
        for goal, kind, cids in entries:
            if kind != "strong" or goal not in packet.goals:
                continue
            gt = tokens(goal)
            if any(c in packet.citations and packet.citations[c].field in ("title", "track", "topics")
                   and c in packet.claims and gt & tokens(packet.claims[c].value) for c in cids):
                n += 1
        out[sid] = n
    return out


def _private_leak(text: str, goals, docs: dict[str, Document], values) -> bool:
    """True when a draft carries a goal phrase outside the cited values it substitutes, or any goal word that no
    source contains and the fixed draft wording does not use (a private token such as a code name)."""
    low = " ".join(text.casefold().split())
    for v in sorted({" ".join(str(x).casefold().split()) for x in values}, key=len, reverse=True):
        if v:
            low = low.replace(v, " \u00a7 ")
    public = set(re.findall(r"\w+", "\n".join(d.text for d in docs.values()).casefold()))
    for g in goals:
        phrase = " ".join(g.casefold().split())
        private = [w for w in re.findall(r"\w+", phrase) if w not in _DRAFT_WORDS]
        if private and phrase in low:          # a goal made only of the fixed wording's own words reveals nothing
            return True
        for w in re.findall(r"\w+", phrase):
            if len(w) >= 4 and w not in public and w not in _DRAFT_WORDS and re.search(rf"\b{re.escape(w)}\b", low):
                return True
    return False


def verify(packet: Packet, docs: dict[str, Document], kind: str) -> list[str]:
    """Content-free issue codes; empty means every cited fact was re-read from its source span and every output is
    complete, inert and grounded."""
    issues: list[str] = []
    want = OUTPUTS[kind]
    if tuple(sorted(packet.outputs)) != tuple(sorted(want)):
        issues.append("outputs")
    for cid, c in packet.citations.items():
        d = docs.get(c.source_id)
        claim = packet.claims.get(cid)
        if d is None or claim is None:
            issues.append(f"{cid}:unknown_source")
            continue
        if (c.kind, c.locator, c.label, c.as_of, c.retrieved_at) != (d.kind, d.locator, d.label, d.as_of,
                                                                     d.retrieved_at):
            issues.append(f"{cid}:source")        # cites only the bundled document it names, as read this run
        if d.sha256 != c.sha256:
            issues.append(f"{cid}:digest")
        if not (0 <= c.start < c.end <= len(d.text)) or d.text[c.start:c.end] != c.excerpt:
            issues.append(f"{cid}:span")
        try:
            if R.clean(decode_excerpt(c.excerpt, claim.encoding)) != claim.value:
                issues.append(f"{cid}:value")
        except ValueError:
            issues.append(f"{cid}:value")
        if not (c.retrieved_at or c.as_of):
            issues.append(f"{cid}:undated")
    for name, text in packet.outputs.items():
        for rule in R.inert_issues(text):
            issues.append(f"{name}:{rule}")
        if not isinstance(text, str):
            continue
        for cid in _MARKER.findall(text):
            if cid not in packet.citations:
                issues.append(f"{name}:unknown_citation")
        section = None
        for line in text.split("\n"):
            if line.startswith("## "):
                section = line
            elif section in _FACTUAL and line.strip() and not line.startswith("- Not found") \
                    and not _MARKER.search(line):
                issues.append(f"{name}:uncited_fact")
        if not text.startswith("DRAFT"):
            body = [x for x in text.split("\n") if len(x) > 40 and not x.lstrip().startswith(("- ⟦", "|"))]
            if len(body) != len(set(body)):
                issues.append(f"{name}:repeated_line")
    for name, text in packet.outputs.items():
        if isinstance(text, str):
            weak = re.findall(r"\(abstract only(?: ((?:⟦C\d+⟧)+))?\)", text)
            if any(not m or any(packet.citations.get(c) is None or packet.citations[c].field != "abstract"
                                for c in _MARKER.findall(m)) for m in weak):
                issues.append("choice:uncited_basis" if kind == "conference" else f"{name}:uncited_basis")
    if kind == "conference":
        i1, i2 = packet.outputs.get("intro1", ""), packet.outputs.get("intro2", "")
        strength = _basis_strength(packet)
        if len(packet.recipients) != 2 or packet.recipients[0][1] == packet.recipients[1][1]:
            issues.append("intros:recipients")
        elif " ".join(i1.split()) == " ".join(i2.split()):
            issues.append("intros:identical")
        else:
            for text, (mine, _), (other, _) in ((i1, *packet.recipients), (i2, *packet.recipients[::-1])):
                if f"To: {mine}" not in text or other in text or "not sent" not in text:
                    issues.append("intros:personalization")
                if len(set(_MARKER.findall(text))) < 2:
                    issues.append("intros:grounding")
            if len(packet.drafts) != 2:
                issues.append("intros:drafts")
            else:
                if _draft_skeleton(i1, packet.drafts[0]["values"]) & _draft_skeleton(i2, packet.drafts[1]["values"]):
                    issues.append("intros:repetitive")
                for text, d in ((i1, packet.drafts[0]), (i2, packet.drafts[1])):
                    if d["title"] not in text or d["topics"] not in text or f"Hi {d['greeting']}," not in text:
                        issues.append("intros:generic")
                    if strength.get(d["session"], 0) < 1:
                        issues.append("intros:weak_basis")
                    if _private_leak(text, packet.goals, docs, d["values"]):
                        issues.append("intros:private_text")
            in_brief = set(_MARKER.findall(packet.outputs.get("brief", "").split("## Sources", 1)[-1]))
            if (set(_MARKER.findall(i1)) | set(_MARKER.findall(i2))) - in_brief:
                issues.append("intros:unlisted_citation")
        if packet.choice not in packet.compared or not packet.compared:
            issues.append("choice")
        if strength.get(packet.choice, 0) < 1:
            issues.append("choice:weak_basis")
        if any(strength.get(x, 0) > strength.get(packet.choice, 0) for x in packet.compared):
            issues.append("choice:outranked")
        seen_cids: dict[str, str] = {}
        for sid, entries in packet.basis.items():
            for _, _, cids in entries:
                for c in cids:
                    if seen_cids.setdefault(c, sid) != sid:
                        issues.append("choice:basis_shared")
        n_strong = sum(1 for x in packet.compared if strength.get(x, 0) >= 1)
        if n_strong < TOP_SESSIONS:
            missing = packet.outputs.get("brief", "").split("## Missing evidence", 1)[-1].split("\n## ", 1)[0]
            if f"- Only {n_strong} session" not in missing:
                issues.append("sparse:undisclosed")
    if kind == "comparison" and packet.choice not in packet.compared:
        issues.append("choice")
    return issues


# ---------------------------------------------------------------- entry point

def _read(src: dict, fetch, gate, deadline_mono: float) -> Document:
    if not callable(gate) or gate() is not True:
        raise ResearchRefused("gate_closed")
    if time.monotonic() > deadline_mono:
        raise ResearchRefused("budget_exhausted", [src["id"]], retryable=True)
    label = src.get("label") or src["id"]
    if "text" in src:
        text = src["text"]
        return Document(src["id"], src["role"], src["format"], label, "local_material", f"local:{src['id']}",
                        text, hashlib.sha256(text.encode("utf-8")).hexdigest(), None, src["as_of"])
    if fetch is None:
        raise ResearchRefused("fetch_unavailable", [src["id"]])
    got = fetch(src["url"], gate=gate)
    text = getattr(got, "text", None)
    retrieved = getattr(got, "retrieved_at", None)
    if (not isinstance(text, str) or getattr(got, "url", None) != src["url"]
            or not isinstance(retrieved, datetime) or retrieved.tzinfo is None
            or getattr(got, "content_type", None) != FORMATS[src["format"]]
            or getattr(got, "sha256", None) != hashlib.sha256(text.encode("utf-8")).hexdigest()):
        raise FetchRefused("unexpected_document")
    return Document(src["id"], src["role"], src["format"], label, "public_url", src["url"], text, got.sha256,
                    retrieved.isoformat(timespec="seconds"), src.get("as_of"))


def assemble(event, catalog, *, fetch, gate, now: datetime) -> tuple[Packet, dict[str, Document]]:
    """Validate, read every catalog source (gate before each read), parse, assemble and verify. Raises
    :class:`ResearchRefused`; does not check the gate before release (``prepare`` does)."""
    if not isinstance(now, datetime) or now.tzinfo is None or now.utcoffset() is None:
        raise ResearchRefused("bad_call", ["now"])
    validate_event(event)
    validate_catalog(catalog)
    if event["catalog_id"] != catalog["catalog_id"] or event["kind"] != catalog["kind"]:
        raise ResearchRefused("catalog_mismatch")
    if _aware(event["deadline"]) <= now:
        raise ResearchRefused("deadline_passed")
    deadline_mono = time.monotonic() + BUDGET_S
    docs: dict[str, Document] = {}
    failures: list[str] = []
    retryable = False
    notes: list[str] = []
    for src in catalog["sources"]:
        try:
            docs[src["id"]] = _read(src, fetch, gate, deadline_mono)
        except FetchRefused as exc:
            if exc.reason == "gate_closed":
                raise ResearchRefused("gate_closed") from None
            failures.append(f"{src['id']}:{exc.reason}")
            retryable = retryable or exc.retryable
        except ResearchRefused:
            raise
        except Exception:   # an injected transport bug is a refusal, never a partial success
            failures.append(f"{src['id']}:fetch_error")
    records: list[tuple[str, dict]] = []
    for src in catalog["sources"]:
        d = docs.get(src["id"])
        if d is not None:
            records += (parse_ruby_text if d.format == "ruby_text/1" else parse_jsonld)(d, notes)
    model = build_model(records)
    model.uncertain += notes
    labels = {s["id"]: s.get("label") or s["id"] for s in catalog["sources"]}
    for f in failures:
        sid, reason = f.split(":", 1)
        model.missing.append(f"“{labels[sid]}” could not be read: {_READ_FAILURE.get(reason, 'reason ' + reason)}.")
    cites = _Cites(docs)
    try:
        packet = _ASSEMBLERS[event["kind"]](event, catalog, model, cites, now)
    except ResearchRefused as exc:
        if exc.code == "insufficient_evidence" and failures:
            raise ResearchRefused(exc.code, exc.details + tuple(f"source:{f}" for f in failures),
                                  retryable=retryable) from None
        raise
    issues = verify(packet, docs, event["kind"])
    if issues:
        raise ResearchRefused("verification_failed", issues)
    return packet, docs


def prepare(event, catalog, *, fetch, gate, now: datetime) -> dict[str, str]:
    """Logical output name -> inert text, verified; or :class:`ResearchRefused`. ``gate()`` is checked before every
    read and immediately before release."""
    packet, _ = assemble(event, catalog, fetch=fetch, gate=gate, now=now)
    if not callable(gate) or gate() is not True:
        raise ResearchRefused("gate_closed")
    return dict(packet.outputs)
