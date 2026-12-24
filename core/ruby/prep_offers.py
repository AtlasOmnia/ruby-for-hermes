"""Issue #27, second step: at most one overnight idea a day becomes an ordinary offer.

**Opt-in, off by default.** The user's choice is one row in ``prep_offer_choice``. :func:`choose` refuses "on" while the
usefulness bar (``prepreview.count``) is not met, and :func:`step` checks the bar again in the transaction that stores
the offer: while it is not met nothing is sent, whatever the choice says. Reaching the bar changes no choice.

**What is said** is exactly ``prepreview.sentence``: the item's own title and time and fixed words, ending "I haven't
prepared anything.". No model writes, reads or changes it.

**Which idea.** One the pass accepted last night, best score first, that the user has not marked not useful. It is left
out unless a snapshot taken now still shows the item open, ahead and unchanged since that night, and ``prepreview``'s
own rules (never work, local-only or conversation items; no secret, no protected work phrase) hold for that record and
for every stored one.

**"Never tell me about".** An idea that touches one of those topics is left out (:func:`_unwanted`), whether or not the
switch that shows the page to the model is on. It is the one use of the page (``ruby.steering``) without a model: words are
compared here, in code, and the answer is a fixed code. The page can only take an idea away, and nothing from it is stored,
logged, sent or shown. Any main word of a topic is enough (whole words; case, accents and simple plurals don't matter),
in the item's title, place, list or calendar name, the kind of item, or the words Ruby would say. When unsure, nothing is
sent: text outside the parts Ruby Controls writes counts as a topic, and a page that is there but can't be read stops
every idea. Meaning is not understood: "health" does not cover "Dentist".

**How it goes out.** There is no second send path. After a check that found nothing to say, the idea meets the
check-in's own delivery gates (``judge_tick._delivery_block`` and the spacing rules), the same validator, and then
``sender.deliver_offer``, which holds every other gate (HOLD, mode, duplicate, hours, busy, budget, channel). Practice
mode stores a shadow offer, as a check-in does. Replies, reactions, cooldown and mutes work as for any other offer.
A night whose model call saw WORK content is WORK-derived (``prep_needs.work_seen``): its ideas go by iMessage only.
On a host relay the text waits for the host, up to an hour: :func:`stopped` checks the choice, the bar and the topics
again when it is collected.

``prep_idea_offers`` keeps one row per attempt, sent or not, so a refused one also uses up the day (``prep_offers`` is
the table of the web lookups, ``ruby.prep.store``). ``prep_idea_held`` keeps why the last idea was held back, only for
the two reasons the user can do something about (:data:`HELD`). Every table here is created by its first write; the
store's ``user_version`` is unchanged and older code ignores them.
Only :func:`step` loads anything that can send; the Controls bridge uses :func:`chosen` and :func:`choose`.
"""
from __future__ import annotations

import re
import unicodedata
from datetime import datetime, timedelta
from types import SimpleNamespace

from . import anticipate, prepreview, prepstore, store
from .schedule import to_local, to_utc

TRIGGER = "overnight_idea"
QUIET = ("gated_silent", "model_silent")     # the check ran and had nothing to say itself

CHOICE_DDL = """CREATE TABLE IF NOT EXISTS prep_offer_choice (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    chosen INTEGER NOT NULL CHECK (chosen IN (0, 1)),
    at TEXT NOT NULL
)"""
OFFERS_DDL = """CREATE TABLE IF NOT EXISTS prep_idea_offers (
    offer_id INTEGER PRIMARY KEY,
    need_id INTEGER NOT NULL,
    need_created_at TEXT NOT NULL,
    at TEXT NOT NULL
)"""
HELD_DDL = """CREATE TABLE IF NOT EXISTS prep_idea_held (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    why TEXT NOT NULL CHECK (why IN ('work', 'source')),
    at TEXT NOT NULL
)"""
HELD = {"channel": "work", "incomplete": "source", "skipped_source": "source"}     # ``step``'s code -> what the page says
# codes of a check that did not get as far as finding out: what an earlier one found stays
NOT_ASKED = ("prep_config", "off", "bar", "today", "not_quiet", "spacing", "no_room", "held", "quiet")
HELD_FOR = timedelta(hours=24)


def chosen(conn) -> bool:
    if conn is None or not prepreview._has(conn, "prep_offer_choice"):
        return False
    row = conn.execute("SELECT chosen FROM prep_offer_choice WHERE id = 1").fetchone()
    return row is not None and row[0] == 1


