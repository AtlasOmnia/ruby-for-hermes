"""The Tech News Space's own state and worker (``ruby.spaces.news``) on the real Spaces service, schema and storage.

``ruby.spaces.feeds`` and ``ruby.spaces.relevance`` are replaced by small stand-ins written from the shared contract, so
nothing here proves the real collector or the real matching. All headlines are invented and nothing is fetched or
sent."""
from __future__ import annotations

import base64
import copy
import hashlib
import json
import os
import signal
import sqlite3
import subprocess
import sys
import textwrap
import threading
import types
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from ruby.hands import authority
from ruby.spaces import news, service, storage, worker
from ruby.spaces.contract import Context

NOW = int(datetime(2027, 1, 15, 8, 0, tzinfo=timezone.utc).timestamp())       # 08:00 in the default zone
DAY = 86400
A, B = ["basic", "", "", "user-a"], ["basic", "", "", "user-b"]
FEED = {"focus", "daily", "brief", "zone", "version", "updated", "pending", "error", "stories", "saved", "interests",
        "zone_set", "highlights", "thumbnails"}
NEW = {"interests": [], "zone_set": False, "highlights": [], "thumbnails": {}}


def tech_news(focus="top"):
    return {"schema": "ruby-spaces/v1", "title": "Tech News",
            "fields": [{"key": "tech_news_" + focus, "label": "Coverage", "type": "text"}],
            "widgets": [{"type": "table", "title": "Headlines"}]}


def digest(identity):
    return hashlib.sha256(json.dumps(["session", *identity]).encode()).hexdigest()


def story(n=1, **kw):
    return {"id": hashlib.sha256(str(n).encode()).hexdigest(), "title": f"Headline {n}", "summary": f"Summary {n}",
            "category": "tech", "source": "Example Wire", "url": f"https://news.example.org/{n}", "published": NOW - n,
            **kw}


def jpeg(n=1, size=300):
    """Canonical base64 of something with a JPEG's first and last bytes; no real picture."""
    return base64.b64encode(b"\xff\xd8\xff\xe0" + bytes([n]) * (size - 6) + b"\xff\xd9").decode()


def highlights(stories, saved, interests):     # test-only double of relevance.highlights
    return [{"id": story["id"], "reason": f"You follow {interests[0]}"} for story in stories[:3]] if interests else []


def validate_story(doc):                       # test-only double of feeds.validate_story
    if not isinstance(doc, dict) or not str(doc.get("url", "")).startswith("https://news.example.org/"):
        raise ValueError("invalid_story")
    return dict(doc)


def refuses(code, call, *args, **kw):
    with pytest.raises(ValueError) as caught:
        call(*args, **kw)
    assert caught.value.args == (code,) and caught.value.__suppress_context__


class World:
    def __init__(self, data: Path):
        self.data, self.now, self.n, self.calls, self.sent = data, NOW, 0, [], []
        self.stories, self.pictures = [story(1), story(2), story(3)], {}

    def ctx(self, actor="desktop", caller="owner"):
        self.n += 1
        return Context(self.data, actor, caller, "s1", f"event-{self.n}", lambda: self.now)

    def ok(self, op, actor="desktop", **fields):
        out = service.handle(self.ctx(actor), {"op": op, **fields})
        assert out["ok"] is True, out
        return out

    def op(self, op, **fields):
        return self.ok(op, actor="operator", **fields)

    def do(self, kind, sid=None, **fields):
        if sid:
            fields |= {"id": sid, "rev": self.ok("show", id=sid)["space"]["rev"]}
        return self.ok("confirm", token=self.ok("preview", change={"kind": kind, **fields})["token"])["id"]

    def news(self, sid, action="read", *, actor="desktop", caller="owner", **fields):
        if action != "read":
            fields.setdefault("version", self.news(sid, actor=actor, caller=caller)["version"])
        if action == "settings":
            result = news.handle(self.ctx(actor, caller), dict(op="news", id=sid, action="settings_preview", **fields))
            action, fields = "settings_confirm", {"token": result["token"]}
        out = news.handle(self.ctx(actor, caller), {"op": "news", "id": sid, "action": action, **fields})
        assert set(out) == FEED
        return out

    def settings(self, sid, **kw):
        return self.news(sid, "settings", **{"focus": "top", "daily": True, "brief": False, "zone": "UTC", **kw})

    def collect(self, focus, now):
        self.calls.append((focus, now))
        if isinstance(self.stories, Exception):
            raise self.stories
        return copy.deepcopy(self.stories)

    def collect_with_thumbnails(self, focus, now):
        return self.collect(focus, now), dict(self.pictures) if type(self.pictures) is dict else self.pictures

    def deliver(self, sid, day, text):
        self.sent.append((sid, day, text))
        return True

    def run(self, **kw):
        counts = news.run_due(self.data, self.now, **{"collect": self.collect, **kw})
        return {key: value for key, value in counts.items() if value}

    def pictured(self, sid):
        """Fetch through the default collector, which also brings pictures."""
        self.news(sid, "refresh")
        assert self.run(collect=None) == {"fetched": 1}
        return self.news(sid)

    def edit(self, work):
        """Change the kept row behind the product's back."""
        conn = sqlite3.connect(self.db)
        doc = json.loads(conn.execute("SELECT doc FROM feeds").fetchone()[0])
        work(doc)
        conn.execute("UPDATE feeds SET doc = ?", (json.dumps(doc),))
        conn.commit()
        conn.close()

    @property
    def db(self):
        return self.data / "spaces" / "news" / "news.sqlite3"


@pytest.fixture
def w(tmp_path, monkeypatch):
    feeds = types.ModuleType("ruby.spaces.feeds")
    feeds.validate_story = validate_story
    monkeypatch.setitem(sys.modules, "ruby.spaces.feeds", feeds)
    relevance = types.ModuleType("ruby.spaces.relevance")
    relevance.highlights = highlights
    monkeypatch.setitem(sys.modules, "ruby.spaces.relevance", relevance)
    data = Path(os.path.realpath(tmp_path)) / "workspace"
    data.mkdir(mode=0o700)
    world = World(data)
    world.feeds, world.relevance = feeds, relevance
    feeds.collect_with_thumbnails = world.collect_with_thumbnails
    world.op("enable")
    return world


@pytest.fixture
def sid(w):
    return w.do("create", definition=tech_news())


def fetched(w, sid):
    w.news(sid, "refresh")
    assert w.run() == {"fetched": 1}
    return w.news(sid)


# ---------- reading ----------

