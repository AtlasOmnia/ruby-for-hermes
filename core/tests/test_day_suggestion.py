"""PLAN-R3 T4: ``day_suggestion`` (rides on the existing ``todoist.reschedule`` proposed action) and the per-level
daily question caps (J5).

The tick tests drive the real tick entry point (``tick.run``) with real Controls v4 files saved through
``controls.save``, a fake clock, a fake router transport (the fake model) and a fake Telegram. Records, refs and texts
are invented. No network, no model, no real profile.
"""
from __future__ import annotations

import json
from contextlib import closing
from datetime import date, timedelta

import pytest

from acting_helpers import T0, incoming, queue_dirs, rec
from conftest import et
from judge_helpers import MODEL, collectors, decision, make_router, ready_script, task
from send_helpers import FakeTelegram, write_env
from ruby import acting, controls, hours as H, offer_text, paths, prompt, questions, store, tick, validate

try:
    from ruby import suggestions
except ImportError:   # RED on the pre-T4 tree: the module does not exist yet
    suggestions = None

TYPE = "todoist.reschedule"
FIELD = "suggest_days"   # the code-computed candidate days shown on a record
CCFG = {"schema": "ruby-collectors/v1", "timeouts_s": {"default": 2},
        **{k: {} for k in ("calendar", "travel", "todoist", "reminders", "weather", "bills", "mail")}}
NO_DEADLINE = {"deadline_state": "none", "deadline": None}
# T0 is Friday 2026-11-27 09:00 ET. The item is overdue; another task is due Sunday 11-29.
ITEM = {**rec(100, "Water the plants"), **NO_DEADLINE}
OTHER = {**rec(101, "Sort the garage shelves", due="2026-11-29", overdue=False), **NO_DEADLINE}
CANDIDATES = ["2026-11-28", "2026-11-30", "2026-12-01"]   # tomorrow; Sunday has a task; then the next free days
TEXT = "Water the plants has been open for a week."
LINE = "Suggested day: Mon Nov 30. Reply go and I'll move 1 Todoist task to Mon Nov 30 (undo within 24 h)."


@pytest.fixture
def qroot(data_dir, tmp_path, monkeypatch):
    root = queue_dirs(tmp_path / "hands" / "workspace" / "queue")
    monkeypatch.setenv("RUBY_HANDS_QUEUE", str(root))
    return root


def setup(data, mode="pilot", level=None, action_level=None):
    (data / "collectors.json").write_text(json.dumps(CCFG))
    (data / "router.json").write_text(json.dumps({"schema": "ruby-router/v1", "model": MODEL}))
    paths.set_mode(data, mode, by="test", now=T0 - timedelta(days=30))
    if mode == "pilot":
        write_env(data.parent)
    if level is not None:
        save_level(data, level)
    with closing(store.open_store(data)) as conn:
        if action_level in ("ask", "act"):
            acting.set_level(conn, TYPE, "ask", by="j", now=T0 - timedelta(days=30), override=True)
        if action_level == "act":
            acting.set_level(conn, TYPE, "act", by="j", now=T0 - timedelta(days=1), override=True)
    return data


def save_level(data, level, *, now=T0 - timedelta(hours=1)):
    hours = {"timezone": "America/New_York", "days": {d: {"start": "08:00", "end": "22:00"} for d in H.DAYS},
             "evening_from": "19:00", "quiet_extra": [], "busy_suppression": False}
    doc = {"schema": "ruby-controls/v4", "profile": controls.profile_of(data),
           "intensity": {"default": level, "schedule": [], "custom": None}, "override": None,
           "hours": hours, "follow_through": {}}
    dg = controls.preview(data, doc, now=now)["digest"]
    return controls.save(data, doc, base_revision=controls.read_revision(data), now=now, digest=dg)


def offer(text=TEXT, day="2026-11-30", ref="todoist:100", sugg_ref=None):
    d = decision("offer", item_ref=ref, text=text, trigger="overdue")
    if day is not None:
        d["day_suggestion"] = {"item_ref": sugg_ref or ref, "day": day}
    return d


def run(records, doc, now=T0):
    r, transport, c = make_router(ready_script(doc))
    tg = FakeTelegram()
    row = tick.run(now=now, collectors=collectors({"todoist": records}), judge_router=r, clock=c.monotonic,
                   transport=tg)
    return row, tg, transport


