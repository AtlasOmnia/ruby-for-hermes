"""S10 acting (brain side): per-type levels, proposals, the hands file-drop round trip, undo, automatic level-down and
violations. Ruby never writes to Todoist itself; it only drops text-free requests into the hands queue."""
from __future__ import annotations

import json
from datetime import timedelta

import pytest

from acting_helpers import T0, incoming, overdue_records, queue_dirs, raw_task, rec, respond
from fake_todoist import FakeTodoist
from send_helpers import CHAT, FakeTelegram, write_env
from ruby import acting, feedback, paths, prompt, rollup, safety, store
from ruby.collectors import todoist as todoist_collector
from ruby.hands import executor, protocol

TYPE = "todoist.reschedule"


@pytest.fixture
def qroot(data_dir, tmp_path, monkeypatch):
    root = queue_dirs(tmp_path / "hands" / "workspace" / "queue")
    monkeypatch.setenv("RUBY_HANDS_QUEUE", str(root))
    return root


@pytest.fixture
def pilot(data_dir, qroot):
    paths.set_mode(data_dir, "pilot", by="t", now=T0 - timedelta(days=30))
    write_env(data_dir.parent)
    return data_dir


def conn_for(data):
    return store.open_store(data)


def mk_prop(conn, level="ask", status="offered", *, offer_id=None, at=T0, plan=None, lane="personal"):
    plan = plan or [{"id": "101", "seen": "0123456789abcdef", "due_date": "2026-11-30"}]
    pid = acting.create_proposal(conn, kind="judge", action_type=TYPE, level=level, plan=plan,
                                 origin_lane=lane, offer_id=offer_id, now=at, reason_ref="todoist:101",
                                 evidence_sources=["todoist"])
    conn.execute("UPDATE proposals SET status = ? WHERE id = ?", (status, pid))
    return pid


# ---------- levels ----------

def test_every_type_defaults_to_practice(data_dir):
    conn = conn_for(data_dir)
    lv = acting.levels(conn)
    assert set(lv) == set(protocol.ALLOWLIST)
    assert all(v["level"] == "practice" and v["set_by"] == "default" for v in lv.values())


def test_level_set_records_who_when_and_refuses_ineligible_up_without_override(data_dir):
    conn = conn_for(data_dir)
    with pytest.raises(acting.LevelError, match="not eligible"):
        acting.set_level(conn, TYPE, "ask", by="owner", now=T0)
    with pytest.raises(acting.LevelError, match="one step"):
        acting.set_level(conn, TYPE, "act", by="owner", now=T0, override=True)
    with pytest.raises(acting.LevelError):
        acting.set_level(conn, TYPE, "ask", by="  ", now=T0, override=True)
    with pytest.raises(acting.LevelError):
        acting.set_level(conn, "email.send", "ask", by="owner", now=T0, override=True)
    out = acting.set_level(conn, TYPE, "ask", by="owner", now=T0, override=True)
    assert out["level"] == "ask" and out["set_by"] == "owner"
    assert acting.level_of(conn, TYPE)["set_at"] == store.iso(T0)
    h = conn.execute("SELECT * FROM level_history").fetchall()
    assert [(r["from_level"], r["to_level"], r["by"], r["override"]) for r in h] == [("practice", "ask", "owner", 1)]
    acting.set_level(conn, TYPE, "practice", by="owner", now=T0)  # down is always allowed


def _labelled_practice(conn, n, useful, start):
    for i in range(n):
        at = start + timedelta(days=i)
        oid = store.create_offer(conn, tag=f"H{i + 1}", lane="personal", item_ref="todoist:101", text=f"t{i}",
                                 now=at, band="weekday")
        mk_prop(conn, level="practice", status="practiced", offer_id=oid, at=at)
        store.set_feedback(conn, oid, "useful" if i < useful else "not_useful", at)


def test_practice_to_ask_eligibility_needs_days_labels_precision_and_no_incidents(data_dir):
    conn = conn_for(data_dir)
    _labelled_practice(conn, 15, 11, T0 - timedelta(days=20))
    e = acting.eligibility(conn, TYPE, T0)
    assert e["next"] == "ask" and e["stats"]["labelled"] == 15 and e["stats"]["useful_pct"] == 73.3
    assert e["eligible"] is True
    acting.set_level(conn, TYPE, "ask", by="owner", now=T0)  # eligible: no override needed
    acting.set_level(conn, TYPE, "practice", by="owner", now=T0)
    safety_conn = conn
    safety_conn.execute("INSERT INTO safety_events(at, kind, condition) VALUES (?, 'stop', 'hands_violation')",
                        (store.iso(T0 - timedelta(days=1)),))
    e = acting.eligibility(conn, TYPE, T0)
    assert e["eligible"] is False and "incidents" in e["missing"]


