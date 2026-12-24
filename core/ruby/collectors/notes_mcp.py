"""Notion and Evernote through their own MCP servers and Hermes' MCP sign-in (issue #40). Read-only.

Both apps run an official remote MCP server with a normal OAuth sign-in (no password ever reaches Ruby or Controls):
Notion ``https://mcp.notion.com/mcp``, Evernote ``https://mcp.evernote.com/mcp`` (beta; paid plans or a 30-day
trial). The user adds the server to the Ruby profile's Hermes settings (``mcp_servers.<server>``: that exact
``url``, ``auth: oauth``) and signs in once with ``hermes -p ruby mcp login <server>``. Ruby then reads with the
tokens Hermes keeps; it never starts a sign-in, follows a redirect or talks to any other address.

Read-only by construction: every call goes through :class:`~ruby.collectors.notes_contract.ReadOnlyTools` with the
app's :data:`App.read` allow-list, in this process and again in the worker that holds the connection, so a write tool
(:data:`App.write`, from each vendor's published tool list) can never be called. Tools the server lists are never
asked for or evaluated; the request names the tool directly.

What is read (each answer must carry the fields the contract needs, or the read fails ``bad_output``):

- Notion: ``notion-search`` for pages the user edited, newest first (``filters.edited_by_user_ids: ["me"]``,
  ``sort: "last_edited"``), then ``notion-fetch`` for each picked page. Notion allows that filter and sort only on
  Business and Enterprise plans; on other plans Notion drops them and says so (``notices``), and Ruby reports
  ``plan_unsupported`` instead of reading random pages. Folder: the page's location (its first ``path`` part).
- Evernote: ``search_notes`` with Evernote's search grammar (``updated:day-N``), then ``get_note`` for each picked
  note. Folder: the notebook.

The response field names are taken from the vendors' documentation and checked only against invented answers: the
live answer shape has not been tested. Anything unexpected fails closed (``bad_output``), never an empty list.
"""
from __future__ import annotations

import html
import json
import os
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, NamedTuple

from . import base, notes, notes_contract

_LIMIT = 4 * 1024 * 1024
_SERVER = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", re.ASCII)


class App(NamedTuple):
    kind: str
    url: str
    read: frozenset
    write: frozenset            # published write tools: listed so a test can prove none of them is reachable
    declaration: notes_contract.Declaration


NOTION = App(
    "notion", "https://mcp.notion.com/mcp", frozenset({"notion-search", "notion-fetch"}),
    frozenset({"notion-create-pages", "notion-update-page", "notion-move-pages", "notion-duplicate-page",
               "notion-delete-pages", "notion-restore-pages", "notion-restore-version", "notion-create-database",
               "notion-update-data-source", "notion-delete-databases", "notion-create-view", "notion-update-view",
               "notion-create-comment", "notion-update-comment", "notion-delete-comment",
               "notion-set-comment-reaction", "notion-set-discussion-resolved", "notion-create-suggested-edit",
               "notion-resolve-suggested-edit", "notion-create-attachment", "notion-create-file-upload",
               "notion-create-folder", "notion-update-folder", "notion-convert-page-to-skill",
               "notion-upload-skill", "notion-update-enabled-skills", "notion-calendar-create-events",
               "notion-calendar-update-events", "notion-calendar-cancel-events", "notion-spawn-session",
               "notion-send-message-to-session", "notion-stop-session"}),
    notes_contract.Declaration("notion", True, "page title and page text", "time the page was last edited",
                               "Notion page id", "where the page sits (its first parent)",
                               "a refused sign-in, an unsupported plan or an unexpected answer fails the read"))
EVERNOTE = App(
    "evernote", "https://mcp.evernote.com/mcp", frozenset({"search_notes", "get_note"}),
    frozenset({"create_note", "edit_note", "delete_note", "restore_note", "move_notes", "update_note_tags",
               "create_notebook", "rename_notebook", "move_notebook", "create_space", "create_tag", "edit_tag",
               "create_task", "update_task", "delete_task", "start_attachment_upload", "finalize_attachment"}),
    notes_contract.Declaration("evernote", True, "note title and note text", "time the note was last updated",
                               "Evernote note id", "notebook",
                               "a refused sign-in or an unexpected answer fails the read"))
