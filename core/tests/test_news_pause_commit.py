"""Coverage and HOLD races at the news commit and request boundaries; offline only."""
import json
import sqlite3
import subprocess
import sys
import textwrap
from datetime import datetime, timezone
from pathlib import Path

import pytest

from ruby import hold_lock, outbound_http, phone, review_epoch
from ruby.spaces import feeds, news, storage, worker
from test_spaces_feeds import TC, UPLOADS, item, media, rss
from test_spaces_news import NOW, PROPOSAL, World, confirm_settings, inbox, sid, tech_news, w  # noqa: F401


def existing(w, sid):
    w.settings(sid, brief=True)
    assert w.run(deliver=worker.inbox(w.data)) == {"fetched": 1, "briefs": 1}
    feed = w.news(sid)
    brief = inbox(w, sid)
    assert "Headline 1" in brief["text"]
    token = w.ok("news", id=sid, action="settings_preview", version=feed["version"], **PROPOSAL)["result"]["token"]
    return feed, brief, token, w.data / "spaces" / worker.DIR_NAME / f"{sid}.json"


@pytest.mark.parametrize("failure", ["expired", "storage_error"])
def test_confirm_rollback_keeps_delivered_brief(w, sid, monkeypatch, failure):
    feed, brief, token, path = existing(w, sid)
    original = path.read_bytes()
    keep, finish = news._keep, storage._finish

    def late(*args):
        keep(*args)
        w.now += 120

    def full(conn, file, known):
        if file == w.db:
            raise sqlite3.OperationalError("disk full")
        finish(conn, file, known)

    with monkeypatch.context() as m:
        if failure == "expired":
            m.setattr(news, "_keep", late)
        else:
            m.setattr(storage, "_finish", full)
        assert confirm_settings(w, sid, token) == {"ok": False, "code": failure}
    assert w.news(sid) == feed and inbox(w, sid) == brief and path.read_bytes() == original
    assert not w.run(deliver=worker.inbox(w.data))


@pytest.mark.parametrize("after", [False, True])
def test_process_loss_with_delivered_brief(w, sid, after):
    feed, brief, token, path = existing(w, sid)
    original = path.read_bytes()
    program = textwrap.dedent("""
        import json, os, sys
        from pathlib import Path
        from ruby.spaces import service, storage
        from ruby.spaces.contract import Context
        data, sid, token, now, after = json.load(sys.stdin)
        ctx = Context(Path(data), "desktop", "owner", "s1", "child", lambda: now)
        commit = storage._commit
        def crash(conn):
            if conn.execute("SELECT 1 FROM sqlite_master WHERE name='pending'").fetchone():
                if after:
                    commit(conn)
                os._exit(77)
            commit(conn)
        storage._commit = crash
        service.handle(ctx, dict(op="news", action="settings_confirm", id=sid, token=token))
    """)
    child = subprocess.run([sys.executable, "-B", "-c", program], input=json.dumps([str(w.data), sid, token, NOW, after]),
                           text=True, cwd=Path(__file__).resolve().parents[1], timeout=30)
    assert child.returncode == 77
    assert path.read_bytes() == original  # no cleanup before commit or after abrupt exit
    if not after:
        assert w.news(sid) == feed and inbox(w, sid) == brief
        assert confirm_settings(w, sid, token)["ok"]
    assert w.news(sid)["focus"] == "gadgets" and inbox(w, sid) is None
    assert not confirm_settings(w, sid, token)["ok"]


def test_stale_file_hidden_even_after_revert(w, sid, monkeypatch):
    _, _, token, path = existing(w, sid)
    original = path.read_bytes()

    def locked(*args):
        raise PermissionError("file busy")

    monkeypatch.setattr(news, "_forget_brief", locked)
    assert confirm_settings(w, sid, token)["ok"]
    assert path.read_bytes() == original and inbox(w, sid) is None
    w.settings(sid, brief=True, focus="top")
    assert path.read_bytes() == original and inbox(w, sid) is None
    assert w.run(deliver=worker.inbox(w.data)) == {"fetched": 1, "briefs": 1}
    assert inbox(w, sid) and path.read_bytes() != original
    w.settings(sid, brief=True, focus="gadgets")
    w.settings(sid, brief=True, focus="top")
    assert inbox(w, sid) is None  # a non-legacy generation cannot recur either
    path.write_bytes(original)
    assert inbox(w, sid) is None


@pytest.mark.parametrize("image", [False, True])
@pytest.mark.parametrize("again", [False, True])
def test_resume_between_get_refusal_and_finish(tmp_path, monkeypatch, image, again):
    data = tmp_path.resolve() / "workspace"
    data.mkdir(mode=0o700)
    world = World(data)
    world.op("enable")
    space = world.do("create", definition=tech_news())
    world.news(space, "refresh")
    urls = [s.url for s in feeds.SOURCES if "top" in s.focuses]
    page = rss(item("Story", TC + "/article/1", NOW, extra=media(UPLOADS + "invented.jpg")))
    calls, resumed = [], []
    check = feeds._check_request

    def request(method, url, **kwargs):
        calls.append(url)
        if url == urls[-1 if image else 0]:
            assert phone.write_phone_hold(data, command="pause", now=datetime.fromtimestamp(NOW, timezone.utc),
                                          source={}, expires_at=None)
        return (200, page) if url == urls[0] else (503, b"")

    def resume(guard):
        try:
            check(guard)
        except feeds._Cancelled:
            with hold_lock.locked(data) as owner, owner.publish():
                review_epoch.advance(data, NOW)
                (data / "HOLD").unlink()
            if again:  # same wall-clock second, same Space and STOP
                world.news(space, "refresh")
            resumed.append(True)
            raise

    monkeypatch.setattr(feeds, "_check_request", resume)
    monkeypatch.setattr(feeds, "_pillow", lambda: (None, None))
    monkeypatch.setattr(outbound_http, "request", request)
    monkeypatch.delenv("RUBY_NO_NETWORK", raising=False)
    counts = news.run_due(data, NOW)
    assert calls == (urls if image else urls[:1]) and resumed == [True]
    feed = world.news(space)
    assert not feed["daily"] and not feed["brief"] and not feed["stories"]
    assert feed["pending"] is again
    assert counts["cancelled"] == 1 and not counts["fetched"]
    retries = []
    news.run_due(data, NOW, collect=lambda *args: retries.append(args) or [])
    assert len(retries) == int(again)
    assert not world.news(space)["pending"]


def test_observed_pause_preserves_daily_and_brief_choices(w, sid):
    w.settings(sid, daily=True, brief=True)
    w.news(sid, "refresh")
    hold = w.data / "HOLD"

    def interrupted(focus, now):
        hold.write_text("x")
        news._request_guard.get()()

    assert w.run(collect=interrupted) == {"cancelled": 1}
    hold.unlink()
    feed = w.news(sid)
    assert feed["daily"] and feed["brief"] and not feed["pending"]
    assert w.run(deliver=worker.inbox(w.data)) == {"fetched": 1, "briefs": 1}