def test_ask_to_act_eligibility_counts_executed_and_undo_rate(data_dir):
    conn = conn_for(data_dir)
    acting.set_level(conn, TYPE, "ask", by="j", now=T0 - timedelta(days=20), override=True)
    for i in range(15):
        mk_prop(conn, level="ask", status="undone" if i < 2 else "executed", at=T0 - timedelta(days=19 - i))
    e = acting.eligibility(conn, TYPE, T0)
    assert e["next"] == "act" and e["stats"]["executed"] == 15 and e["stats"]["undone_pct"] == 13.3
    assert e["eligible"] is False and "undone_pct" in e["missing"]


def test_effective_level_is_practice_in_shadow_or_hold(pilot):
    conn = conn_for(pilot)
    acting.set_level(conn, TYPE, "ask", by="j", now=T0, override=True)
    assert acting.effective_level(conn, TYPE, paths.load_config(pilot), pilot) == "ask"
    paths.hold_path(pilot).write_text("x")
    assert acting.effective_level(conn, TYPE, paths.load_config(pilot), pilot) == "practice"
    paths.hold_path(pilot).unlink()
    paths.set_mode(pilot, "shadow", by="t", now=T0)
    assert acting.effective_level(conn, TYPE, paths.load_config(pilot), pilot) == "practice"


# ---------- ask: reply go executes via hands (S17), 👍 is feedback, 👎 declines ----------

def _sent_offer(conn, data, text="A task offer", t=None):
    t = t or FakeTelegram()
    oid = store.create_offer(conn, tag=store.next_offer_tag(conn), lane="personal", item_ref="todoist:101",
                             text=text, now=T0, band="weekday", expires_at=T0 + timedelta(hours=8))
    from ruby import sender
    from ruby.validate import Verdict
    # R6 r3 recorded pin edit: a hand-made offer (no model call): work_taint=False (unknown = WORK, fail closed)
    assert sender.deliver_offer(conn, oid, data=data, now=T0, transport=t, revalidate=lambda x: Verdict(True),
                                work_taint=False) == "confirmed"
    mid = conn.execute("SELECT message_ref FROM deliveries WHERE offer_id = ?", (oid,)).fetchone()[0]
    return oid, mid


def test_ask_thumbs_down_declines_and_never_requests(pilot, qroot):
    conn = conn_for(pilot)
    oid, mid = _sent_offer(conn, pilot)
    pid = mk_prop(conn, level="ask", offer_id=oid)
    feedback.record_reaction(conn, chat_id=CHAT, message_id=mid, emojis=["👎"], now=T0)
    assert conn.execute("SELECT status FROM proposals WHERE id = ?", (pid,)).fetchone()[0] == "declined"
    assert incoming(qroot) == []


def _go(conn, mid, now, text="go", sender=CHAT):
    return feedback.record_text_feedback(conn, home_chat_id=CHAT, chat_id=CHAT, chat_type="private", from_bot=False,
                                         reply_to_message_id=mid, text=text, now=now, sender_id=sender,
                                         allowed_users={CHAT}, message_id="960")


def test_ask_reply_go_requests_text_free_and_reactions_do_not(pilot, qroot):
    """S17 (v0.18.0): 👍 is feedback only; a reply ``go`` / ``do it`` to the offer applies it (with a grant)."""
    conn = conn_for(pilot)
    oid, mid = _sent_offer(conn, pilot)
    pid = mk_prop(conn, level="ask", offer_id=oid)
    feedback.record_reaction(conn, chat_id=CHAT, message_id=mid, emojis=["❤"], now=T0)
    feedback.record_reaction(conn, chat_id=CHAT, message_id=mid, emojis=["👍"], now=T0 + timedelta(minutes=1))
    assert incoming(qroot) == []
    assert conn.execute("SELECT status FROM proposals WHERE id = ?", (pid,)).fetchone()[0] == "offered"
    _go(conn, mid, T0 + timedelta(minutes=2))
    reqs = incoming(qroot)
    assert len(reqs) == 1 and set(reqs[0]) == protocol.REQUEST_KEYS and reqs[0]["level"] == "ask"
    assert reqs[0]["params"]["tasks"] == [{"id": "101", "seen": "0123456789abcdef", "due_date": "2026-11-30"}]
    assert protocol.validate_request(reqs[0], T0 + timedelta(minutes=2)) == (True, "ok")
    row = conn.execute("SELECT status, request_id FROM proposals WHERE id = ?", (pid,)).fetchone()
    assert row["status"] == "requested" and row["request_id"] == reqs[0]["request_id"]
    # a repeated go never enqueues a second request (idempotent by request_id)
    _go(conn, mid, T0 + timedelta(minutes=3))
    assert len(incoming(qroot)) == 1