APPS = {"notion": NOTION, "evernote": EVERNOTE}


# ---------------------------------------------------------------- answer helpers (tolerant names, strict meaning)

def _first(doc: dict, *names):
    for name in names:
        if isinstance(doc, dict) and doc.get(name) not in (None, ""):
            return doc[name]
    return None


def _when(value) -> datetime | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):   # epoch milliseconds (Evernote)
        try:
            return datetime.fromtimestamp(value / 1000, timezone.utc)
        except (ValueError, OverflowError, OSError):
            return None
    if isinstance(value, str):
        try:
            mod = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
        return mod if mod.tzinfo is not None else None
    return None


_TAG = re.compile(r"<[^>]{0,2000}>")


def _plain(value) -> str | None:
    if not isinstance(value, str):
        return None
    if "<" in value and ">" in value:   # ENML / HTML
        value = html.unescape(_TAG.sub(" ", value))
    return value


def _rows(doc, *keys) -> list:
    rows = _first(doc, *keys) if isinstance(doc, dict) else doc
    if not isinstance(rows, list):
        raise base.CollectorError("bad_output")
    return rows


def _pick(rows: list, now: datetime, cfg: dict) -> list:
    return notes.select(rows, now, cfg)


def _notion(call: Callable, cfg: dict, now: datetime) -> list[dict]:
    found = call("notion-search", {"query": "", "query_type": "internal",
                                   "filters": {"edited_by_user_ids": ["me"]}, "sort": "last_edited"})
    if not isinstance(found, dict):
        raise base.CollectorError("bad_output")
    if found.get("notices"):
        raise base.CollectorError("plan_unsupported")
    rows = []
    for r in _rows(found, "results"):
        if not isinstance(r, dict) or r.get("type", "page") != "page":
            continue
        ident = _first(r, "id")
        mod = _when(_first(r, "last_edited_time", "lastEditedTime", "timestamp"))
        if not isinstance(ident, str) or mod is None:
            raise base.CollectorError("bad_output")
        path = r.get("path")
        folder = path[0] if isinstance(path, list) and path and isinstance(path[0], str) else (
            path.split("/")[0].strip() if isinstance(path, str) and path.strip() else None)
        rows.append({"id": ident, "title": str(_first(r, "title") or ""), "modified": mod, "mtime": mod.timestamp(),
                     "folder": folder})
    items = []
    for r in _pick(rows, now, cfg):
        page = call("notion-fetch", {"id": r["id"]})
        text = _first(page, "text", "content", "markdown") if isinstance(page, dict) else None
        items.append({**{k: r[k] for k in ("id", "title", "modified", "folder")}, "text": _plain(text)})
    return items


