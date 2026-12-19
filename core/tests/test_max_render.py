"""S18 FR02 — pointer-safe Day Driver rendering through the UNCHANGED outbound validator.

Part 1 replays the behavior-scout's synthetic validator probe (cases A–Q) against ``ruby.validate`` exactly as
pinned at e69a045, updated 2026-12-04: ``work_content_overlap`` was removed by an explicit design decision, so the
former refusals (A, B, D–G, L) now pass; the validator still refuses a pointer question (J) and a completed-action
claim (Q).

Part 2 pins ``ruby.saferender``: an ordered ladder legacy → safe frame → degrade colliding personal titles →
degrade every title, each step checked by the same validator; nothing passes means nothing is sent.

Part 3 drives the real Day Driver (``tick.run`` → ``driver.step`` → ``Live.send``) with a fake Telegram transport
and WORK records that carry ``project: "WORK"`` / ``calendar: "WORK Calendar"``. All records and titles are invented.
"""
from __future__ import annotations

import hashlib
import re
from datetime import timedelta

import pytest

from conftest import REPO
from dayplan_helpers import Routed, World, cal, events, item, q, run, setup, t, task
from send_helpers import CHAT, FakeTelegram

VALIDATE_BLOB_E69A045 = "5cb8e9be5bcf2466f724e33463072d8c86d31a0b"
# 2026-12-04: work_content_overlap removed by an explicit design decision; the only validator change since e69a045.
VALIDATE_BLOB_WORK_OVERLAP_OFF = "3e556402dfe8e241c171365ac7ca85f3c886fca8"
# R6 (recorded re-point): pointer_only_template no longer applies to WORK-lane items (validate.template_only); R6 r2
# (re-pointed again from b5c96170): + work_location (a WORK event's own place never leaves) and the docstring. R6 r3
# (re-pointed again from e0e66545): work_location over every WORK record's place on every text, model_view, work_tainted.
# R6 r4 (re-pointed again from b1564b76): labelled body places, the place denylist, F1/F4 matching, no-lane fact taint.
# R6 r5 (re-pointed again from 27c6be09): labelled value = rest of the line, no title / subject release,
# place pass health.
# R6 r6 (re-pointed again from b9e7e0b6): the head of each labelled value refused as a whole phrase.
# R6 r7 (re-pointed again from 146ce1ba): every leading prefix of a head refused; no time / date in a head.
# R6 r8 (re-pointed again from 33f6c4a9): the token window of each labelled value (review R7).
# Open-source rename (re-pointed again from 7f4fb3ba): lane-name substitution and comment/docstring cleanup only; the
# code is AST-identical to 7f4fb3ba after the rename.
VALIDATE_BLOB_RENAME = "fd8a50e3d44123f73199639f3586c727823672c2"
# Windows: exact snapshot cache and UTF-8 writes with legacy Windows read fallback.
# Only _places_doc, _denylist_parts and _write_places changed; matching policy stays pinned.
# Beta 6: model_view removes neutral task bookkeeping before existing WORK redaction.
# Outbound rules are unchanged from b92ec042d09a6d9f47a58077dc39a40227c669bd.
VALIDATE_BLOB_R6 = "8081d29f4808cadc754e1307dd1f4e1f128fb9a7"


def _sr():
    from ruby import saferender      # lazily: a missing module fails each test, not collection
    return saferender


# ---- part 1: probe A–Q replay (validator unchanged) -----------------------------------------------------------

LABEL = "WORK"
WORK_TASK = {"source": "todoist", "ref": "todoist:9001", "lane": "work", "local_only": True,
            "title": "Synthetic intake packet review", "project": "WORK"}
WORK_CAL = {"source": "calendar", "ref": "calendar:e1", "lane": "work", "title": "Synthetic standup",
           "calendar": "WORK Calendar", "busy": True}
PERSONAL = {"source": "todoist", "ref": "todoist:1001", "lane": "personal", "title": "Draft budget outline",
            "project": "Home"}
PERSONAL_COLLIDE = {"source": "todoist", "ref": "todoist:1002", "lane": "personal", "title": "Review intake form",
                    "project": "Home"}
