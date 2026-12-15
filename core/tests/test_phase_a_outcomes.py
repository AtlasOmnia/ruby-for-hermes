"""Phase A: every delivered nudge gets one derived outcome (derive on read; no schema change; nothing is written).

Replay shaped like 4 Dec: three iMessage offers; one followed by a handling marker, one by a date change in Todoist,
one by nothing. The store says ``no_reaction`` three times; the deriver says acted, edited, ignored."""
from __future__ import annotations

import json
import subprocess
import sys
from datetime import datetime, timedelta
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
from ruby import handling, outcomes, safety, sender, store  # noqa: E402

T0 = datetime.fromisoformat("2026-12-04T08:00:00-05:00")
CHAT = "any;-;synthetic.user@example.invalid"


def _rec(ref, due, prio="p4"):
    return {"ref": ref, "source": "todoist", "lane": "personal", "due": due, "priority": prio, "project": "Inbox",
            "title": "SECRET-TITLE-" + ref}


def _nudge(conn, ref, at, *, tick, records, transport="imessage", kind="offer", shadow=False, deliver=True):
    store.save_snapshot(conn, tick, at, "weekday", records, [])
    oid = store.create_offer(conn, tag=store.next_offer_tag(conn), lane="personal", item_ref=ref,
                             text="SECRET-TEXT", now=at, band="weekday", tick_id=tick, kind=kind, shadow=shadow,
                             expires_at=at.replace(hour=19, minute=0))
    if deliver:
        did = store.claim_send(conn, oid, at, transport=transport, chat_id=CHAT)
        store.finish_send(conn, oid, did, at, confirmed=True, message_id=f"G-{oid}")
    return oid


@pytest.fixture
def day(tmp_path):
    conn = store.open_store(tmp_path)
    a, b, c = "todoist:1001", "todoist:1002", "todoist:1003"
    base = [_rec(a, "2026-12-03"), _rec(b, "2026-12-04"), _rec(c, "2026-12-04")]
    o1 = _nudge(conn, a, T0, tick="t1", records=base)
    o2 = _nudge(conn, b, T0 + timedelta(hours=1, minutes=30), tick="t2", records=base)
    o3 = _nudge(conn, c, T0 + timedelta(hours=2), tick="t3", records=base)
    handling.mark(conn, a, now=T0 + timedelta(minutes=20), state="doing", source="chat", require_known=False)
    later = [_rec(a, "2026-12-03"), _rec(b, "2026-12-08"), _rec(c, "2026-12-04")]     # b moved by the user
    store.save_snapshot(conn, "t4", T0 + timedelta(hours=4), "weekday", later, [])
    return conn, (o1, o2, o3)


def _by_offer(rows):
    return {r["nudge_id"]: r for r in rows if r["nudge_kind"] == "offer"}


def test_replay_shaped_like_4_dec_gives_acted_edited_ignored(day):
    conn, (o1, o2, o3) = day
    end = T0.replace(hour=19, minute=1)
    sender.sweep(conn, end)                                # baseline behaviour: three no_reaction labels
    assert [r[0] for r in conn.execute("SELECT label FROM feedback ORDER BY offer_id")] == ["no_reaction"] * 3
    got = _by_offer(outcomes.derive(conn, end + timedelta(hours=1)))
    assert [got[o]["outcome"] for o in (o1, o2, o3)] == ["acted", "edited", "ignored"]
    assert got[o1]["evidence"].startswith("handling:") and got[o2]["evidence"].startswith("snapshot:")
    assert {got[o]["strength"] for o in (o1, o2)} == {"strong"}


def test_ignored_is_never_assigned_before_expiry(day):
    conn, (o1, o2, o3) = day
    got = _by_offer(outcomes.derive(conn, T0 + timedelta(hours=5)))
    assert got[o3]["outcome"] == "pending"


def test_every_delivered_nudge_lands_in_exactly_one_bucket_and_counts_add_up(day):
    conn, ids = day
    _nudge(conn, "todoist:9", T0, tick="t9", records=[], shadow=True)          # shadow: not a nudge
    _nudge(conn, "todoist:8", T0, tick="t8", records=[], deliver=False)        # never delivered: not a nudge
    rows = outcomes.derive(conn, T0 + timedelta(days=1))
    assert sorted(r["nudge_id"] for r in rows if r["nudge_kind"] == "offer") == sorted(ids)
    assert all(r["outcome"] in outcomes.OUTCOMES for r in rows)
    s = outcomes.summary(conn, T0 + timedelta(days=1))
    assert s["schema"] == "ruby-acceptance/v1" and s["nudges"] == 3
    assert sum(s["counts"].values()) == s["nudges"]