@pytest.mark.parametrize("focus", news.FOCUSES)
def test_a_new_space_shows_defaults_and_nothing_is_stored_or_fetched(w, focus):
    sid = w.do("create", definition=tech_news(focus))
    assert w.news(sid) == {"focus": focus, "daily": False, "brief": False, "zone": "UTC", "version": 1, "updated": 0,
                           "pending": False, "error": "", "stories": [], "saved": [], **NEW}
    assert w.run(deliver=w.deliver) == {} and w.calls == [] and not w.db.parent.exists()


@pytest.mark.parametrize("change", [
    {"title": "Tech news"}, {"widgets": [{"type": "table", "title": "All"}]},
    {"fields": [{"key": "tech_news_other", "label": "Coverage", "type": "text"}]},
    {"fields": [{"key": "tech_news_top", "label": "Coverage", "type": "note"}]}])
def test_only_the_exact_marker_is_a_news_space(w, change):
    sid = w.do("create", definition={**tech_news(), **change})
    refuses("not_news", w.news, sid)
    refuses("not_news", w.news, sid, "refresh", version=1)
    assert not w.db.parent.exists()


@pytest.mark.parametrize("request_", [
    None, [], {}, {"op": "news"}, {"op": "news", "id": "spc_0123456789ab", "action": "fetch"},
    {"op": "news", "id": "spc_0123456789ab", "action": ["read"]},
    {"op": "show", "id": "spc_0123456789ab", "action": "read"},
    {"op": "news", "id": "spc_0123456789ab", "action": "read", "version": 1},
    {"op": "news", "id": "spc_0123456789ab", "action": "refresh"},
    {"op": "news", "id": "spc_0123456789ab", "action": "refresh", "version": True},
    {"op": "news", "id": "spc_0123456789ab", "action": "save", "version": 1, "story": "A" * 64},
    {"op": "news", "id": "spc_0123456789ab", "action": "settings_preview", "version": 1, "focus": "top", "daily": 1,
     "brief": False, "zone": "UTC"},
    {"op": "news", "id": "spc_0123456789ab", "action": "settings_preview", "version": 1, "focus": "all", "daily": True,
     "brief": False, "zone": "UTC"},
    {"op": "news", "id": "spc_0123456789ab", "action": "settings_preview", "version": 1, "focus": "top", "daily": True},
    {"op": "news", "id": "spc_0123456789ab", "action": "settings_preview", "version": 1, "focus": "top", "daily": True,
     "brief": False, "zone": "UTC", "interests": "iOS"},
    {"op": "news", "id": "spc_0123456789ab", "action": "settings_preview", "version": 1, "focus": "top", "daily": True,
     "brief": False, "zone": "UTC", "interests": [], "thumbnails": {}},
    {"op": "news", "id": "spc_0123456789ab", "action": "refresh", "version": 1, "interests": []}])
def test_malformed_requests_are_refused(w, request_):
    refuses("invalid_request", news.handle, w.ctx(), request_)


@pytest.mark.parametrize("zone", ["", "Mars/Olympus", "../etc/passwd", "/etc/localtime", "america/new_york", "EST5"])
def test_an_unknown_timezone_is_refused_and_changes_nothing(w, sid, zone):
    refuses("unknown_timezone", w.settings, sid, zone=zone)
    assert w.news(sid)["version"] == 1


def test_only_the_enrolled_account_and_the_desktop_may_ask(w, sid):
    refuses("not_enrolled", w.news, sid, actor="web", caller=digest(A))
    w.op("owner", identity=A)
    assert w.news(sid, actor="web", caller=digest(A))["version"] == 1
    refuses("not_enrolled", w.news, sid, actor="web", caller=digest(B))
    refuses("session_unverified", w.news, sid, actor="session")
    refuses("forbidden", w.news, sid, actor="operator")
    refuses("not_found", w.news, "spc_0123456789ab")


def test_access_lost_while_reading_withholds_the_feed(w, sid, monkeypatch):
    real = news._read
    monkeypatch.setattr(news, "_read", lambda *a: (real(*a), w.op("disable"))[0])
    refuses("disabled", w.news, sid)


# ---------- refresh, versions ----------

def test_refresh_only_queues_and_the_worker_fetches_once(w, sid):
    out = w.news(sid, "refresh")
    assert out["pending"] is True and out["version"] == 2 and out["stories"] == [] and w.calls == []
    assert w.run() == {"fetched": 1} and w.calls == [("top", NOW)]
    feed = w.news(sid)
    assert (feed["pending"], feed["updated"], feed["error"], feed["version"]) == (False, NOW, "", 3)
    assert feed["stories"] == w.stories
    assert w.run() == {} and len(w.calls) == 1


def test_every_change_needs_the_current_version(w, sid):
    feed = fetched(w, sid)
    for action, extra in (("refresh", {}), ("save", {"story": story(1)["id"]}), ("unsave", {"story": story(1)["id"]}),
                          ("settings", {"focus": "top", "daily": True, "brief": True, "zone": "UTC"})):
        for version in (feed["version"] - 1, feed["version"] + 1, 0, -1):
            refuses("stale", w.news, sid, action, version=version, **extra)
    assert w.news(sid) == feed