RECS_PROJ = [WORK_TASK, PERSONAL, PERSONAL_COLLIDE]
RECS_CAL = [WORK_CAL, PERSONAL]
RECS_BARE = [dict(WORK_TASK, project=None), PERSONAL]
PERS = {"lane": "personal", "source": "dayplan"}
PT = "WORK — focus block"
BASE = "Plan for today — Reply go to put these blocks on your Ruby calendar: "
PLAN_NOW = BASE + f"09:00-09:45 Draft budget outline · 10:00-11:00 {PT}"
MINIMAL = "Today: 09:00-09:45 Draft budget outline · 10:00-11:00 work item. Reply go to add these."

PROBE = [
    ("A", PLAN_NOW, PERS, RECS_PROJ, "offer", None),
    ("B", PLAN_NOW, PERS, RECS_CAL, "offer", None),
    ("C", PLAN_NOW, PERS, RECS_BARE, "offer", None),
    ("D", f"{PT}: done? Reply done · +30 · later · tomorrow · skip", PERS, RECS_PROJ, "offer", None),
    ("E", f"{PT} block now, 60 min", PERS, RECS_PROJ, "offer", None),
    ("F", BASE + "09:00-09:45 Review intake form", PERS, RECS_PROJ, "offer", None),
    ("G", BASE + "09:00-09:45 Draft budget outline · 10:00-11:00 work item", PERS, RECS_CAL, "offer", None),
    ("H", BASE + "09:00-09:45 Draft budget outline · 10:00-11:00 work item", PERS, RECS_PROJ, "offer", None),
    ("I", "A WORK item needs you at 10 AM — check WORK calendar.", WORK_TASK, RECS_PROJ, "offer", None),
    ("J", "A WORK item needs you at 10 AM — check WORK calendar.", WORK_TASK, RECS_PROJ, "question",
     "pointer_only_question"),
    ("K", "10:00-11:00 work item: done? Reply done · +30 · later · tomorrow · skip", PERS, RECS_CAL, "offer", None),
    ("L", BASE + "10:00-11:00 work item Synthetic intake packet review", PERS, RECS_PROJ, "offer", None),
    ("M", MINIMAL, PERS, RECS_CAL, "offer", None),
    ("N", MINIMAL, PERS, RECS_PROJ, "offer", None),
    ("O", MINIMAL, PERS, [WORK_CAL, WORK_TASK, PERSONAL], "offer", None),
    ("P", "Today: 09:00-09:45 task · 10:00-11:00 work item. Reply go to add these.", PERS,
     [WORK_CAL, WORK_TASK, PERSONAL_COLLIDE], "offer", None),
    ("Q", "Today: I moved 09:00-09:45 task. Reply go to add these.", PERS, RECS_CAL, "offer", "completed_action_claim"),
]


def test_validator_is_the_pinned_blob():
    raw = (REPO / "ruby" / "validate.py").read_bytes()
    assert hashlib.sha1(b"blob %d\0" % len(raw) + raw).hexdigest() == VALIDATE_BLOB_R6


@pytest.mark.parametrize("case,text,item_,records,kind,rule", PROBE, ids=[c[0] for c in PROBE])
def test_probe_case_reproduces(case, text, item_, records, kind, rule):
    from ruby import validate
    got = validate.validate(text, kind=kind, item=item_, records=records, lane_label=LABEL)
    assert (got.ok, got.rule) == (rule is None, rule), case


# ---- part 2: saferender ladder --------------------------------------------------------------------------------

def _e(span, title=None, pointer=False):
    return _sr().Entry(span=span, title=title, pointer=pointer)


def test_placeholders_and_safe_frames_carry_no_content_tokens():
    from ruby import validate
    sr = _sr()
    assert validate.content_tokens(sr.POINTER_PLACEHOLDER) == set()
    assert validate.content_tokens(sr.TASK_PLACEHOLDER) == set()
    entries = [_e("09:00-09:45", None), _e("10:00-11:00", pointer=True)]
    frame = sr.plan_frame([sr.name(e, keep=False) for e in entries])
    assert validate.content_tokens(frame) == set() and "Reply go" in frame
    assert validate.content_tokens(sr.start_frame(sr.name(entries[1], keep=False), 60)) == set()


