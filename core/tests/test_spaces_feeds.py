"""Public tech news for a Space: ``ruby.spaces.feeds``. Every feed below is invented; nothing is fetched."""
from __future__ import annotations

import base64
import hashlib
import http.client
import io
import json
import socket
import threading
import time
from datetime import datetime, timezone
from email.utils import format_datetime
from html import escape

import pytest

from ruby import outbound_http
from ruby.spaces import feeds

NOW = int(datetime(2026, 12, 31, 12, 0, tzinfo=timezone.utc).timestamp())
HOUR = 3600
TC, VERGE = "https://techcrunch.com", "https://www.theverge.com"


def rfc(ts):
    return format_datetime(datetime.fromtimestamp(ts, timezone.utc))


def item(title="Invented headline", link=TC + "/2026/12/31/invented/", at=NOW - HOUR,
         summary="A short invented summary.", extra=""):
    """One RSS item; ``title`` and ``summary`` are HTML, escaped once for XML as publishers do."""
    return (f"<item><title>{escape(title)}</title><link>{escape(link)}</link><pubDate>{rfc(at)}</pubDate>"
            f"<description>{escape(summary)}</description>{extra}</item>")


def rss(*items, head=""):
    return (f'<?xml version="1.0" encoding="UTF-8"?>{head}<rss version="2.0"'
            f' xmlns:media="http://search.yahoo.com/mrss/" xmlns:content="http://purl.org/rss/1.0/modules/content/"'
            f' xmlns:atom="http://www.w3.org/2005/Atom">'
            f'<channel><title>Channel title</title><link>{TC}/</link>{"".join(items)}</channel></rss>').encode()


def atom(*entries):
    return ('<?xml version="1.0" encoding="UTF-8"?><feed xmlns="http://www.w3.org/2005/Atom"><title>Feed title</title>'
            + "".join(entries) + "</feed>").encode()


def entry(title="Atom headline", link=VERGE + "/news/123/atom-headline", when="2026-12-31T06:00:00-05:00",
          body='<summary type="html">Atom &lt;b&gt;summary&lt;/b&gt;.</summary>', kind="html"):
    return (f'<entry><title type="{kind}">{title}</title><link rel="replies" href="{VERGE}/replies/1"/>'
            f'<link rel="alternate" type="text/html" href="{link}"/><published>{when}</published>'
            f"<updated>2026-12-31T11:59:00Z</updated>{body}</entry>")


EMPTY = rss()


def source(focus="top", label="TechCrunch"):
    return next(s for s in feeds.SOURCES if focus in s.focuses and s.label == label)


def serve(pages, seen=None):
    """A fetch that answers from ``{url: bytes or exception}`` and an empty feed for every other source."""
    def fetch(url):
        if seen is not None:
            seen.append(url)
        page = pages.get(url, EMPTY)
        if isinstance(page, Exception):
            raise page
        return page
    return fetch


def one(body, label="TechCrunch"):
    return feeds.collect("top", NOW, fetch=serve({source(label=label).url: body}))


# ---------------------------------------------------------------- the stories

def test_rss_story_has_exactly_the_contract_shape():
    [story] = one(rss(item(link=TC + "/2026/12/31/invented/?utm_source=rss#more")))
    url = TC + "/2026/12/31/invented/"
    assert story == {
        "id": hashlib.sha256(url.rstrip("/").encode()).hexdigest(), "title": "Invented headline",
        "summary": "A short invented summary.", "category": "tech", "source": "TechCrunch", "url": url,
        "published": NOW - HOUR}
    assert feeds.validate_story(story) == story


def test_atom_story_uses_the_alternate_link_and_first_publication_time():
    [story] = one(atom(entry()), "The Verge")
    assert (story["title"], story["summary"], story["source"]) == ("Atom headline", "Atom summary.", "The Verge")
    assert story["url"] == VERGE + "/news/123/atom-headline"
    assert story["published"] == NOW - HOUR


def test_atom_plain_text_is_literal_and_content_stands_in_for_a_missing_summary():
    body = '<content type="html">&lt;p&gt;First.&lt;/p&gt;&lt;p&gt;Second.&lt;/p&gt;</content>'
    [story] = one(atom(entry(title="Using &lt;b&gt; tags", kind="text", body=body)), "The Verge")
    assert story["title"] == "Using ‹b› tags"
    assert story["summary"] == "First. Second."


def test_id_is_stable_across_tracking_edits_and_later_runs():
    first = one(rss(item(link=TC + "/a/story/?utm=1")))[0]
    later = one(rss(item(title="Edited headline", link=TC + "/a/story", at=NOW - 2 * HOUR)))[0]
    assert first["id"] == later["id"]


