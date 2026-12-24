"""Notes source contract ``ruby-notes/v1`` (issue #40): one set of rules for every notes app.

A notes app can connect when it provides the :data:`MINIMUM`:

=====================  ===================================================================================
``read_only``          Ruby never changes notes: the reader has no write path (tool readers: an allow-list).
``title_and_text``     each note's title and text (text ``None`` = that one note's body could not be read).
``modified``           when each note last changed (a time with a zone), so Ruby reads recent notes first.
``stable_id``          an id that stays the same, so an old note is never treated as new.
``folder``             a folder, notebook or label, so work and personal settings keep working. Optional:
                       a note without one counts as work (or is skipped when ``unmapped_lane`` is ``ignore``).
``no_notes_vs_failed`` a failed read raises :class:`~ruby.collectors.base.CollectorError`; ``[]`` means no notes.
=====================  ===================================================================================

A reader is any object with a :class:`Declaration` (``declaration``) and ``read(cfg, now) -> list[dict]``; each item
is ``{"id", "title", "text", "modified", "folder"}`` (``folder`` a name, a list of labels, or ``None``) plus an
optional ``"exported"`` date (``YYYY-MM-DD``) for a copy such as an export. :func:`collect` turns the items into the
same note records the Obsidian and Apple Notes readers make (``notes.make_record``): the same lanes, per-note and
per-snapshot limits, ``pointer_only`` for work notes, and the same persistence rule (title, folder and body are
dropped when the snapshot is stored). The snapshot source is ``notes_<kind>`` (:data:`SOURCE_RE`); every part of
Ruby that knows notes treats any such source as a note, so a new app needs only its reader.

Readers are found by kind: the built-in ones (:data:`BUILTIN`) are imported only when used, others are added with
:func:`register`. A malformed item fails the whole read (``bad_item``), so junk never looks like an empty notebook.

The two older readers are described by the same contract (:data:`OBSIDIAN`, :data:`APPLE`); their code is unchanged.
"""
from __future__ import annotations

import importlib
import re
from datetime import date, datetime
from typing import Callable, NamedTuple

from . import base, notes

CONTRACT = "ruby-notes/v1"
MINIMUM = ("read_only", "title_and_text", "modified", "stable_id", "folder", "no_notes_vs_failed")
KIND_RE = re.compile(r"[a-z][a-z0-9]{1,23}", re.ASCII)
SOURCE_RE = re.compile(r"notes_[a-z][a-z0-9]{1,23}", re.ASCII)   # kept literal in the modules that may not import this
MAX_ID = 512
MAX_LABELS = 20


class Declaration(NamedTuple):
    """How one app meets the :data:`MINIMUM` (plain words, shown in Controls and the docs)."""
    kind: str
    read_only: bool
    title_and_text: str
    modified: str
    stable_id: str
    folder: str | None          # None: the app has none, so every note counts as work
    no_notes_vs_failed: str


OBSIDIAN = Declaration(
    "obsidian", True, "file name and Markdown body", "file modification time", "path inside the vault",
    "folder inside the vault", "a missing or unreadable vault fails the read; an empty vault is no notes")
APPLE = Declaration(
    "apple", True, "note name and plain text (locked notes skipped)", "Notes modification date", "Notes note id",
    "account and folder", "a refused or failed Notes script fails the read; no notes is an empty list")


def missing(decl) -> list[str]:
    """Minimum items the declaration does not meet (empty = it meets the contract)."""
    if not isinstance(decl, Declaration):
        return list(MINIMUM)
    out = []
    if decl.read_only is not True:
        out.append("read_only")
    for name in ("title_and_text", "modified", "stable_id", "no_notes_vs_failed"):
        if not isinstance(getattr(decl, name), str) or not getattr(decl, name).strip():
            out.append(name)
    if decl.folder is not None and (not isinstance(decl.folder, str) or not decl.folder.strip()):
        out.append("folder")
    return out


def source_of(kind: str) -> str:
    return f"notes_{kind}"


def is_source(source) -> bool:
    return isinstance(source, str) and SOURCE_RE.fullmatch(source) is not None


# ---------------------------------------------------------------- reader registry

BUILTIN = {"notion": ("notes_mcp", "notion"), "evernote": ("notes_mcp", "evernote"), "keep": ("notes_keep", None),
           "keepworkspace": ("notes_keep_workspace", None)}
_registered: dict[str, Callable] = {}


def register(kind: str, factory: Callable) -> None:
    """Add a reader for ``kind`` (``factory()`` returns the reader). Built-in kinds cannot be replaced."""
    if not isinstance(kind, str) or not KIND_RE.fullmatch(kind) or kind in BUILTIN or kind in ("obsidian", "apple"):
        raise ValueError("notes kind not allowed")
    if not callable(factory):
        raise ValueError("notes reader factory must be callable")
    _registered[kind] = factory