@pytest.mark.parametrize("records", [RECS_PROJ, RECS_CAL, [WORK_CAL, WORK_TASK, PERSONAL]], ids=["proj", "cal", "both"])
def test_plan_with_protected_records_keeps_legacy_text(records):
    from ruby import validate
    sr = _sr()
    entries = [_e("09:00-09:45", "Draft budget outline"), _e("10:00-11:00", pointer=True)]
    got = sr.choose(sr.plan_ladder(entries, legacy=PLAN_NOW),
                    lambda s: validate.validate(s, kind="offer", item=PERS, records=records, lane_label=LABEL).ok)
    # 2026-12-04 (an explicit design decision): work_content_overlap removed, so the legacy text passes
    assert (got.text, got.step) == (PLAN_NOW, "legacy")
    assert validate.validate(got.text, kind="offer", item=PERS, records=records, lane_label=LABEL).ok


def test_legacy_text_kept_when_it_already_passes():
    from ruby import validate
    sr = _sr()
    entries = [_e("09:00-09:45", "Draft budget outline"), _e("10:00-11:00", pointer=True)]
    got = sr.choose(sr.plan_ladder(entries, legacy=PLAN_NOW),
                    lambda s: validate.validate(s, kind="offer", item=PERS, records=RECS_BARE, lane_label=LABEL).ok)
    assert (got.text, got.step) == (PLAN_NOW, "legacy")


def test_colliding_personal_title_alone_is_degraded():
    from ruby import validate
    sr = _sr()
    records = [WORK_CAL, WORK_TASK, PERSONAL, PERSONAL_COLLIDE]
    entries = [_e("08:00-08:30", "Draft budget outline"), _e("09:00-09:45", "Review intake form"),
               _e("10:00-11:00", pointer=True)]
    ok = lambda s: validate.validate(s, kind="offer", item=PERS, records=records, lane_label=LABEL).ok  # noqa: E731
    got = sr.choose(sr.plan_ladder(entries, legacy=None, ok_title=ok), ok)
    # 2026-12-04 (an explicit design decision): work_content_overlap removed, so a personal title sharing WORK words is kept
    assert got.step == "safe_frame"
    assert "Draft budget outline" in got.text and "09:00-09:45 Review intake form" in got.text and ok(got.text)


def test_work_title_in_a_personal_plan_now_passes():
    from ruby import validate
    sr = _sr()
    entries = [_e("10:00-11:00", "Synthetic intake packet review")]      # a WORK title mislabelled as personal
    ok = lambda s: validate.validate(s, kind="offer", item=PERS, records=RECS_PROJ, lane_label=LABEL).ok  # noqa: E731
    got = sr.choose(sr.plan_ladder(entries, legacy=BASE + "10:00-11:00 work item Synthetic intake packet review",
                                   ok_title=ok), ok)
    # 2026-12-04 (an explicit design decision): work_content_overlap removed, so the legacy text passes
    assert got.step == "legacy" and ok(BASE + "10:00-11:00 work item Synthetic intake packet review")   # probe L


def test_nothing_passes_means_suppressed():
    from ruby import validate
    sr = _sr()
    entries = [_e("10:00-11:00", pointer=True)]
    ladder = sr.plan_ladder(entries, legacy=PLAN_NOW)
    trap = [dict(WORK_TASK, body=" ".join(text for _, text in ladder))]   # every candidate copied verbatim by a WORK body
    got = sr.choose(ladder, lambda s: validate.validate(s, kind="offer", item=PERS, records=trap, lane_label=LABEL).ok)
    assert got.step == "legacy"       # 2026-12-04: a verbatim WORK body no longer refuses (work_content_overlap removed)
    assert sr.choose(ladder, lambda s: False) == sr.choose([], lambda s: True)   # nothing passes -> nothing sent
    assert sr.choose(ladder, lambda s: False).text is None


