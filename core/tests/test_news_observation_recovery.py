"""Failed news cancellation must survive Resume and a clean interpreter. Offline publisher double only."""
import json
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

from ruby.spaces import feeds, news, policy, service, storage, worker
from test_news_inbox_hold import Phone, pair
from test_spaces_feeds import TC, UPLOADS, item, media, rss
from test_spaces_worker import w  # noqa: F401


RESTART = """
import json, os, sys
from ruby import outbound_http
from ruby.spaces import feeds, worker
at, url0, page = json.load(sys.stdin)
seen = []
def request(method, url, **kw):
    seen.append(url)
    return (200, page.encode()) if url == url0 else (503, b'')
outbound_http.request = request
feeds._pillow = lambda: (None, None)
worker._clock = lambda: at
os.environ.pop('RUBY_NO_NETWORK', None)
assert worker.main(['--inbox']) == 0
assert worker.main(['--inbox']) == 0
print(json.dumps(seen))
"""


def restart(w):
    picture = UPLOADS + "fiction.jpg"
    page = rss(item("Story", TC + "/article/1", w.now, extra=media(picture)))
    urls = [source.url for source in feeds.SOURCES if "top" in source.focuses]
    child = subprocess.run([sys.executable, "-B", "-c", RESTART], cwd=Path(__file__).resolve().parents[1],
                           input=json.dumps([w.now, urls[0], page.decode()]), capture_output=True, text=True, timeout=30)
    assert child.returncode == 0, child
    return json.loads(child.stdout.splitlines()[-1]), urls + [picture]


@pytest.mark.parametrize("boundary", ["page", "startup", "inbox"])
@pytest.mark.parametrize("click", [False, True])
def test_commit_failure_then_resume_restart(w, monkeypatch, boundary, click):
    first, second = pair(w)
    w.settings(first)
    assert w.run() == {"fetched": 1, "briefs_unconfigured": 1}
    # One fresh click can replace one old request but never restore its sibling.
    for sid in ((second,) if boundary == "inbox" else (first, second)):
        assert w.news(sid, "refresh")["pending"]
    phone = Phone(w.data)
    phone.now = w.now
    commit, inbox = storage._commit, worker.inbox
    failed = []

    def full(conn):
        if (w.data / "HOLD").exists() and conn.execute("SELECT 1 FROM sqlite_master WHERE name='feeds'").fetchone():
            failed.append(conn.total_changes)
            raise sqlite3.OperationalError("private path")
        commit(conn)

    def late(data):
        keep = inbox(data)

        def deliver(*args):
            phone.hold()
            return keep(*args)
        return deliver

    with monkeypatch.context() as m:
        m.setattr(storage, "_commit", full)
        if boundary == "inbox":
            # Brief only on the first Space; do not consume its manual refresh before delivery.
            m.setattr(worker, "inbox", late)
        else:
            phone.hold()
        if boundary == "page":
            assert service.handle(w.ctx(), {"op": "list"}) == {"ok": False, "code": "held"}
        else:
            code, out = w.raw("--inbox")
            assert code == 1 and json.loads(out) == {"ok": False, "code": "storage_error"}
        assert failed and failed[0] > 0
    phone.lift()
    if click:
        assert w.news(first, "refresh")["pending"]
    calls, expected = restart(w)
    assert calls == (expected if click else [])
    for sid in (first, second):
        feed = w.news(sid)
        assert not feed["pending"] and feed["daily"] is (sid == first) and feed["brief"] is (sid == first)


def test_refused_preparation_never_observes_hold_or_fetches(w, monkeypatch):
    first, _ = pair(w)
    w.news(first, "refresh")
    phone = Phone(w.data)
    phone.now = w.now
    phone.hold()
    seen = []
    gate = policy.gate

    def observe(*args):
        seen.append(True)
        return gate(*args)

    def refuse(*args, **kw):
        raise OSError("private path")

    with monkeypatch.context() as m:
        m.setattr(policy, "gate", observe)
        m.setattr(news.win_io, "sync_dir", refuse)
        code, out = w.raw()
        assert not seen and code == 1 and "private path" not in out
    phone.lift()
    assert restart(w)[0] == []  # the marker was created but its sync failed