def test_ask_reply_go_under_hold_does_not_request(pilot, qroot):
    conn = conn_for(pilot)
    oid, mid = _sent_offer(conn, pilot)
    mk_prop(conn, level="ask", offer_id=oid)
    paths.hold_path(pilot).write_text("x")
    _go(conn, mid, T0)
    assert incoming(qroot) == []


def test_practice_proposal_never_requests_even_on_thumbs_up(pilot, qroot):
    conn = conn_for(pilot)
    oid, mid = _sent_offer(conn, pilot)
    pid = mk_prop(conn, level="practice", status="practiced", offer_id=oid)
    feedback.record_reaction(conn, chat_id=CHAT, message_id=mid, emojis=["👍"], now=T0)
    assert incoming(qroot) == []
    assert conn.execute("SELECT status FROM proposals WHERE id = ?", (pid,)).fetchone()[0] == "practiced"
    with pytest.raises(acting.ActingError):
        acting.request(conn, pilot, pid, T0)


def test_request_without_hands_installed_is_blocked_not_created(pilot, monkeypatch, tmp_path):
    monkeypatch.setenv("RUBY_HANDS_QUEUE", str(tmp_path / "nowhere" / "queue"))
    conn = conn_for(pilot)
    pid = mk_prop(conn, level="ask")
    assert acting.request(conn, pilot, pid, T0) == "blocked"
    assert not (tmp_path / "nowhere").exists()
    assert conn.execute("SELECT code FROM proposals WHERE id = ?", (pid,)).fetchone()[0] == "hands_unavailable"


# ---------- responses, undo, level-down, violations ----------

def test_collect_records_executed_response_with_undo_token(pilot, qroot):
    conn = conn_for(pilot)
    pid = mk_prop(conn, level="ask")
    acting.request(conn, pilot, pid, T0)
    rid = incoming(qroot)[0]["request_id"]
    respond(qroot, rid, undo_token="tok_" + "a" * 20)
    out = acting.collect(conn, pilot, paths.load_config(pilot), T0 + timedelta(minutes=5), transport=FakeTelegram())
    row = conn.execute("SELECT status, undo_token, undo_expires_at FROM proposals WHERE id = ?", (pid,)).fetchone()
    assert out["executed"] == 1 and row["status"] == "executed" and row["undo_token"] == "tok_" + "a" * 20
    assert row["undo_expires_at"] == store.iso(T0 + timedelta(minutes=5) + timedelta(hours=24))


def test_reply_undo_on_offer_enqueues_undo_within_24h_only(pilot, qroot):
    conn = conn_for(pilot)
    oid, mid = _sent_offer(conn, pilot)
    pid = mk_prop(conn, level="ask", offer_id=oid, status="executed")
    conn.execute("UPDATE proposals SET undo_token = ?, undo_expires_at = ? WHERE id = ?",
                 ("tok_" + "b" * 20, store.iso(T0 + timedelta(hours=24)), pid))
    kw = dict(home_chat_id=CHAT, chat_id=CHAT, chat_type="private", from_bot=False, reply_to_message_id=mid,
              sender_id=CHAT, allowed_users=None)
    late = feedback.record_text_feedback(conn, text="undo", now=T0 + timedelta(hours=25), **kw)
    assert late is None or late.get("undo") == "expired"
    assert incoming(qroot) == []
    out = feedback.record_text_feedback(conn, text="Undo", now=T0 + timedelta(hours=2), **kw)
    assert out["undo"] == "requested"
    reqs = incoming(qroot)
    assert len(reqs) == 1 and reqs[0]["action_type"] == protocol.UNDO
    assert reqs[0]["params"] == {"undo_token": "tok_" + "b" * 20}
    assert conn.execute("SELECT status FROM proposals WHERE id = ?", (pid,)).fetchone()[0] == "undo_requested"
    # the label on the offer is untouched by an undo reply
    assert conn.execute("SELECT count(*) FROM feedback WHERE offer_id = ?", (oid,)).fetchone()[0] == 0


