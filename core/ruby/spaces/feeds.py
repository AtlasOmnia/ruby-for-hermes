"""Public tech headlines for a Tech News Space, read from a fixed list of publishers' own RSS and Atom feeds.

:func:`collect` is the only entry point a caller needs. It takes no address and sends nothing about the owner: each
request is a bare GET of a URL in :data:`SOURCES`, without cookies, a referrer or a redirect. ``RUBY_NO_NETWORK=1``
refuses before a connection is opened, unless the caller passes its own ``fetch(url) -> bytes``.

A feed is untrusted input. One that is too large, too deep, not RSS 2.0 or Atom, or that has a document type (the only
way to declare an entity) is refused whole. A single item is left out when it has no headline or publication time, is
older than :data:`MAX_AGE`, or links anywhere but the publisher's own site. Text comes out plain: no markup, no hidden
characters, and ``<`` and ``>`` only as the look-alikes ``‹`` and ``›``. No model is called and nothing is stored.

:func:`collect_with_thumbnails` adds small pictures for some stories. An image address counts only when the feed gives
it for that story and it is on the publisher's own image host in :data:`IMAGE_HOSTS`; its query is dropped. Pillow, when
installed, decodes the picture and writes a new JPEG from the pixels alone. Without Pillow no image is requested. A
picture that is missing, refused, broken or late never costs a story, and no image address is returned.

Errors are ``ValueError`` with one fixed code: ``news_focus``, ``news_offline``, ``news_unavailable`` (no source could
be read), ``news_empty`` (sources were read, but have nothing recent) or ``news_story``.
"""
from __future__ import annotations

import base64
import hashlib
import http.client
import os
import re
import threading
import unicodedata
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from io import BytesIO
from typing import Callable, NamedTuple
from xml.parsers import expat

from .. import outbound_http
from .news import _request_guard

FOCUSES = ("top", "ai_only", "ai_startups", "gadgets")
CATEGORIES = ("ai", "startups", "tech", "gadgets", "funding")
#: publisher label: the one host its article links may use
HOSTS = {"TechCrunch": "techcrunch.com", "The Verge": "www.theverge.com", "Ars Technica": "arstechnica.com",
         "Engadget": "www.engadget.com"}
#: publisher label: the (host, start of path) its pictures may come from. s.yimg.com also serves other Yahoo sites.
IMAGE_HOSTS = {"TechCrunch": (("techcrunch.com", "/wp-content/uploads/"),),
               "The Verge": (("platform.theverge.com", "/wp-content/uploads/"),),
               "Ars Technica": (("cdn.arstechnica.net", "/wp-content/uploads/"),),
               "Engadget": (("s.yimg.com", "/os/creatr-uploaded-images/"),)}


class Source(NamedTuple):
    key: str
    label: str
    url: str
    category: str            # used when neither the headline nor the publisher's tags say more
    focuses: tuple[str, ...]

    @property
    def host(self) -> str:
        return HOSTS[self.label]


SOURCES = (
    Source("techcrunch", "TechCrunch", "https://techcrunch.com/feed/", "tech", ("top",)),
    Source("verge", "The Verge", "https://www.theverge.com/rss/index.xml", "tech", ("top",)),
    Source("ars", "Ars Technica", "https://feeds.arstechnica.com/arstechnica/index", "tech", ("top",)),
    Source("techcrunch-ai", "TechCrunch", "https://techcrunch.com/category/artificial-intelligence/feed/", "ai",
           ("ai_only", "ai_startups")),
    Source("techcrunch-startups", "TechCrunch", "https://techcrunch.com/category/startups/feed/", "startups",
           ("ai_startups",)),
    Source("techcrunch-venture", "TechCrunch", "https://techcrunch.com/category/venture/feed/", "funding",
           ("ai_startups",)),
    Source("verge-ai", "The Verge", "https://www.theverge.com/rss/ai-artificial-intelligence/index.xml", "ai",
           ("ai_only", "ai_startups")),
    Source("engadget", "Engadget", "https://www.engadget.com/rss.xml", "tech", ("gadgets",)),
    Source("verge-tech", "The Verge", "https://www.theverge.com/rss/tech/index.xml", "tech", ("gadgets",)),
    Source("ars-gadgets", "Ars Technica", "https://feeds.arstechnica.com/arstechnica/gadgets", "gadgets",
           ("gadgets",)),
)

