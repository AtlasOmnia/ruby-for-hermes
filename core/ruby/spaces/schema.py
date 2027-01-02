"""Ruby Spaces definitions and row values: strict, pure checks (contract: docs/design/controls-spaces-v1.md).

Both functions return a fresh normalized copy or raise ``ValueError`` with one fixed code and never the offending text:
``invalid_definition``, ``invalid_values``, ``limit`` (too many, too long or too large) or ``secret``.
"""
from __future__ import annotations

import json
import re
import unicodedata
from datetime import date

from .. import secrets
from .contract import CONTRACT

FIELD_TYPES = ("text", "note", "number", "money", "date", "bool", "enum")
#: widget: (types its ``field`` may have, whether it needs one, types its ``group`` may have, whether it needs one)
WIDGETS = {
    "table": ((), False, (), False),
    "form": ((), False, (), False),
    "checklist": (("bool",), True, (), False),
    "note": (("note",), True, (), False),
    "board": (("enum",), True, (), False),
    "chart": (("number", "money"), True, ("text", "enum", "date"), False),
    "summary": (("number", "money"), False, (), False),
    "counter": (("number",), True, (), False),
    "progress": (("bool",), True, (), False),
    "quiz": (("text",), True, ("text",), True),
}
MAX_FIELDS, MAX_WIDGETS, MAX_OPTIONS = 24, 12, 50
MAX_TITLE, MAX_TEXT, MAX_NOTE = 100, 2000, 8000
MAX_DEFINITION, MAX_VALUES = 32 * 1024, 12 * 1024   # bytes of UTF-8 JSON
MAX_NUMBER = 2 ** 53 - 1   # the largest whole number JavaScript keeps exactly
#: Names that mean something to JavaScript objects or look like code; the builder adds ``_field`` to them.
RESERVED_KEYS = frozenset(
    "constructor prototype proto eval exec function script javascript html iframe style href src url import".split())

_KEY = re.compile(r"[a-z][a-z0-9_]{0,31}")
_DAY = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
_CONTROL = re.compile("[\u2028\u2029\u202a-\u202e\u2066-\u2069\U000e0000-\U000e007f]")   # line, direction and tag marks
_HIDDEN = re.compile("[\u00ad\u180e\u200b\u2060-\u2064\ufeff]")
_ACTIVE = re.compile(r"<[a-z/!?%]|[a-z][a-z0-9+.-]*://|\bwww\.|\b(?:javascript|vbscript)\s*:|\bdata:[a-z]+/|\{\{|\{%|\$\{",
                     re.I)


def _plain(text: str, lines: bool = False) -> bool:
    return not _CONTROL.search(text) and not any(
        unicodedata.category(c) in ("Cc", "Cs") and not (lines and c in "\n\r\t") for c in text)


def inert(text: str) -> bool:
    """Whether ``text`` may appear in a definition: no markup, address, template code or hidden characters."""
    return _plain(text) and not _HIDDEN.search(text) and not _ACTIVE.search(text)


def _bytes(doc: dict) -> int:
    return len(json.dumps(doc, ensure_ascii=False, separators=(",", ":")).encode())


def _wording(text) -> str:
    if type(text) is not str:
        raise ValueError("invalid_definition")
    text = text.strip()
    if len(text) > MAX_TITLE:
        raise ValueError("limit")
    if not text or not inert(text):
        raise ValueError("invalid_definition")
    if secrets.contains(text):
        raise ValueError("secret")
    return text


def _part(doc, required: set, optional: set = frozenset()) -> None:
    if type(doc) is not dict or not required <= doc.keys() <= required | optional:
        raise ValueError("invalid_definition")


def _several(items, most: int) -> list:
    if type(items) is not list:
        raise ValueError("invalid_definition")
    if not 1 <= len(items) <= most:
        raise ValueError("limit")
    return items


def _distinct(names: list) -> None:
    if len({name.casefold() for name in names}) != len(names):
        raise ValueError("invalid_definition")