@pytest.mark.parametrize("label,expect", [("useful", "useful"), ("not_useful", "dismissed"), ("tune", "unsure")])
def test_labels_map_to_outcomes(day, label, expect):
    conn, (o1, o2, o3) = day
    store.set_feedback(conn, o3, label, T0 + timedelta(hours=3), reaction="x", source="reaction")
    assert _by_offer(outcomes.derive(conn, T0 + timedelta(days=1)))[o3]["outcome"] == expect


def test_a_negative_label_beats_activity_and_executed_proposals_are_acted(day):
    conn, (o1, o2, o3) = day
    store.set_feedback(conn, o1, "not_useful", T0 + timedelta(hours=3), reaction="👎")
    conn.execute("INSERT INTO proposals(kind, action_type, level, local_date, status, origin_lane, plan, offer_id, "
                 "created_at, updated_at, executed_at) VALUES ('judge','todoist.reschedule','act','2026-12-04',"
                 "'executed','personal','[]',?,?,?,?)", (o3, store.iso(T0), store.iso(T0), store.iso(T0)))
    got = _by_offer(outcomes.derive(conn, T0 + timedelta(days=1)))
    assert (got[o1]["outcome"], got[o3]["outcome"]) == ("dismissed", "acted")


def test_a_date_change_ruby_made_is_not_the_users_edit(day):
    conn, (o1, o2, o3) = day
    conn.execute("INSERT INTO proposals(kind, action_type, level, local_date, status, origin_lane, plan, offer_id, "
                 "created_at, updated_at, executed_at) VALUES ('judge','todoist.reschedule','practice','2026-12-04',"
                 "'practiced','personal','[]',?,?,?,NULL)", (o2, store.iso(T0), store.iso(T0)))
    assert _by_offer(outcomes.derive(conn, T0 + timedelta(days=1)))[o2]["outcome"] == "edited"
    other = _nudge(conn, "todoist:1002", T0 + timedelta(hours=3), tick="t5",
                   records=[_rec("todoist:1002", "2026-12-08")])
    conn.execute("INSERT INTO proposals(kind, action_type, level, local_date, status, origin_lane, plan, offer_id, "
                 "created_at, updated_at, executed_at) VALUES ('judge','todoist.reschedule','act','2026-12-04',"
                 "'executed','personal','[]',?,?,?,?)", (other, store.iso(T0), store.iso(T0),
                                                        store.iso(T0 + timedelta(hours=3, minutes=30))))
    assert _by_offer(outcomes.derive(conn, T0 + timedelta(days=1)))[o2]["outcome"] == "ignored"


def test_item_gone_in_the_window_is_unknown_not_acted_and_missing_source_is_not(day):
    """R5 (was ..._is_acted_...): a task leaving its source has no completion evidence -> unknown, never acted."""
    conn, (o1, o2, o3) = day
    conn.execute("INSERT INTO thread_items(ref, last_seen, gone_at) VALUES ('todoist:1003', ?, ?)",
                 (store.iso(T0), store.iso(T0 + timedelta(hours=6))))
    store.save_snapshot(conn, "t6", T0 + timedelta(hours=7), "weekday", [], [])   # failed source: no records
    got = _by_offer(outcomes.derive(conn, T0 + timedelta(days=1)))
    assert (got[o3]["outcome"], got[o3]["strength"], got[o3]["evidence"]) == ("unknown", None, "thread_items:gone")
    assert got[o2]["outcome"] == "edited"


def test_summary_carries_counts_only_and_no_rate_below_ten(day):
    conn, _ = day
    s = outcomes.summary(conn, T0 + timedelta(days=1))
    blob = json.dumps(s)
    assert "SECRET" not in blob and "todoist:" not in blob
    assert s["enough"] is False and s["rates"] is None
    assert s["counts"]["acted"] == 1 and s["counts"]["edited"] == 1 and s["counts"]["ignored"] == 1


def test_summary_gives_rates_from_ten_nudges(tmp_path):
    conn = store.open_store(tmp_path)
    for i in range(10):
        oid = _nudge(conn, f"todoist:{i}", T0 + timedelta(minutes=i), tick=f"t{i}", records=[], transport="telegram")
        if i < 4:
            store.set_feedback(conn, oid, "useful", T0 + timedelta(hours=1), reaction="👍")
        elif i < 5:
            store.set_feedback(conn, oid, "not_useful", T0 + timedelta(hours=1), reaction="👎")
    s = outcomes.summary(conn, T0 + timedelta(days=1))
    assert s["enough"] is True
    assert s["rates"] == {"accepted_pct": 40.0, "false_alarm_min_pct": 10.0, "false_alarm_max_pct": 60.0}