def test_newest_first_and_bounded():
    items = [item(f"Headline {n}", f"{TC}/s/{n}", NOW - n * 60) for n in range(60)]
    stories = one(rss(*reversed(items)))
    assert [s["title"] for s in stories] == [f"Headline {n}" for n in range(feeds.MAX_PER_SOURCE)]
    pages = {s.url: rss(*(item(f"{s.key} AI {n}", f"https://{s.host}/{s.key}/{n}") for n in range(60)))
             for s in feeds.SOURCES}
    for focus in feeds.FOCUSES:
        sources = sum(focus in s.focuses for s in feeds.SOURCES)
        assert len(feeds.collect(focus, NOW, fetch=serve(pages))) == min(feeds.MAX_STORIES,
                                                                       sources * feeds.MAX_PER_SOURCE)


def test_the_same_story_in_two_feeds_appears_once():
    ai, startups = [s for s in feeds.SOURCES if "ai_startups" in s.focuses and s.label == "TechCrunch"][:2]
    same, edited, copy = (item("Shared headline", TC + "/x/1"), item("Edited since", TC + "/x/1/?utm=2"),
                          item("Shared: headline!", TC + "/x/2"))
    stories = feeds.collect("ai_startups", NOW,
                            fetch=serve({ai.url: rss(same), startups.url: rss(edited, copy)}))
    assert [s["url"] for s in stories] == [TC + "/x/1"]


def test_headlines_in_other_scripts_are_not_mistaken_for_each_other():
    stories = one(rss(item("新しい電話", TC + "/x/1"), item("新しい計算機", TC + "/x/2"), item("!!!", TC + "/x/3"),
                      item("???", TC + "/x/4")))
    assert len(stories) == 4


@pytest.mark.parametrize("summary, shown", [
    ("Invented headline", ""),
    ("<p>Invented headline.</p>", ""),
    ("Invented headline - The part that is new.", "The part that is new."),
    ("Invented headline grabs attention.", "Invented headline grabs attention."),
    ("New part. The post <a href='#'>Invented headline</a> appeared first on TechCrunch.", "New part."),
    ("New part. © 2026 TechCrunch. All rights reserved. For personal use only.", "New part."),
    ("<p>New part.</p><p><a href='#'>Read the full story at The Verge.</a></p>", "New part."),
])
def test_summary_never_repeats_the_headline_or_boilerplate(summary, shown):
    assert one(rss(item(summary=summary)))[0]["summary"] == shown


def test_description_is_used_once_even_with_a_full_article_beside_it():
    extra = "<content:encoded>The whole article.</content:encoded><media:title>Photo title</media:title>" \
            "<media:description>Photo text</media:description>"
    [story] = one(rss(item(extra=extra)))
    assert (story["title"], story["summary"]) == ("Invented headline", "A short invented summary.")


def test_long_text_is_cut_at_a_word():
    [story] = one(rss(item("word " * 100, summary="longer " * 5000)))
    assert len(story["title"]) <= feeds.MAX_TITLE and story["title"].endswith("word…")
    assert len(story["summary"]) <= feeds.MAX_SUMMARY and story["summary"].endswith("longer…")


# ---------------------------------------------------------------- hostile or broken input

def test_markup_scripts_and_hidden_characters_never_survive():
    nasty = ("<script>steal()</script><style>x{}</style><img src=x onerror=alert(1)>Safe <b>bo</b>ld &amp;lt;i&amp;gt; "
             "te\u202ext\u200b<iframe src='//evil.example'>inner</iframe>")
    [story] = one(rss(item("<svg onload=x>Phones <$500 &#8217;til&nbsp;noon", summary=nasty)))
    assert story["title"] == "Phones ‹$500 ’til noon"
    assert story["summary"] == "Safe bold &lt;i&gt; text"


@pytest.mark.parametrize("link", [
    "http://techcrunch.com/a", "https://techcrunch.com.evil.example/a", "https://evil.example/a",
    "https://techcrunch.com@evil.example/a", "https://user:pw@techcrunch.com/a", "https://techcrunch.com:8443/a",
    "https://127.0.0.1/a", "https://sub.techcrunch.com/a", "javascript:alert(1)", "//techcrunch.com/a", "/a",
    "https://techcrunch.com/", "https://techcrunch.com/?p=123", "https://techcrunch.com/a/../b",
    "https://techcrunch.com/a//b", "https://techcrunch.com/a%2f..%2fb", "https://techcrunch.com\\@evil.example/a",
    "https://techcrunch.com/a b", "https://techcrunch.com/a\"b", "https://[::1/a", "https://www.theverge.com/a", "",
    "https://techcrunch.com/" + "a" * 600,
])
def test_a_link_outside_the_publisher_drops_only_that_story(link):
    stories = one(rss(item("Bad link", link), item("Good link", TC + "/good")))
    assert [s["title"] for s in stories] == ["Good link"]


