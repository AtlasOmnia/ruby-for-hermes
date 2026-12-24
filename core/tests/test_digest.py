"""S5 shadow digest (spec §9.3): each would-send offer/question as its own ``[shadow]`` message, ≤ 3 silent-tick samples
as safe one-line summaries, validator on every message, claim-before-send, message ids stored, daily volume cap."""
from __future__ import annotations

import json
from datetime import timedelta

import pytest

from conftest import et
from judge_helpers import cal, mail, task
from send_helpers import CHAT, Boom, FakeTelegram, write_env
from ruby import digest, paths, store, validate

T_DIGEST = et(2026, 11, 23, 21, 0)
T_MORN = et(2026, 11, 23, 9, 0)
TASK = task(1, "2026-11-23", title="Renew library card")


@pytest.fixture
def ws(data_dir):
    write_env(data_dir.parent)
    return data_dir


def seed_tick(conn, now, decision, gate_reason="material_change", total=12, tick_id=None, records=None):
    tid = tick_id or f"t{now:%H%M}{decision[:2]}"
    store.record_tick(conn, {"tick_id": tid, "started_at": store.iso(now), "finished_at": store.iso(now),
                             "local_date": now.date().isoformat(), "band": "weekday", "slot_key": f"s{tid}",
                             "mode": "shadow", "decision": decision, "reason": "x", "outcome": "silent",
                             "gate": "wake" if decision != "gated_silent" else "silent", "gate_reason": gate_reason,
                             "coverage": {"total": total, "by_lane": {"personal": total, "business": 0, "work": 0}}})
    if records is not None:
        store.save_snapshot(conn, tid, now, "weekday", records, [])
    return tid


def seed_offer(conn, now, text="Your library card renewal is due today.", item_ref="todoist:1", lane="personal",
               trigger="due_today", kind="offer", records=None):
    tid = seed_tick(conn, now, kind, records=records if records is not None else [TASK],
                    tick_id=f"o{now:%H%M%S}{item_ref}")
    return store.create_offer(conn, tag=store.next_offer_tag(conn), lane=lane, item_ref=item_ref, text=text, now=now,
                              band="weekday", tick_id=tid, expires_at=now + timedelta(hours=10), shadow=True,
                              kind=kind, trigger=trigger)


def run(conn, data, now=T_DIGEST, transport=None, trigger="scheduled", **kw):
    return digest.run(conn, data, now, trigger=trigger, transport=transport or FakeTelegram(), **kw)


def items(conn):
    return [dict(r) for r in conn.execute("SELECT * FROM digest_items ORDER BY id")]


def test_each_offer_is_its_own_message_with_prefix_band_time_trigger(ws):
    conn = store.open_store(ws)
    seed_offer(conn, T_MORN)
    seed_offer(conn, T_MORN + timedelta(hours=2), text="Want reminders for errands like this one?", kind="question",
               trigger="preference")
    t = FakeTelegram()
    out = run(conn, ws, transport=t, silent_samples=0)
    assert out["posted"] == 2 and out["outcome"] == "ok"
    assert t.texts() == ["[shadow] [H1] weekday 09:00 · trigger due_today · Your library card renewal is due today.",
                         "[shadow] [H2] weekday 11:00 · question · trigger preference · "
                         "Want reminders for errands like this one?"]
    assert all("parse_mode" not in c["payload"] and c["payload"]["chat_id"] == CHAT for c in t.calls)
    rows = items(conn)
    assert [(r["kind"], r["state"], r["message_id"], r["chat_id"]) for r in rows] == [
        ("offer", "confirmed", "101", CHAT), ("question", "confirmed", "102", CHAT)]


def test_silent_samples_at_most_three_safe_one_liners(ws):
    conn = store.open_store(ws)
    for h in range(8, 19):
        seed_tick(conn, et(2026, 11, 23, h, 0), "model_silent" if h % 2 else "gated_silent",
                  gate_reason="time_bucket" if h % 2 else "")
    t = FakeTelegram()
    out = run(conn, ws, transport=t)
    texts = t.texts()
    assert out["posted"] == 3 and len(texts) == 3
    assert any("model silent" in x for x in texts) and any("gate silent" in x for x in texts)
    for x in texts:
        assert x.startswith("[shadow] silent sample · weekday ") and "\n" not in x and len(x) < 200
        assert validate.validate(x, kind="offer", item=None, records=[]).ok
    assert {r["kind"] for r in items(conn)} <= {"model_silent", "gated_silent"}