def test_false_completion_claim_still_refused():
    from ruby import validate
    sr = _sr()
    ok = lambda s: validate.validate(s, kind="offer", item=PERS, records=RECS_CAL, lane_label=LABEL).ok  # noqa: E731
    assert sr.choose([("legacy", "Today: I moved 09:00-09:45 task. Reply go to add these.")], ok).text is None
    entries = [_e("09:00-09:45", "I moved the boxes already")]
    got = sr.choose(sr.plan_ladder(entries, legacy=None, ok_title=ok), ok)
    assert got.text is not None and "moved" not in got.text and ok(got.text)


def test_ping_ladders_pass_with_protected_records():
    from ruby import validate
    sr = _sr()
    ok = lambda s: validate.validate(s, kind="offer", item=PERS, records=RECS_PROJ + [WORK_CAL],  # noqa: E731
                                     lane_label=LABEL).ok
    e = _e("10:00-11:00", pointer=True)
    for kind, legacy in (("start_nudge", f"{PT} block now, 60 min"),
                         ("end_check", f"{PT}: done? Reply done · +30 · later · tomorrow · skip"),
                         ("ask_shape", f"{PT} has moved 3 times. Drop it, shrink it, or pick a fixed time?")):
        got = sr.choose(sr.ping_ladder(e, kind, legacy=legacy, minutes=60, slips=3), ok)
        # 2026-12-04 (an explicit design decision): work_content_overlap removed, so the legacy text passes
        assert (got.text, got.step) == (legacy, "legacy"), kind


# ---- part 3: the real Day Driver with a fake Telegram ---------------------------------------------------------

WORK_TITLE = "Synthetic intake packet review"
WORK_EVENT = "Synthetic standup"
TITLES = ("Renew library card", "Quote follow-up for the office job")
CAL_ID = "c_" + "0123456789abcdef" * 4 + "@group.calendar.google.com"
PRIVATE_TITLE = re.compile(r"\b(intake|packet|synthetic)\b", re.I)   # WORK title words (pointer blocks never carry them)


@pytest.fixture
def queues(tmp_path, monkeypatch):
    from ruby.hands import queue as hqueue
    calq, handq = tmp_path / "ruby-requests", tmp_path / "hands-queue"
    hqueue.ensure(calq)
    hqueue.ensure(handq)
    monkeypatch.setenv("RUBY_CALENDAR_QUEUE", str(calq))
    monkeypatch.setenv("RUBY_HANDS_QUEUE", str(handq))
    return calq, handq


def protected_world(*, personal=TITLES[0], work_body=None):
    w = World()
    w.add(dict(task(1, "2026-11-23", title=personal), fp="0123456789abcdef"))
    w.add(dict(task(3, "2026-11-23", lane="business", title=TITLES[1]), fp="fedcba9876543210"))
    work = dict(task(9, "2026-11-23", lane="work", title=WORK_TITLE), project="WORK", local_only=True)
    if work_body:
        work["body"] = work_body
    w.add(work)
    w.add(cal("standup", "2026-11-23T08:00:00-05:00", end="2026-11-23T09:00:00-05:00", title="Team standup"))
    w.add(cal("work1", "2026-11-23T17:00:00-05:00", end="2026-11-23T17:30:00-05:00", lane="work", title=WORK_EVENT,
              calendar="WORK Calendar"))
    return w


def go_live(data_dir):
    from ruby import dayplan
    setup(data_dir, dayplan_mode=None)
    dayplan.set_calendar(data_dir, CAL_ID, by="test", now=t(12, day=20))
    dayplan.set_mode(data_dir, "live", by="test", now=t(12, day=20))


def reply(data_dir, message_id, text, now, *, msg="901"):
    from ruby import feedback, store
    conn = store.open_store(data_dir)
    try:
        return feedback.record_text_feedback(conn, home_chat_id=CHAT, chat_id=CHAT, chat_type="private",
                                             from_bot=False, reply_to_message_id=message_id, text=text, now=now,
                                             sender_id=CHAT, allowed_users={CHAT}, message_id=msg)
    finally:
        conn.close()


def plan_doc():
    return {"items": [item("todoist:1", 30), item("todoist:3", 45), item("todoist:9", 30)]}