def body(transport, n=-1) -> dict:
    return transport.posts()[n][2]


def system(transport, n=-1) -> str:
    return body(transport, n)["messages"][0]["content"]


def user(transport, n=-1) -> str:
    return body(transport, n)["messages"][-1]["content"]


def schema(transport, n=-1) -> dict:
    return body(transport, n)["response_format"]["json_schema"]["schema"]


def sent(data, tg) -> list[str]:
    """The offer texts that went out (the sender adds its own tag / first-day note around each)."""
    texts = [r["text"] for r in q(data, "SELECT text FROM offers WHERE state IN ('confirmed', 'unconfirmed')")]
    assert len(texts) == len(tg.calls) and all(t in m for t, m in zip(texts, tg.texts()))
    return texts


def q(data, sql, *args):
    with closing(store.open_store(data)) as conn:
        return [dict(r) for r in conn.execute(sql, args)]


# ---------------------------------------------------------------- candidate days and the sentence (pure)

def test_candidate_days_are_tomorrow_then_free_days_before_the_deadline_without_a_load_claim():
    assert suggestions.candidate_days(ITEM, [ITEM, OTHER], T0) == CANDIDATES
    dl = {**ITEM, "deadline_state": "date", "deadline": "2026-11-30"}
    assert suggestions.candidate_days(dl, [dl, OTHER], T0) == ["2026-11-28", "2026-11-30"]   # never past it
    busy = [OTHER, {**OTHER, "ref": "todoist:102", "due": "2026-11-28"}]
    assert suggestions.candidate_days(ITEM, [ITEM, *busy], T0)[0] == "2026-11-28"          # tomorrow always
    for bad in ({k: v for k, v in ITEM.items() if k not in NO_DEADLINE},                   # deadline unknown
                {**ITEM, "recurring": True}, {**ITEM, "due": "2026-11-20T10:00:00-05:00", "due_has_time": True},
                {**ITEM, "lane": "work"}, {**ITEM, "local_only": True}, {**ITEM, "pointer_only": True},
                {**ITEM, "source": "reminders", "ref": "reminders:100"}):
        assert suggestions.candidate_days(bad, [bad, OTHER], T0) == []
    assert suggestions.FIELD == FIELD
    shown = suggestions.annotate([ITEM, OTHER, {**ITEM, "ref": "todoist:103", "lane": "work"}], T0)
    assert shown[0][suggestions.FIELD] == CANDIDATES and suggestions.FIELD not in shown[2]
    forged = suggestions.annotate([{**ITEM, "lane": "work", suggestions.FIELD: ["2026-11-29"]}], T0)
    assert suggestions.FIELD not in forged[0]                                               # a source cannot set it


def test_the_code_sentence_fits_the_limit_claims_nothing_and_survives_the_wording_guard():
    worst = max((suggestions.sentence([{"id": "100", "seen": "x", "due_date": (date(2026, 1, 1) + timedelta(days=i))
                                        .isoformat()}]) for i in range(366)), key=len)
    assert len(worst) == suggestions.SENTENCE_MAX
    assert prompt.DAY_SUGGESTION_TEXT_MAX + 1 + suggestions.SENTENCE_MAX <= prompt.MAX_TEXT
    assert not validate.CLAIM_RE.search(worst)
    line = suggestions.sentence([{"id": "100", "seen": "x", "due_date": "2026-11-30"}])
    assert line == LINE
    for model_text in (TEXT, "Do it right now, urgently!", "x" * 300, "Want help? Or not?"):
        out, _, codes = offer_text.review(model_text, item=ITEM, annotation=None, action_bound=True,
                                          want_ask=False, now=T0, suggestion=line)
        assert out.endswith(" " + line) and len(out) <= prompt.MAX_TEXT, (model_text, codes)
    assert offer_text.review(TEXT, item=ITEM, annotation=None, action_bound=True, want_ask=False, now=T0,
                             suggestion=line)[0] == f"{TEXT} {line}"


# ---------------------------------------------------------------- through the tick

