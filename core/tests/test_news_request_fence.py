"""Exercise the worker and both production GET paths with invented offline responses."""
import threading
from types import SimpleNamespace

import pytest

from ruby import outbound_http
from ruby.spaces import feeds, news
from test_spaces_feeds import TC, UPLOADS, item, media, rss
from test_spaces_news import ENDINGS, NOW, World, tech_news


@pytest.mark.parametrize("change", [*ENDINGS, "hold", "expired", "replaced", "unchanged"])
@pytest.mark.parametrize("boundary", ["first_feed", "last_feed", "first_image"])
def test_each_get_requires_live_claim(tmp_path, monkeypatch, change, boundary):
    data = tmp_path.resolve() / "workspace"
    data.mkdir(mode=0o700)
    world = World(data)
    world.op("enable")
    sid = world.do("create", definition=tech_news())
    world.news(sid, "refresh")
    urls = [source.url for source in feeds.SOURCES if "top" in source.focuses]
    images = [UPLOADS + f"invented-{n}.jpg" for n in range(2)]
    page = rss(*(item(f"Story {n}", TC + f"/article/{n}", NOW - n, extra=media(url))
                 for n, url in enumerate(images)))
    trigger = {"first_feed": urls[0], "last_feed": urls[-1], "first_image": images[0]}[boundary]
    calls, completed = [], []
    elapsed = 0
    main = threading.current_thread()

    def request(method, url, **kwargs):
        nonlocal elapsed
        calls.append((method, url, threading.current_thread() is main))
        if url == trigger:
            if change in ENDINGS:
                ENDINGS[change](world, sid)  # includes real writes during I/O
            elif change == "hold":
                (data / "HOLD").write_text("x")
            elif change == "expired":
                elapsed = news.LEASE_SECONDS
            elif change == "replaced":
                world.edit(lambda doc: doc.update(claim="b" * 32))
            completed.append(change)
        return (200, page) if url == urls[0] else (503, b"")

    monkeypatch.setattr(news, "time", SimpleNamespace(monotonic=lambda: elapsed))
    monkeypatch.setattr(feeds, "_pillow", lambda: (None, None))  # 503: no decoder needed
    monkeypatch.setattr(outbound_http, "request", request)
    monkeypatch.delenv("RUBY_NO_NETWORK", raising=False)
    counts = news.run_due(data, NOW)
    assert completed == [change]
    expected = urls + images
    if change != "unchanged":
        expected = expected[:expected.index(trigger) + 1]
    assert calls == [("GET", url, url in urls) for url in expected]
    if change == "hold":
        assert counts["cancelled"] == 1
        (data / "HOLD").unlink()
    assert counts["fetched"] == int(change == "unchanged") and not counts["failed"]
    assert len(world.news(sid)["stories"]) == (2 if change == "unchanged" else 0)