def drive(data_dir, w, *, until=(13, 0), monkeypatch=None):
    """Plan at 08:00, reply ``go`` to the plan, then tick every 10 min; returns (tg, step outputs)."""
    from ruby.dayplan import driver
    outs = []
    if monkeypatch is not None:
        real = driver.step
        monkeypatch.setattr(driver, "step", lambda *a, **k: outs.append(real(*a, **k)) or outs[-1])
    go_live(data_dir)
    r, tg = Routed(plans=[plan_doc()]), FakeTelegram()
    run(t(8, 0), w, r, tg)
    plans = events(data_dir, "ping", ping_kind="plan_offer", outcome="sent")
    if plans:
        reply(data_dir, plans[0]["message_id"], "go", t(8, 5))
    now = t(8, 0)
    while now < t(*until):
        now += timedelta(minutes=10)
        run(now, w, r, tg)
    return tg, outs


def test_driver_sends_pointer_safe_plan_and_pings_with_protected_records(data_dir, queues, monkeypatch):
    calq, _ = queues
    tg, outs = drive(data_dir, protected_world(), monkeypatch=monkeypatch)
    refused = [e for e in events(data_dir, "ping") if e["outcome"] == "refused"]
    assert not refused, [(e["ping_kind"], e["reason"]) for e in refused]
    texts = tg.texts()
    assert texts and texts[0].startswith("[D") and "Reply go" in texts[0]
    assert "WORK — focus block" in texts[0] and TITLES[0] in texts[0] and TITLES[1] in texts[0]
    for text in texts:   # pointer blocks never carry the WORK title (the driver renders them as a pointer label)
        assert not PRIVATE_TITLE.search(text), text
    sent = {e["message_id"]: e for e in events(data_dir, "ping") if e["outcome"] == "sent"}
    journal = {e["text"] for e in sent.values()}
    for text in texts:          # the journal records exactly the text that left
        assert re.match(r"^\[D\d+\] ", text) and text.split("] ", 1)[1] in journal, text
    work_pings = [e for e in sent.values() if e["ref"] == "todoist:9"]
    assert work_pings and all("WORK — focus block" in e["text"] for e in work_pings)
    assert q(data_dir, "SELECT accepted_at FROM day_plans")[0]["accepted_at"]      # go → grants → requests
    assert list((calq / "incoming").glob("*.json"))
    assert sum(o.get("render_degraded", 0) for o in outs) == 0   # 2026-12-04: legacy text passes, nothing degraded


def test_driver_degrades_colliding_personal_title_only(data_dir, queues):
    tg, _ = drive(data_dir, protected_world(personal="Review intake form"), until=(8, 10))
    texts = tg.texts()
    assert texts, [(e["ping_kind"], e["outcome"], e["reason"]) for e in events(data_dir, "ping")]
    sr = _sr()
    # 2026-12-04 (an explicit design decision): the colliding personal title is no longer degraded
    assert TITLES[1] in texts[0] and "Review intake form" in texts[0] and sr.TASK_PLACEHOLDER not in texts[0]


def test_driver_never_sends_a_claim_title(data_dir, queues):
    tg, _ = drive(data_dir, protected_world(personal="I moved the boxes already"), until=(8, 10))
    texts = tg.texts()
    assert texts and "moved" not in texts[0].lower()


def test_driver_suppresses_honestly_when_no_safe_text_passes(data_dir, queues):
    # the WORK record shares the end-check reply vocabulary: no end-check wording can pass for the pointer block
    tg, _ = drive(data_dir, protected_world(work_body="done later skip"))
    work = [e for e in events(data_dir, "ping") if e["ref"] == "todoist:9" and e["ping_kind"] == "end_check"]
    # 2026-12-04 (an explicit design decision): shared WORK-body words no longer refuse the end check.
    # Cadence may delay a check (suppressed rows, retried later) but must never veto it with a refusal.
    assert work and not [e for e in work if e["outcome"] == "refused"], work
    assert any(e["outcome"] == "sent" for e in work), work
    for text in tg.texts():
        assert not PRIVATE_TITLE.search(text), text
