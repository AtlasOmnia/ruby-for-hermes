"""Commitments ledger retention (ruby.planning_dates / ruby.planning_commitments): minimal collected titles, bounded rows.

Every task, title and ref here is invented and synthetic; nothing touches the network, a real profile or a real data
dir (``data_dir`` is a pytest tmp dir).
"""
from __future__ import annotations

import json
from datetime import timedelta

import pytest

from conftest import et
from ruby import planning_commitments, planning_dates as md, store

NOW = et(2026, 12, 14, 9, 0)        # Monday 09:00 local


@pytest.fixture
def conn(data_dir):
    c = store.open_store(data_dir)
    yield c
    c.close()


def _rec(ref, title, due, lane="work", **kw):
    return {"lane": lane, "source": "todoist", "ref": ref, "fetched_at": store.iso(NOW), "title": title, "due": due,
            "due_has_time": False, "overdue": False, **kw}


def _cov(n=1):
    return [{"source": "todoist", "ok": True, "error": None, "n": n}]


def _all_text(conn) -> str:
    out = []
    for (name,) in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name LIKE 'planning_dates_%'"):
        for row in conn.execute(f"SELECT * FROM {name}"):
            out.append(" ".join(str(v) for v in tuple(row)))
    return "\n".join(out)


def _rows_for(conn, item_id) -> dict:
    return {t: conn.execute(f"SELECT count(*) FROM {t} WHERE item_id = ?", (item_id,)).fetchone()[0]
            for t in ("planning_dates_links", "planning_dates_reminders", "planning_dates_shown", "planning_dates_log")}


def _show(conn, key, now):
    """What ruby.planning_outlook does after a confirmed send: mark the item's current stage shown."""
    for e in md.entries(conn, now):
        if e["key"] == key:
            md.mark_shown(conn, {"shown": [{"item_id": e["id"], "stage": e["stage"], "due_date": e["due_date"],
                                            "sig": e["sig"]}]}, now)


# ---------------------------------------------------------------- minimal collected titles

def test_collected_title_beyond_the_week_is_not_stored_incl_work(conn):
    recs = [_rec("todoist:w1", "Synthetic quarterly deck", "2026-12-28", "work"),
            _rec("todoist:p1", "Synthetic passport renewal", "2026-12-30", "personal")]
    md.observe(conn, recs, _cov(2), NOW)
    assert md.get(conn, "todoist:w1")["title"] is None and md.get(conn, "todoist:p1")["title"] is None
    assert "Synthetic" not in _all_text(conn)                        # 14 and 16 days out: never shown, never kept
    later = et(2026, 12, 22, 9)                                      # w1 is 6 days out now, p1 still 8
    md.observe(conn, recs, _cov(2), later)
    assert md.get(conn, "todoist:w1")["title"] == "Synthetic quarterly deck"
    assert md.get(conn, "todoist:p1")["title"] is None
    assert "Synthetic quarterly deck — due Mon Dec 28 (in 6 days)." in md.outlook(conn, later)["lines"]


def test_collected_title_follows_the_source_and_is_scrubbed_when_closed(conn):
    md.observe(conn, [_rec("todoist:w2", "Synthetic shift rota", "2026-12-15", "work")], _cov(), NOW)
    assert md.get(conn, "todoist:w2")["title"] == "Synthetic shift rota"
    gone = NOW + timedelta(hours=1)
    assert md.observe(conn, [], _cov(0), gone)["closed"] == 1
    item = md.get(conn, "todoist:w2")
    assert item["state"] == "done" and item["title"] is None
    assert "Synthetic shift rota" not in _all_text(conn)
    back = NOW + timedelta(hours=2)                                  # it comes back: the source gives the title again
    assert md.observe(conn, [_rec("todoist:w2", "Synthetic shift rota", "2026-12-15", "work")], _cov(), back)[
        "reopened"] == 1
    assert md.get(conn, "todoist:w2")["title"] == "Synthetic shift rota"
    # protection is kept: a protected record never gains a title, through close and reopen
    p = _rec("todoist:x1", "Synthetic sealed packet", "2026-12-15", "work", local_only=True)
    md.observe(conn, [p], _cov(), back)
    md.observe(conn, [], _cov(0), back + timedelta(hours=1))
    md.observe(conn, [p], _cov(), back + timedelta(hours=2))
    assert md.get(conn, "todoist:x1")["protected"] == 1 and md.get(conn, "todoist:x1")["title"] is None
    assert "Synthetic sealed packet" not in _all_text(conn)