MAX_BYTES = 2 * 1024 * 1024
MAX_ELEMENTS, MAX_DEPTH, MAX_ENTRIES = 20_000, 32, 100
MAX_PER_SOURCE, MAX_STORIES = 12, 30
MAX_TITLE, MAX_SUMMARY, MAX_URL = 200, 400, 500
MAX_HTML = 32 * 1024                    # of one title or summary; far more than is ever shown
MAX_AGE, MAX_SKEW = 3 * 86400, 3600     # seconds before and after ``now``
TIMEOUT = 10.0                          # seconds, per socket operation
_HEADERS = {"Accept": "application/rss+xml, application/atom+xml, application/xml, text/xml",
            "Accept-Encoding": "identity", "User-Agent": "Ruby-Spaces/1.0 (RSS reader)"}

MAX_THUMBNAILS = 10                     # also the most image requests one collection makes
MAX_THUMBNAIL = 16_000                  # base64 characters
MAX_IMAGE_BYTES, MAX_IMAGE_PIXELS = 3 * 1024 * 1024, 16_000_000
MIN_IMAGE_SIDE, MAX_IMAGE_RATIO = 64, 4                 # smaller or longer is a spacer or a banner, not a photo
IMAGE_TIMEOUT, IMAGE_BUDGET = 4.0, 20.0                 # seconds: per socket operation, and for all pictures together
_IMAGE_HEADERS = {**_HEADERS, "Accept": "image/jpeg, image/png, image/webp"}
_SIZES = ((320, 240), (240, 180), (160, 120))
_QUALITIES = (78, 64, 50, 36)

_ATOM = "http://www.w3.org/2005/Atom "  # expat joins namespace and name with the separator, a space
_FIELDS = frozenset("title link description summary content pubDate published updated category".split())
_MEDIA = frozenset("http://search.yahoo.com/mrss/ " + name for name in ("thumbnail", "content"))
_BLOCKS = frozenset("p br div li ul ol h1 h2 h3 h4 h5 h6 blockquote tr td hr".split())
_SKIPPED = frozenset("script style figure iframe".split())
# Percent escapes only for non-ASCII bytes, so an escaped slash, dot or control character can't pass.
_URL = re.compile(r"https://([a-z0-9.-]+)"
                  r"((?:/(?!\.{1,2}(?:[/?#]|$))(?:[A-Za-z0-9._~+,-]|%[89A-Fa-f][0-9A-Fa-f])+)+/?)(?:[?#]\S*)?")
_IMAGE_URL = re.compile(r"https://([a-z0-9.-]+)((?:/[A-Za-z0-9_][A-Za-z0-9._~-]*)*"
                        r"/[A-Za-z0-9_](?:[A-Za-z0-9_~-]*|[A-Za-z0-9._~-]*\.(?i:jpe?g|png|webp)))(?:[?#]\S*)?")
_BOILERPLATE = re.compile(
    r"\s*(?:The post .* appeared first on .*|© \d{4} .*All rights reserved.*"
    r"|(?:Read (?:the )?(?:full )?(?:story|article)|Continue reading)\b[^.]{0,60}\.?(?: Comments)?)$")
_FUNDING = re.compile(r"\b(?:raises?|raised|secures?|closes?|lands?)\b.*(?:[$€£]\s?\d|\b(?:million|billion)\b)"
                      r"|\bseries [a-h]\b|\b(?:seed|funding) round\b|\bventure (?:capital|fund)\b", re.I)
_AI = re.compile(r"\bA\.?I\b|(?i:\b(?:artificial intelligence|machine learning|llms?|chatbots?|openai|chatgpt|anthropic"
                 r"|deepmind)\b)")
# For "ai_only": more wording that can only mean AI, and the signs of a business story that merely sits in an AI feed.
_AI_MORE = re.compile(r"\b(?:xAI|GenAI|GPT-?\d\w*)\b"
                      r"|(?i:\b(?:perplexity|mistral|generative|language models?|neural net(?:work)?s?|deep learning)\b)")