def test_deriving_writes_nothing_and_precision_is_unchanged(day):
    conn, (o1, _, _) = day
    store.set_feedback(conn, o1, "useful", T0 + timedelta(hours=1), reaction="👍")
    cfg = {"mode": "pilot", "mode_set_at": store.iso(T0 - timedelta(days=1))}
    before = (conn.total_changes, safety.rolling_precision(conn, cfg))
    outcomes.derive(conn, T0 + timedelta(days=1))
    outcomes.summary(conn, T0 + timedelta(days=1))
    assert (conn.total_changes, safety.rolling_precision(conn, cfg)) == before


# ---------- Controls: status {contract: v4} carries the summary; older contracts are unchanged ----------

def _ctl(home, cmd, payload, now):
    env = {"HERMES_HOME": str(home), "RUBY_NOW": now.isoformat(), "PATH": "/usr/bin:/bin"}
    r = subprocess.run([sys.executable, "-B", str(REPO / "ruby_controls.py"), cmd], input=json.dumps(payload),
                       capture_output=True, text=True, env=env, timeout=60)
    return json.loads(r.stdout)


def test_controls_status_v4_carries_the_acceptance_summary(tmp_path):
    home = tmp_path / "profiles" / "ruby"
    (home / "workspace").mkdir(parents=True)
    conn = store.open_store(home / "workspace")
    _nudge(conn, "todoist:1", T0, tick="t1", records=[], transport="telegram")
    conn.close()
    now = T0 + timedelta(days=1)
    v4 = _ctl(home, "status", {"contract": "ruby-controls/v4"}, now)
    assert v4["ok"] is True and v4["acceptance"]["schema"] == "ruby-acceptance/v1"
    assert v4["acceptance"]["nudges"] == 1 and v4["acceptance"]["counts"]["ignored"] == 1
    assert "acceptance" not in _ctl(home, "status", {}, now)
    assert "acceptance" not in _ctl(home, "describe", {"contract": "ruby-controls/v4"}, now)


# ---------- review amendments F1, F2, F3, F7 ----------

def test_f1_a_calendar_item_leaving_its_window_is_not_acted_nor_is_a_task_leaving(tmp_path):   # R5 rename
    conn = store.open_store(tmp_path)
    cal = _nudge(conn, "calendar:evt-1", T0, tick="c1", records=[])
    rem = _nudge(conn, "reminder:7", T0 + timedelta(minutes=30), tick="c2", records=[])
    for ref, gone in (("calendar:evt-1", T0 + timedelta(hours=22)), ("reminder:7", T0 + timedelta(hours=2))):
        conn.execute("INSERT INTO thread_items(ref, last_seen, gone_at) VALUES (?, ?, ?)",
                     (ref, store.iso(T0), store.iso(gone)))
    got = _by_offer(outcomes.derive(conn, T0 + timedelta(days=1)))
    assert (got[cal]["outcome"], got[cal]["evidence"]) == ("ignored", None)          # the critic's probe
    assert (got[rem]["outcome"], got[rem]["evidence"]) == ("unknown", "thread_items:gone")   # R5: not acted


def test_f2_one_marker_is_credited_to_the_latest_nudge_on_the_item_only(tmp_path):
    conn = store.open_store(tmp_path)
    ref = "todoist:2001"
    first = _nudge(conn, ref, T0, tick="d1", records=[_rec(ref, "2026-12-04")])
    second = _nudge(conn, ref, T0 + timedelta(hours=5), tick="d2", records=[_rec(ref, "2026-12-04")])
    handling.mark(conn, ref, now=T0 + timedelta(hours=6), state="doing", source="chat", require_known=False)
    got = _by_offer(outcomes.derive(conn, T0 + timedelta(days=1)))
    assert got[second]["outcome"] == "acted" and got[second]["evidence"].startswith("handling:")
    assert (got[first]["outcome"], got[first]["evidence"]) == ("ignored", None)      # its own outcome
    s = outcomes.summary(conn, T0 + timedelta(days=1))
    assert s["counts"]["acted"] == 1 and s["counts"]["ignored"] == 1