@pytest.mark.parametrize("bad", [
    item(at=NOW - feeds.MAX_AGE - 1), item(at=NOW + feeds.MAX_SKEW + 1),
    f"<item><title>No date</title><link>{TC}/a</link></item>",
    f"<item><title>Bad date</title><link>{TC}/a</link><pubDate>yesterday</pubDate></item>",
    f"<item><title>Odd date</title><link>{TC}/a</link><pubDate>Mon, 01 Jan 0001 00:00:00 +2300</pubDate></item>",
    item(title="<b></b>"),
], ids=["stale", "future", "undated", "bad date", "overflow", "untitled"])
def test_stale_future_undated_or_untitled_items_are_dropped(bad):
    assert [s["title"] for s in one(rss(bad, item("Fresh", TC + "/fresh")))] == ["Fresh"]


def test_age_limits_are_inclusive_and_small_clock_skew_reads_as_now():
    stories = one(rss(item("Old", TC + "/old", NOW - feeds.MAX_AGE), item("Skewed", TC + "/new", NOW + feeds.MAX_SKEW)))
    assert [(s["title"], s["published"]) for s in stories] == [("Skewed", NOW), ("Old", NOW - feeds.MAX_AGE)]


BOMB = '<!DOCTYPE rss [<!ENTITY a "ha"><!ENTITY b "&a;&a;&a;">]>'
XXE = '<!DOCTYPE rss [<!ENTITY x SYSTEM "file:///etc/hosts">]>'
BROKEN = {
    "entities": rss(item(), head=BOMB), "external entity": rss(item(), head=XXE),
    "external dtd": rss(item(), head='<!DOCTYPE rss SYSTEM "https://evil.example/x.dtd">'),
    "utf-16 doctype": rss(item(), head=XXE).decode().replace("UTF-8", "UTF-16").encode("utf-16"),
    "undefined entity": rss("<item><title>&nope;</title></item>"),
    "html page": b"<html><body><item><title>x</title></item></body></html>",
    "truncated": rss(item())[:-20], "empty": b"", "not bytes": "text",
    "unknown encoding": b'<?xml version="1.0" encoding="x-nope"?><rss/>',
    "too deep": rss("<a>" * 100 + "</a>" * 100), "too many": rss("<a/>" * (feeds.MAX_ELEMENTS + 1)),
    "too large": rss(item()) + b" " * feeds.MAX_BYTES,
}


@pytest.mark.parametrize("body", BROKEN.values(), ids=BROKEN)
def test_an_unsafe_or_broken_feed_is_refused_whole(body):
    with pytest.raises(ValueError, match="^news_unavailable$"):
        feeds.read_source(source(), NOW, fetch=lambda url: body)


@pytest.mark.parametrize("part", ["<!--", "<![", "<a ", "</", "<p>", "&#", "The post ", "© 2026 ", "raises ",
                                  "Read story "])