_BUSINESS = re.compile(r"\b(?:start-?ups?|venture|fund(?:s|ed|ing|raising)?|investors?|valuations?)\b", re.I)
_TOPICS = (
    ("funding", _FUNDING), ("ai", _AI), ("startups", re.compile(r"\bstart-?ups?\b", re.I)),
    ("gadgets", re.compile(
        r"\b(?:gadgets?|(?:smart)?phones?|iphones?|ipads?|macbooks?|laptops?|tablets?|headphones|earbuds"
        r"|smartwatch(?:es)?|wearables?|cameras?|consoles?|tvs?|deals?)\b", re.I)))


def collect(focus: str, now: int, *, fetch: Callable[[str], bytes] | None = None) -> list[dict]:
    """Up to :data:`MAX_STORIES` recent stories for ``focus``, newest first. A source that fails is left out."""
    return [story for story, _ in _gather(focus, now, fetch)]


def collect_with_thumbnails(focus: str, now: int, *,
                            fetch: Callable[[str], bytes] | None = None) -> tuple[list[dict], dict[str, str]]:
    """What :func:`collect` returns, and ``{story id: base64 JPEG}`` for at most :data:`MAX_THUMBNAILS` of them, newest
    first. ``fetch``, when given, answers for feeds and pictures alike."""
    found = _gather(focus, now, fetch)
    return [story for story, _ in found], _thumbnails(found, fetch or _fetch_image)


def _gather(focus: str, now: int, fetch) -> list[tuple[dict, dict]]:
    """``(story, its feed entry)`` for each story of ``focus``."""
    if type(focus) is not str or focus not in FOCUSES:
        raise ValueError("news_focus")
    found, failure, read = [], None, False
    for source in SOURCES:
        if focus in source.focuses:
            try:
                found += _read(source, now, fetch, ai_only=focus == "ai_only")
                read = True
            except ValueError as exc:
                failure = exc
    if not read:
        raise failure
    seen, stories = set(), []
    for story, entry in found:
        headline = re.sub(r"[\W_]+", "", story["title"].casefold()) or story["id"]
        if story["id"] not in seen and headline not in seen:
            stories.append((story, entry))
        seen |= {story["id"], headline}
    if not stories:
        raise ValueError("news_empty")
    return sorted(stories, key=lambda s: (-s[0]["published"], s[0]["id"]))[:MAX_STORIES]


def read_source(source: Source, now: int, *, fetch: Callable[[str], bytes] | None = None) -> list[dict]:
    """The newest usable stories of one source, possibly none; ``news_unavailable`` when it can't be read."""
    return [story for story, _ in _read(source, now, fetch)]


def _read(source: Source, now: int, fetch, *, ai_only: bool = False) -> list[tuple[dict, dict]]:
    if fetch is None:
        if os.environ.get("RUBY_NO_NETWORK") == "1":
            raise ValueError("news_offline")
        fetch = _fetch
    _check_request(_request_guard.get())
    try:
        body = fetch(source.url)
        if type(body) is not bytes or len(body) > MAX_BYTES:
            raise ValueError
        entries = _entries(body)
    except (OSError, http.client.HTTPException, expat.ExpatError, ValueError, LookupError):
        raise ValueError("news_unavailable") from None
    stories = []
    for entry in entries:
        try:
            story = _story(entry, source, now)
        except (ValueError, OverflowError, AssertionError):    # html.parser asserts on some malformed declarations
            continue
        if not ai_only or _about_ai(story, _tags(entry)):
            stories.append((story, entry))
    return sorted(stories, key=lambda s: -s[0]["published"])[:MAX_PER_SOURCE]


