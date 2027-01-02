"""Resume at the first store release after the worker observes a phone pause."""
from contextlib import contextmanager

import pytest

from ruby import outbound_http
from ruby.spaces import feeds, news, service, storage, worker
from ruby.spaces.feeds import collect_with_thumbnails
from test_spaces_news import tech_news
from test_spaces_review_binding import World as Phone
from test_spaces_worker import w  # noqa: F401


def pair(w):
    w.op("enable")
    return sorted(w.do("create", definition=tech_news(focus)) for focus in ("top", "gadgets"))


@pytest.mark.parametrize("again", [False, True], ids=["no_click", "same_second_click"])
@pytest.mark.parametrize("boundary", ["scan", "fetch_claim", "finish", "brief_claim", "inbox", "reopen"])
def test_pause_ends_run_before_next_space(w, monkeypatch, boundary, again):
    first, second = pair(w)
    w.settings(first)
    assert w.news(second, "refresh")["pending"]
    phone = Phone(w.data)
    phone.now = w.now
    calls, resumed = [], []
    writing, claimed, inbox, collect = storage.writing, news._claimed, worker.inbox, w.collect

    def fetch(focus, now):
        calls.append((focus, storage._GUARD.locked()))
        return collect(focus, now)

    @contextmanager
    def transaction(*args, **kw):
        try:
            with writing(*args, **kw) as conn:
                yield conn
        finally:
            if not resumed and (w.data / "HOLD").exists():
                phone.lift()
                resumed.append(True)
                if again:
                    w.news(second, "refresh")

    def at_claim(ctx, sid, work, **kw):
        name = work.__qualname__.split(".")[0] + "_claim" if work.__name__ == "claim" else work.__name__
        if sid == first and name.lstrip("_") == boundary:
            phone.hold()
        return claimed(ctx, sid, work, **kw)

    def delivery(data):
        keep = inbox(data)

        def deliver(*args):
            if boundary == "reopen":
                return False
            if boundary == "inbox":
                phone.hold()
            return keep(*args)
        return deliver

    monkeypatch.setattr(w, "collect", fetch)
    if boundary == "scan":
        phone.hold()
    with monkeypatch.context() as m:
        m.setattr(storage, "writing", transaction)
        m.setattr(news, "_claimed", at_claim)
        m.setattr(worker, "inbox", delivery)
        result = w.run("--inbox")
    assert resumed == [True] and not w.folder.exists()
    finished = boundary in ("brief_claim", "inbox", "reopen")
    attempted = boundary in ("inbox", "reopen")
    assert calls == ([("top", False)] if finished or boundary == "finish" else [])
    expected = {"cancelled": 2 if boundary == "finish" else 1}
    if finished:
        expected["fetched"] = 1
    if attempted:
        expected["briefs_failed"] = 1
    assert result == expected
    feed = w.news(second)
    assert not feed["daily"] and not feed["brief"] and feed["pending"] is again
    calls.clear()
    follow = w.run("--inbox")
    expected = {} if attempted else {"briefs": 1}
    if not finished or again:
        expected["fetched"] = int(not finished) + int(again)
    assert follow == expected
    assert calls == ([] if finished else [("top", False)]) + ([(feed["focus"], False)] if again else [])
    assert not w.news(second)["pending"] and w.run("--inbox") == {}


def test_worker_clears_page_timestamp_without_counting_it_twice(w, monkeypatch):
    first, second = pair(w)
    phone = Phone(w.data)
    phone.now = w.now
    w.news(first, "refresh")
    phone.hold()
    with monkeypatch.context() as m:
        # Resume after page revocation but before the page's best-effort sweep.
        m.setattr(service, "_forget_held", lambda *_: phone.lift())
        assert service.handle(w.ctx(), {"op": "list"}) == {"ok": False, "code": "held"}
    with storage.reading(w.data), news._db(w.data) as rows:
        version, doc = news._row(rows, first)
        assert doc["queued"] == w.now and not doc["bound"] and not doc["claim"]
    w.news(second, "refresh")
    phone.hold()
    assert w.run() == {"cancelled": 1}
    phone.lift()
    with storage.reading(w.data), news._db(w.data) as rows:
        assert news._row(rows, first) == (version, {**doc, "queued": 0})
        assert news._row(rows, second)[1]["queued"] == 0
    assert w.run() == {} and not w.fetches


@pytest.mark.parametrize("mode", ["resume", "click", "disk_full"])
def test_publisher_transport_after_inbox_pause(w, monkeypatch, mode):
    first, second = pair(w)
    w.settings(first)
    assert w.run() == {"fetched": 1, "briefs_unconfigured": 1}
    focus = w.news(second, "refresh")["focus"]
    phone = Phone(w.data)
    phone.now = w.now
    calls, lifted = [], []
    inbox = worker.inbox

    def request(method, url, **kwargs):
        calls.append((url, storage._GUARD.locked()))
        return 503, b""

    def full(*args, **kw):
        raise OSError("private path")

    def late(data):
        keep = inbox(data)

        def deliver(*args):
            phone.hold()
            try:
                return keep(*args)
            finally:
                phone.lift()
                if mode == "click":
                    w.news(second, "refresh")
                lifted.append(True)
        return deliver

    monkeypatch.setattr(feeds, "collect_with_thumbnails", collect_with_thumbnails)
    monkeypatch.setattr(outbound_http, "request", request)
    monkeypatch.delenv("RUBY_NO_NETWORK", raising=False)
    monkeypatch.setattr(worker, "inbox", late)
    if mode == "disk_full":
        monkeypatch.setattr(news, "_cancel_locked", full)
        code, out = w.raw("--inbox")
        assert code == 1 and '"storage_error"' in out and "private path" not in out
        assert lifted == [True] and calls == []
        return
    assert w.run("--inbox") == {"briefs_failed": 1, "cancelled": 1}
    assert lifted == [True] and calls == []
    assert w.run("--inbox") == ({"failed": 1} if mode == "click" else {})
    urls = [source.url for source in feeds.SOURCES if focus in source.focuses]
    assert urls and calls == ([(url, False) for url in urls] if mode == "click" else [])
    assert w.run("--inbox") == {}
