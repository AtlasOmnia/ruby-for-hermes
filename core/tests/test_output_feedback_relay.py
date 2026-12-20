"""Review outputs for host-relayed deliveries: truthful state, private text, one entry and canonical rating."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from pathlib import Path

import pytest

from ruby import host_relay as hr, output_feedback, paths, sender, store
from ruby.missions import permissions
from ruby.validate import Verdict

T0 = datetime(2026, 12, 15, 2, 0, tzinfo=timezone.utc)
TEXT = "Morning brief: return the fictional library book today."


@pytest.fixture
def ruby_ws(tmp_path, monkeypatch):
    data = tmp_path / "profiles" / "ruby" / "workspace"
    data.parent.mkdir(parents=True)
    assert permissions.make_private_dir(data)
    monkeypatch.setenv("RUBY_DATA", str(data))
    return data


def _relay(data):
    paths.set_mode(data, "pilot", by="test", now=T0 - timedelta(days=5))
    code = hr.enable(data, host="parent", platform="discord", target_sha256="b" * 64,
                     now=T0 - timedelta(days=4))["confirm_relay"]
    hr.enable(data, host="parent", platform="discord", target_sha256="b" * 64,
              now=T0 - timedelta(days=4), confirm=code)


def _offer(conn, data, *, item_ref="tasks:1", text="Return the fictional library book today.",
           tick_id="tick-1", records=None):
    store.save_snapshot(conn, tick_id, T0, None, records or [], [])
    oid = store.create_offer(conn, tag=store.next_offer_tag(conn), lane="personal", item_ref=item_ref, text=text,
                             now=T0, band="weekday", kind="offer", shadow=False,
                             expires_at=T0 + timedelta(hours=3), tick_id=tick_id)
    assert sender.deliver_offer(conn, oid, data=data, now=T0, transport=None,
                                revalidate=lambda _text: Verdict(True), work_taint=False,
                                channel_binding=hr.route(data)) == "unconfirmed"
    return oid


def test_relayed_brief_is_listed_once_and_rating_reaches_its_canonical_run(ruby_ws):
    _relay(ruby_ws)
    conn = store.open_store(ruby_ws)
    try:
        _offer(conn, ruby_ws, item_ref="rhythm:brief:1", text=TEXT, tick_id="rhythm-tick")
        conn.execute(
            "INSERT INTO rhythm_runs(run_id,local_date,slot,day_type,mode,outcome,state,text,created_at,prompt_version,"
            "items,tick_id) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            ("brief-run", "2026-12-15", "brief", "weekday", "live", "unconfirmed", "unconfirmed", TEXT,
             store.iso(T0), "rhythm-v2", "[]", "rhythm-tick"))
        conn.commit()
        [handoff] = hr.take(conn, generation=1, data=ruby_ws, now=T0 + timedelta(minutes=1))
        hr.confirm(conn, data=ruby_ws, now=T0 + timedelta(minutes=2), ref=handoff["ref"], message_ids=["600"])
    finally:
        conn.close()
    page = output_feedback.command(ruby_ws, "list", before=None)
    assert [item["key"] for item in page["items"]] == ["s:1"]
    item = page["items"][0]
    assert (item["kind"], item["state"], item["text"]) == ("suggestion", "confirmed", TEXT)
    assert output_feedback.command(ruby_ws, "rate", key=item["key"], revision=item["revision"],
                                   rating="not_useful") == {"saved": True}
    conn = store.open_store(ruby_ws)
    try:
        assert conn.execute("SELECT label FROM feedback WHERE offer_id=1").fetchone()[0] == "not_useful"
        assert conn.execute("SELECT label FROM rhythm_runs WHERE id=1").fetchone()[0] == "not_useful"
    finally:
        conn.close()


def test_controls_ratings_propagate_and_auto_mute_the_relayed_slot(ruby_ws):
    """Three Not useful ratings through Review outputs reach both feedback tables and mute the slot."""
    _relay(ruby_ws)
    conn = store.open_store(ruby_ws)
    try:
        for n in range(1, 4):
            text = f"{TEXT} Item {n}."
            conn.execute(
                "INSERT INTO rhythm_runs(run_id,local_date,slot,day_type,mode,outcome,state,text,created_at,"
                "prompt_version,items,tick_id) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (f"brief-run-{n}", "2026-12-15", "brief", "weekday", "live", "unconfirmed", "unconfirmed", text,
                 store.iso(T0 + timedelta(seconds=n)), "rhythm-v2", "[]", f"rhythm-tick-{n}"))
            run_pk = conn.execute("SELECT id FROM rhythm_runs WHERE run_id=?", (f"brief-run-{n}",)).fetchone()[0]
            _offer(conn, ruby_ws, item_ref=f"rhythm:brief:{run_pk}", text=text, tick_id=f"rhythm-tick-{n}")
        conn.commit()
        handoffs = hr.take(conn, generation=1, data=ruby_ws, now=T0 + timedelta(minutes=1), limit=3)
        for n, handoff in enumerate(handoffs, 1):
            hr.confirm(conn, data=ruby_ws, now=T0 + timedelta(minutes=2), ref=handoff["ref"],
                       message_ids=[f"600{n}"])
    finally:
        conn.close()
    page = output_feedback.command(ruby_ws, "list", before=None)
    assert sorted(item["key"] for item in page["items"]) == ["s:1", "s:2", "s:3"]
    for item in page["items"]:
        assert output_feedback.command(ruby_ws, "rate", key=item["key"], revision=item["revision"],
                                       rating="not_useful") == {"saved": True}
    conn = store.open_store(ruby_ws)
    try:
        assert [row[0] for row in conn.execute("SELECT label FROM feedback ORDER BY offer_id")] == [
            "not_useful", "not_useful", "not_useful"]
        assert [row[0] for row in conn.execute("SELECT label FROM rhythm_runs ORDER BY id")] == [
            "not_useful", "not_useful", "not_useful"]
        assert [row[0] for row in conn.execute(
            "SELECT slot FROM rhythm_mutes WHERE cleared_at IS NULL")] == ["brief"]
    finally:
        conn.close()


def test_relayed_output_state_stays_truthful_and_work_tainted_text_stays_hidden(ruby_ws):
    _relay(ruby_ws)
    conn = store.open_store(ruby_ws)
    try:
        _offer(conn, ruby_ws, text="Return the fictional library book today.", tick_id="personal-tick")
        _offer(conn, ruby_ws, item_ref="tasks:2", text="Protected suggestion title.", tick_id="work-tick",
               records=[{"lane": "work", "title": "Fictional work item"}])
        [first] = hr.take(conn, generation=1, data=ruby_ws, now=T0 + timedelta(minutes=1), limit=1)
        hr.confirm(conn, data=ruby_ws, now=T0 + timedelta(minutes=2), ref=first["ref"], message_ids=["600"])
        [second] = hr.take(conn, generation=1, data=ruby_ws, now=T0 + timedelta(minutes=3), limit=1)
    finally:
        conn.close()
    taken = {item["key"]: item for item in output_feedback.command(ruby_ws, "list", before=None)["items"]}
    assert (taken["s:1"]["state"], taken["s:2"]["state"]) == ("confirmed", "unconfirmed")
    conn = store.open_store(ruby_ws)
    try:
        hr.confirm(conn, data=ruby_ws, now=T0 + timedelta(minutes=4), ref=second["ref"], message_ids=["601"])
    finally:
        conn.close()
    page = output_feedback.command(ruby_ws, "list", before=None)
    by_id = {item["key"]: item for item in page["items"]}
    assert (by_id["s:1"]["state"], by_id["s:1"]["text"]) == ("confirmed", "Return the fictional library book today.")
    assert (by_id["s:2"]["state"], by_id["s:2"]["text"]) == ("confirmed", None)
    rendered = repr(page)
    assert "Protected suggestion title." not in rendered and "b" * 64 not in rendered