def test_f2_a_snapshot_change_and_an_item_gone_are_credited_once(tmp_path):
    conn = store.open_store(tmp_path)
    a, b = "todoist:3001", "todoist:3002"
    a1 = _nudge(conn, a, T0, tick="e1", records=[_rec(a, "2026-12-04"), _rec(b, "2026-12-04")])
    b1 = _nudge(conn, b, T0 + timedelta(minutes=5), tick="e2", records=[_rec(a, "2026-12-04"), _rec(b, "2026-12-04")])
    a2 = _nudge(conn, a, T0 + timedelta(hours=3), tick="e3", records=[_rec(a, "2026-12-04"), _rec(b, "2026-12-04")])
    b2 = _nudge(conn, b, T0 + timedelta(hours=3, minutes=5), tick="e4",
                records=[_rec(a, "2026-12-04"), _rec(b, "2026-12-04")])
    store.save_snapshot(conn, "e5", T0 + timedelta(hours=4), "weekday", [_rec(a, "2026-12-09")], [])
    conn.execute("INSERT INTO thread_items(ref, last_seen, gone_at) VALUES (?, ?, ?)",
                 (b, store.iso(T0), store.iso(T0 + timedelta(hours=4))))
    got = _by_offer(outcomes.derive(conn, T0 + timedelta(days=1)))
    assert [got[o]["outcome"] for o in (a1, a2, b1, b2)] == ["ignored", "edited", "ignored", "unknown"]   # R5


def test_f3_a_recurring_task_whose_date_advanced_is_acted_not_edited(tmp_path):
    conn = store.open_store(tmp_path)
    ref, other = "todoist:4001", "todoist:4002"
    rec = dict(_rec(ref, "2026-12-04"), recurring=True)
    plain = _rec(other, "2026-12-04")
    o1 = _nudge(conn, ref, T0, tick="f1", records=[rec, plain])
    o2 = _nudge(conn, other, T0 + timedelta(minutes=5), tick="f2", records=[rec, plain])
    store.save_snapshot(conn, "f3", T0 + timedelta(hours=3), "weekday",
                        [dict(rec, due="2026-12-11"), _rec(other, "2026-12-08")], [])
    got = _by_offer(outcomes.derive(conn, T0 + timedelta(days=1)))
    assert (got[o1]["outcome"], got[o1]["evidence"]) == ("acted", "snapshot:f3")
    assert (got[o2]["outcome"], got[o2]["evidence"]) == ("edited", "snapshot:f3")


def test_r3_f9_recurring_dates_compare_as_dates_a_time_added_on_the_same_day_is_edited(tmp_path):
    conn = store.open_store(tmp_path)
    ref = "todoist:4101"
    rec = dict(_rec(ref, "2026-12-04"), recurring=True)
    o1 = _nudge(conn, ref, T0, tick="g1", records=[rec])
    store.save_snapshot(conn, "g2", T0 + timedelta(hours=3), "weekday", [dict(rec, due="2026-12-04T17:00:00")], [])
    got = _by_offer(outcomes.derive(conn, T0 + timedelta(days=1)))
    assert got[o1]["outcome"] == "edited"            # text "2026-12-04T17:00:00" > "2026-12-04", same date


def test_idle_acceptance_does_not_create_sidecars_for_ideas(tmp_path):
    from ruby import controls, ideas
    store.open_store(tmp_path).close()
    before = {x.name: x.read_bytes() for x in tmp_path.iterdir() if x.is_file()}
    assert set(before) == {"ruby.db"}
    assert controls.acceptance_view(tmp_path, T0)["acceptance"]["ok"]
    assert {x.name: x.read_bytes() for x in tmp_path.iterdir() if x.is_file()} == before
    with ideas._ro(tmp_path) as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == store.SCHEMA_VERSION


def test_f7_acceptance_view_closes_the_failed_read_only_handle_and_never_reopens_read_write(tmp_path, monkeypatch):
    import sqlite3
    from ruby import controls
    store.open_store(tmp_path).close()
    opened = []

    class Refusing:
        closed = False

        def execute(self, *a):
            raise sqlite3.OperationalError("synthetic: unable to open")

        def close(self):
            self.closed = True

    def connect(target, *a, **k):
        h = Refusing()
        opened.append((str(target), k.get("uri"), h))
        return h
    monkeypatch.setattr(sqlite3, "connect", connect)
    got = controls.acceptance_view(tmp_path, T0)
    assert got == {"acceptance": {"ok": False, "code": "store_unreadable"}}
    assert len(opened) == 1 and opened[0][0].startswith("file:") and "mode=ro" in opened[0][0] and opened[0][1] is True
    assert opened[0][2].closed is True