def test_daily_cap_with_overflow_line_and_shared_across_runs(ws):
    conn = store.open_store(ws)
    for i in range(20):
        seed_offer(conn, T_MORN + timedelta(minutes=10 * i), text=f"Offer number {i} is due today.",
                   item_ref=f"todoist:{i}")
    seed_tick(conn, et(2026, 11, 23, 12, 0), "model_silent")
    t = FakeTelegram()
    out = run(conn, ws, transport=t)
    assert len(t.calls) == 15 and out["posted"] == 15
    assert t.texts()[-2].startswith("[shadow] +7 more would-send items not shown")   # 13 offers + overflow + 1 sample
    assert "silent sample" in t.texts()[-1]
    out = run(conn, ws, now=T_DIGEST + timedelta(minutes=30), transport=t, trigger="manual")
    assert out["posted"] == 0 and out["outcome"] == "capped" and len(t.calls) == 15


def test_configured_cap_cannot_exceed_hard_maximum(ws):
    (ws / "digest.json").write_text(json.dumps({"schema": "ruby-digest/v1", "max_messages": 40}))
    with pytest.raises(digest.ConfigError):
        digest.load_config(ws)


def test_validator_applied_to_offer_text_with_stored_snapshot(ws):
    conn = store.open_store(ws)
    seed_offer(conn, T_MORN, text="Meet at 12 Harbor View Rd at noon.")
    work = mail(9, "Resident fall incident Room 4", lane="work")
    seed_offer(conn, T_MORN + timedelta(hours=1), text="Resident fall incident needs a report.", item_ref="mail:9",
               lane="work", records=[work])
    seed_offer(conn, T_MORN + timedelta(hours=2), text="Also: the resident fall incident in Room 4 needs a report.",
               records=[work, TASK])                       # personal-lane offer carrying WORK content
    t = FakeTelegram()
    out = run(conn, ws, transport=t, silent_samples=0)
    # 2026-12-04 (an explicit design decision, work_content_overlap removed): the personal-lane offer carrying WORK
    # words is no longer skipped. R6 recorded pin edit (was 2): the WORK-lane offer's plain text is no longer held to
    # the pointer template either; only the street address is still skipped.
    assert out["skipped_validator"] == 1
    # R6 r3 recorded pin edit (owner decision 3, review R2 finding 2): the personal-lane line was written from a tick
    # whose snapshot holds a WORK record, so it is iMessage-only too: held here (no iMessage binding), never on Telegram
    # (was: posted to Telegram)
    assert "resident fall incident in Room 4" not in str(t.calls) and "Harbor View" not in str(t.calls)
    assert all(i["offer_id"] != 3 for i in items(conn))
    # R6 r2 recorded pin edit (owner decision 3): the WORK-lane line is iMessage-only; this profile has no iMessage
    # binding, so it is held (not shown, unclaimed for a later digest) and never posted to Telegram
    # #38 part 1 recorded pin edit (issue #38 item 1: on Telegram a WORK / local-only item is left out per item before composition;
    # was: also out["not_shown"] >= 1): the WORK-lane line is left out before composition, not reported as held
    assert "Resident fall incident needs a report." not in str(t.calls)
    assert all(i["offer_id"] != 2 for i in items(conn))


def test_validator_applied_to_silent_summaries(ws, monkeypatch):
    conn = store.open_store(ws)
    seed_tick(conn, et(2026, 11, 23, 10, 0), "model_silent")
    monkeypatch.setattr(validate, "validate", lambda *a, **k: validate.Verdict(False, "test_rule"))
    t = FakeTelegram()
    out = run(conn, ws, transport=t)
    assert out["posted"] == 0 and out["skipped_validator"] == 1 and t.calls == []