def test_closed_dismissed_and_merged_items_keep_no_title(conn):
    a = md.record(conn, ref="chat:a", owner="owner", kind="task", title="Synthetic gate latch", due="2026-12-15",
                  now=NOW)["key"]
    b = md.record(conn, ref="chat:b", owner="owner", kind="task", title="Synthetic garage shelf", due="2026-12-15",
                  now=NOW)["key"]
    q = md.record(conn, ref="chat:q", owner="owner", kind="task", title="Synthetic quiet chore", due="2026-12-15",
                  now=NOW)["key"]
    md.complete(conn, a, NOW)
    md.dismiss(conn, b, NOW, scope="all")
    md.dismiss(conn, q, NOW)                                         # quiet for this date only: still open
    md.record(conn, ref="chat:b", owner="owner", kind="task", title="Synthetic garage shelf", due="2026-12-15",
              now=NOW + timedelta(hours=1))                          # told again: stays closed, gains no title
    assert md.get(conn, a)["title"] is None and md.get(conn, b)["title"] is None
    assert md.get(conn, b)["state"] == "dismissed"
    assert md.get(conn, q)["title"] == "Synthetic quiet chore"
    c = md.record(conn, ref="chat:c", owner="owner", kind="deadline", title="Synthetic new glasses",
                  due="2026-12-15", now=NOW)["key"]
    md.observe(conn, [_rec("todoist:t9", "Synthetic glasses pickup", "2026-12-15", "personal")], _cov(), NOW)
    other = md.get(conn, "todoist:t9")["key"]
    md.link(conn, c, "todoist:t9", NOW)
    assert md.get(conn, other)["state"] == "merged" and md.get(conn, other)["title"] is None
    assert md.get(conn, c)["state"] == "open" and md.get(conn, c)["title"]
    text = _all_text(conn)
    assert "Synthetic gate latch" not in text and "Synthetic garage shelf" not in text


def test_owner_linked_title_is_not_dropped_by_a_far_collected_view(conn):
    k = md.record(conn, ref="chat:far", owner="owner", kind="task", title="Synthetic gym card", due="2026-12-30",
                  now=NOW)["key"]
    md.link(conn, k, "todoist:t7", NOW)
    md.observe(conn, [_rec("todoist:t7", "Synthetic gym card renewal", "2026-12-30", "personal")], _cov(), NOW)
    assert md.get(conn, k)["title"] == "Synthetic gym card"          # the owner told it: kept while open


# ---------------------------------------------------------------- bounded rows

def test_closed_and_merged_rows_are_purged_after_retention(conn):
    a = md.record(conn, ref="chat:a", owner="owner", kind="task", title="Synthetic library books", due="2026-12-15",
                  now=NOW)["key"]
    r = md.due_reminders(conn, NOW)[0]
    md.mark_reminded(conn, r, NOW, "sent")
    _show(conn, a, NOW)
    a_id = md.get(conn, a)["id"]
    md.complete(conn, a, NOW)
    c = md.record(conn, ref="chat:c", owner="owner", kind="deadline", title="Synthetic new glasses",
                  due="2026-12-15", now=NOW)["key"]
    md.observe(conn, [_rec("todoist:t9", "Synthetic glasses pickup", "2026-12-15", "personal")], _cov(), NOW)
    other = md.get(conn, "todoist:t9")["key"]
    other_id = md.get(conn, other)["id"]
    md.link(conn, c, "todoist:t9", NOW)
    md.prune(conn, NOW + timedelta(days=13))
    assert md.get(conn, a)["state"] == "done" and md.get(conn, other)["state"] == "merged"     # inside 14 days
    md.observe(conn, [], [], NOW + timedelta(days=15))                                       # every tick prunes
    for key in (a, other):
        with pytest.raises(md.DatesError):
            md.get(conn, key)
    assert _rows_for(conn, a_id) == {t: 0 for t in _rows_for(conn, a_id)}
    assert _rows_for(conn, other_id) == {t: 0 for t in _rows_for(conn, other_id)}
    assert conn.execute("SELECT count(*) FROM planning_dates_items WHERE id IN (?, ?)", (a_id, other_id)).fetchone()[0] == 0
    assert md.get(conn, c)["state"] == "open"                         # open: untouched, overdue but < 30 days


