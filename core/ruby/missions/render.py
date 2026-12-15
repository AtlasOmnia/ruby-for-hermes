"""Inert text rendering for mission packets (Beta 5 F).

Everything that reaches a packet passes through :func:`clean` (source values) and then :func:`md` (Markdown outputs)
or :func:`plain` (plain-text drafts). The result is inert UTF-8 text:

- no control, bidirectional-override or zero-width characters;
- no HTML: ``<`` and ``>`` become ``‹`` / ``›``, so a viewer cannot see a tag;
- no live links or embeds: URL schemes (``https:``, ``javascript:``, ``data:text`` ...) and ``www.`` are defanged
  (``https[:]//``, ``www[.]``); in Markdown the syntax characters of source text are backslash-escaped, so
  ``![x](...)``, ``[x](...)``, emphasis, tables and headings from a source render as literal text; in plain text the
  link / embed bracket pairs are split (``] (``, ``! [``).

Structure (headings, list markers, bold, table pipes, citation markers) is emitted only by this package's callers
through the helpers below, never copied from a source, and source text never starts a line. :func:`inert_issues` is
the structural check the research verifier (and any later consumer) runs on the final text. Pure functions; no I/O.
"""
from __future__ import annotations

import re
import unicodedata

MAX_VALUE = 600          # characters kept from one source value
MAX_OUTPUT = 64 * 1024   # characters in one rendered output

_INVISIBLE = re.compile("[\u200b-\u200f\u202a-\u202e\u2060-\u2069\ufeff\u00ad\u061c\u180e]")
_CONTROL = re.compile("[\u0000-\u001f\u007f-\u009f\u2028\u2029]")
_SCHEME = re.compile(r"(?i)\b(https?|ftp|file|javascript|vbscript|mailto|blob|wss?)(\s*):"
                     r"|\b(data|tel|sms)(\s*):(?=\S)")
_WWW = re.compile(r"(?i)\bwww\.")
_TAG = re.compile(r"</?[A-Za-z][^<>]{0,200}>")
_MD_SPECIAL = re.compile(r"([\\`*_{}\[\]()#!|~&])")


def clean(value: object, limit: int = MAX_VALUE) -> str:
    """One-line, NFC, invisible-free, whitespace-collapsed text, at most ``limit`` characters (``…`` marks a cut)."""
    text = unicodedata.normalize("NFC", str(value))
    text = text.replace("⟦", "[").replace("⟧", "]")   # citation markers are ours alone
    text = _INVISIBLE.sub("", text)
    text = _TAG.sub(" ", text)                         # markup inside a value is not content
    text = _CONTROL.sub(" ", text)
    text = " ".join(text.split())
    if len(text) > limit:
        text = text[: max(1, limit - 1)].rstrip() + "…"
    return text


def defang(text: str) -> str:
    """No angle brackets, no live URL scheme, no ``www.`` autolink."""
    text = text.replace("<", "‹").replace(">", "›")
    text = _SCHEME.sub(lambda m: f"{m.group(1) or m.group(3)}[:]", text)
    return _WWW.sub(lambda m: m.group(0)[:-1] + "[.]", text)


def plain(value: object, limit: int = MAX_VALUE) -> str:
    """Source-derived text for a plain-text draft."""
    text = defang(clean(value, limit))
    return re.sub(r"\]\s*\(", "] (", text).replace("![", "! [")


def md(value: object, limit: int = MAX_VALUE) -> str:
    """Source-derived text for a Markdown output: defanged and with Markdown syntax characters escaped."""
    return _MD_SPECIAL.sub(r"\\\1", defang(clean(value, limit)))


def locator(url: str) -> str:
    """A non-clickable locator for a citation: host and path without the scheme."""
    return md(url.split("://", 1)[-1], 160)


_LIVE = (
    (re.compile(r"(?<!\\)!\["), "image_embed"),
    (re.compile(r"(?<!\\)\]\("), "inline_link"),        # CommonMark allows no space between ] and (
    (re.compile(r"(?i)\b(https?|ftp|file|javascript|vbscript|mailto|blob|wss?)\s*:|\b(data|tel|sms)\s*:(?=\S)"),
     "url_scheme"),
    (re.compile(r"(?i)\bwww\.(?!\])"), "autolink"),
    (re.compile(r"[<>]"), "angle_bracket"),
)


def inert_issues(text: object) -> list[str]:
    """Empty when ``text`` is inert; otherwise the rule names it breaks (the caller refuses the output)."""
    if not isinstance(text, str) or not text.strip():
        return ["empty"]
    issues: list[str] = []
    if len(text) > MAX_OUTPUT:
        issues.append("too_long")
    if _INVISIBLE.search(text):
        issues.append("invisible_character")
    if _CONTROL.search(text.replace("\n", "")):
        issues.append("control_character")
    issues += [rule for pattern, rule in _LIVE if pattern.search(text)]
    return issues


def table(header: list[str], rows: list[list[str]]) -> str:
    """A Markdown table from already-escaped cells (``md`` escapes ``|``)."""
    out = ["| " + " | ".join(header) + " |", "| " + " | ".join("---" for _ in header) + " |"]
    out += ["| " + " | ".join(r) + " |" for r in rows]
    return "\n".join(out)


def cites(ids) -> str:
    """``⟦C1⟧⟦C4⟧``: citation markers. :func:`clean` maps ``⟦`` / ``⟧`` in source text to brackets, so a source can
    never forge a marker, and the markers are not Markdown link syntax."""
    return "".join(f"⟦{i}⟧" for i in dict.fromkeys(ids))


cites_plain = cites