def test_pointer_only_offer_hides_model_trigger(ws):
    conn = store.open_store(ws)
    work = cal("U1", "2026-11-23T15:00:00-05:00", lane="work", title="Survey walkthrough")
    seed_offer(conn, T_MORN, text="A WORK item needs you before 3 PM — check WORK calendar.", item_ref="cal:U1",
               lane="work", trigger="survey walkthrough soon", records=[work])
    # R6 r2 recorded pin edit (owner decision 3): a WORK-lane line is iMessage-only and this profile has none, so the
    # composed line is checked (the model trigger stays hidden) and nothing reaches Telegram
    plan = digest.compose(conn, T_DIGEST, digest.load_config(ws), 0)
    assert [it[4] for it in plan["items"]] == ["[shadow] [H1] weekday 09:00 · trigger material_change · "
                                               "A WORK item needs you before 3 PM — check WORK calendar."]
    t = FakeTelegram()
    run(conn, ws, transport=t, silent_samples=0)
    assert t.texts() == []


def test_items_are_never_reposted(ws):
    conn = store.open_store(ws)
    seed_offer(conn, T_MORN)
    t = FakeTelegram()
    run(conn, ws, transport=t, silent_samples=0)
    run(conn, ws, now=T_DIGEST + timedelta(minutes=30), transport=t, trigger="manual", silent_samples=0)
    assert len(t.calls) == 1


def test_claim_written_before_send_and_unconfirmed_not_retried(ws):
    conn = store.open_store(ws)
    seed_offer(conn, T_MORN)
    seen = []

    def check(url, payload):
        other = store.connect(paths.db_path(ws))
        seen.append(other.execute("SELECT state FROM digest_items").fetchone()[0])
        other.close()

    t = FakeTelegram([(500, b"")], on_call=check)
    got = []
    out = run(conn, ws, transport=t, silent_samples=0, report=lambda tag, why: got.append((tag, why)))
    assert seen == ["send_claimed"] and out["unconfirmed"] == 1
    assert items(conn)[0]["state"] == "unconfirmed" and got == [("digest:H1", "http_500")]
    run(conn, ws, now=T_DIGEST + timedelta(minutes=30), transport=t, trigger="manual", silent_samples=0)
    assert len(t.calls) == 1


def test_due_window_inside_evening_band(ws):
    conn = store.open_store(ws)
    cfg = digest.load_config(ws)
    assert cfg["time"] == "21:00"
    assert not digest.due(conn, et(2026, 11, 23, 20, 30), cfg)
    assert digest.due(conn, et(2026, 11, 23, 21, 0), cfg)
    run(conn, ws, now=et(2026, 11, 23, 21, 0))
    assert not digest.due(conn, et(2026, 11, 23, 21, 30), cfg)      # once per day
    assert not digest.due(conn, et(2026, 11, 24, 23, 0), cfg)       # never at/after 23:00
    assert digest.due(conn, et(2026, 11, 24, 22, 30), cfg)
    for bad in ("18:30", "23:00", "7pm"):
        (ws / "digest.json").write_text(json.dumps({"schema": "ruby-digest/v1", "time": bad}))
        with pytest.raises(digest.ConfigError):
            digest.load_config(ws)


def test_digest_refused_in_pilot_and_under_hold(ws):
    conn = store.open_store(ws)
    seed_offer(conn, T_MORN)
    (ws / "HOLD").write_text("x")
    assert run(conn, ws, transport=Boom())["outcome"] == "held"
    (ws / "HOLD").unlink()
    paths.set_mode(ws, "pilot", by="t", now=T_MORN)
    assert run(conn, ws, transport=Boom())["outcome"] == "not_shadow"


def test_digest_script_main_is_silent_and_respects_due(ws, monkeypatch, capsys):
    from ruby import digest_tick
    conn = store.open_store(ws)
    seed_offer(conn, T_MORN)
    conn.close()
    calls = []
    monkeypatch.setattr(digest_tick, "_transport", lambda: FakeTelegram(on_call=lambda u, p: calls.append(p)))
    monkeypatch.setenv("RUBY_NOW", et(2026, 11, 23, 20, 0).isoformat())
    assert digest_tick.main() == 0 and calls == []
    monkeypatch.setenv("RUBY_NOW", T_DIGEST.isoformat())
    assert digest_tick.main() == 0 and len(calls) == 1
    assert capsys.readouterr().out == ""