def test_dismissed_item_still_reported_is_kept_title_free_and_quiet(conn):
    rec = _rec("todoist:d1", "Synthetic hedge trim", "2026-12-16", "personal")
    md.observe(conn, [rec], _cov(), NOW)
    k = md.get(conn, "todoist:d1")["key"]
    md.dismiss(conn, k, NOW, scope="all")
    for i in range(1, 21):
        now = NOW + timedelta(days=i)
        md.observe(conn, [rec], _cov(), now)                          # the source still has it
        assert not [x for x in md.due_reminders(conn, now) if x["key"] == k]
    item = md.get(conn, k)                                           # kept (title-free) so the dismissal sticks
    assert item["state"] == "dismissed" and item["title"] is None


def test_stale_open_items_expire_but_live_or_told_again_items_stay(conn):
    start = et(2026, 12, 2, 9)
    x = md.record(conn, ref="chat:x", owner="owner", kind="task", title="Synthetic old errand", due="2026-12-01",
                  now=start)["key"]
    w = md.record(conn, ref="chat:w", owner="owner", kind="task", title="Synthetic stale form", due="2026-12-01",
                  now=start)["key"]
    z = md.record(conn, ref="chat:z", owner="owner", kind="task", title="Synthetic recent chore", due="2026-12-20",
                  now=start)["key"]
    live = _rec("todoist:y1", "Synthetic live overdue", "2026-12-01", "personal")
    md.observe(conn, [live], _cov(), start)
    md.observe(conn, [live], _cov(), et(2027, 1, 1, 9))              # the source still reports it
    jan2 = et(2027, 1, 2, 9)                                         # 32 days past due, not seen for 31 days
    out = md.prune(conn, jan2)
    assert out["expired"] == 2
    for key in (x, w):
        item = md.get(conn, key)
        assert item["state"] == "expired" and item["title"] is None
    assert md.get(conn, "todoist:y1")["state"] == "open" and md.get(conn, "todoist:y1")["title"]
    assert md.get(conn, z)["state"] == "open"                         # 13 days overdue: kept
    assert {r["key"] for r in md.due_reminders(conn, jan2)} <= {md.get(conn, "todoist:y1")["key"], z}
    again = md.record(conn, ref="chat:x", owner="owner", kind="task", title="Synthetic old errand",
                      due="2027-01-10", now=et(2027, 1, 3, 9))       # told again: back, with its title
    assert again["key"] == x and md.get(conn, x)["state"] == "open"
    assert md.get(conn, x)["title"] == "Synthetic old errand"
    md.prune(conn, et(2027, 1, 17, 9))                               # expired 15 days ago: purged
    with pytest.raises(md.DatesError):
        md.get(conn, w)
    assert md.get(conn, x)["state"] == "open"


