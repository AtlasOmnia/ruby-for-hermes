"""Mail body extraction for Ruby's in-memory snapshot (spec §4 decision, 2026-11-27).

``extract(emlx_bytes)`` parses an Apple Mail ``.emlx`` (byte-count line + RFC 822 message + plist) and
returns ``{"text", "attachments"}`` or ``None``. The text is cleaned for a bounded model record: HTML →
text (script/style/head and ``<blockquote>`` history dropped), quoted ``>`` lines removed, and everything
after a reply/forward header ("On … wrote:", "-----Original Message-----", Outlook "From:/Sent:"), a
signature separator ("-- ") or a mobile signature ("Sent from my …") is cut. Whitespace is collapsed.
Attachments are reported by file name and MIME type only; their content is never decoded.
The caller caps length and marks the record ``untrusted_content``; nothing here is persisted.
"""
from __future__ import annotations

import email
import email.policy
import re
from html.parser import HTMLParser

MAX_ATTACHMENTS = 10
_CUT = re.compile(
    r"^(on\b.{0,300}\bwrote:\s*$|-{2,}\s*original message\s*-{2,}|-{2,}\s*forwarded message\s*-{2,}|_{8,}\s*$|"
    r"from:\s.+\bsent:\s|sent from my\b|get outlook for\b|--\s*$)", re.I)
_SKIP_TAGS = {"script", "style", "head", "title", "blockquote"}
_BLOCK_TAGS = {"p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "table", "ul", "ol", "hr"}


class _Text(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out: list[str] = []
        self.skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in _SKIP_TAGS:
            self.skip += 1
        elif tag in _BLOCK_TAGS:
            self.out.append("\n")

    def handle_startendtag(self, tag, attrs):
        if tag in _BLOCK_TAGS:
            self.out.append("\n")

    def handle_endtag(self, tag):
        if tag in _SKIP_TAGS:
            self.skip = max(0, self.skip - 1)
        elif tag in _BLOCK_TAGS:
            self.out.append("\n")

    def handle_data(self, data):
        if not self.skip:
            self.out.append(data)


def html_to_text(html: str) -> str:
    p = _Text()
    try:
        p.feed(html)
        p.close()
    except Exception:  # noqa: BLE001 — malformed HTML degrades to what was parsed
        pass
    return "".join(p.out)


def clean_text(text: str) -> str:
    kept = []
    for raw in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        line = raw.strip()
        if _CUT.match(line) or (raw.rstrip("\n") == "-- "):
            break
        if line.startswith(">"):
            continue
        if line:
            kept.append(line)
    return " ".join(" ".join(kept).split())


def _message(data: bytes):
    if not data:
        return None
    nl = data.find(b"\n")
    head = data[:nl].strip() if nl > 0 else b""
    if not head.isdigit():
        return None
    raw = data[nl + 1: nl + 1 + int(head)]
    if not raw.strip():
        return None
    return email.message_from_bytes(raw, policy=email.policy.default)


def _content(part) -> str:
    try:
        return part.get_content()
    except Exception:  # noqa: BLE001 — unknown charset etc.
        payload = part.get_payload(decode=True) or b""
        return payload.decode("utf-8", errors="replace")


def extract(data: bytes) -> dict | None:
    try:
        msg = _message(data)
        if msg is None:
            return None
        attachments = []
        for part in msg.walk():
            if part.is_multipart():
                continue
            name = part.get_filename()
            if part.get_content_disposition() == "attachment" or (name and part.get_content_maintype() != "text"):
                if len(attachments) < MAX_ATTACHMENTS:
                    attachments.append({"name": " ".join(str(name or "unnamed").split())[:120],
                                        "type": part.get_content_type()})
        body = msg.get_body(preferencelist=("html", "plain"))
        if body is None:
            text = ""
        elif body.get_content_subtype() == "html":
            text = clean_text(html_to_text(_content(body)))
        else:
            text = clean_text(_content(body))
        return {"text": text, "attachments": attachments}
    except Exception:  # noqa: BLE001 — a bad message never breaks the collector
        return None
