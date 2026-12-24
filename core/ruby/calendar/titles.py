"""Titles never come from requests. The public worker uses fixed titles, without a task token."""
from __future__ import annotations

import unicodedata
from typing import Callable
from . import protocol

Resolver = Callable[[str], "str | None"]


def sanitize_title(value):
    if not isinstance(value, str):
        return None
    text = " ".join("".join(" " if unicodedata.category(c) in ("Cc", "Zl", "Zp") else c
                            for c in value if unicodedata.category(c) != "Cf").split())
    return text[:100] or None


def title_for(block, origin_lane, resolver):
    if origin_lane == "work":
        return protocol.WORK_TITLE
    if resolver is None or protocol.TITLE_REF_RE.fullmatch(block["title_ref"]) is None:
        return "Ruby — focus block"
    try:
        return sanitize_title(resolver(block["title_ref"].split(":", 1)[1]))
    except Exception:
        return None