def test_retention_keeps_open_reminder_history_and_bounds_shown_rows(conn):
    k = md.record(conn, ref="chat:k", owner="owner", kind="deadline", title="Synthetic club form", due="2026-12-28",
                  now=NOW)["key"]
    item_id = md.get(conn, k)["id"]
    hist = lambda: conn.execute("SELECT stage, due_date, local_date, outcome FROM planning_dates_reminders WHERE "
                                "item_id = ? ORDER BY id", (item_id,)).fetchall()
    days = 28                                                        # Dec 14 .. Jan 10: shown daily from Dec 21
    for i in range(days):
        now = NOW + timedelta(days=i)
        _show(conn, k, now)
        before = [tuple(r) for r in hist()]
        md.prune(conn, now)
        assert [tuple(r) for r in hist()] == before                   # approved reminder history never pruned
        assert not [x for x in md.due_reminders(conn, now) if x["key"] == k]     # never a double reminder
    assert [r[0] for r in hist()] == ["d7", "d3", "d1", "today", "overdue"]
    shown = conn.execute("SELECT count(*) FROM planning_dates_shown WHERE item_id = ?", (item_id,)).fetchone()[0]
    assert shown <= md.SHOWN_DAYS + len(md.STAGES) < days - 7         # bounded, not one row per day forever
    nxt = NOW + timedelta(days=days)
    e = [x for x in md.entries(conn, nxt) if x["key"] == k][0]
    assert e["mentions"] > 0                                         # "already mentioned" survives the pruning


def test_log_rows_are_bounded(conn):
    k = md.record(conn, ref="chat:l", owner="owner", kind="task", title="Synthetic log chore", due="2026-12-15",
                  now=NOW)["key"]
    md.quiet(conn, k, until=NOW + timedelta(days=1), now=NOW)
    later = NOW + timedelta(days=31)
    md.quiet(conn, k, until=later + timedelta(days=1), now=later)    # recent owner activity: not stale
    md.prune(conn, later)
    assert md.get(conn, k)["state"] == "open"
    assert [c for _, c in md.log(conn, k)] == ["quiet"]               # older than 30 days: dropped


# ---------------------------------------------------------------- owner forget (ruby.planning_commitments)

def _cli(capsys, data_dir, *args):
    rc = planning_commitments.main(["--data", str(data_dir), "--now", NOW.isoformat(), *args])
    return rc, json.loads(capsys.readouterr().out)


def test_owner_forget_removes_every_row(capsys, data_dir):
    rc, out = _cli(capsys, data_dir, "add", "Synthetic dentist forms", "--due", "2026-12-15")
    assert rc == 0 and out["ok"]
    rc, out = _cli(capsys, data_dir, "link", "told:synthetic-dentist-forms", "todoist:f1")
    assert rc == 0
    c = store.open_store(data_dir)
    try:
        item_id = md.get(c, "told:synthetic-dentist-forms")["id"]
        md.mark_reminded(c, md.due_reminders(c, NOW)[0], NOW, "sent")
        _show(c, md.get(c, "told:synthetic-dentist-forms")["key"], NOW)
        c.commit()
    finally:
        c.close()
    rc, out = _cli(capsys, data_dir, "forget", "todoist:f1")          # any linked ref works
    assert rc == 0 and out["ok"] and out["forgotten"] is True and out["refs"] == 2
    rc, out = _cli(capsys, data_dir, "show", "told:synthetic-dentist-forms")
    assert rc == 1 and out == {"ok": False, "code": "no_item"}
    rc, out = _cli(capsys, data_dir, "forget", "told:nothing-here")
    assert rc == 1 and out["code"] == "no_item"
    c = store.open_store(data_dir)
    try:
        assert "Synthetic dentist" not in _all_text(c) and "dentist" not in _all_text(c)
        assert _rows_for(c, item_id) == {t: 0 for t in _rows_for(c, item_id)}
        assert c.execute("SELECT count(*) FROM planning_dates_items").fetchone()[0] == 0
        assert c.execute("SELECT code FROM planning_dates_log WHERE item_id IS NULL").fetchall()[-1][0] == "forgotten"
    finally:
        c.close()
    rc, out = _cli(capsys, data_dir, "prune")
    assert rc == 0 and out["ok"] and set(out) >= {"expired", "purged", "shown", "log"}