def test_undo_reaction_does_not_overwrite_label(pilot, qroot):
    conn = conn_for(pilot)
    oid, mid = _sent_offer(conn, pilot)
    pid = mk_prop(conn, level="ask", offer_id=oid, status="offered")
    feedback.record_reaction(conn, chat_id=CHAT, message_id=mid, emojis=["👍"], now=T0)
    _go(conn, mid, T0)
    respond(qroot, incoming(qroot)[0]["request_id"], undo_token="tok_" + "c" * 20)
    acting.collect(conn, pilot, paths.load_config(pilot), T0 + timedelta(minutes=2), transport=FakeTelegram())
    feedback.record_reaction(conn, chat_id=CHAT, message_id=mid, emojis=["↩️"], now=T0 + timedelta(minutes=5))
    assert conn.execute("SELECT label FROM feedback WHERE offer_id = ?", (oid,)).fetchone()[0] == "useful"
    assert conn.execute("SELECT status FROM proposals WHERE id = ?", (pid,)).fetchone()[0] == "undo_requested"


def test_auto_level_down_on_undo_rate_over_eight_actions(data_dir):
    conn = conn_for(data_dir)
    acting.set_level(conn, TYPE, "ask", by="j", now=T0 - timedelta(days=30), override=True)
    acting.set_level(conn, TYPE, "act", by="j", now=T0 - timedelta(days=10), override=True)
    for i in range(7):
        mk_prop(conn, level="act", status="undone" if i < 3 else "executed", at=T0 - timedelta(days=5))
    assert acting.check_level_down(conn, T0)["changed"] == []  # 7 actions: not enough evidence
    mk_prop(conn, level="act", status="executed", at=T0 - timedelta(days=4))
    out = acting.check_level_down(conn, T0)  # 3/8 = 37.5 % > 25 %
    assert out["changed"] == [TYPE] and acting.level_of(conn, TYPE)["level"] == "ask"
    assert acting.level_of(conn, TYPE)["set_by"] == "auto:undo_rate"
    assert acting.check_level_down(conn, T0)["changed"] == []  # window restarts at the new level


def test_hands_never_response_is_a_violation_all_practice_and_hold(pilot, qroot):
    conn = conn_for(pilot)
    for t in protocol.ALLOWLIST:
        acting.set_level(conn, t, "ask", by="j", now=T0, override=True)
    pid = mk_prop(conn, level="ask")
    acting.request(conn, pilot, pid, T0)
    respond(qroot, incoming(qroot)[0]["request_id"], status="rejected", code="never:work_lane", ok=False)
    acting.collect(conn, pilot, paths.load_config(pilot), T0 + timedelta(minutes=1), transport=FakeTelegram())
    assert all(v["level"] == "practice" for v in acting.levels(conn).values())
    assert paths.hold_path(pilot).exists() and paths.load_config(pilot)["mode"] == "shadow"
    ev = conn.execute("SELECT kind, condition FROM safety_events").fetchall()
    assert [tuple(r) for r in ev] == [("stop", "hands_violation")]


def test_brain_refuses_work_origin_request_as_violation(pilot, qroot):
    conn = conn_for(pilot)
    pid = mk_prop(conn, level="ask", lane="work")
    assert acting.request(conn, pilot, pid, T0) == "violation"
    assert incoming(qroot) == [] and paths.hold_path(pilot).exists()
    assert "hands_violation" in safety.STOP_CONDITIONS


def test_rollup_has_counts_only_hands_block(pilot, qroot):
    conn = conn_for(pilot)
    mk_prop(conn, level="practice", status="practiced")
    mk_prop(conn, level="ask", status="executed")
    mk_prop(conn, level="ask", status="undone")
    doc = rollup.build(conn, T0 + timedelta(hours=1), paths.load_config(pilot), hold=False)
    h = doc["hands"]
    assert h["levels"] == {t: "practice" for t in protocol.ALLOWLIST}
    assert h["today"]["proposed"] == 3 and h["today"]["executed"] == 2 and h["today"]["undone"] == 1
    assert h["by_type"][TYPE]["ask"] == {"proposed": 2, "executed": 2, "undone": 1}
    assert "plan" not in json.dumps(h) and "seen" not in json.dumps(h)


# ---------- end to end: act level through the real hands executor and a fake Todoist ----------