def test_repetitive_text_stays_cheap(part):
    text = part * (15_000 // len(part))
    feed = rss(*(item(f"Headline {n}", f"{TC}/{n}", summary=text, extra=f"<category>{escape(text)}</category>")
                 for n in range(20)))
    started = time.monotonic()
    feeds.read_source(source(), NOW, fetch=lambda url: feed)
    assert time.monotonic() - started < 2


# ---------------------------------------------------------------- sources, failures and the network

def test_one_failed_source_leaves_the_others():
    pages = {source().url: OSError("private detail"), source(label="The Verge").url: atom(entry())}
    assert [s["source"] for s in feeds.collect("top", NOW, fetch=serve(pages))] == ["The Verge"]


@pytest.mark.parametrize("failure", [OSError("private detail"), http.client.IncompleteRead(b""), ValueError("detail")])
def test_no_working_source_is_one_fixed_code(failure):
    def fetch(url):
        raise failure
    with pytest.raises(ValueError) as caught:
        feeds.collect("top", NOW, fetch=fetch)
    assert caught.value.args == ("news_unavailable",)


def test_working_feeds_without_fresh_news_are_not_an_outage():
    with pytest.raises(ValueError, match="^news_empty$"):
        feeds.collect("top", NOW, fetch=serve({}))


@pytest.mark.parametrize("focus", ["", "all", None, [], "https://evil.example/feed"])
def test_unknown_focus_fetches_nothing(focus):
    seen = []
    with pytest.raises(ValueError, match="^news_focus$"):
        feeds.collect(focus, NOW, fetch=serve({}, seen))
    assert seen == []


def test_sources_are_fixed_https_publishers_and_each_focus_mixes_them():
    assert len({s.key for s in feeds.SOURCES}) == len({s.url for s in feeds.SOURCES}) == len(feeds.SOURCES)
    for s in feeds.SOURCES:
        assert outbound_http.origin(s.url)[0] == "https" and set(s.focuses) <= set(feeds.FOCUSES)
        assert s.category in feeds.CATEGORIES and feeds.HOSTS[s.label] == s.host
    for focus in feeds.FOCUSES:
        seen = []
        with pytest.raises(ValueError):
            feeds.collect(focus, NOW, fetch=serve({}, seen))
        assert seen == [s.url for s in feeds.SOURCES if focus in s.focuses]
        assert len({s.label for s in feeds.SOURCES if focus in s.focuses}) >= 2


def test_network_switch_refuses_before_any_request(monkeypatch):
    def never(*args, **kwargs):
        raise AssertionError("network used")
    monkeypatch.setenv("RUBY_NO_NETWORK", "1")
    monkeypatch.setattr(outbound_http, "request", never)
    monkeypatch.setattr(socket, "getaddrinfo", never)
    with pytest.raises(ValueError, match="^news_offline$"):
        feeds.collect("top", NOW)
    assert feeds.collect("top", NOW, fetch=serve({source().url: rss(item())}))


def test_default_fetch_sends_a_bare_bounded_request_and_never_redirects(monkeypatch):
    calls, hosts = [], {s.url: s.host for s in feeds.SOURCES}

    def request(method, url, **kw):
        calls.append((method, url, kw))
        return (200 if url == source().url else 302, rss(item(url, f"https://{hosts[url]}/a")))
    monkeypatch.setattr(outbound_http, "request", request)
    assert [s["title"] for s in feeds.collect("top", NOW)] == [source().url]
    assert [c[1] for c in calls] == [s.url for s in feeds.SOURCES if "top" in s.focuses]
    for method, _, kw in calls:
        assert method == "GET" and not kw.get("follow_redirects") and not kw.get("body")
        assert kw["max_bytes"] == feeds.MAX_BYTES + 1 and 0 < kw["timeout"] <= 15
        assert set(kw["headers"]) == {"Accept", "Accept-Encoding", "User-Agent"}


# ---------------------------------------------------------------- categories and validation

@pytest.mark.parametrize("title, category", [
    ("Invented Labs raises $20 million to build robots", "funding"), ("Example Co closes Series B", "funding"),
    ("Phone maker raises prices again", "gadgets"), ("A new AI model arrives", "ai"),
    ("The senator said nothing", "tech"), ("Startup founders gather", "startups"),
    ("Best laptop deals this week", "gadgets"), ("Browser update lands", "tech"),
])
def test_category_comes_from_the_headline(title, category):
    assert one(rss(item(title)))[0]["category"] == category


def test_category_falls_back_to_publisher_tags_then_the_feed():
    tagged = item("Plain headline", extra="<category>AI</category><category>Policy</category>")
    assert one(rss(tagged))[0]["category"] == "ai"
    ai = next(s for s in feeds.SOURCES if s.category == "ai")
    assert feeds.read_source(ai, NOW, fetch=lambda url: rss(item(link=f"https://{ai.host}/a")))[0]["category"] == "ai"


GOOD = {"id": "a" * 64, "title": "Title", "summary": "", "category": "ai", "source": "TechCrunch",
        "url": TC + "/a/story/", "published": NOW}


def test_validate_returns_a_copy():
    story = feeds.validate_story(GOOD)
    assert story == GOOD and story is not GOOD


@pytest.mark.parametrize("change", [
    {"id": "A" * 64}, {"id": "a" * 63}, {"id": "a" * 64 + "\n"}, {"id": 1}, {"title": ""}, {"title": " x"},
    {"title": "<b>x</b>"}, {"title": "x\u202e"}, {"title": "x" * 201}, {"title": None}, {"summary": "a\nb"},
    {"summary": "x" * 401}, {"category": "sport"}, {"category": []}, {"source": "Example"}, {"source": []},
    {"source": "The Verge"}, {"url": "http://techcrunch.com/a"}, {"url": TC + "/a?x=1"}, {"url": TC + "/a#b"},
    {"url": TC + "/a\n"}, {"url": None}, {"published": 0}, {"published": True}, {"published": 1.5},
    {"published": 10 ** 12}, {"extra": 1},
])
def test_validate_refuses_anything_else(change):
    with pytest.raises(ValueError, match="^news_story$"):
        feeds.validate_story({**GOOD, **change})


@pytest.mark.parametrize("story", [None, [], "x", {}, {k: v for k, v in GOOD.items() if k != "summary"}])
def test_validate_refuses_other_shapes(story):
    with pytest.raises(ValueError, match="^news_story$"):
        feeds.validate_story(story)


# ---------------------------------------------------------------- AI only

def ai_only(*items):
    """The titles kept for "ai_only" when one dedicated AI feed has ``items``."""
    page = {source("ai_only").url: rss(*items)}
    try:
        return [s["title"] for s in feeds.collect("ai_only", NOW, fetch=serve(page))]
    except ValueError as exc:
        assert str(exc) == "news_empty"
        return []


def tags(*names):
    return "".join(f"<category>{name}</category>" for name in names)


def test_ai_only_reads_nothing_but_the_dedicated_ai_feeds():
    seen = []
    story = item("A new AI model arrives")
    feeds.collect("ai_only", NOW, fetch=serve({source("ai_only").url: rss(story)}, seen))
    assert seen == ["https://techcrunch.com/category/artificial-intelligence/feed/",
                    "https://www.theverge.com/rss/ai-artificial-intelligence/index.xml"]


@pytest.mark.parametrize("title, summary, extra", [
    ("A new AI model arrives", "", ""), ("OpenAI changes its plans", "", ""), ("GPT-7 is here", "", ""),
    ("Mistral releases a new model", "The French startup grew.", tags("AI")),
    ("Perplexity launches Comet", "", tags("Startups")),
    ("A quiet launch", "The company trains large language models.", ""),
    ("Example Labs raises $20 million for AI chips", "", tags("Startups")),
    ("Example Labs raises $20 million", "It sells an AI assistant to hospitals.", tags("Venture")),
    ("Robotaxis reach a new city", "", tags("Transportation", "AI")),
])
def test_ai_only_keeps_stories_that_say_ai(title, summary, extra):
    assert ai_only(item(title, summary=summary, extra=extra)) == [title]


@pytest.mark.parametrize("title, summary, extra", [
    ("Robotaxis reach a new city", "", ""), ("Robotaxis reach a new city", "", tags("Transportation")),
    ("Example Foods raises $20 million", "Lunch, delivered.", tags("AI")),
    ("Founders gather in Paris", "A week of startup parties.", tags("AI")),
    ("Founders gather in Paris", "", tags("AI", "Venture")),
    ("Example Capital closes $950M fund", "Climate, fintech and AI founders.", tags("AI")),
    ("Officials SAID to email Ai Weiwei", "", ""),
])
def test_ai_only_drops_stories_without_evidence_and_broad_startup_funding(title, summary, extra):
    assert ai_only(item(title, summary=summary, extra=extra)) == []


def test_ai_only_filters_before_the_per_source_limit():
    other = [item(f"Plain {n}", f"{TC}/p/{n}", NOW - n) for n in range(feeds.MAX_PER_SOURCE)]
    assert ai_only(*other, item("An older AI story", at=NOW - HOUR)) == ["An older AI story"]


def test_ai_and_startups_still_keeps_everything():
    page = rss(item("Example Foods raises $20 million", extra=tags("AI")), item("Plain", TC + "/p"))
    stories = feeds.collect("ai_startups", NOW, fetch=serve({source("ai_startups").url: page}))
    assert {s["title"] for s in stories} == {"Example Foods raises $20 million", "Plain"}


# ---------------------------------------------------------------- pictures: which address is asked for

UPLOADS = TC + "/wp-content/uploads/"
PHOTO = UPLOADS + "2026/12/photo.jpg"


def media(url, attrs='medium="image"', name="content"):
    return f'<media:{name} url="{escape(url)}" {attrs}/>'


@pytest.fixture
def plain_codec(monkeypatch):
    """Pictures without Pillow: what was fetched comes back as the thumbnail."""
    monkeypatch.setattr(feeds, "_pillow", lambda: ("Image", "ImageOps"))
    monkeypatch.setattr(feeds, "_thumbnail", lambda body, pillow: body.decode())


def asked(page, label="TechCrunch"):
    """Every address besides the feeds that collecting ``page`` with pictures asks for."""
    seen = []
    stories, _ = feeds.collect_with_thumbnails("top", NOW, fetch=serve({source(label=label).url: page}, seen))
    assert stories == one(page, label)
    return [url for url in seen if url not in {s.url for s in feeds.SOURCES}]


@pytest.mark.parametrize("extra", [
    media(PHOTO), media(PHOTO, 'type="image/jpeg"'), media(PHOTO, "", "thumbnail"),
    f"<media:group>{media(PHOTO)}</media:group>", f'<enclosure url="{PHOTO}" type="image/jpeg" length="1"/>',
    media(PHOTO + "?w=1200&utm_source=rss#top"), media("https://ads.example/x.jpg") + media(PHOTO),
])
def test_a_declared_picture_on_the_publishers_host_is_asked_for_without_its_query(plain_codec, extra):
    assert asked(rss(item(extra=extra))) == [PHOTO]


def test_the_first_picture_in_the_storys_own_text_is_the_fallback(plain_codec):
    photo = "https://platform.theverge.com/wp-content/uploads/sites/2/2026/12/lead.jpg"
    html = f'<figure><img alt="" src="{photo}?quality=90&amp;strip=all" /></figure><p>Text.</p><img src="{photo}2.jpg">'
    body = f'<content type="html">{escape(html)}</content>'
    assert asked(atom(entry(body=body)), "The Verge") == [photo]
    pixel = f'<content type="html">{escape("<img src=https://t.example/p.png>" + html)}</content>'
    assert asked(atom(entry(body=pixel)), "The Verge") == []


@pytest.mark.parametrize("url", [
    PHOTO.replace("https", "http"), "https://evil.example/wp-content/uploads/a.jpg",
    "https://techcrunch.com.evil.example/wp-content/uploads/a.jpg", "//techcrunch.com/wp-content/uploads/a.jpg",
    "https://user:pw@techcrunch.com/wp-content/uploads/a.jpg", "https://techcrunch.com:8443/wp-content/uploads/a.jpg",
    "https://img.techcrunch.com/wp-content/uploads/a.jpg", "https://TechCrunch.com/wp-content/uploads/a.jpg",
    "https://127.0.0.1/wp-content/uploads/a.jpg", "https://[::1]/wp-content/uploads/a.jpg",
    "https://cdn.arstechnica.net/wp-content/uploads/a.jpg", TC + "/wp-admin/a.jpg", TC + "/a.jpg",
    UPLOADS + "../../a.jpg", UPLOADS + "./a.jpg", UPLOADS + "%2e%2e/a.jpg", UPLOADS + "/a.jpg", UPLOADS + "a%2fb.jpg",
    UPLOADS + "a\\b.jpg", UPLOADS + "a.svg", UPLOADS + "a.php", UPLOADS + "a.php/b.gif", UPLOADS, UPLOADS + "é.jpg",
    UPLOADS + "a" * 600 + ".jpg", PHOTO + "?" + "x" * 2000, "data:image/png;base64,AAAA", "file:///etc/hosts", "",
])
def test_any_other_picture_address_is_never_asked_for(plain_codec, url):
    html = f'<img src="{escape(url)}">'
    assert asked(rss(item(summary=html, extra=media(url) + media(url, "", "thumbnail")))) == []


@pytest.mark.parametrize("extra", [media(PHOTO, 'medium="video"'), media(PHOTO, 'type="video/mp4"'),
                                   f'<enclosure url="{PHOTO}" type="audio/mpeg"/>', f'<enclosure url="{PHOTO}"/>'])
def test_other_media_is_not_a_picture(plain_codec, extra):
    assert asked(rss(item(extra=extra))) == []


def test_every_picture_host_is_pinned_to_a_folder():
    assert feeds.IMAGE_HOSTS.keys() == feeds.HOSTS.keys()
    for host, path in (pin for pins in feeds.IMAGE_HOSTS.values() for pin in pins):
        assert outbound_http.origin(f"https://{host}{path}") == ("https", host, 443)
        assert path.startswith("/") and path.endswith("/") and path.count("/") >= 3


# ---------------------------------------------------------------- pictures: effort, failures and the network

def illustrated(count):
    return rss(*(item(f"Headline {n}", f"{TC}/s/{n}", NOW - n * 60, extra=media(f"{UPLOADS}{n}.jpg"))
                 for n in range(count)))


def test_the_newest_ten_get_one_request_each_and_no_address_comes_back(plain_codec):
    seen = []
    page = illustrated(12)
    fetch = serve({source().url: page, **{f"{UPLOADS}{n}.jpg": b"pixels" for n in range(12)}}, seen)
    stories, pictures = feeds.collect_with_thumbnails("top", NOW, fetch=fetch)
    assert list(pictures) == [s["id"] for s in stories[:10]] and set(pictures.values()) == {"pixels"}
    assert [url for url in seen if UPLOADS in url] == [f"{UPLOADS}{n}.jpg" for n in range(10)]
    assert UPLOADS not in json.dumps([stories, pictures])
    assert all(feeds.validate_story(s) == s for s in stories)


@pytest.mark.parametrize("failure", [OSError("private detail"), http.client.IncompleteRead(b""), ValueError("x"),
                                     MemoryError(), AssertionError()])
def test_a_failed_picture_costs_no_story_and_no_other_picture(plain_codec, failure, capfd):
    pages = {source().url: illustrated(3), UPLOADS + "0.jpg": failure,
             UPLOADS + "1.jpg": b"ok", UPLOADS + "2.jpg": b"ok"}
    stories, pictures = feeds.collect_with_thumbnails("top", NOW, fetch=serve(pages))
    assert [s["title"] for s in stories] == ["Headline 0", "Headline 1", "Headline 2"]
    assert list(pictures) == [s["id"] for s in stories[1:]]
    assert capfd.readouterr() == ("", "")


def test_failures_count_towards_the_request_limit(plain_codec):
    seen = []
    pages = {source().url: illustrated(12), **{f"{UPLOADS}{n}.jpg": OSError() for n in range(12)}}
    stories, pictures = feeds.collect_with_thumbnails("top", NOW, fetch=serve(pages, seen))
    assert (len(stories), pictures, sum(UPLOADS in url for url in seen)) == (12, {}, feeds.MAX_THUMBNAILS)


def test_a_stalled_picture_is_abandoned_and_finished_ones_are_kept(plain_codec, monkeypatch):
    monkeypatch.setattr(feeds, "IMAGE_BUDGET", 0.3)
    stall, seen = threading.Event(), []
    plain = serve({source().url: illustrated(3), UPLOADS + "0.jpg": b"ok"}, seen)

    def fetch(url):
        if url == UPLOADS + "1.jpg":
            stall.wait(10)
        return plain(url)
    started = time.monotonic()
    try:
        stories, pictures = feeds.collect_with_thumbnails("top", NOW, fetch=fetch)
        assert time.monotonic() - started < 5
        assert len(stories) == 3 and list(pictures) == [stories[0]["id"]]
    finally:
        stall.set()
    for thread in threading.enumerate():
        if thread.name == "ruby-news-pictures":
            thread.join(5)
    assert UPLOADS + "2.jpg" not in seen and len(pictures) == 1          # nothing more is started or added


def test_without_pillow_or_a_thread_there_are_stories_and_no_picture_requests(monkeypatch):
    seen = []
    fetch = serve({source().url: illustrated(2)}, seen)
    monkeypatch.setattr(feeds, "_pillow", lambda: None)
    stories, pictures = feeds.collect_with_thumbnails("top", NOW, fetch=fetch)
    assert (len(stories), pictures) == (2, {}) and not any(UPLOADS in url for url in seen)

    def refuse(self):
        raise RuntimeError("can't start new thread")
    monkeypatch.setattr(feeds, "_pillow", lambda: ("Image", "ImageOps"))
    monkeypatch.setattr(threading.Thread, "start", refuse)
    stories, pictures = feeds.collect_with_thumbnails("top", NOW, fetch=fetch)
    assert (len(stories), pictures) == (2, {})


def test_plain_collect_never_asks_for_a_picture(plain_codec):
    seen = []
    feeds.collect("top", NOW, fetch=serve({source().url: illustrated(2)}, seen))
    assert seen == [s.url for s in feeds.SOURCES if "top" in s.focuses]


def test_errors_are_those_of_collect(plain_codec):
    for focus, pages, code in (("all", {}, "news_focus"), ("top", {}, "news_empty"),
                               ("top", {s.url: OSError() for s in feeds.SOURCES}, "news_unavailable")):
        with pytest.raises(ValueError, match=f"^{code}$"):
            feeds.collect_with_thumbnails(focus, NOW, fetch=serve(pages))


def test_network_switch_also_covers_pictures(plain_codec, monkeypatch):
    def never(*args, **kwargs):
        raise AssertionError("network used")
    monkeypatch.setenv("RUBY_NO_NETWORK", "1")
    monkeypatch.setattr(outbound_http, "request", never)
    with pytest.raises(ValueError, match="^news_offline$"):
        feeds.collect_with_thumbnails("top", NOW)
    with pytest.raises(ValueError, match="^news_offline$"):
        feeds._fetch_image(PHOTO)


def test_default_picture_request_is_bare_bounded_and_never_redirects(plain_codec, monkeypatch):
    calls = []

    def request(method, url, **kw):
        calls.append((method, url, kw))
        if url == source().url:
            return 200, illustrated(2)
        return (200, b"ok") if url == UPLOADS + "0.jpg" else (302, b"elsewhere")
    monkeypatch.delenv("RUBY_NO_NETWORK", raising=False)
    monkeypatch.setattr(outbound_http, "request", request)
    stories, pictures = feeds.collect_with_thumbnails("top", NOW)
    assert pictures == {stories[0]["id"]: "ok"}
    images = [call for call in calls if UPLOADS in call[1]]
    assert len(images) == 2
    for method, _, kw in images:
        assert method == "GET" and not kw.get("follow_redirects") and not kw.get("body")
        assert kw["max_bytes"] == feeds.MAX_IMAGE_BYTES + 1 and 0 < kw["timeout"] <= 5
        assert set(kw["headers"]) == {"Accept", "Accept-Encoding", "User-Agent"}


# ---------------------------------------------------------------- pictures: the JPEG (skipped without Pillow)

def noise(width, height, mode="RGB"):
    from PIL import Image
    return Image.effect_noise((width, height), 120).convert(mode)


def encode(image, kind="JPEG", **options):
    out = io.BytesIO()
    image.save(out, kind, **options)
    return out.getvalue()


def thumb(body):
    """The thumbnail of ``body``, decoded again: ``(bytes, Pillow image)``."""
    Image = pytest.importorskip("PIL.Image")
    text = feeds._thumbnail(body, feeds._pillow())
    assert len(text) <= 16_000 and text.startswith("/9j/")
    raw = base64.b64decode(text, validate=True)
    assert base64.b64encode(raw).decode() == text and raw.endswith(b"\xff\xd9")
    image = Image.open(io.BytesIO(raw))
    image.load()
    assert (image.format, image.mode) == ("JPEG", "RGB")
    return raw, image


@pytest.mark.parametrize("kind, mode", [("JPEG", "RGB"), ("JPEG", "L"), ("JPEG", "CMYK"), ("PNG", "RGBA"), ("PNG", "P"),
                                        ("PNG", "1"), ("WEBP", "RGB")])
def test_even_noise_fits_the_limit_and_keeps_its_shape(kind, mode):
    pytest.importorskip("PIL")
    _, image = thumb(encode(noise(1600, 900, mode), kind))
    assert image.width <= 320 and image.height <= 240 and abs(image.width / image.height - 16 / 9) < 0.03


def test_an_ordinary_photo_stays_at_full_thumbnail_size():
    Image = pytest.importorskip("PIL.Image")
    _, image = thumb(encode(Image.linear_gradient("L").resize((1200, 800)).convert("RGB")))
    assert image.size == (320, 213)


def test_metadata_and_trailing_bytes_are_gone_and_orientation_is_applied():
    Image = pytest.importorskip("PIL.Image")
    exif = Image.Exif()
    exif[0x0112], exif[0x010E] = 6, "PRIVATE-DESCRIPTION"
    body = encode(noise(800, 400), exif=exif, comment=b"PRIVATE-COMMENT", icc_profile=b"PRIVATE-PROFILE") \
        + b"<script>PRIVATE-TAIL</script>"
    assert body.count(b"PRIVATE") == 4
    raw, image = thumb(body)
    assert b"PRIVATE" not in raw and b"script" not in raw
    assert not image.getexif() and image.info.keys() <= {"jfif", "jfif_version", "jfif_unit", "jfif_density"}
    assert image.height > image.width


def test_transparency_becomes_white():
    Image = pytest.importorskip("PIL.Image")
    _, image = thumb(encode(Image.new("RGBA", (200, 200), (255, 0, 0, 0)), "PNG"))
    assert min(image.getpixel((100, 100))) > 250


def refused_pictures():
    Image = pytest.importorskip("PIL.Image")
    small = encode(noise(200, 200))
    frames = [noise(100, 100), noise(100, 100)]
    return {
        "empty": b"", "text": b"<html>not found</html>", "svg": b"<svg xmlns='http://www.w3.org/2000/svg'/>",
        "not bytes": "text", "truncated": small[:len(small) // 2], "gif": encode(noise(200, 200, "P"), "GIF"),
        "bmp": encode(noise(200, 200), "BMP"), "tiff": encode(noise(200, 200), "TIFF"),
        "too large": small + b" " * feeds.MAX_IMAGE_BYTES, "pixel bomb": encode(Image.new("1", (4001, 4000)), "PNG"),
        "tracking pixel": encode(noise(1, 1), "PNG"), "banner": encode(noise(1000, 200)),
        "animated webp": encode(frames[0], "WEBP", save_all=True, append_images=frames[1:]),
        "animated png": encode(frames[0], "PNG", save_all=True, append_images=frames[1:]),
    }


def test_anything_but_one_reasonable_photo_is_refused():
    pillow, accepted = feeds._pillow(), []
    for name, body in refused_pictures().items():
        try:
            feeds._thumbnail(body, pillow)
            accepted.append(name)
        except (ValueError, OSError):
            pass
    assert accepted == []


def test_real_pictures_reach_their_stories_and_bad_ones_do_not():
    pytest.importorskip("PIL")
    pages = {source().url: illustrated(3), UPLOADS + "0.jpg": encode(noise(1152, 648)),
             UPLOADS + "1.jpg": b"broken", UPLOADS + "2.jpg": encode(noise(640, 480), "WEBP")}
    stories, pictures = feeds.collect_with_thumbnails("top", NOW, fetch=serve(pages))
    assert len(stories) == 3 and list(pictures) == [stories[0]["id"], stories[2]["id"]]
