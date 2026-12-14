"""F1 regression: category-specific counts, including the actual delivered reset. F2 keeps immediate enforcement."""
from datetime import timedelta
import pytest
from conftest import et
from ruby import backlog, caps, controls, store
import max_world as mw
from test_max_backlog import _run_until
MON = (2026, 11, 23)

def _rec(ref, due, lane="personal", **kw):
    return {"source": "todoist", "ref": ref, "lane": lane, "due": due, "title": "t " + ref, **kw}


def _cov():
    return [{"source": "todoist", "ok": True}, {"source": "calendar", "ok": True}]


# ---- reset headline counts (FR03/FR04 delivered text) -----------------------------------------------------------

def test_headline_protected_count_belongs_to_due_today_bucket():
    """Fixture shape: 1 protected item due today, 1 protected item overdue. The headline says 'N due today (P of
    them protected ...)': P must count only due-today protected items."""
    now = et(*MON, 12)
    recs = [_rec("todoist:1", "2026-11-20"), _rec("todoist:2", "2026-11-21"),
            _rec("todoist:3", "2026-11-23"), _rec("todoist:4", "2026-11-23"),
            _rec("todoist:9001", "2026-11-23", lane="work", local_only=True),
            _rec("todoist:9002", "2026-11-22", lane="work", local_only=True)]
    a = backlog.assess(recs, _cov(), now=now)
    text = backlog.headline(a)
    due_today_protected = 1
    assert a["due_today"] == 3 and a["overdue"] == 3
    assert f"({due_today_protected} of them protected work item)" in text, text


def test_headline_never_says_protected_of_zero_due_today():
    now = et(*MON, 12)
    recs = [_rec("todoist:1", "2026-11-20"), _rec("todoist:2", "2026-11-21"),
            _rec("todoist:9002", "2026-11-22", lane="work", local_only=True)]
    a = backlog.assess(recs, _cov(), now=now)
    text = backlog.headline(a)
    assert a["trigger"] and a["due_today"] == 0
    assert "0 due today (" not in text, text



@pytest.mark.parametrize("zero_due", [False, True])
def test_delivered_reset_counts_each_protected_bucket(tmp_path, monkeypatch, zero_due):
    env = mw.make_env(tmp_path / "w")
    for k in env["unset"]:
        monkeypatch.delenv(k, raising=False)
    for k, v in env["env"].items():
        monkeypatch.setenv(k, v)
    r = mw.Run(env, replies=())
    if zero_due:
        for task in r.world.api.values():
            task["due"]["date"] = "2026-11-22"
            task["due"]["string"] = "2026-11-22"
    _run_until(r, mw.t(12, 0), replies=[(mw.t(8, 5), "plan", "go", mw.USER, mw.CHAT)])
    msgs = r.messages("reset")
    assert len(msgs) == 1
    text = msgs[0]["text"]
    print("DELIVERED", text)
    if zero_due:
        assert "8 overdue (2 of them protected work items), 0 due today" in text
        assert "0 due today (" not in text
    else:
        assert "4 overdue (1 of them protected work item), 4 due today (1 of them protected work item)" in text
    assert all(token.lower() not in text.lower() for token in (*mw.WORK_TITLES, *mw.PRIVATE_TOKENS))


def test_immediate_boost_status_matches_claims_without_tick(tmp_path, monkeypatch):
    data = tmp_path / "profiles" / "ruby" / "workspace"
    data.mkdir(parents=True)
    monkeypatch.setenv("RUBY_DATA", str(data))
    now = et(*MON, 9)
    settings = {"schema": "ruby-controls/v2", "profile": "ruby",
        "support_boost": {"level": "max", "set_at": now.isoformat(),
                          "expires_at": (now + timedelta(hours=8)).isoformat()}}
    preview = controls.preview(data, settings)
    controls.save(data, settings, base_revision=0, now=now, digest=preview["digest"])
    st = controls.status(data, now)
    assert st["loaded"] is False and st["pending"] is True and st["effective"] is None
    assert st["support_budget"]["state"] == "active"
    assert st["support_budget"]["effective"]["nudges"] == {"weekday": 16, "weekend": 8, "hour": 4, "gap_min": 20}
    conn = store.open_store(data)
    try:
        results = [caps.global_claim(conn, now + timedelta(minutes=21*i), surface="interrupt", kind="offer", ref=str(i))
                   for i in range(14)]
        assert results == [None] * 14
        used = caps.global_used(conn, now + timedelta(minutes=21*13))
        assert used["day_cap"] == st["counters"]["day_cap"] == 16
        assert used["hour_cap"] == st["counters"]["hour_cap"] == 4
    finally:
        conn.close()
    assert controls.read_effective(data) is None