def reader_for(kind: str):
    if kind in BUILTIN:
        module, name = BUILTIN[kind]
        mod = importlib.import_module(f"{__package__}.{module}")
        return mod.reader(name) if name else mod.reader()
    factory = _registered.get(kind)
    if factory is None:
        raise base.CollectorError("app_unknown")
    return factory()


# ---------------------------------------------------------------- items -> records

def _modified(value) -> datetime:
    if isinstance(value, datetime):
        mod = value
    elif isinstance(value, str):
        mod = datetime.fromisoformat(value.replace("Z", "+00:00"))
    else:
        raise ValueError
    if mod.tzinfo is None or mod.utcoffset() is None:
        raise ValueError
    return mod


def _folders(value) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, list) or len(value) > MAX_LABELS or not all(isinstance(x, str) for x in value):
        raise ValueError
    return [" ".join(x.split()) for x in value if x.strip()]


def _item(it) -> dict:
    if not isinstance(it, dict):
        raise ValueError
    ident, title, text = it.get("id"), it.get("title"), it.get("text")
    if not isinstance(ident, str) or not ident.strip() or len(ident) > MAX_ID:
        raise ValueError
    if not isinstance(title, str) or (text is not None and not isinstance(text, str)):
        raise ValueError
    exported = it.get("exported")
    if exported is not None and (not isinstance(exported, str) or date.fromisoformat(exported).isoformat() != exported):
        raise ValueError
    mod = _modified(it.get("modified"))
    return {"id": ident, "title": title, "text": text, "mod": mod, "mtime": mod.timestamp(),
            "folders": _folders(it.get("folder")), "exported": exported}


def lane_of(folders: list, cfg: dict) -> str:
    """Lane for a note's folders / labels: no folder -> work (``ignore`` when ``unmapped_lane`` is ``ignore``); any
    folder mapped to ``ignore`` -> ``ignore``; folders in different lanes -> the strictest lane."""
    unmapped = cfg.get("unmapped_lane", base.STRICT_LANE)
    if not folders:
        return base.IGNORE if unmapped == base.IGNORE else base.STRICT_LANE
    lanes = {base.resolve_lane([f], cfg.get("folders", {}), unmapped) for f in folders}
    if base.IGNORE in lanes:
        return base.IGNORE
    return lanes.pop() if len(lanes) == 1 else base.STRICT_LANE


def collect(kind: str, cfg: dict, now: datetime, *, reader=None) -> base.Result:
    """One read of the ``kind`` app as ``notes_<kind>`` records (see the module docstring); never raises."""
    source = source_of(kind) if isinstance(kind, str) and KIND_RE.fullmatch(kind) else "notes_app"

    def body() -> base.Result:
        base.admit(cfg)
        if source == "notes_app":
            raise base.CollectorError("app_unknown")
        app = reader if reader is not None else reader_for(kind)
        decl = getattr(app, "declaration", None)
        if missing(decl) or decl.kind != kind:
            raise base.CollectorError("contract_unmet")
        items = app.read(cfg, now)
        if not isinstance(items, list):
            raise base.CollectorError("bad_output")
        cands = []
        seen = set()
        for raw in items:
            try:
                it = _item(raw)
            except (ValueError, TypeError, OverflowError):
                raise base.CollectorError("bad_item") from None
            if it["id"] in seen:
                raise base.CollectorError("bad_item")
            seen.add(it["id"])
            lane = lane_of(it["folders"], cfg)
            if lane != base.IGNORE:
                cands.append({**it, "lane": lane})
        fetched = base.stamp(now)
        state = notes.budget(cfg)
        records = []
        for c in notes.select(cands, now, cfg):
            text = None if c["text"] is None else notes.strip_markdown(c["text"])
            rec = notes.make_record(source=source, kind=kind, key=c["id"], lane=c["lane"], title=c["title"],
                                    folder=" / ".join(c["folders"]) or None, modified=c["mod"], text=text,
                                    budget_state=state, cfg=cfg, fetched=fetched)
            if c["exported"]:
                rec["exported"] = c["exported"]   # a copy: the model sees the export date beside the note
            records.append(rec)
        records.sort(key=lambda r: r["ref"])
        return base.Result(records, base.coverage(source, True, None, len(records)))

    return base.guarded(source, body)


# ---------------------------------------------------------------- read-only tool fence

class ReadOnlyTools:
    """The only way a tool reader reaches its app: ``call(tool, arguments)`` runs ``tool`` only when it is on the
    reader's read-only allow-list; anything else raises ``tool_not_allowed`` before ``transport`` is touched."""

    def __init__(self, allowed, transport: Callable):
        self.allowed = frozenset(allowed)
        self._transport = transport

    def __call__(self, tool, arguments):
        if not isinstance(tool, str) or tool not in self.allowed:
            raise base.CollectorError("tool_not_allowed")
        if not isinstance(arguments, dict):
            raise base.CollectorError("arguments_invalid")
        return self._transport(tool, dict(arguments))