def _field(raw) -> dict:
    _part(raw, {"key", "label", "type"}, {"options"})
    key, kind = raw["key"], raw["type"]
    if type(key) is not str or not _KEY.fullmatch(key) or key in RESERVED_KEYS or kind not in FIELD_TYPES:
        raise ValueError("invalid_definition")
    if (kind == "enum") != ("options" in raw) or raw.get("options") == []:
        raise ValueError("invalid_definition")
    out = {"key": key, "label": _wording(raw["label"]), "type": kind}
    if kind == "enum":
        out["options"] = [_wording(option) for option in _several(raw["options"], MAX_OPTIONS)]
        _distinct(out["options"])
    return out


def _widget(raw, types: dict) -> dict:
    _part(raw, {"type", "title"}, {"field", "group"})
    if type(raw["type"]) is not str or raw["type"] not in WIDGETS:
        raise ValueError("invalid_definition")
    out = {"type": raw["type"], "title": _wording(raw["title"])}
    field_types, field_needed, group_types, group_needed = WIDGETS[raw["type"]]
    for name, allowed, needed in (("field", field_types, field_needed), ("group", group_types, group_needed)):
        if name in raw:
            if type(raw[name]) is not str or types.get(raw[name]) not in allowed:
                raise ValueError("invalid_definition")
            out[name] = raw[name]
        elif needed:
            raise ValueError("invalid_definition")
    if "group" in out and out["group"] == out["field"]:
        raise ValueError("invalid_definition")
    return out


def validate(doc: dict) -> dict:
    """The definition as a fresh, normalized copy."""
    _part(doc, {"schema", "title", "fields", "widgets"})
    if doc["schema"] != CONTRACT:
        raise ValueError("invalid_definition")
    title = _wording(doc["title"])
    fields = [_field(raw) for raw in _several(doc["fields"], MAX_FIELDS)]
    _distinct([f["key"] for f in fields])
    _distinct([f["label"] for f in fields])
    types = {f["key"]: f["type"] for f in fields}
    widgets = [_widget(raw, types) for raw in _several(doc["widgets"], MAX_WIDGETS)]
    out = {"schema": CONTRACT, "title": title, "fields": fields, "widgets": widgets}
    if _bytes(out) > MAX_DEFINITION:
        raise ValueError("limit")
    return out


def _value(field: dict, value):
    kind = field["type"]
    if kind in ("text", "note"):
        if type(value) is not str or not _plain(value, lines=kind == "note"):
            raise ValueError("invalid_values")
        if len(value) > (MAX_NOTE if kind == "note" else MAX_TEXT):
            raise ValueError("limit")
        if secrets.contains(value) or secrets.contains(f"{field['label']}: {value}"):
            raise ValueError("secret")
        return value
    if kind == "bool":
        good = type(value) is bool
    elif kind == "money":
        good = type(value) is int and abs(value) <= MAX_NUMBER
    elif kind == "number":
        good = type(value) in (int, float) and abs(value) <= MAX_NUMBER   # false for NaN and infinities
    elif kind == "enum":
        good = type(value) is str and value in field["options"]
    else:
        good = type(value) is str and _DAY.fullmatch(value) is not None
        if good:
            try:
                date.fromisoformat(value)
            except ValueError:
                good = False
    if not good:
        raise ValueError("invalid_values")
    return value


def values(definition: dict, raw: dict, partial: bool = False) -> dict:
    """The row values as a fresh dict. Every field is optional. ``None`` means empty: a whole row leaves it out, a
    partial change keeps it, so the caller can clear the stored value."""
    fields = {f["key"]: f for f in validate(definition)["fields"]}
    if type(raw) is not dict or not raw.keys() <= fields.keys():
        raise ValueError("invalid_values")
    out = {}
    for key, value in raw.items():
        if value is not None:
            out[key] = _value(fields[key], value)
        elif partial:
            out[key] = None
    if _bytes(out) > MAX_VALUES:
        raise ValueError("limit")
    return out