def _evernote(call: Callable, cfg: dict, now: datetime) -> list[dict]:
    days = max(1, int(-(-float(cfg.get("since_h", 24)) // 24)))
    found = call("search_notes", {"query": f"updated:day-{days}"})
    rows = []
    for r in _rows(found, "notes", "results"):
        if not isinstance(r, dict):
            raise base.CollectorError("bad_output")
        ident = _first(r, "guid", "id", "noteGuid")
        mod = _when(_first(r, "updated", "updatedAt", "updated_at"))
        if not isinstance(ident, str) or mod is None:
            raise base.CollectorError("bad_output")
        book = _first(r, "notebookName", "notebook_name", "notebook")
        book = _first(book, "name") if isinstance(book, dict) else book
        rows.append({"id": ident, "title": str(_first(r, "title") or ""), "modified": mod, "mtime": mod.timestamp(),
                     "folder": book if isinstance(book, str) else None})
    items = []
    for r in _pick(rows, now, cfg):
        note = call("get_note", {"guid": r["id"]})
        text = _first(note, "content", "text", "body", "markdown") if isinstance(note, dict) else None
        items.append({**{k: r[k] for k in ("id", "title", "modified", "folder")}, "text": _plain(text)})
    return items


READS = {"notion": _notion, "evernote": _evernote}


def read_items(kind: str, transport: Callable, cfg: dict, now: datetime) -> list[dict]:
    """The app's read through the read-only fence (``transport(tool, arguments) -> dict`` is never given anything
    else)."""
    app = APPS[kind]
    return READS[kind](notes_contract.ReadOnlyTools(app.read, transport), cfg, now)


class McpNotes:
    """Contract reader. ``transport`` (tests) replaces the Hermes MCP worker."""

    def __init__(self, kind: str, transport: Callable | None = None):
        self.app = APPS[kind]
        self.declaration = self.app.declaration
        self._transport = transport

    def read(self, cfg: dict, now: datetime) -> list[dict]:
        if self._transport is not None:
            return read_items(self.app.kind, self._transport, cfg, now)
        return _worker(self.app, cfg, now)


def reader(kind: str) -> McpNotes:
    return McpNotes(kind)


# ---------------------------------------------------------------- the Hermes MCP worker (one disposable process)

_PASS_ENV = ("HOME", "USERPROFILE", "LOCALAPPDATA", "SYSTEMROOT", "SystemRoot", "TEMP", "TMP", "TMPDIR",
             "DEVELOPER_DIR", "HERMES_HOME", "HERMES_AGENT_DIR", "HERMES_SAFE_MODE", "HERMES_SAFE_WORKER", "RUBY_DATA")


_ENTRY = "import sys; sys.path.insert(0, sys.argv[1]); from ruby.collectors import notes_mcp; notes_mcp._main()"


def _worker(app: App, cfg: dict, now: datetime) -> list[dict]:
    server = cfg.get("server")
    if not isinstance(server, str) or not _SERVER.fullmatch(server):
        raise base.CollectorError("server_invalid")
    if os.getenv("RUBY_NO_NETWORK") == "1":
        raise base.CollectorError("network_off")
    from . import hosted_read
    hosted_read._profile()   # an explicit profile whose workspace is Ruby's data dir
    from .. import paths
    env = {k: v for k, v in os.environ.items() if k in _PASS_ENV}
    env["HERMES_AGENT_DIR"] = str(paths.hermes_agent_dir())
    env["HERMES_DISABLE_LAZY_INSTALLS"] = "1"
    keys = ("since_h", "recent", "limit")
    req = {"kind": app.kind, "server": server, "now": now.isoformat(), "cfg": {k: cfg[k] for k in keys if k in cfg}}
    try:
        proc = subprocess.run([sys.executable, "-I", "-B", "-c", _ENTRY, str(Path(__file__).resolve().parents[2])],
                              input=json.dumps(req), capture_output=True, text=True, env=env,
                              timeout=float(cfg.get("timeout_s", 30)))
    except subprocess.TimeoutExpired:
        raise base.CollectorError("timeout") from None
    except OSError:
        raise base.CollectorError("worker_unavailable") from None
    if proc.returncode != 0 or len(proc.stdout) > _LIMIT:
        raise base.CollectorError("mcp_unavailable")
    try:
        out = json.loads(proc.stdout)
    except ValueError:
        raise base.CollectorError("bad_output") from None
    if isinstance(out, dict) and isinstance(out.get("error"), str) and re.fullmatch(r"[a-z][a-z0-9_]{0,39}", out["error"]):
        raise base.CollectorError(out["error"])
    if not isinstance(out, dict) or not isinstance(out.get("items"), list):
        raise base.CollectorError("bad_output")
    return out["items"]


def _entry(servers, server: str, app: App) -> dict:
    """The profile's Hermes MCP entry must be exactly this app's official server with OAuth."""
    cfg = servers.get(server) if isinstance(servers, dict) else None
    if (not isinstance(cfg, dict) or cfg.get("url") != app.url or cfg.get("auth") != "oauth"
            or cfg.get("enabled", True) is not True or cfg.get("disabled", False) is not False
            or cfg.get("transport", "streamable-http") != "streamable-http"
            or set(cfg) - {"url", "auth", "oauth", "enabled", "disabled", "tools", "timeout", "connect_timeout",
                           "transport"}):
        raise base.CollectorError("server_not_configured")
    return cfg


async def _session_read(req: dict) -> list[dict]:   # pragma: no cover - needs a signed-in live server
    import httpx2
    from hermes_cli.config import load_config_readonly
    from mcp import ClientSession, types
    from mcp.client.streamable_http import streamable_http_client
    from tools.mcp.auth.coordinator import get_manager
    from tools.mcp.auth.flows import suppress_interactive_oauth
    from tools.mcp.auth.storage import HermesTokenStorage
    from hermes_constants import get_hermes_home

    app, server = APPS[req["kind"]], req["server"]
    home = Path(os.environ["HERMES_HOME"])
    if get_hermes_home() != home:
        raise base.CollectorError("profile_mismatch")
    entry = _entry(load_config_readonly().get("mcp_servers"), server, app)
    if not HermesTokenStorage(server, hermes_home=home).has_cached_tokens():
        raise base.CollectorError("not_signed_in")
    budget = {"left": 2 * _LIMIT}

    async def before(request):
        if request.url != httpx2.URL(app.url):     # never another address, never a redirect target
            raise base.CollectorError("address_refused")

    async def after(response):
        response.raise_for_status()                 # no sign-in retries from here: sign in again in Hermes
        size = int(response.headers.get("content-length") or 0)
        budget["left"] -= size
        if budget["left"] < 0:
            raise base.CollectorError("response_too_large")

    with suppress_interactive_oauth():
        auth = get_manager().get_or_build_provider(server, app.url, entry.get("oauth"))
        client = httpx2.AsyncClient(auth=auth, trust_env=False, follow_redirects=False, timeout=10,
                                    event_hooks={"request": [before], "response": [after]})
        async with client, streamable_http_client(app.url, http_client=client) as streams:
            async with ClientSession(*streams, read_timeout_seconds=10) as session:
                await session.initialize()

                async def call(tool, arguments):
                    request = types.CallToolRequest(params=types.CallToolRequestParams(name=tool, arguments=arguments))
                    result = await session.send_request(request, types.CallToolResult)
                    if result.is_error:
                        raise base.CollectorError("tool_failed")
                    if isinstance(result.structured_content, dict):
                        return result.structured_content
                    text = result.content[0].text if result.content and hasattr(result.content[0], "text") else None
                    if not isinstance(text, str) or len(text) > _LIMIT:
                        raise base.CollectorError("bad_output")
                    return json.loads(text)

                return await _drive(req, call)


class _Pending(Exception):
    pass


async def _drive(req: dict, call) -> list[dict]:
    """Run the synchronous app read over an async ``call`` by replaying: each step re-runs the read with the answers
    so far, and the next request leaves only after it passed the read-only fence (``read_items``)."""
    answers: list = []
    now = datetime.fromisoformat(req["now"])
    while True:
        log = iter(answers)
        pending = {}

        def transport(tool, arguments):
            try:
                return next(log)
            except StopIteration:
                pending["next"] = (tool, arguments)
                raise _Pending() from None
        try:
            items = read_items(req["kind"], transport, req["cfg"], now)
        except _Pending:
            tool, arguments = pending["next"]
            answers.append(await call(tool, arguments))
            continue
        return [{**it, "modified": it["modified"].isoformat()} for it in items]


def _main() -> None:   # pragma: no cover - the worker process (``python -I -B -c`` from :func:`_worker`)
    import asyncio
    import logging
    logging.disable(logging.CRITICAL)
    out = sys.stdout
    sys.stdout = sys.stderr
    agent = Path(os.environ["HERMES_AGENT_DIR"])
    sys.path.insert(0, str(agent))
    from .. import paths
    try:
        paths.attach_hermes_packages(agent)
    except Exception:  # noqa: BLE001 — packages already on this Python, or the imports below fail
        pass
    try:
        request = json.loads(sys.stdin.read(65536))
        if request.get("kind") not in APPS or not _SERVER.fullmatch(str(request.get("server"))):
            raise base.CollectorError("bad_request")
        result = {"items": asyncio.run(_session_read(request))}
    except base.CollectorError as exc:
        result = {"error": exc.code}
    except Exception:  # noqa: BLE001 — no SDK text, note content or path ever leaves the worker
        result = {"error": "mcp_failed"}
    out.write(json.dumps(result, ensure_ascii=False))