def validate_story(story: dict) -> dict:
    """A copy of ``story`` if it has exactly the contract's fields, plain text and its publisher's own link."""
    text = ("id", "title", "summary", "category", "source", "url")
    if type(story) is not dict or story.keys() != {*text, "published"} or any(type(story[k]) is not str for k in text) \
            or type(story["published"]) is not int or not 0 < story["published"] < 253402300800 \
            or not re.fullmatch(r"[0-9a-f]{64}", story["id"]) or story["category"] not in CATEGORIES \
            or story["source"] not in HOSTS or _link(story["url"], HOSTS[story["source"]]) != story["url"] \
            or not 0 < len(story["title"]) <= MAX_TITLE or len(story["summary"]) > MAX_SUMMARY \
            or any(_plain(story[k]) != story[k] for k in ("title", "summary")):
        raise ValueError("news_story")
    return dict(story)


class _Cancelled(Exception):
    """Stop the batch, not an ordinary source or decoding failure."""


def _check_request(check):
    if check is not None:
        try:
            check()
        except Exception:  # noqa: BLE001 -- never expose a storage or policy error
            raise _Cancelled from None


def _fetch(url: str) -> bytes:
    status, body = outbound_http.request("GET", url, headers=dict(_HEADERS), timeout=TIMEOUT, max_bytes=MAX_BYTES + 1)
    if status != 200:
        raise ValueError
    return body


def _fetch_image(url: str) -> bytes:
    if os.environ.get("RUBY_NO_NETWORK") == "1":
        raise ValueError("news_offline")
    status, body = outbound_http.request("GET", url, headers=dict(_IMAGE_HEADERS), timeout=IMAGE_TIMEOUT,
                                         max_bytes=MAX_IMAGE_BYTES + 1)
    if status != 200:
        raise ValueError
    return body


# ---------------------------------------------------------------- XML

def _entries(body: bytes) -> list[dict]:
    """``{field: (is_html, text)}`` for each RSS item or Atom entry, from its direct children in the feed's own
    namespace. The first of a repeated field wins; categories are joined. ``image`` holds the addresses of the pictures
    declared anywhere in the entry, unchecked and separated by spaces."""
    entries: list[dict] = []
    prefix, entry, entry_depth, parts, depth, count = "", None, 0, None, 0, 0

    def refuse(*_):
        raise ValueError

    def start(name, attrs):
        nonlocal prefix, entry, entry_depth, parts, depth, count
        depth, count = depth + 1, count + 1
        if depth > MAX_DEPTH or count > MAX_ELEMENTS:
            refuse()
        if depth == 1:
            if name not in ("rss", _ATOM + "feed"):
                refuse()
            prefix = _ATOM if name != "rss" else ""
        elif entry is None:
            if name == (prefix + "entry" if prefix else "item") and len(entries) < MAX_ENTRIES:
                entry, entry_depth = {}, depth
        elif name in _MEDIA or (name == "enclosure" and not prefix):
            kind = attrs.get("type", "image/" if name != "enclosure" else "")
            if kind.startswith("image/") and attrs.get("medium", "image") == "image":
                entry.setdefault("image", (False, []))[1].append(attrs.get("url", "") + " ")
        elif depth == entry_depth + 1 and name.startswith(prefix):
            field = name[len(prefix):]
            if field not in _FIELDS or (prefix and field == "link" and attrs.get("rel", "alternate") != "alternate"):
                return
            if field == "category":
                parts = entry.setdefault(field, (False, []))[1]
                parts.append(" ; " + attrs.get("term", ""))
            elif field not in entry:
                parts = [attrs.get("href", "")] if prefix and field == "link" else []
                entry[field] = (not prefix or attrs.get("type") == "html", parts)

    def end(_name):
        nonlocal entry, parts, depth
        if entry is not None and depth == entry_depth:
            entries.append({field: (is_html, "".join(text)) for field, (is_html, text) in entry.items()})
            entry = None
        elif entry is not None and depth == entry_depth + 1:
            parts = None
        depth -= 1

    def characters(text):
        if parts is not None:
            parts.append(text)

    parser = expat.ParserCreate(namespace_separator=" ")
    parser.buffer_text = True
    parser.StartDoctypeDeclHandler = refuse
    parser.StartElementHandler, parser.EndElementHandler, parser.CharacterDataHandler = start, end, characters
    parser.Parse(body, True)
    return entries


# ---------------------------------------------------------------- one story