@pytest.mark.parametrize("level,action_level,outcome", [("max", "ask", "ask"), ("close", "ask", "ask"),
                                                        ("active", "ask", "ask"), ("max", "act", "act_as_ask")])
def test_a_valid_day_suggestion_is_sent_with_its_day_and_the_reply_line(data_dir, qroot, level, action_level,
                                                                        outcome):
    data = setup(data_dir, level=level, action_level=action_level)
    row, tg, transport = run([ITEM, OTHER], offer())
    assert system(transport).startswith("Ruby judgment prompt judge-v8+day_suggestion\n")
    assert "day_suggestion" in schema(transport)["properties"]
    assert f'"{FIELD}": {json.dumps(CANDIDATES)}' in user(transport)
    assert (row["decision"], row["outcome"], row["action_outcome"], row["suggestion"]) == (
        "offer", "sent", outcome, "offered")
    (text,) = sent(data, tg)
    assert text == f"{TEXT} {LINE}" and "Reminder:" not in text and len(text) <= prompt.MAX_TEXT
    (p,) = q(data, "SELECT kind, level, status, plan, offer_id FROM proposals")
    assert (p["kind"], p["level"], p["status"], p["offer_id"]) == ("judge", "ask", "offered", row["offer_id"])
    assert [t["due_date"] for t in json.loads(p["plan"])] == ["2026-11-30"]
    assert incoming(qroot) == []                                    # nothing moves before the user's reply


@pytest.mark.parametrize("day,ref,code", [("2026-11-29", None, "day_not_offered"),   # a task already that day
                                          ("2026-11-27", None, "day_not_offered"),   # today
                                          ("2026-11-20", None, "day_not_offered"),   # its current due date
                                          ("2026-12-10", None, "day_not_offered"),   # past the horizon
                                          ("Monday", None, "day_not_offered"),
                                          ("2026-11-30", "todoist:101", "item_mismatch")])
def test_a_day_not_in_the_candidate_list_is_refused_and_the_plain_offer_stays(data_dir, qroot, day, ref, code):
    data = setup(data_dir, level="max", action_level="ask")
    row, tg, _ = run([ITEM, OTHER], offer(day=day, sugg_ref=ref))
    assert (row["decision"], row["outcome"], row["suggestion"]) == ("offer", "sent", f"rejected:{code}")
    assert sent(data, tg) == [TEXT]
    assert q(data, "SELECT id FROM proposals") == [] and incoming(qroot) == []


def test_a_done_claim_is_refused_and_nothing_is_sent(data_dir, qroot):
    data = setup(data_dir, level="max", action_level="ask")
    row, tg, _ = run([ITEM, OTHER], offer(text="I moved the plants task for you."))
    assert row["suggestion"] == "rejected:done_claim"
    assert (row["decision"], row["reason"]) == ("failed", "validator:completed_action_claim")
    assert tg.calls == [] and q(data, "SELECT id FROM proposals") == [] and q(data, "SELECT id FROM offers") == []


@pytest.mark.parametrize("over,code", [({"lane": "work"}, "lane:work"), ({"local_only": True}, "lane:local_only"),
                                       ({"pointer_only": True}, "lane:pointer_only")])
def test_work_local_only_and_pointer_only_items_cannot_be_suggested_about(data_dir, qroot, over, code):
    data = setup(data_dir, level="max", action_level="ask")
    item = {**ITEM, **over}
    row, tg, transport = run([item, OTHER], offer())
    shown = [ln for ln in user(transport).splitlines() if 'ref="todoist:100"' in ln]
    if code == "lane:pointer_only":
        assert shown and FIELD not in shown[0]           # no candidate days offered for it
        assert row["suggestion"] == f"rejected:{code}"
    else:   # #38 part 1 recorded pin edit (issue #38: a WORK item never holds the personal part; left out per item before composition on Telegram)
        assert shown == [] and row.get("suggestion") in (None, f"rejected:{code}")
    assert not any("Suggested day" in t or "Reply go" in t for t in tg.texts())
    assert q(data, "SELECT id FROM proposals") == [] and incoming(qroot) == []