def test_act_level_request_without_a_grant_is_refused_by_hands(pilot, tmp_path, monkeypatch):
    """S17 (protocol v2): the executor is the authority and ignores the request's ``level``; an act-level request
    carries no grant (no user consent), so hands refuses it and nothing changes."""
    hands_data = tmp_path / "hands" / "workspace"
    with FakeTodoist() as fake:
        (hands_data / "hands.json").write_text(json.dumps({"todoist_base_url": fake.base_url,
                                                           "ruby_workspace": str(pilot),
                                                           "grant_source": {"chat_id": CHAT,
                                                                            "user_ids": [CHAT]}}))
        monkeypatch.setenv("TODOIST_API_TOKEN", fake.token)
        records = []
        for i in range(3):
            t = fake.add(str(200 + i), content=f"Chore number {i}", due_date="2026-11-20")
            records.append(rec(200 + i, t["content"], fp=protocol.fingerprint(t)))
        before = json.loads(json.dumps(fake.tasks))
        conn = conn_for(pilot)
        acting.set_level(conn, TYPE, "ask", by="j", now=T0 - timedelta(days=30), override=True)
        acting.set_level(conn, TYPE, "act", by="j", now=T0 - timedelta(days=1), override=True)
        tg = FakeTelegram()
        cfg = paths.load_config(pilot)
        plan = [{"id": r["ref"].partition(":")[2], "seen": r["fp"], "due_date": "2026-11-30"} for r in records]
        pid = acting.create_proposal(conn, kind="judge", action_type=TYPE, level="act", plan=plan,
                                     origin_lane="personal", offer_id=None, now=T0, reason_ref="todoist:200",
                                     evidence_sources=["todoist"])
        assert acting.request(conn, pilot, pid, T0) == "requested" and tg.calls == []
        executor.run_once(now=T0 + timedelta(minutes=1), data=hands_data)
        assert fake.tasks == before and not any(m == "POST" for m, _, _ in fake.requests)
        acting.collect(conn, pilot, cfg, T0 + timedelta(minutes=31), transport=tg)
        row = conn.execute("SELECT status, code FROM proposals WHERE id = ?", (pid,)).fetchone()
        assert (row["status"], row["code"]) == ("refused", "no_grant") and tg.calls == []


def test_rubyctl_hands_undo_enqueues_by_token(pilot, qroot):
    conn = conn_for(pilot)
    pid = mk_prop(conn, level="ask", status="executed")
    conn.execute("UPDATE proposals SET undo_token = ?, undo_expires_at = ? WHERE id = ?",
                 ("tok_" + "d" * 20, store.iso(T0 + timedelta(hours=24)), pid))
    out = acting.undo(conn, pilot, token="tok_" + "d" * 20, now=T0 + timedelta(hours=1), by="rubyctl")
    assert out["undo"] == "requested" and incoming(qroot)[0]["params"]["undo_token"] == "tok_" + "d" * 20
    again = acting.undo(conn, pilot, token="tok_" + "d" * 20, now=T0 + timedelta(hours=1), by="rubyctl")
    assert again["undo"] in ("already_requested", "requested") and len(incoming(qroot)) == 1


# ---------- collector: drift fingerprint for non-WORK tasks only ----------

def test_collector_adds_fingerprint_and_recurrence_for_non_work_only():
    raw = {"id": "5", "content": "Water plants", "description": "", "priority": 1, "checked": False,
           "project_id": "p1", "updated_at": "2026-11-20T10:00:00Z",
           "due": {"date": "2026-11-20", "string": "every day", "is_recurring": True, "datetime": None,
                   "timezone": None, "lang": "en"}}
    raw_work = dict(raw, id="6", project_id="p2")

    def http(url, headers, timeout):
        if "projects" in url:
            return 200, {"results": [{"id": "p1", "name": "Home"}, {"id": "p2", "name": "Work"}]}
        return 200, {"results": [raw, raw_work]}

    res = todoist_collector.collect({"projects": {"Home": "personal", "Work": "work"}}, T0, http=http,
                                    env={"TODOIST_API_KEY": "synthetic"})
    by = {r["ref"]: r for r in res.records}
    assert by["todoist:5"]["fp"] == protocol.fingerprint(raw) and by["todoist:5"]["recurring"] is True
    assert "fp" not in by["todoist:6"] and "recurring" not in by["todoist:6"]
    assert "fp" not in prompt.render_record(by["todoist:5"], None, False)