def _story(entry: dict, source: Source, now: int) -> dict:
    published = _published(entry)
    if not now - MAX_AGE <= published <= now + MAX_SKEW:
        raise ValueError
    url = _link(entry.get("link", (False, ""))[1].strip(), source.host)
    title = _shorten(_text(entry, "title"), MAX_TITLE)
    summary = _summary(_text(entry, "description") or _text(entry, "summary") or _text(entry, "content"), title)
    return validate_story({
        "id": hashlib.sha256(url.rstrip("/").encode()).hexdigest(), "title": title, "summary": summary,
        "category": _category(title, _tags(entry), source.category),
        "source": source.label, "url": url, "published": min(published, now)})


def _published(entry: dict) -> int:
    if "pubDate" in entry:
        when = parsedate_to_datetime(entry["pubDate"][1].strip())
        if when.tzinfo is None:            # RFC 5322: "-0000" is UTC without a known local zone
            when = when.replace(tzinfo=timezone.utc)
    else:
        when = datetime.fromisoformat((entry.get("published") or entry.get("updated") or (False, ""))[1].strip())
        if when.tzinfo is None:
            raise ValueError
    return int(when.timestamp())


def _link(link: str, host: str) -> str:
    """``link`` without its query and fragment, if it is an article address on exactly ``host``."""
    match = _URL.fullmatch(link)
    if not match or match[1] != host or len(match[1] + match[2]) + 8 > MAX_URL:
        raise ValueError("news_story")
    return "https://" + match[1] + match[2]


def _tags(entry: dict) -> str:
    return entry.get("category", (False, ""))[1][:1000]


def _about_ai(story: dict, tags: str) -> bool:
    """Whether the story itself says AI. The publisher's AI tag alone is not enough for a funding or startup story."""
    text = f'{story["title"]} {story["summary"]}'
    title = story["title"]
    if re.search(r"\b(?:funds?|venture capital)\b", title, re.I):
        return bool(_AI.search(title) or _AI_MORE.search(title))
    if _AI.search(text) or _AI_MORE.search(text):
        return True
    return bool(_AI.search(tags)) and not (_FUNDING.search(text) or _BUSINESS.search(f"{text} {tags}"))


def _category(title: str, tags: str, default: str) -> str:
    if _FUNDING.search(title):
        return "funding"
    if _AI.search(title):
        return "ai"
    if default == "tech":
        for text in (title, tags):
            for category, pattern in _TOPICS:
                if pattern.search(text):
                    return category
    return default


# ---------------------------------------------------------------- text