def test_crash_immediately_after_worker_observation(w):
    first, second = pair(w)
    for sid in (first, second):
        w.news(sid, "refresh")
    phone = Phone(w.data)
    phone.now = w.now
    phone.hold()
    program = """
import os, sys
from ruby.spaces import news, worker
worker._clock = lambda: int(sys.argv[1])
news._cancel_locked = lambda ctx: os._exit(73)
worker.main([])
"""
    child = subprocess.run([sys.executable, "-B", "-c", program, str(w.now)], timeout=30,
                           cwd=Path(__file__).resolve().parents[1])
    assert child.returncode == 73
    phone.lift()
    assert restart(w)[0] == []

@pytest.mark.parametrize('fault,cut,expected', [('short',7,'unsafe_storage'),('replace',0,'storage_error'),('full',0,'storage_error'),('full',7,'storage_error')])
def test_interrupted_marker_write_recovers_without_a_manual_delete(w, monkeypatch, fault, cut, expected):
    import errno
    first, _ = pair(w)
    w.news(first, "refresh")
    phone = Phone(w.data)
    phone.now = w.now
    phone.hold()
    opening = news.os.fdopen
    failed = []

    class Interrupted:
        def __init__(self, out):
            self.out = out

        def __enter__(self):
            return self

        def __exit__(self, *args):
            self.out.close()

        def write(self, data):
            assert data == news._CHECK
            self.out.write(data[:cut])
            self.out.flush()
            failed.append(cut)
            if fault == "short":
                return cut
            raise OSError(errno.ENOSPC, "disk full")

    def wrap(fd, mode="r", *args, **kwargs):
        out = opening(fd, mode, *args, **kwargs)
        return Interrupted(out) if mode == "wb" else out

    with monkeypatch.context() as m:
        if fault == 'replace':
            def refused(src,dst):
                assert Path(dst).name == '.hold-check' and Path(src).read_bytes()==news._CHECK
                failed.append(cut)
                raise OSError(errno.ENOSPC, 'replace failed')
            m.setattr(news.win_io, "replace", refused)
        else:
            m.setattr(news.os, "fdopen", wrap)
        code, out = w.raw()
        assert failed == [cut] and code == 1 and json.loads(out) == {"ok": False, "code": expected} and not w.fetches
        assert not list((w.data/storage.DIR_NAME/"news").glob(".hold-*"))
    assert service.handle(w.ctx(), {"op": "list"}) == {"ok": False, "code": "held"}
    phone.lift()
    assert restart(w)[0] == []
    assert not w.news(first)["pending"]

@pytest.mark.parametrize("name,contents", [
    (".hold-0123456789abcdef", b""), (".hold-0123456789abcdef", news._CHECK[:7]),
    (".hold-0123456789abcdef", news._CHECK), (".hold-check", b""), (".hold-check", news._CHECK[:7]),
])
def test_interrupted_check_reopens_and_preserves_lifecycle(w, name, contents):
    first, _ = pair(w)
    w.news(first, "refresh")
    storage.check_owned(w.data)
    leftover = w.data / storage.DIR_NAME / "news" / name
    with open(leftover, "xb", opener=lambda path, flags: news.os.open(path, flags, 0o600)) as f:
        f.write(contents)
    with pytest.raises(policy.Refused):
        storage.check_owned(w.data)
    assert service.handle(w.ctx(), {"op": "list"})["ok"]
    assert not leftover.exists()
    storage.check_owned(w.data)
    # A published check may have seen HOLD. Unpublished work cannot have seen it.
    assert w.news(first)["pending"] is (name != ".hold-check")


@pytest.mark.parametrize("name", [".hold-0123456789abcdef", ".hold-check", ".hold-unrelated"])
def test_unrecognized_check_is_never_removed(w, name):
    first, _ = pair(w)
    w.news(first, "refresh")
    unknown = w.data / storage.DIR_NAME / "news" / name
    with open(unknown, "xb", opener=lambda path, flags: news.os.open(path, flags, 0o600)) as f:
        f.write(b"other data")
    service.handle(w.ctx(), {"op": "list"})
    assert unknown.read_bytes() == b"other data"
    with pytest.raises(policy.Refused):
        storage.check_owned(w.data)