def test_simultaneous_changes_admit_exactly_one(w, sid):
    fetched(w, sid)
    version, gate, results = w.news(sid)["version"], threading.Barrier(6), []
    contexts = [w.ctx() for _ in range(6)]

    def save(ctx, n):
        gate.wait()
        try:
            results.append(news.handle(ctx, {"op": "news", "id": sid, "action": "save", "version": version,
                                             "story": story(n % 3 + 1)["id"]})["version"])
        except ValueError as exc:
            results.append(str(exc))
    threads = [threading.Thread(target=save, args=(ctx, n)) for n, ctx in enumerate(contexts)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert sorted(map(str, results)) == [str(version + 1)] + ["stale"] * 5
    assert len(w.news(sid)["saved"]) == 1


def test_a_queued_refresh_expires(w, sid):
    w.news(sid, "refresh")
    w.now += news.QUEUE_SECONDS
    feed = w.news(sid)
    assert feed["pending"] is False and feed["error"] == "refresh_expired"
    assert w.run() == {} and w.calls == []


# ---------- saved copies ----------

def test_saved_copies_outlive_refreshes_coverage_changes_and_a_reopen(w, sid):
    fetched(w, sid)
    w.news(sid, "save", story=story(2)["id"])
    w.stories = [story(8), story(2, title="Edited later")]
    feed = fetched(w, sid)
    assert feed["stories"] == w.stories and feed["saved"] == [story(2)]
    w.news(sid, "save", story=story(8)["id"])
    assert w.settings(sid, focus="gadgets", daily=False)["saved"] == [story(8), story(2)]
    assert w.news(sid, "unsave", story=story(2)["id"])["saved"] == [story(8)]


def test_saving_twice_keeps_one_copy_and_unknown_stories_are_refused(w, sid):
    fetched(w, sid)
    for _ in range(2):
        assert w.news(sid, "save", story=story(1)["id"])["saved"] == [story(1)]
    refuses("story_not_found", w.news, sid, "save", story=story(99)["id"])


def test_saved_copies_are_never_dropped_to_make_room(w, sid, monkeypatch):
    monkeypatch.setattr(news, "MAX_SAVED", 1)
    fetched(w, sid)
    w.news(sid, "save", story=story(1)["id"])
    refuses("saved_limit", w.news, sid, "save", story=story(2)["id"])
    assert w.news(sid)["saved"] == [story(1)]


def test_the_largest_feed_fits_one_response_and_pictures_give_way_to_text(w, monkeypatch):
    wide = "\U0001f600"                                                       # twelve bytes of ASCII JSON
    reasons = [{"id": story(n)["id"], "reason": wide * news.MAX_REASON} for n in range(news.MAX_HIGHLIGHTS)]
    monkeypatch.setattr(w.relevance, "highlights", lambda *a: reasons)

    def full(n):
        return story(n, summary="x" * (news.MAX_STORY - len(json.dumps(story(n, summary="")))))
    doc = {**news._FRESH, "interests": [wide * 48] * news.MAX_INTERESTS,
           "stories": [full(n) for n in range(news.MAX_STORIES)],
           "saved": [full(n + 100) for n in range(news.MAX_SAVED)],
           "thumbnails": {story(n)["id"]: jpeg(n, 12000) for n in range(news.MAX_THUMBNAILS)}}
    assert len(jpeg(1, 12000)) == news.MAX_THUMBNAIL and len(json.dumps(full(1))) == news.MAX_STORY
    feed = news._view(1, doc, "", NOW)
    assert len(feed["stories"]) + len(feed["saved"]) == 260 and len(feed["highlights"]) == news.MAX_HIGHLIGHTS
    assert 0 < len(feed["thumbnails"]) < news.MAX_THUMBNAILS
    feed["inbox"] = {"day": "2027-01-15", "kept": NOW, "text": "x" * worker.MAX_BRIEF}
    assert len(json.dumps({"ok": True, "result": feed})) < service.MAX_RESPONSE
    assert len(news._view(1, {**doc, "saved": []}, "", NOW)["thumbnails"]) == news.MAX_THUMBNAILS


# ---------- rows and pages from before interests, zone_set and thumbnails ----------

def old_row(w, **kw):
    def work(doc):
        for key in news._ADDED:
            del doc[key]
        doc.update(kw)
    w.edit(work)


@pytest.mark.parametrize("zone, daily, brief, chosen", [
    ("UTC", False, False, False), ("UTC", True, False, True), ("UTC", False, True, True),
    ("Europe/Paris", False, False, True)])
def test_an_older_row_keeps_everything_and_reading_it_changes_nothing(w, sid, zone, daily, brief, chosen):
    fetched(w, sid)
    w.settings(sid, zone=zone, daily=daily, brief=brief)
    before = w.news(sid, "save", story=story(2)["id"])
    old_row(w)
    raw = w.db.read_bytes()
    assert w.news(sid) == {**before, "interests": [], "zone_set": chosen}
    assert w.db.read_bytes() == raw
    after = w.news(sid, "unsave", story=story(2)["id"])
    assert after == {**before, "interests": [], "zone_set": chosen, "saved": [], "version": before["version"] + 1}


def test_an_older_daily_utc_schedule_still_runs_and_stays_a_choice_after_a_disable(w, sid):
    w.settings(sid)
    old_row(w)
    assert w.run() == {"fetched": 1}
    old_row(w)
    w.op("disable"), w.op("enable")
    feed = w.news(sid)
    assert (feed["daily"], feed["zone"], feed["zone_set"]) == (False, "UTC", True)


def test_a_row_with_only_some_of_the_new_keys_is_refused(w, sid):
    w.news(sid, "refresh")
    w.edit(lambda doc: doc.pop("zone_set"))
    refuses("store_corrupt", w.news, sid)


def test_an_older_page_keeps_the_interests_and_its_default_zone_is_no_choice(w, sid):
    assert w.settings(sid, daily=False)["zone_set"] is False
    assert w.settings(sid, daily=False, interests=["iOS"])["zone_set"] is True
    feed = w.settings(sid, daily=False, focus="gadgets")
    assert feed["interests"] == ["iOS"] and feed["zone_set"] is True


@pytest.mark.parametrize("kw", [{"daily": True}, {"brief": True}, {"zone": "Europe/Paris"}])
def test_a_schedule_or_another_zone_from_an_older_page_is_a_choice(w, sid, kw):
    assert w.settings(sid, **{"daily": False, **kw})["zone_set"] is True


# ---------- interests and highlights ----------

def test_interests_are_kept_tidied_and_cleared(w, sid):
    given = ["  local   models ", "iOS", "ios", "C++", "AT&T", "R & D", "Node.js", "AI/ML", "हिन्दी"]
    feed = w.settings(sid, interests=given)
    assert feed["interests"] == ["local models", "iOS", "C++", "AT&T", "R & D", "Node.js", "AI/ML", "हिन्दी"]
    assert w.news(sid)["interests"] == feed["interests"]
    assert w.settings(sid, interests=[])["interests"] == [] and w.news(sid)["highlights"] == []


@pytest.mark.parametrize("bad", [
    "x", "x" * 49, "", 7, None, ["iOS"], "https://example.org/a", "www.example", "example.com", "bit.ly/abc",
    "a@b.example", "/approve", "!rm", "--force", "rm -rf", "$HOME", "`id`", "MEDIA:x", "[[reply]]", "<b>iOS</b>", "a;b",
    "555-123-4567", "i\u200bOS", "i\u202eOS", "i\0OS", "sk-" + "aB3dE5fG7hJ9kL1mN3pQ5rS7"])
def test_links_commands_secrets_and_other_shapes_are_no_interest(w, sid, bad):
    w.settings(sid, interests=["Ruby"])
    before = w.news(sid)
    refuses("invalid_interests", w.settings, sid, interests=["iOS", bad])
    assert w.news(sid) == before


def test_at_most_eight_interests(w, sid):
    eight = [f"Topic {n}" for n in range(8)]
    assert w.settings(sid, interests=eight)["interests"] == eight
    refuses("invalid_interests", w.settings, sid, interests=[*eight, "Topic 9"])


@pytest.mark.parametrize("value", [["x"], ["y" * 49], [7], ["iOS"] * 9, "iOS"])
def test_altered_interests_are_refused(w, sid, value):
    w.settings(sid, interests=["iOS"])
    w.edit(lambda doc: doc.update(interests=value))
    refuses("store_corrupt", w.news, sid)


def test_highlights_come_from_the_page_the_saved_copies_and_the_interests(w, sid, monkeypatch):
    w.settings(sid, interests=["Ruby"])
    fetched(w, sid)
    w.news(sid, "save", story=story(2)["id"])
    seen = []
    monkeypatch.setattr(w.relevance, "highlights", lambda *a: (seen.append(copy.deepcopy(a)), highlights(*a))[1])
    assert w.news(sid)["highlights"] == [{"id": story(n)["id"], "reason": "You follow Ruby"} for n in (1, 2, 3)]
    assert seen == [(w.stories, [story(2)], ["Ruby"])]


def test_only_well_formed_highlights_of_headlines_on_the_page_are_shown(w, sid, monkeypatch):
    fetched(w, sid)
    good = [{"id": story(n)["id"], "reason": "r"} for n in (1, 2, 3)]
    bad = [{"id": story(9)["id"], "reason": "r"}, {**good[0], "reason": ""}, {**good[0], "reason": 1}, None,
           {**good[0], "reason": "x" * (news.MAX_REASON + 1)}, {**good[0], "extra": 1}]
    monkeypatch.setattr(w.relevance, "highlights", lambda *a: [*bad, *good, good[0]])
    assert w.news(sid)["highlights"] == good


def test_without_the_matching_module_the_page_still_opens_but_its_faults_are_not_hidden(w, sid, monkeypatch):
    w.settings(sid, interests=["Ruby"])
    fetched(w, sid)

    def broken(*a):
        raise RuntimeError("Ruby")
    monkeypatch.setattr(w.relevance, "highlights", broken)
    refuses("internal", w.news, sid)
    monkeypatch.setitem(sys.modules, "ruby.spaces.relevance", None)
    feed = w.news(sid)
    assert feed["highlights"] == [] and feed["stories"] == w.stories


def test_interests_reach_no_collector_brief_counter_or_log(w, sid, capfd, caplog):
    caplog.set_level(0)
    w.settings(sid, brief=True, interests=["Zebra project"])
    seen = []

    def both(*args, **kw):
        seen.append((args, kw))
        return w.stories, {}
    w.feeds.collect_with_thumbnails = both
    counts = news.run_due(w.data, w.now, deliver=w.deliver)
    assert seen == [(("top", NOW), {})] and counts["fetched"] == counts["briefs"] == 1
    assert "zebra" not in repr([counts, w.sent, caplog.text, capfd.readouterr()]).lower()


# ---------- pictures ----------

def test_pictures_come_with_the_default_collector_and_are_kept(w, sid):
    w.pictures = {story(1)["id"]: jpeg(1), story(3)["id"]: jpeg(3)}
    assert w.pictured(sid)["thumbnails"] == w.pictures and w.calls == [("top", NOW)]
    fetched(w, sid)                                                           # a collector without pictures
    assert w.news(sid)["thumbnails"] == w.pictures


BAD_PICTURES = [
    "", 7, None, [jpeg()], "data:image/jpeg;base64," + jpeg(), jpeg() + "\n", jpeg(size=301).rstrip("="), "é" * 8,
    jpeg(size=12001), base64.b64encode(b"<svg onload=x>").decode(), base64.b64encode(b"\xff\xd8\xff\xe0 cut").decode(),
    jpeg(size=301)[:-3] + "R=="]                                              # the same bytes, spelled differently


def test_the_last_bad_picture_differs_only_in_its_unused_bits():
    assert base64.b64decode(BAD_PICTURES[-1]) == base64.b64decode(jpeg(size=301)) and BAD_PICTURES[-1] != jpeg(size=301)


@pytest.mark.parametrize("bad", BAD_PICTURES)
def test_a_malformed_picture_is_dropped_and_its_story_stays(w, sid, bad):
    w.pictures = {story(1)["id"]: bad, story(2)["id"]: jpeg(2), story(9)["id"]: jpeg(9), "../x": jpeg(4)}
    feed = w.pictured(sid)
    assert feed["thumbnails"] == {story(2)["id"]: jpeg(2)} and feed["stories"] == w.stories
    w.edit(lambda doc: doc["thumbnails"].update({story(1)["id"]: bad, story(9)["id"]: jpeg(9)}))
    assert w.news(sid)["thumbnails"] == {story(2)["id"]: jpeg(2)}


@pytest.mark.parametrize("bad", [None, [], "x"])
def test_no_pictures_at_all_cost_no_story(w, sid, bad):
    w.pictures = bad
    feed = w.pictured(sid)
    assert feed["stories"] == w.stories and feed["thumbnails"] == {}


def test_at_most_ten_pictures_the_page_first_then_saved_copies(w, sid):
    w.pictures = {story(1)["id"]: jpeg(1)}
    w.pictured(sid)
    w.news(sid, "save", story=story(1)["id"])
    w.stories = [story(n) for n in range(2, 11)]
    w.pictures = {story(n)["id"]: jpeg(n) for n in range(2, 11)}
    assert set(w.pictured(sid)["thumbnails"]) == {story(n)["id"] for n in range(1, 11)}
    w.stories.append(story(11))
    w.pictures[story(11)["id"]] = jpeg(11)
    assert set(w.pictured(sid)["thumbnails"]) == {story(n)["id"] for n in range(2, 12)}


def test_pictures_go_when_their_story_is_no_longer_shown(w, sid):
    w.pictures = {story(n)["id"]: jpeg(n) for n in (1, 2)}
    w.pictured(sid)
    w.news(sid, "save", story=story(1)["id"])
    assert w.settings(sid, focus="ai_only")["thumbnails"] == {story(1)["id"]: jpeg(1)}
    assert w.news(sid, "unsave", story=story(1)["id"])["thumbnails"] == {}
    kept = []
    w.edit(lambda doc: kept.append(doc["thumbnails"]))
    assert kept == [{}]


# ---------- 07:00 local ----------

def at(zone, *when):
    return int(datetime(*when, tzinfo=ZoneInfo(zone)).timestamp())


@pytest.mark.parametrize("day", [(2027, 3, 13), (2027, 3, 14), (2027, 3, 15), (2027, 11, 6), (2027, 11, 7),
                                 (2027, 11, 8)])                 # clocks change on 14 March and 7 November
def test_the_daily_fetch_is_at_seven_on_the_wall_clock_once_a_day(w, sid, day):
    zone = "America/New_York"
    w.now = at(zone, *day, 0, 30)
    w.settings(sid, zone=zone)
    w.now = at(zone, *day, 6, 59, 59)
    assert w.run() == {}
    w.now = at(zone, *day, 7)
    assert w.run() == {"fetched": 1}
    w.now = at(zone, *day, 23, 59)
    assert w.run() == {}
    w.now = at(zone, *day[:2], day[2] + 1, 6, 59, 59)
    assert w.run() == {}
    w.now += 1
    assert w.run() == {"fetched": 1}


def test_turning_daily_on_after_seven_catches_up_the_same_day(w, sid):
    w.settings(sid)
    assert w.run() == {"fetched": 1}
    w.settings(sid, daily=False)
    w.now += DAY
    assert w.run() == {}


def test_a_refresh_after_seven_counts_as_that_mornings_fetch_but_one_before_does_not(w, sid):
    w.now = NOW - 2 * 3600
    w.settings(sid)
    fetched(w, sid)
    w.now = NOW
    assert w.run() == {"fetched": 1}
    w.now += DAY
    fetched(w, sid)
    assert w.run() == {}


def test_a_timestamp_from_a_wrong_clock_does_not_stop_daily_fetches(w, sid):
    w.settings(sid)
    w.now += 400 * DAY
    w.run()
    w.now = NOW + DAY
    assert w.run() == {"fetched": 1}


# ---------- failures ----------

@pytest.mark.parametrize("bad, code", [
    (ValueError("feed_unavailable"), "feed_unavailable"), (ValueError("https://private.example/x"), "fetch_failed"),
    (OSError("/Users/someone"), "fetch_failed"), ([], "no_stories"), ([{"url": "http://evil"}], "invalid_feed"),
    ([story(1, id="x")], "invalid_feed"), ([story(1, extra=1)], "invalid_feed"),
    ([story(1, summary="x" * news.MAX_STORY)], "invalid_feed")])
def test_a_failed_refresh_keeps_the_page_and_says_so(w, sid, bad, code):
    before = fetched(w, sid)
    w.stories = bad
    w.news(sid, "refresh")
    assert w.run() == {"failed": 1}
    feed = w.news(sid)
    assert (feed["error"], feed["pending"]) == (code, False)
    assert feed["stories"] == before["stories"] and feed["updated"] == before["updated"]
    assert w.run() == {} and w.news(sid, "refresh")["error"] == ""


def test_automatic_retries_back_off_and_a_click_does_not_wait(w, sid):
    w.settings(sid)
    w.stories = ValueError("feed_unavailable")
    waits, last = [], None
    for _ in range(7 * 12):
        if w.run():
            waits.append(w.now - last if last else 0)
            last = w.now
        w.now += 300
    assert waits == [0, 900, 1800, 3600, 7200, 7200]
    w.news(sid, "refresh")
    assert w.run() == {"failed": 1}


def test_bad_items_are_left_out_and_repeats_shown_once(w, sid):
    w.stories = [story(1), {"url": "javascript:x"}, story(1), *(story(n) for n in range(2, 100))]
    assert [s["id"] for s in fetched(w, sid)["stories"]] == [story(n)["id"] for n in range(1, news.MAX_STORIES + 1)]


def test_the_default_collector_is_the_feeds_module_and_its_absence_is_reported(w, sid, monkeypatch):
    w.news(sid, "refresh")
    assert w.run(collect=None) == {"fetched": 1} and w.news(sid)["stories"] == w.stories
    monkeypatch.setitem(sys.modules, "ruby.spaces.feeds", None)
    w.news(sid, "refresh")
    assert w.run(collect=None) == {"failed": 1} and w.news(sid)["error"] == "unavailable"


# ---------- access, archive, HOLD and STOP while work waits or runs ----------

def stop(w):
    (w.data / authority.STOP).write_text(json.dumps({"v": 1, "stop_id": "s" + os.urandom(8).hex(),
                                                     "at": "2027-01-15T08:00:00+00:00"}))


ENDINGS = {
    "disable": lambda w, sid: (w.op("disable"), w.op("enable")),
    "account": lambda w, sid: w.op("owner", identity=B),
    "archive": lambda w, sid: (w.do("archive", sid), w.do("restore", sid)),
    "stop": lambda w, sid: stop(w),
}


@pytest.mark.parametrize("how", ENDINGS)
def test_a_waiting_refresh_does_not_survive(w, sid, how):
    w.news(sid, "refresh")
    ENDINGS[how](w, sid)
    assert w.news(sid)["pending"] is False
    assert w.run() == {} and w.calls == []


@pytest.mark.parametrize("how", ENDINGS)
def test_a_fetch_that_was_running_is_dropped(w, sid, how):
    w.news(sid, "refresh")

    def collect(focus, now):
        ENDINGS[how](w, sid)
        return w.stories
    assert w.run(collect=collect) == {"discarded": 1}
    assert w.news(sid)["stories"] == [] and w.news(sid)["updated"] == 0


@pytest.mark.parametrize("during", [False, True])
def test_hold_ends_waiting_and_running_work_for_good(w, sid, during):
    hold = w.data / "HOLD"
    w.news(sid, "refresh")
    if during:
        assert w.run(collect=lambda focus, now: (hold.write_text("x"), w.stories)[1]) == {"cancelled": 1}
    else:
        hold.write_text("x")
        assert w.run() == {"cancelled": 1} and w.calls == []
    refuses("held", w.news, sid)
    assert w.run() == {}
    hold.unlink()
    feed = w.news(sid)
    assert (feed["pending"], feed["error"], feed["stories"]) == (False, "refresh_cancelled", [])
    assert w.run() == {}


def test_hold_on_a_disabled_store_is_quiet_and_still_ends_waiting_work(w, sid):
    w.news(sid, "refresh")
    w.op("disable")
    (w.data / "HOLD").write_text("x")
    assert w.run() == {"cancelled": 1} and w.run() == {}


def test_an_archived_space_is_readable_but_nothing_runs_or_changes(w, sid):
    w.settings(sid, brief=True)
    w.do("archive", sid)
    assert w.run(deliver=w.deliver) == {} and w.calls == []
    refuses("archived", w.news, sid, "refresh")
    w.do("restore", sid)
    assert w.run(deliver=w.deliver) == {"fetched": 1, "briefs": 1}


def test_disable_turns_daily_and_brief_off_until_they_are_chosen_again(w, sid):
    fetched(w, sid)
    w.settings(sid, brief=True)
    old = w.news(sid, "save", story=story(1)["id"])
    w.op("disable")
    assert w.run(deliver=w.deliver) == {}
    refuses("disabled", w.news, sid)
    w.op("enable")
    feed = w.news(sid)
    assert (feed["daily"], feed["brief"], feed["saved"]) == (False, False, [story(1)])
    refuses("stale", w.news, sid, "refresh", version=old["version"])
    w.now += DAY
    assert w.run(deliver=w.deliver) == {}
    w.settings(sid)
    assert w.run() == {"fetched": 1}


def test_another_account_sees_and_inherits_nothing(w, sid):
    w.op("owner", identity=A)
    web = {"actor": "web", "caller": digest(A)}
    w.news(sid, "settings", focus="gadgets", daily=True, brief=True, zone="Europe/Paris", interests=["Zebra"],
           **web)
    w.pictures = {story(1)["id"]: jpeg()}
    w.run(collect=None)
    old = w.news(sid, "save", story=story(1)["id"], **web)
    assert old["interests"] == ["Zebra"] and old["thumbnails"] == w.pictures
    w.op("owner", identity=B)
    for who in ({"actor": "web", "caller": digest(B)}, {}):
        feed = w.news(sid, **who)
        assert feed == {"focus": "top", "daily": False, "brief": False, "zone": "UTC", "version": old["version"] + 1,
                        "updated": 0, "pending": False, "error": "", "stories": [], "saved": [], **NEW}
    b = {"actor": "web", "caller": digest(B)}
    assert w.news(sid, "refresh", **b)["interests"] == []
    assert b"Zebra" not in w.db.read_bytes() and jpeg()[:40].encode() not in w.db.read_bytes()
    w.news(sid, "settings", focus="top", daily=False, brief=False, zone="UTC", **b)
    w.now += DAY
    assert w.run(deliver=w.deliver) == {} and w.sent == []
    refuses("not_enrolled", w.news, sid, **web)


def test_enrolling_the_first_account_keeps_what_the_desktop_saved(w, sid):
    fetched(w, sid)
    w.news(sid, "save", story=story(1)["id"])
    w.op("owner", identity=A)
    assert w.news(sid, actor="web", caller=digest(A))["saved"] == [story(1)]


def test_changing_coverage_or_turning_daily_off_drops_the_running_fetch(w, sid):
    for change in ({"focus": "gadgets"}, {"focus": "gadgets", "daily": False}):
        w.settings(sid, focus=w.news(sid)["focus"])

        def collect(focus, now):
            w.settings(sid, **change)
            return w.stories
        assert w.run(collect=collect) == {"discarded": 1}
        assert w.news(sid)["stories"] == []


def test_a_story_saved_during_a_fetch_is_kept(w, sid):
    fetched(w, sid)
    w.news(sid, "refresh")

    def collect(focus, now):
        w.news(sid, "save", story=story(3)["id"])
        return [story(9)]
    assert w.run(collect=collect) == {"fetched": 1}
    feed = w.news(sid)
    assert feed["stories"] == [story(9)] and feed["saved"] == [story(3)]


# ---------- two workers, crashes, damage ----------

def test_a_second_worker_leaves_a_running_fetch_alone(w, sid):
    w.news(sid, "refresh")
    inner = []

    def collect(focus, now):
        inner.append(w.run())
        return w.stories
    assert w.run(collect=collect) == {"fetched": 1}
    assert inner == [{}] and w.calls == []


def test_a_fetch_that_outlived_its_lease_is_dropped_even_if_nobody_took_over(w, sid, monkeypatch):
    clock = [0.0]
    monkeypatch.setattr(news.time, "monotonic", lambda: clock[0])
    w.news(sid, "refresh")

    def slow(focus, now):
        clock[0] += news.LEASE_SECONDS
        return w.stories
    assert w.run(collect=slow) == {"discarded": 1}
    assert w.news(sid)["stories"] == [] and w.news(sid)["pending"] is True
    assert w.run() == {"fetched": 1}


def test_a_late_worker_cannot_write_over_the_one_that_took_over(w, sid, monkeypatch):
    clock = [0.0]
    monkeypatch.setattr(news.time, "monotonic", lambda: clock[0])
    w.news(sid, "refresh")

    def killed(focus, now):                    # leaves its claim in place, as a worker that is still fetching does
        raise KeyboardInterrupt

    def slow(focus, now):
        clock[0] += news.LEASE_SECONDS
        w.now += news.LEASE_SECONDS
        with pytest.raises(KeyboardInterrupt):
            w.run(collect=killed)
        return w.stories
    assert w.run(collect=slow) == {"discarded": 1}
    assert w.news(sid)["stories"] == [] and w.run() == {}


CHILD = textwrap.dedent("""
    import json, os, sys, time, types
    from pathlib import Path
    from ruby.spaces import news
    feeds = types.ModuleType("ruby.spaces.feeds")
    feeds.validate_story = dict
    sys.modules["ruby.spaces.feeds"] = feeds
    data, now, mode, log, stories = Path(sys.argv[1]), int(sys.argv[2]), sys.argv[3], sys.argv[4], sys.argv[5]
    def note(text):
        fd = os.open(log, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
        os.write(fd, (text + "\\n").encode())
        os.close(fd)
    def collect(focus, at):
        note("fetch")
        if mode == "die-fetching":
            os.kill(os.getpid(), 9)
        time.sleep(0.3)
        return json.loads(stories)
    def deliver(sid, day, text):
        note("send")
        if mode == "die-sending":
            os.kill(os.getpid(), 9)
        return True
    keep = news._keep
    def torn(conn, sid, version, doc):
        if doc["stories"]:
            conn.execute("PRAGMA cache_size = 1")
            keep(conn, sid, version, {**doc, "error": "x" * 400000})
            os.kill(os.getpid(), 9)
        keep(conn, sid, version, doc)
    if mode == "die-writing":
        news._keep = torn
    print(json.dumps(news.run_due(data, now, collect=collect, deliver=deliver)))
""")


def child(w, mode, log):
    return subprocess.Popen([sys.executable, "-B", "-c", CHILD, str(w.data), str(w.now), mode, str(log),
                             json.dumps(w.stories)], cwd=Path(__file__).resolve().parents[1],
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)


def test_worker_processes_at_the_same_time_fetch_and_send_once(w, sid, tmp_path):
    w.settings(sid, brief=True)
    log = tmp_path / "log"
    workers = [child(w, "run", log) for _ in range(4)]
    outs = [p.communicate(timeout=60) for p in workers]
    assert [p.returncode for p in workers] == [0] * 4, outs
    counts = [json.loads(out) for out, _ in outs]
    assert sum(c["fetched"] for c in counts) == sum(c["briefs"] for c in counts) == 1
    assert sorted(log.read_text().split()) == ["fetch", "send"]


@pytest.mark.skipif(os.name != "posix", reason="SIGKILL")
def test_a_worker_that_died_fetching_blocks_only_until_its_lease_ends(w, sid, tmp_path):
    w.news(sid, "refresh")
    p = child(w, "die-fetching", tmp_path / "log")
    p.communicate(timeout=60)
    assert p.returncode == -signal.SIGKILL
    assert w.news(sid)["pending"] is True and w.run() == {}
    w.now += news.LEASE_SECONDS
    assert w.run() == {"fetched": 1}


@pytest.mark.skipif(os.name != "posix", reason="SIGKILL")
def test_a_worker_that_died_while_saving_leaves_the_last_complete_page(w, sid, tmp_path):
    w.news(sid, "refresh")
    p = child(w, "die-writing", tmp_path / "log")
    p.communicate(timeout=60)
    assert p.returncode == -signal.SIGKILL
    assert Path(f"{w.db}-journal").stat().st_size > 0
    feed = w.news(sid)
    assert (feed["pending"], feed["stories"], feed["error"], feed["version"]) == (True, [], "", 2)


def test_a_failed_commit_changes_nothing(w, sid, monkeypatch):
    before = w.news(sid, "refresh")
    real = storage._finish

    def full(conn, path, known):
        if path == w.db:
            raise sqlite3.OperationalError("disk full at /private/path")
        real(conn, path, known)
    with monkeypatch.context() as m:
        m.setattr(storage, "_finish", full)
        refuses("storage_error", w.settings, sid)
    assert w.news(sid) == before


@pytest.mark.skipif(os.name != "posix", reason="modes and links")
def test_unsafe_or_damaged_files_are_refused_and_left_alone(w, sid):
    w.news(sid, "refresh")
    good = w.db.read_bytes()
    assert w.db.stat().st_mode & 0o777 == 0o600 and w.db.parent.stat().st_mode & 0o777 == 0o700
    os.chmod(w.db, 0o644)
    refuses("unsafe_storage", w.news, sid)
    refuses("unsafe_storage", w.run)
    os.chmod(w.db, 0o600)
    w.db.write_bytes(b"not a database" * 100)
    refuses("store_corrupt", w.news, sid)
    away = w.db.with_name("elsewhere")
    away.write_bytes(good)
    w.db.unlink()
    w.db.symlink_to(away)
    refuses("unsafe_storage", w.news, sid, "refresh", version=2)
    assert away.read_bytes() == good


@pytest.mark.parametrize("sql, code", [
    ("UPDATE feeds SET doc = '[]'", "store_corrupt"),
    ("UPDATE feeds SET doc = json_set(doc, '$.daily', 1)", "store_corrupt"),
    ("UPDATE feeds SET doc = json_set(doc, '$.saved', json('[{\"id\":\"x\"}]'))", "store_corrupt"),
    ("PRAGMA user_version = 2", "unsupported_store"), ("CREATE TABLE more(x)", "unsupported_store")])
def test_altered_state_is_refused(w, sid, sql, code):
    w.news(sid, "refresh")
    conn = sqlite3.connect(w.db)
    conn.execute(sql)
    conn.commit()
    conn.close()
    refuses(code, w.news, sid)
    refuses(code, w.run)


def test_the_spaces_store_itself_is_untouched(w, sid):
    path = w.data / "spaces" / "state.sqlite3"
    before = path.read_bytes()
    w.settings(sid, brief=True)
    w.run(deliver=w.deliver)
    w.news(sid, "save", story=story(1)["id"])
    assert path.read_bytes() == before


@pytest.mark.parametrize("now", [0, -1, True, 1.5, None, 10 ** 15])
def test_the_worker_refuses_a_bad_clock(w, now):
    refuses("invalid_context", news.run_due, w.data, now)


def test_the_worker_does_nothing_before_spaces_is_enabled(tmp_path):
    data = Path(os.path.realpath(tmp_path)) / "new"
    data.mkdir(mode=0o700)
    assert not any(news.run_due(data, NOW).values()) and list(data.iterdir()) == []
    (data / "HOLD").write_text("x")
    assert not any(news.run_due(data, NOW).values()) and [p.name for p in data.iterdir()] == ["HOLD"]


# ---------- the morning brief ----------

def inbox(w, sid):
    return worker.read_brief(w.ctx(), sid)


def test_a_new_coverage_takes_the_old_brief_out_of_the_inbox_and_gets_its_own(w, sid):
    w.settings(sid, brief=True)
    assert w.run(deliver=worker.inbox(w.data)) == {"fetched": 1, "briefs": 1} and "Headline 1" in inbox(w, sid)["text"]
    w.settings(sid, brief=True, zone="Europe/Paris")
    assert inbox(w, sid) is not None                                         # the same coverage keeps it
    w.settings(sid, brief=True, focus="ai_only")
    assert inbox(w, sid) is None and not list((w.data / "spaces" / worker.DIR_NAME).iterdir())
    w.stories = [story(8)]
    assert w.run(deliver=worker.inbox(w.data)) == {"fetched": 1, "briefs": 1}
    assert w.calls[-1][0] == "ai_only" and "Headline 8" in inbox(w, sid)["text"]


def test_a_brief_on_its_way_while_the_coverage_changes_is_not_kept(w, sid):
    w.settings(sid, brief=True)

    def deliver(*a):
        w.settings(sid, brief=True, focus="ai_only")
        return worker.inbox(w.data)(*a)
    assert w.run(deliver=deliver) == {"fetched": 1, "briefs_failed": 1}
    assert inbox(w, sid) is None


@pytest.mark.skipif(os.name != "posix", reason="modes and links")
def test_an_unsafe_inbox_stops_the_change_of_coverage(w, sid):
    w.settings(sid, brief=True)
    w.run(deliver=worker.inbox(w.data))
    before = w.news(sid)
    os.chmod(w.data / "spaces" / worker.DIR_NAME, 0o755)
    refuses("unsafe_storage", w.settings, sid, focus="ai_only")
    assert w.news(sid) == before


def test_the_brief_is_its_own_choice_and_goes_out_once_a_day(w, sid):
    w.settings(sid)
    assert w.run(deliver=w.deliver) == {"fetched": 1} and w.sent == []
    w.settings(sid, brief=True)
    assert w.run(deliver=w.deliver) == {"briefs": 1}
    assert w.sent == [(sid, "2027-01-15", "Tech News, 2027-01-15\n- Headline 1 (Example Wire)\n"
                       "- Headline 2 (Example Wire)\n- Headline 3 (Example Wire)\n"
                       "Open Tech News in Ruby Spaces to read more.")]
    fetched(w, sid)
    assert w.run(deliver=w.deliver) == {}
    w.now += DAY
    assert w.run(deliver=w.deliver) == {"fetched": 1, "briefs": 1} and w.sent[1][1] == "2027-01-16"


def test_without_a_delivery_adapter_nothing_is_sent_or_used_up(w, sid):
    w.settings(sid, brief=True)
    assert w.run() == {"fetched": 1, "briefs_unconfigured": 1}
    assert w.run(deliver=w.deliver) == {"briefs": 1}


def test_the_brief_fetches_fresh_headlines_and_never_sends_late(w, sid):
    fetched(w, sid)
    w.settings(sid, daily=False, brief=True)
    w.now += DAY
    assert w.run(deliver=w.deliver) == {"fetched": 1, "briefs": 1} and len(w.calls) == 2
    assert len(w.sent) == 1 and w.run(deliver=w.deliver) == {}
    w.sent.clear()
    w.now = NOW + DAY + 4 * 3600
    w.news(sid, "refresh")
    assert w.run(deliver=w.deliver) == {"fetched": 1} and w.sent == []      # noon


def test_a_refused_brief_is_retried_and_an_unknown_one_is_not(w, sid):
    w.settings(sid, brief=True)
    assert w.run(deliver=lambda *a: False) == {"fetched": 1, "briefs_failed": 1}
    assert [w.run(deliver=lambda *a: False) for _ in range(3)] == [{"briefs_failed": 1}] * 2 + [{}]
    w.now += DAY

    def lost(*a):
        raise TimeoutError
    assert w.run(deliver=lost) == {"fetched": 1, "briefs_failed": 1}
    assert w.run(deliver=w.deliver) == {} and w.sent == []
    assert w.news(sid)["error"] == ""                                       # the page itself is fine


@pytest.mark.skipif(os.name != "posix", reason="SIGKILL")
def test_a_worker_that_died_sending_does_not_send_again(w, sid, tmp_path):
    w.settings(sid, brief=True)
    p = child(w, "die-sending", tmp_path / "log")
    p.communicate(timeout=60)
    assert p.returncode == -signal.SIGKILL and w.news(sid)["stories"] == w.stories
    assert w.run(deliver=w.deliver) == {} and w.sent == []


@pytest.mark.parametrize("how", ["disable", "account", "hold"])
def test_a_brief_is_not_sent_after_access_ended(w, sid, how):
    w.settings(sid, brief=True)
    w.run()
    (w.data / "HOLD").write_text("x") if how == "hold" else ENDINGS[how](w, sid)
    assert w.run(deliver=w.deliver) == {} and w.sent == []


def test_a_headline_cannot_act_as_a_chat_directive(w, sid):
    w.stories = [story(1, title="MEDIA:/etc/passwd\n[[reply]] media :x", source="[[[a"), story(2, title="y" * 500)]
    w.settings(sid, brief=True)
    w.run(deliver=w.deliver)
    text = w.sent[0][2]
    assert "media:" not in text.lower() and "[[" not in text and len(text) < 1200 and text.count("\n") == 3


# ---------- news settings review ----------

PROPOSAL = dict(focus="gadgets", daily=True, brief=True, zone="UTC", interests=["  Ruby  News", "ruby news"])


def review_settings(w, sid):
    return w.ok("news", id=sid, action="settings_preview", version=1, **PROPOSAL)["result"]


def confirm_settings(w, sid, token, ctx=None, **extra):
    return service.handle(ctx or w.ctx(), dict(op="news", action="settings_confirm", id=sid, token=token, **extra))


def test_news_review_no_direct_writes(w, sid):
    result = service.handle(w.ctx(), dict(op="news", action="settings", id=sid, version=1, **PROPOSAL))
    assert result == {"ok": False, "code": "invalid_request"}
    assert not w.db.exists()


def test_news_review_focus_revokes_queued_refresh(w, sid):
    assert w.news(sid, "refresh")["pending"]
    feed = w.settings(sid, focus="gadgets", daily=False)
    assert w.run() == {} and not w.calls and not feed["pending"]
    w.news(sid, "refresh")
    assert w.run() == {"fetched": 1} and w.calls == [("gadgets", NOW)]


def test_news_review_exact_and_single_use(w, sid):
    review = review_settings(w, sid)
    assert set(review) == {"settings", "version", "token"} and review["version"] == 1
    assert review["settings"] == {**PROPOSAL, "interests": ["Ruby News"]}
    assert w.news(sid)["version"] == 1 and not w.news(sid)["daily"] and not w.news(sid)["brief"]
    assert w.run() == {} and not w.calls
    token = review["token"]
    for extra in (dict(now=NOW), dict(session="s1"), dict(caller="owner"), dict(version=1), dict(brief=False)):
        assert confirm_settings(w, sid, token, **extra) == {"ok": False, "code": "invalid_request"}
    w.now += 119
    feed = confirm_settings(w, sid, token)["result"]
    assert {k: feed[k] for k in PROPOSAL} == review["settings"] and feed["version"] == 2
    assert confirm_settings(w, sid, token) == {"ok": False, "code": "already_applied"}
    assert w.news(sid)["version"] == 2


@pytest.mark.parametrize("how", [*ENDINGS, "session", "caller", "other_space", "version", "expired", "reenroll"])
def test_news_review_invalidated(w, sid, how):
    if how == "reenroll":
        w.op("owner", identity=A)
    token = review_settings(w, sid)["token"]
    ctx, target, code = w.ctx(), sid, "unknown_token"
    if how in ENDINGS:
        ENDINGS[how](w, sid)
        if how == "archive":
            code = "stale"
    elif how == "reenroll":
        w.op("owner", identity=None)
        w.op("owner", identity=A)
    elif how == "other_space":
        target = w.do("create", definition=tech_news())
    elif how == "version":
        w.news(sid, "refresh")
        code = "stale"
    elif how == "expired":
        w.now += 120
        code = "expired"
    else:
        ctx = replace(ctx, **{how: "other"})
    assert confirm_settings(w, target, token, ctx) == {"ok": False, "code": code}
    assert not confirm_settings(w, sid, token)["ok"]
    for key in {sid, target}:
        feed = w.news(key)
        assert not feed["daily"] and not feed["brief"]


@pytest.mark.parametrize("field", ["daily", "brief"])
def test_news_review_no_silent_switch_change(w, sid, field):
    w.news(sid, "refresh")
    review = w.ok("news", id=sid, action="settings_preview", version=2, focus="top", daily=False,
                  brief=False, zone="UTC", interests=["Ruby"])["result"]
    w.edit(lambda doc: doc.update({field: True}))  # even a restored feed with the same version
    assert confirm_settings(w, sid, review["token"]) == {"ok": False, "code": "stale"}
    assert w.news(sid)[field] and not w.news(sid)["interests"]


def test_news_review_concurrent(w, sid):
    token = review_settings(w, sid)["token"]
    barrier, outcomes = threading.Barrier(2), []

    def confirm(ctx):
        barrier.wait(timeout=10)
        outcomes.append(confirm_settings(w, sid, token, ctx).get("code", "saved"))

    threads = [threading.Thread(target=confirm, args=(w.ctx(),)) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=15)
    assert sorted(outcomes) == ["already_applied", "saved"] and w.news(sid)["version"] == 2


@pytest.mark.parametrize("after", [False, True])
def test_news_review_process_loss_at_store_commit(w, sid, after):
    token = review_settings(w, sid)["token"]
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
    assert w.news(sid)["daily"] is after
    assert confirm_settings(w, sid, token)["ok"] is not after
    assert w.news(sid)["version"] == 2 and not confirm_settings(w, sid, token)["ok"]