def choose(conn, on: bool, now: datetime) -> bool:
    """Keep the user's choice. False, and nothing written, for "on" while the bar is not met."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        ok = not on or prepreview.count(conn)["met"]
        if ok:
            conn.execute(CHOICE_DDL)
            conn.execute("INSERT OR REPLACE INTO prep_offer_choice (id, chosen, at) VALUES (1, ?, ?)",
                         (int(on), store.iso(now)))
            _note(conn, None, now)
        conn.execute("COMMIT")
        return ok
    except BaseException:
        conn.execute("ROLLBACK")
        raise


def _note(conn, why: str | None, now: datetime) -> None:
    if why:
        conn.execute(HELD_DDL)
        conn.execute("INSERT OR REPLACE INTO prep_idea_held (id, why, at) VALUES (1, ?, ?)", (why, store.iso(now)))
    elif prepreview._has(conn, "prep_idea_held"):
        conn.execute("DELETE FROM prep_idea_held")


def held(conn, now: datetime) -> str | None:
    """Why the last idea of the past day was held back: ``work`` (WORK-derived, and no iMessage), ``source`` (a connected
    source could not be read) or ``None``. A topic is never named here."""
    if conn is None or not prepreview._has(conn, "prep_idea_held"):
        return None
    row = conn.execute("SELECT why FROM prep_idea_held WHERE at > ?", (store.iso(to_utc(now) - HELD_FOR),)).fetchone()
    return row[0] if row else None


def _refusal(conn, now: datetime) -> str | None:
    """Why nothing may be sent now: ``off``, ``bar`` or ``today``; ``None`` = one may."""
    if not chosen(conn):
        return "off"
    if not prepreview.count(conn)["met"]:
        return "bar"
    if prepreview._has(conn, "prep_idea_offers"):
        lo, hi = store.counted_day(conn, now)
        if conn.execute("SELECT 1 FROM prep_idea_offers WHERE at >= ? AND at < ? LIMIT 1",
                        (store.iso(lo), store.iso(hi))).fetchone() is not None:
            return "today"
    return None


def _ideas(conn, now: datetime) -> list[dict]:
    night = (to_local(now).date() - timedelta(days=1)).isoformat()
    answers = prepreview._answers(conn)
    rows = [r for r in prepstore.read(conn, since_night=night) if r["night"] == night and prepreview._reviewable(r)
            and answers.get((r["id"], r["created_at"])) != "not_useful"]
    return sorted(rows, key=lambda r: (-(r["score"] if r["score"] is not None else float("-inf")), r["id"]))


def _same(row: dict, rec: dict, now: datetime) -> bool:
    """Is the item still open, still ahead and at the time the pass saw?"""
    kind = row["commitment_type"]          # another source under the same ref is refused by ``prepreview._text``
    if kind == "reply":
        return rec.get("needs_reply") is True
    start, timed = prepreview._start(row)
    raw = rec.get("start" if kind == "meeting" else "due")
    at = anticipate._aware(raw)
    if start is None or rec.get("all_day") or rec.get("busy") is False or rec.get("overdue"):
        return False
    if not timed:
        return at is None and anticipate._day(raw) == start.date() >= to_local(now).date()
    return at is not None and to_utc(at) == to_utc(start) > to_utc(now)


def _sentence(conn, row: dict, rec: dict, now: datetime, withhold) -> str | None:
    """The sentence the review shows, if the record as it is now gives the same one."""
    ref, fresh = row["commitment_key"], [(store.iso(now), rec)]
    seen = prepreview._records(conn, {ref}, to_utc(now) - timedelta(days=prepreview.NIGHTS + 1)).get(ref, [])
    text = prepreview._text(row, seen + fresh, now, withhold)[0]
    return text if text and text == prepreview._text(row, fresh, now, withhold)[0] else None


# ---------- "Never tell me about" ----------

# The other parts of the page. ``unless``: only a line that says no to something counts; ``skip``: times and style.
_PARTS = {"tell me about": "unless", "anything else ruby should know": "unless", "when": "skip", "how": "skip"}
_HEAD = re.compile(r"^\s{0,3}#{1,6}[\s*_]*(.*?)[\s#*_:]*$")
_NO = re.compile(r"\b(?:no|not|never|nothing|none|dont|doesnt|stop|skip|avoid|without|except|leave|ignore|less|hate)\b")
_WORD = re.compile(r"[^\W_]+(?:-[^\W_]+)*|[^\w\s]")
_SMALL = set("a an the and or nor of for to in on at with from by as is are be am was do does dont doesnt did not no never "
             "nothing none any anything everything something thing things stuff all about regarding related tell me remind "
             "mention message bring up ruby please send when if unless before after until it its this that these those my our "
             "your his her their i im we us you he she they them who what which where how so but just also still more other "
             "etc have has had can could should would might may will help get avoid stop skip leave ignore out".split())
_KINDS = {"meeting": "calendar event meeting appointment", "task": "task todo reminder chore",
          "reply": "email mail message reply inbox"}
_FIELDS = ("title", "subject", "location", "calendar", "project", "account", "sender_domain")


def _fold(text: str) -> str:
    t = "".join(c for c in unicodedata.normalize("NFKD", text.casefold()) if unicodedata.category(c)[0] != "M")
    return re.sub(r"['\u2019]", "", re.sub(r"['\u2019]s\b", "", t)).replace("\u2010", "-")


def _words(folded: str) -> list[str]:
    """Words and emoji; "check-up" is also "checkup"."""
    out = []
    for w in _WORD.findall(folded):
        if w[0].isalnum():
            out += w.split("-") + ([w.replace("-", "")] if "-" in w else [])
        elif unicodedata.category(w) == "So":
            out.append(w)
    return out


def _forms(w: str) -> set[str]:
    """The word and what it may be the plural of."""
    if len(w) < 3 or w[-1] != "s" or w == "news":
        return {w}
    return {w, w[:-1]} | ({w[:-2]} if w.endswith("es") else set()) | ({w[:-3] + "y"} if w.endswith("ies") else set())


def _topics(page: str):
    part = "all"               # under "Never tell me about", and wherever the page is not laid out as Controls writes it
    for line in page.splitlines():
        head = _HEAD.match(line)
        if head:
            part = _PARTS.get(" ".join(_fold(head.group(1)).split()), "all")
        if part == "all" or (part == "unless" and _NO.search(_fold(line))):
            yield line


def _about(page: str, rec: dict, kind: str, said: str) -> bool:
    """Does the item, or the sentence about it, touch a topic of the page?"""
    text = _fold(" ".join([said.removesuffix(prepreview.ENDING), _KINDS[kind],
                           *(rec[f] for f in _FIELDS if isinstance(rec.get(f), str))]))
    have = set().union(*(_forms(w) for w in _words(text)))

    def there(w: str) -> bool:     # Chinese, Japanese, Thai and others write no spaces between words
        return bool(_forms(w) & have) or (any("\u0e00" <= c <= "\u11ff" or c >= "\u2e80" for c in w) and w in text)

    for line in _topics(page):
        words = _words(_fold(line))
        main = [w for w in words if w not in _SMALL and not w.isdigit()]
        if any(map(there, main)) if main else words and all(map(there, words)):     # "IT", "The Who"
            return True
    return False


def _unwanted(data, rec: dict, kind: str, said: str) -> str | None:
    """Why the page keeps this idea quiet, as a fixed code; ``None`` = it does not."""
    from . import steering
    text, code = steering._page(data)
    if code in ("absent", "empty"):
        return None
    if text is None:
        return "topics_unreadable"
    return "topic" if _about(text, rec, kind, said) else None


def stopped(conn, data, *, ref: str, source: str | None, text: str, now: datetime) -> bool:
    """May an idea that waits for the host to collect it no longer go out? The pass, the choice and the bar as they are
    now, and the topics against the newest stored record of the item. When unsure: yes."""
    prep = anticipate.load_prep(data)
    if prep is None or prep["mode"] == "off" or _refusal(conn, now) in ("off", "bar"):
        return True
    kind = next((k for k, s in prepreview.SOURCES.items() if s == source), None)
    seen = prepreview._records(conn, {ref}, to_utc(now) - timedelta(days=1)).get(ref)
    if kind is None or not seen:
        return True
    return _unwanted(data, max(seen, key=lambda r: r[0])[1], kind, text) is not None


def _imessage(data, channel_binding) -> bool:
    from . import paths, sender
    try:
        return channel_binding is None and sender.imsg_binding(paths.profile_home(data)) is not None
    except (sender.CredentialsError, OSError):
        return False


def step(conn, rec: dict, *, cur, **kw) -> str:
    """Once per check, after everything else in it; ``cur()`` is the time now. Returns a fixed code, never content."""
    out = _step(conn, rec, cur=cur, **kw)
    if out not in NOT_ASKED:
        _note(conn, HELD.get(out), cur())
    return out


def _step(conn, rec: dict, *, data, cfg: dict, ccfg: dict, jcfg: dict, cur, collectors, transport, channel_binding=None,
          task_binding=None) -> str:
    now = cur()
    try:
        prep = anticipate.load_prep(data)
    except anticipate.ConfigError:
        return "prep_config"
    if prep is None or prep["mode"] == "off":
        return "off"
    why = _refusal(conn, now)
    if why:
        return why
    if rec.get("decision") not in (*QUIET, "skipped_source"):
        return "not_quiet"
    ideas = _ideas(conn, now)
    if not ideas:
        return "none"
    if rec["decision"] == "skipped_source":     # the check itself could not read the calendar
        return "skipped_source"
    from . import caps, judge_tick, learned, native_offers, paths, schedule_evidence, sender, snapshot, validate
    shadow = cfg["mode"] == "shadow"
    if not shadow:     # never right after another message, nor the last one the day or the hour has room for
        last = conn.execute("SELECT max(at) FROM send_ledger WHERE kind != 'confirm'").fetchone()[0]
        if not caps.spacing_ok(now, store.parse_iso(last) if last else None, False) or judge_tick._spaced_out(conn, now):
            return "spacing"
        used = caps.global_used(conn, now)
        if not judge_tick._finds_fit(conn, cfg, now) or used["counted_hour"] >= used["hour_cap"]:
            return "no_room"
    snap = snapshot.build(ccfg, now, collectors=collectors,
                          **({"task_binding": task_binding} if task_binding is not None else {}))
    now = cur()
    band = judge_tick.band_at(now)
    if snap["skip_tick"]:
        return "skipped_source"
    if paths.hold_path(data).exists():
        return "held"
    records = snap["records"]
    if band is None or judge_tick._busy_gate(conn, data, records, now):
        return "quiet"
    if not all(c.get("ok") for c in snap["coverage"]):
        return "incomplete"     # an idea is never urgent: it waits for a check that could read every connected source
    by_ref = {r["ref"]: r for r in records if isinstance(r.get("ref"), str)}
    vrecords = records + validate.fact_records(learned.active_facts(conn))
    label = ((ccfg or {}).get("lane_labels") or {}).get("work") or validate.DEFAULT_LANE_LABEL
    native = isinstance(channel_binding, native_offers.NativeRoute)
    withhold, why, work = prepreview.withholder(conn, data, now), "none", False
    for row in ideas:
        fresh = by_ref.get(row["commitment_key"])
        if fresh is None or not _same(row, fresh, now):
            continue
        text = _sentence(conn, row, fresh, now, withhold)
        if not text:
            continue
        # here and in ``_store``, not in ``check``: a refusal by ``check`` at the send is a safety stop for all of Ruby
        why = _unwanted(data, fresh, row["commitment_type"], text)
        if why:
            continue
        taint = row["work_seen"] != 0            # unknown counts as WORK, as everywhere
        if not shadow and taint and not _imessage(data, channel_binding):
            work = True
            continue
        if not shadow and native and row["lane"] != "personal":
            why = "lane"
            continue
        item = {**fresh, "_today": to_local(now).date()}

        def check(said: str, item=item):
            rule = schedule_evidence.refusal(said, item, records)
            return validate.Verdict(False, rule) if rule else validate.validate(
                said, kind="offer", item=item, records=vrecords, home_addresses=jcfg["home_address"],
                employee_names=jcfg["employee_names"], lane_label=label)

        pick = SimpleNamespace(decision="offer", item_ref=item["ref"], trigger=TRIGGER, related_refs=None,
                               time_critical=False)
        why = judge_tick._delivery_block(conn, pick, item, SimpleNamespace(refs=by_ref), band.name, now, cfg,
                                         time_critical=False, records=records, jcfg=jcfg)
        if why:
            continue
        verdict = check(text)
        if not verdict.ok or sender.delivered_today(conn, text, now):
            why = verdict.rule or "duplicate"
            continue
        oid, why = _store(conn, data, rec, row, item, text, now, shadow=shadow, band=band.name,
                          expires=judge_tick._expires(item, by_ref, now), key=judge_tick.item_key(item))
        if why:
            return why
        out = "practice" if shadow else sender.deliver_offer(
            conn, oid, data=data, now=now, transport=transport or sender.urllib_transport, revalidate=check,
            work_taint=taint, **({"channel_binding": channel_binding} if channel_binding is not None else {}))
        if shadow or out in judge_tick.SEND_OUTCOMES:      # it (may have) reached the user: the topic's cooldown starts
            judge_tick._remember_topic(conn, rec, oid, pick, item, records, now, shadow=shadow, taint=taint)
        return out
    return "channel" if work else why


def _store(conn, data, rec, row, item, text, now, *, shadow, band, expires, key) -> tuple[int | None, str | None]:
    """Store the offer and the day's one attempt together. The choice, the bar, the day and the topics are read
    again here."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        oid, why = None, _refusal(conn, now) or _unwanted(data, item, row["commitment_type"], text)
        if why is None:
            conn.execute(OFFERS_DDL)
            oid = store.create_offer(conn, tag=store.next_offer_tag(conn), lane=item["lane"], item_ref=item["ref"], text=text,
                                     now=now, band=band, tick_id=rec["tick_id"], shadow=shadow, trigger=TRIGGER,
                                     expires_at=expires, item_source=item.get("source"), item_key=key)
            conn.execute("INSERT INTO prep_idea_offers (offer_id, need_id, need_created_at, at) VALUES (?, ?, ?, ?)",
                         (oid, row["id"], row["created_at"], store.iso(now)))
        conn.execute("COMMIT")
        return oid, why
    except BaseException:
        conn.execute("ROLLBACK")
        raise