class _Html(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.skipping = 0

    def handle_starttag(self, tag, attrs):
        self.skipping += tag in _SKIPPED
        if tag in _BLOCKS:
            self.parts.append(" ")

    def handle_endtag(self, tag):
        self.skipping = max(0, self.skipping - (tag in _SKIPPED))
        if tag in _BLOCKS:
            self.parts.append(" ")

    def handle_data(self, data):
        if not self.skipping:
            self.parts.append(data)


def _raw(entry: dict, field: str) -> tuple[bool, str]:
    is_html, raw = entry.get(field, (False, ""))
    if len(raw) > MAX_HTML:
        raw = raw[:MAX_HTML]
        if raw.rfind("<") > raw.rfind(">"):       # don't leave half a tag
            raw = raw[:raw.rfind("<")]
    return is_html, raw


def _text(entry: dict, field: str) -> str:
    is_html, raw = _raw(entry, field)
    if is_html:
        parser = _Html()
        parser.feed(raw)
        parser.close()
        raw = "".join(parser.parts)
    return _plain(raw)


def _plain(text: str) -> str:
    text = " ".join(text.translate({ord("<"): "‹", ord(">"): "›"}).split())
    return " ".join("".join(c for c in text if unicodedata.category(c)[0] != "C").split())


def _summary(text: str, title: str) -> str:
    """``text`` without the publisher's closing line or a repeat of the headline."""
    text = _BOILERPLATE.sub("", text[:4 * MAX_SUMMARY])
    if text.casefold().startswith(title.casefold()):
        rest = text[len(title):]
        if not rest.strip(" .!?…"):
            return ""
        if re.match(r"\s*[.:|–—]\s|\s+-\s", rest):
            text = rest.lstrip(" .:|–—-")
    return _shorten(text, MAX_SUMMARY)


def _shorten(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    return (text[:limit - 1].rpartition(" ")[0] or text[:limit - 1]).rstrip(" ,;:-") + "…"


# ---------------------------------------------------------------- pictures

class _FirstImage(HTMLParser):
    url = None

    def handle_starttag(self, tag, attrs):
        if tag == "img" and self.url is None:
            self.url = dict(attrs).get("src") or ""


def _image(entry: dict, label: str) -> str | None:
    """The story's picture: one the feed declares for it, else the first in its own text. None unless it is on the
    publisher's image host; without its query and fragment."""
    urls = entry.get("image", (False, ""))[1].split()[:8]
    for field in ("description", "summary", "content"):
        is_html, raw = _raw(entry, field)
        if is_html:
            parser = _FirstImage()
            parser.feed(raw)
            parser.close()
            urls.append(parser.url or "")
    for url in urls:
        match = _IMAGE_URL.fullmatch(url) if len(url) <= 2 * MAX_URL else None
        if match and len(match[1] + match[2]) + 8 <= MAX_URL \
                and any(match[1] == host and match[2].startswith(path) for host, path in IMAGE_HOSTS[label]):
            return "https://" + match[1] + match[2]
    return None


def _pillow():
    """Pillow's ``(Image, ImageOps)``, or None where it is not installed."""
    try:
        from PIL import Image, ImageOps
    except Exception:  # noqa: BLE001 -- a damaged install means no pictures, not no news
        return None
    return Image, ImageOps


def _thumbnails(found: list, fetch: Callable[[str], bytes]) -> dict[str, str]:
    """Runs on a thread of its own, so a slow name lookup or a server that drips bytes can't hold the stories back:
    after :data:`IMAGE_BUDGET` seconds whatever is finished counts."""
    pillow = _pillow()
    if pillow is None:
        return {}
    out, ended = {}, threading.Event()
    check = _request_guard.get()  # new threads need not inherit context variables

    def work():
        tried = 0
        for story, entry in found:
            try:
                url = _image(entry, story["source"])
                if url is None:
                    continue
                if ended.is_set() or tried == MAX_THUMBNAILS:
                    return
                tried += 1
                _check_request(check)
                if ended.is_set():  # permission check may have waited on the store
                    return
                out[story["id"]] = _thumbnail(fetch(url), pillow)
            except _Cancelled:
                return
            except Exception:  # noqa: BLE001 -- a picture is optional, and its error may name an address
                continue

    try:
        thread = threading.Thread(target=work, name="ruby-news-pictures", daemon=True)
        thread.start()
        thread.join(IMAGE_BUDGET)
    except RuntimeError:                          # no thread to be had
        return {}
    ended.set()
    return out.copy()


def _thumbnail(body: bytes, pillow: tuple) -> str:
    """A small new JPEG of ``body``'s pixels, as base64, without its metadata, color profile or trailing data."""
    Image, ImageOps = pillow
    if type(body) is not bytes or len(body) > MAX_IMAGE_BYTES:
        raise ValueError
    with Image.open(BytesIO(body), formats=("JPEG", "PNG", "WEBP")) as image:
        width, height = image.size
        if min(width, height) < MIN_IMAGE_SIDE or width * height > MAX_IMAGE_PIXELS \
                or max(width, height) > MAX_IMAGE_RATIO * min(width, height) or getattr(image, "is_animated", False):
            raise ValueError
        image.draft("RGB", (2 * _SIZES[0][0], 2 * _SIZES[0][1]))       # a large JPEG is decoded at a smaller scale
        pixels = ImageOps.exif_transpose(image).convert("RGBA")
    for size in _SIZES:
        pixels.thumbnail(size)
        flat = Image.new("RGB", pixels.size, "white")
        flat.paste(pixels, mask=pixels.getchannel("A"))
        for quality in _QUALITIES:
            jpeg = BytesIO()
            flat.save(jpeg, "JPEG", quality=quality, optimize=True)
            text = base64.b64encode(jpeg.getvalue()).decode("ascii")
            if len(text) <= MAX_THUMBNAIL:
                return text
    raise ValueError