@pytest.mark.parametrize("mode,action_level", [("pilot", None), ("shadow", "ask")])
def test_at_action_level_practice_no_day_suggestion_is_offered(data_dir, qroot, mode, action_level):
    data = setup(data_dir, mode=mode, level="max", action_level=action_level)
    row, tg, transport = run([ITEM, OTHER], offer())
    assert system(transport).startswith("Ruby judgment prompt judge-v8\n")
    assert "day_suggestion" not in json.dumps(body(transport)) and FIELD not in user(transport)
    assert (row["decision"], row["reason"]) == ("failed", "invalid:schema")   # the field is not in the schema
    assert tg.calls == [] and q(data, "SELECT id FROM proposals") == []


def test_quiet_and_balanced_have_no_suggestion_fields_and_quiet_keeps_the_base_bytes(data_dir, qroot):
    data = setup(data_dir, action_level="ask")
    silent = decision("silent")
    _, _, base = run([ITEM, OTHER], silent)
    assert system(base).startswith("Ruby judgment prompt judge-v7\n") and schema(base) == prompt.SCHEMA
    for day, level in enumerate(("quiet", "balanced"), 1):
        save_level(data, level, now=T0 + timedelta(days=day, hours=-1))
        with closing(store.open_store(data)) as conn, conn:
            conn.execute("DELETE FROM wake_state")
        _, _, t = run([ITEM, OTHER], silent, now=T0 + timedelta(days=day))
        assert "day_suggestion" not in json.dumps(schema(t)) and FIELD not in user(t)
        if level == "quiet":
            assert system(t) == system(base) and schema(t) == prompt.SCHEMA
        else:
            assert system(t).startswith("Ruby judgment prompt judge-v8\n")


def test_a_message_never_exceeds_320_characters(data_dir, qroot):
    data = setup(data_dir, level="max", action_level="ask")
    filler = "The plants on the shelf need water and the pots need a wipe. " * 6
    longest = filler[:prompt.MAX_TEXT - 1].rstrip() + "."
    assert len(longest) <= prompt.MAX_TEXT
    row, tg, _ = run([ITEM, OTHER], offer(text=longest))
    assert row["suggestion"] == "rejected:overlength" and sent(data, tg) == [longest]
    assert q(data, "SELECT id FROM proposals") == []
    fits = filler[:prompt.DAY_SUGGESTION_TEXT_MAX - 1].rstrip() + "."
    with closing(store.open_store(data)) as conn, conn:
        conn.execute("DELETE FROM wake_state")
        conn.execute("DELETE FROM offer_topics")
    row, tg, _ = run([ITEM, OTHER], offer(text=fits), now=T0 + timedelta(days=1))
    assert row["suggestion"] == "offered"
    text = q(data, "SELECT text FROM offers ORDER BY id DESC LIMIT 1")[0]["text"]
    assert len(tg.calls) == 1 and text in tg.texts()[0]
    assert text.endswith(" Reply go and I'll move 1 Todoist task to Mon Nov 30 (undo within 24 h).")
    assert len(text) <= prompt.MAX_TEXT


# ---------------------------------------------------------------- questions: daily caps per level (J5)

NAMES = ("plants", "garage", "books", "gutters", "laptop")


@pytest.mark.parametrize("level,cap", [(None, 1), ("quiet", 1), ("balanced", 1), ("active", 2), ("close", 3),
                                       ("max", 3)])
def test_question_caps_per_level(data_dir, level, cap):
    setup(data_dir, mode="shadow", level=level)
    mon = et(2026, 11, 23, 9, 0)
    tasks = [task(200 + i, "2026-11-23", title=f"Tidy the {n}") for i, n in enumerate(NAMES)]
    outcomes = []
    for i in range(cap + 1):
        d = decision("question", f"todoist:{200 + i}", f"Do you have what you need for the {NAMES[i]}?")
        d.update(question_category="preference", question_topic=f"supplies-{NAMES[i]}")
        r, transport, c = make_router(ready_script(d))
        row = tick.run(now=mon + timedelta(minutes=90 * i), collectors=collectors({"todoist": tasks[:i + 1]}),
                       judge_router=r, clock=c.monotonic)
        assert f"questions_left_today: {max(0, cap - i)}" in user(transport)
        outcomes.append(row["reason"])
    assert outcomes == ["shadow_prepared"] * cap + ["question_budget"]
    assert questions.daily_max(level) == cap
