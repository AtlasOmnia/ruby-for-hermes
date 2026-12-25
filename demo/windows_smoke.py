#!/usr/bin/env python3
"""Offline smoke harness for Ruby on native Windows (also runs on macOS/Linux). Sends nothing, needs no network.

Three steps, each in its own child Python process (the same interpreter that runs this file):

  1. preflight  -- Python version, the America/New_York zone (tzdata on Windows), sqlite3, then an import of every
                   Ruby module the later steps use. A failed import is reported as BLOCKED with the module and the
                   Ruby source line that triggered it (for example ``import fcntl`` in ``ruby/controls.py``).
  2. briefing   -- runs the real ``demo/sample_briefing.py`` unchanged and compares its output, line by line, with
                   ``demo/expected-output.txt`` (line endings normalized; output decoded as UTF-8).
  3. telegram   -- drives Ruby's real tick, sender and ``ruby_feedback`` gateway hook with invented records, an
                   invented bot token / chat id and a capture-only Telegram transport that never opens a socket:
                     a. pilot mode, personal-lane offer      -> handed to the Telegram transport once (captured);
                     b. pilot mode, WORK-lane task           -> left out before the model is asked
                                                                (``all_work_excluded``); a WORK offer given straight
                                                                to the sender is refused before the transport
                                                                (``refused:held_work_imessage_only``);
                     c. practice (shadow) mode, personal     -> nothing reaches the transport;
                     d. inbound, through the gateway hook    -> a stranger's ``stop`` and a plain message fall through
                                                                untouched; the allowed user's ``too much`` reply labels
                                                                the offer; the allowed user's ``stop`` is handled in
                                                                code (HOLD + one captured confirmation); a tick after
                                                                that HOLD hands nothing to the transport.

Isolation, in every child: HOME / USERPROFILE / HERMES_HOME / TEMP / TMP / TMPDIR point inside the work directory;
RUBY_* / HERMES_* / TELEGRAM_* variables from the calling shell are dropped; RUBY_NO_NETWORK=1. A Python audit hook
refuses (raises) any socket creation, connect, bind, DNS lookup, urllib request, subprocess / exec / spawn /
startfile, and any file or SQLite write, rename, delete, mkdir, chmod or link outside the work directory. Refused
events are counted and any refusal fails the run. Reads are not restricted.

Usage (from the repository root):
    python demo/windows_smoke.py                       # work directory: a new folder under the system temp dir
    python demo/windows_smoke.py --workdir <new, empty directory> [--keep]

Exit codes: 0 all checks passed (``SMOKE OK``); 1 a check failed (``SMOKE FAILED``); 2 refused to start (bad
arguments, non-empty --workdir, no Ruby core); 3 blocked (``SMOKE BLOCKED``): Ruby code needs a module such as
``fcntl``, or an ``os`` / ``signal`` feature such as ``os.O_NOFOLLOW``, that this platform's Python does not provide;
each BLOCKER line names the Ruby file and line. A machine-readable summary is written to
``<workdir>/smoke-report.json``. An automatic temp work directory is deleted after a passing run unless --keep is
given; a failing or blocked run keeps it for inspection.
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile
import traceback
from datetime import datetime, timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent
DEFAULT_CORE = HERE.parent / "core"
SAMPLE = HERE / "sample_briefing.py"
EXPECTED = HERE / "expected-output.txt"

EXIT_OK, EXIT_FAILED, EXIT_REFUSED, EXIT_BLOCKED = 0, 1, 2, 3
RESULT_TAG = "SMOKE-RESULT "
CHILD_TIMEOUT_S = 300

# Invented values only. The token has the Bot API shape (digits ':' text) and is never valid anywhere.
TOKEN = "123456789:SYNTHETIC-not-a-real-token"
HOME_CHAT = "424242"          # a private chat: its id equals the allowed user's id
ALLOWED_USER = "424242"
STRANGER = "777001"
OTHER_CHAT = "515151"

# Modules the briefing and Telegram steps import (directly or through the plugin).
RUBY_MODULES = ("ruby.paths", "ruby.store", "ruby.router", "ruby.validate", "ruby.sender", "ruby.controls",
                "ruby.ideas", "ruby.rhythm", "ruby.digest", "ruby.tick", "ruby.questions", "ruby.feedback",
                "ruby.phone", "ruby.collectors.base")

DROP_PREFIXES = ("RUBY_", "HERMES_", "TELEGRAM_", "PYTHON")
ISOLATED_KEYS = ("HOME", "USERPROFILE", "HOMEDRIVE", "HOMEPATH", "TEMP", "TMP", "TMPDIR", "XDG_CONFIG_HOME",
                 "XDG_DATA_HOME", "XDG_CACHE_HOME", "XDG_STATE_HOME")
PROXY_KEYS = ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY", "http_proxy", "https_proxy", "all_proxy",
              "no_proxy")


# ----------------------------------------------------------------------------------------------- child-side guard

class GuardRefused(RuntimeError):
    """Raised by the audit hook: the smoke run does not allow this operation."""


_WRITE_FLAGS = 0
for _name in ("O_WRONLY", "O_RDWR", "O_APPEND", "O_CREAT", "O_TRUNC"):
    _WRITE_FLAGS |= getattr(os, _name, 0)

NET_EVENTS = {"socket.__new__", "socket.bind", "socket.connect", "socket.getaddrinfo", "socket.gethostbyname",
              "socket.gethostbyaddr", "socket.getnameinfo", "socket.sendto", "socket.sendmsg", "urllib.Request",
              "http.client.connect", "ftplib.connect", "smtplib.connect", "webbrowser.open"}
SPAWN_EVENTS = {"subprocess.Popen", "os.system", "os.exec", "os.spawn", "os.posix_spawn", "os.startfile",
                "os.fork", "os.forkpty", "pty.spawn"}
PATH_EVENTS = {"os.remove": (0,), "os.rmdir": (0,), "os.mkdir": (0,), "os.chmod": (0,), "os.chown": (0,),
               "os.truncate": (0,), "os.utime": (0,), "os.rename": (0, 1), "os.link": (0, 1),
               "os.symlink": (0, 1), "shutil.rmtree": (0,), "shutil.move": (0, 1), "shutil.copyfile": (1,),
               "shutil.copytree": (1,)}


def _norm(p) -> str:
    if isinstance(p, bytes):
        p = os.fsdecode(p)
    return os.path.normcase(os.path.realpath(os.path.abspath(os.fspath(p))))


def _sqlite_path(db):
    """The file a ``sqlite3.connect`` target names, or None for an in-memory / unparseable target."""
    if isinstance(db, bytes):
        db = os.fsdecode(db)
    if not isinstance(db, (str, os.PathLike)):
        return None
    db = os.fspath(db)
    if db in ("", ":memory:"):
        return None
    if db.startswith("file:"):
        from urllib.parse import unquote, urlsplit
        parts = urlsplit(db)
        if "mode=memory" in parts.query:
            return None
        path = unquote(parts.path)
        if len(path) >= 3 and path[0] == "/" and path[2] == ":":   # file:///C:/... on Windows
            path = path[1:]
        return path or None
    return db


def install_guard(root: Path) -> dict:
    """Refuse network, process spawning and writes outside ``root`` for the rest of this (child) process."""
    root_n = _norm(root)
    state = {"refused": [], "checked_writes": 0}

    def inside(p) -> bool:
        try:
            q = _norm(p)
        except (TypeError, ValueError, OSError):
            return False
        return q == root_n or q.startswith(root_n.rstrip(os.sep) + os.sep)

    def refuse(event: str, detail: str):
        state["refused"].append({"event": event, "detail": detail[:200]})
        raise GuardRefused(f"smoke guard refused {event}: {detail[:200]}")

    def hook(event, args):
        if event in NET_EVENTS:
            refuse(event, "network access is not allowed in the smoke run")
        if event in SPAWN_EVENTS:
            refuse(event, "starting another program is not allowed in the smoke run")
        if event == "open":
            path, mode, flags = (tuple(args) + (None, None, None))[:3]
            if path is None or isinstance(path, int):
                return
            writing = (any(c in mode for c in "wax+") if isinstance(mode, str)
                       else bool((flags or 0) & _WRITE_FLAGS))
            if writing:
                state["checked_writes"] += 1
                if not inside(path):
                    refuse(event, f"write outside the work directory: {os.fsdecode(os.fspath(path))}")
            return
        if event in PATH_EVENTS:
            for i in PATH_EVENTS[event]:
                if i < len(args) and args[i] is not None and not isinstance(args[i], int):
                    state["checked_writes"] += 1
                    if not inside(args[i]):
                        refuse(event, f"change outside the work directory: {os.fsdecode(os.fspath(args[i]))}")
            return
        if event == "sqlite3.connect" and args:
            path = _sqlite_path(args[0])
            if path is not None:
                state["checked_writes"] += 1
                if not inside(path):
                    refuse(event, f"database outside the work directory: {path}")

    sys.addaudithook(hook)
    return state


def guard_summary(state: dict) -> dict:
    return {"refused_count": len(state["refused"]), "refused": state["refused"][:20],
            "checked_writes": state["checked_writes"]}


def emit(result: dict) -> None:
    sys.stdout.flush()
    print(RESULT_TAG + json.dumps(result, sort_keys=True), flush=True)


PLATFORM_MODULES = ("os", "signal", "socket", "select", "stat", "time", "fcntl", "posix", "nt")


def platform_gap(exc: BaseException) -> str | None:
    """``missing_module`` for a failed import, ``missing_platform_attribute`` for e.g. ``os.O_NOFOLLOW`` /
    ``signal.SIGKILL`` that this platform's Python does not provide; None for any other error."""
    if isinstance(exc, ImportError):
        return "missing_module"
    if isinstance(exc, AttributeError):
        obj = getattr(exc, "obj", None)
        if getattr(obj, "__name__", None) in PLATFORM_MODULES and type(obj).__name__ == "module":
            return "missing_platform_attribute"
    return None


def import_blocker(exc: BaseException, core: Path) -> dict:
    """Where an import failed: the missing module and the innermost frame inside the Ruby core."""
    info = {"error": f"{type(exc).__name__}: {exc}"[:300], "kind": platform_gap(exc),
            "missing_module": getattr(exc, "name", None) if isinstance(exc, ImportError) else None,
            "ruby_file": None, "ruby_line": None, "ruby_source": None}
    core_n = _norm(core)
    for fr in traceback.extract_tb(exc.__traceback__):
        try:
            fn = _norm(fr.filename)
        except (TypeError, ValueError, OSError):
            continue
        if fn.startswith(core_n.rstrip(os.sep) + os.sep):
            info.update(ruby_file=os.path.relpath(fn, core_n).replace(os.sep, "/"), ruby_line=fr.lineno,
                        ruby_source=(fr.line or "").strip()[:160])
    return info


# ------------------------------------------------------------------------------------------------ child: preflight

def child_preflight(core: Path, root: Path) -> int:
    state = install_guard(root)
    checks = []

    def check(name, ok, detail=""):
        checks.append({"name": name, "ok": bool(ok), "detail": detail})

    check("python>=3.11", sys.version_info >= (3, 11), platform.python_version())
    try:
        from zoneinfo import ZoneInfo
        z = ZoneInfo("America/New_York")
        off = datetime(2026, 11, 23, 8, 0, tzinfo=z).utcoffset()
        check("zoneinfo America/New_York", off == timedelta(hours=-5),
              f"UTC offset on 2026-11-23: {off.total_seconds() / 3600:+.0f} h")
    except Exception as exc:  # noqa: BLE001
        check("zoneinfo America/New_York", False, f"{type(exc).__name__}: {exc} (on Windows: pip install tzdata)")
    try:
        import sqlite3
        check("sqlite3", True, sqlite3.sqlite_version)
    except Exception as exc:  # noqa: BLE001
        check("sqlite3", False, f"{type(exc).__name__}: {exc}")
    for opt in ("yaml", "pytest"):
        try:
            __import__(opt)
            checks.append({"name": f"optional {opt}", "ok": True, "detail": "importable", "optional": True})
        except Exception as exc:  # noqa: BLE001
            checks.append({"name": f"optional {opt}", "ok": True, "detail": f"not importable ({type(exc).__name__})",
                           "optional": True})

    sys.path.insert(0, str(core))
    blockers = []
    import importlib
    for mod in RUBY_MODULES:
        try:
            importlib.import_module(mod)
            check(f"import {mod}", True)
        except Exception as exc:  # noqa: BLE001
            b = import_blocker(exc, core)
            b["module"] = mod
            blockers.append(b)
            check(f"import {mod}", False, b["error"])
    for c in checks:
        print(f"  [{'ok' if c['ok'] else 'FAIL'}] {c['name']}" + (f" -- {c['detail']}" if c["detail"] else ""))
    env_ok = all(c["ok"] for c in checks if not c["name"].startswith("import "))
    status = "ok" if env_ok and not blockers else ("blocked" if env_ok else "failed")
    emit({"step": "preflight", "status": status, "checks": checks, "blockers": blockers,
          "guard": guard_summary(state)})
    return 0


# ------------------------------------------------------------------------------------------------- child: briefing

def child_briefing(core: Path, root: Path, workdir: Path) -> int:
    """Run the unchanged sample briefing under the guard. Its stdout is the demo's own output."""
    state = install_guard(root)
    import runpy
    sys.argv = [str(SAMPLE), "--workdir", str(workdir), "--core", str(core)]
    code, blocker, error = None, None, None
    try:
        runpy.run_path(str(SAMPLE), run_name="__main__")
        code = 0
    except SystemExit as exc:
        code = exc.code if isinstance(exc.code, int) else (0 if exc.code is None else 1)
    except BaseException as exc:  # noqa: BLE001 — report, never hide
        info = import_blocker(exc, core)
        if info["kind"]:
            blocker = info
        else:
            error = info
        traceback.print_exc(file=sys.stderr)
    sys.stdout.flush()
    print(RESULT_TAG + json.dumps({"step": "briefing", "exit": code, "blocker": blocker, "error": error,
                                   "guard": guard_summary(state)}, sort_keys=True), file=sys.stderr, flush=True)
    return 0


# ------------------------------------------------------------------------------------------------- child: telegram

class CaptureTelegram:
    """Stands in for Ruby's Telegram HTTP transport ``(url, payload, timeout) -> (status, body)``. It records the
    request shape (the token is redacted from the URL) and answers like the Bot API would. It never opens a socket;
    the audit hook would refuse it if anything did."""

    def __init__(self, first_id: int = 100):
        self.calls: list[dict] = []
        self.next_id = first_id

    def __call__(self, url, payload, timeout):
        host, _, rest = str(url).partition("://")[2].partition("/")
        method = rest.rsplit("/", 1)[-1]
        self.calls.append({"host": host, "method": method, "token_in_url": TOKEN in str(url),
                           "chat_id": str(payload.get("chat_id")), "text": payload.get("text")})
        if method != "sendMessage":
            return 404, b'{"ok": false}'
        self.next_id += 1
        return 200, json.dumps({"ok": True, "result": {"message_id": self.next_id,
                                                       "chat": {"id": int(payload["chat_id"])}}}).encode()


class ScriptedJudge:
    """Local-model stand-in at ``ruby.router.Router``'s transport seam (no socket): one loaded model, one idle slot,
    and every ``ruby_judgment`` completion answered with a fixed decision. Any other schema gets a silent/empty
    answer and is recorded, so the report shows exactly what was asked."""

    MODEL = "smoke/local-model"

    def __init__(self, decision: dict):
        self.decision = decision
        self.asked: list[str] = []

    def __call__(self, method, url, body, connect_timeout, total_timeout):
        path = "/" + url.split("://", 1)[1].split("/", 1)[1] if "/" in url.split("://", 1)[1] else "/"
        path = path.split("?", 1)[0]
        if method == "GET" and path.endswith("/models"):
            return 200, {"object": "list", "data": [{"id": self.MODEL, "object": "model",
                                                     "status": {"value": "loaded"}}]}
        if method == "GET" and path.endswith("/slots"):
            return 200, [{"id": 0, "is_processing": False}]
        if method == "POST" and path.endswith("/chat/completions"):
            name = body["response_format"]["json_schema"]["name"]
            self.asked.append(name)
            if name == "ruby_judgment":
                doc = self.decision
            elif name == "ruby_rhythm":
                doc = {"slot": "brief", "items": []}
            else:
                return 404, None
            return 200, {"model": self.MODEL, "choices": [{"index": 0, "finish_reason": "stop", "message": {
                "role": "assistant", "content": json.dumps(doc)}}], "usage": {"prompt_tokens": 10,
                                                                            "completion_tokens": 10}}
        return 404, None


class _Clock:
    def __init__(self):
        self.t = 1000.0

    def monotonic(self) -> float:
        return self.t

    def sleep(self, s: float) -> None:
        self.t += s


def child_telegram(core: Path, root: Path) -> int:
    state = install_guard(root)
    sys.path.insert(0, str(core))
    checks: list[dict] = []
    details: dict = {}

    def check(scenario, name, ok, detail=""):
        detail = str(detail).replace("\r", "").replace("\n", " / ")[:300]
        checks.append({"scenario": scenario, "name": name, "ok": bool(ok), "detail": detail})
        print(f"  [{'ok' if ok else 'FAIL'}] {scenario}: {name}" + (f" -- {detail}" if detail else ""))

    try:
        from zoneinfo import ZoneInfo
        from ruby import paths, phone, store, tick
        from ruby.collectors import base
    except ImportError as exc:
        emit({"step": "telegram", "status": "blocked", "blockers": [import_blocker(exc, core)], "checks": [],
              "guard": guard_summary(state)})
        return 0

    et = ZoneInfo("America/New_York")
    t0 = datetime(2026, 11, 23, 9, 0, tzinfo=et)          # Monday, weekday band
    fetched = "2026-11-23T14:00:00+00:00"
    collectors_cfg = {"schema": "ruby-collectors/v1", "timeouts_s": {"default": 2},
                      **{k: {} for k in ("calendar", "travel", "todoist", "reminders", "weather", "bills", "mail")}}

    def task(tid, due, lane, title):
        return base.record(lane, "todoist", f"todoist:{tid}", fetched, title=title, due=due,
                           due_has_time="T" in due, overdue=False, evidence_sources=["todoist"])

    def decision(ref, text, lane):
        return {"decision": "offer", "item_ref": ref, "trigger": "due_soon", "lane": lane, "time_critical": False,
                "text": text}

    def collectors(records):
        def make(source):
            def fn(cfg, now, *rest):
                recs = list(records.get(source, []))
                return base.Result(recs, base.coverage(source, True, None, len(recs)))
            return fn
        return {s: make(s) for s in ("calendar", "travel", "todoist", "reminders", "weather", "bills", "mail")}

    def profile(name: str, mode: str) -> Path:
        """A throwaway ``profiles/ruby`` home with an invented .env; returns its workspace (Ruby's data dir)."""
        data = root / name / "profiles" / "ruby" / "workspace"
        data.mkdir(parents=True)
        (data / "collectors.json").write_text(json.dumps(collectors_cfg), encoding="utf-8")
        (data / "router.json").write_text(json.dumps({"schema": "ruby-router/v1", "model": ScriptedJudge.MODEL}),
                                          encoding="utf-8")
        (data.parent / ".env").write_text(
            "# invented smoke-test values; not a real bot\n"
            f"TELEGRAM_BOT_TOKEN={TOKEN}\nTELEGRAM_HOME_CHANNEL={HOME_CHAT}\nTELEGRAM_ALLOWED_USERS={ALLOWED_USER}\n",
            encoding="utf-8")
        os.environ["RUBY_DATA"] = str(data)
        os.environ["HERMES_HOME"] = str(data.parent)
        paths.set_mode(data, mode, by="smoke", now=t0 - timedelta(days=30))
        return data

    def run_tick(now, records, doc, transport):
        clock = _Clock()
        judge = ScriptedJudge(doc)
        from ruby import router
        r = router.Router({"model": ScriptedJudge.MODEL, "poll_interval_s": 30}, transport=judge,
                          clock=clock.monotonic, sleep=clock.sleep)
        rec = tick.run(now=now, collectors=collectors(records), judge_router=r, clock=clock.monotonic,
                       transport=transport)
        return rec, judge

    def rows(data, sql, args=()):
        conn = store.open_store(data)
        try:
            return [dict(r) for r in conn.execute(sql, args).fetchall()]
        finally:
            conn.close()

    personal_task = task(1, "2026-11-30", "personal", "Pick up groceries")
    personal_doc = decision("todoist:1", "Pick up groceries on the way home.", "personal")
    work_task = task(7, "2026-11-23", "work", "Quarterly binder review")

    shared: dict = {}

    def scenario_a(name):
        """Pilot mode, personal lane: routed to Telegram (handed to the capture transport, nothing leaves)."""
        data = profile("a-personal", "pilot")
        tg = CaptureTelegram()
        rec, judge = run_tick(t0, {"todoist": [personal_task]}, personal_doc, tg)
        details["a"] = {"reason": rec.get("reason"), "decision": rec.get("decision"), "schemas": judge.asked}
        check(name, "tick reason is 'sent'", rec.get("reason") == "sent", rec.get("reason"))
        check(name, "exactly one sendMessage handed to the capture transport",
              [c["method"] for c in tg.calls] == ["sendMessage"], [c["method"] for c in tg.calls])
        if tg.calls:
            c = tg.calls[0]
            check(name, "addressed to the Bot API host with the profile's token",
                  c["host"] == "api.telegram.org" and c["token_in_url"], c["host"])
            check(name, "addressed to the invented home chat", c["chat_id"] == HOME_CHAT, c["chat_id"])
            check(name, "text is the tagged offer", isinstance(c["text"], str) and c["text"].startswith("[")
                  and "Pick up groceries on the way home." in c["text"], (c["text"] or "")[:80])
        dl = rows(data, "SELECT status, transport, chat_id FROM deliveries")
        check(name, "one confirmed telegram delivery row",
              [(d["status"], d["transport"]) for d in dl] == [("confirmed", "telegram")], dl)
        if rec.get("reason") == "sent" and len(tg.calls) == 1:
            shared.update(data_a=data, sent_mid=str(tg.next_id))

    def scenario_b(name):
        """Pilot mode, WORK lane: the tick leaves it out before the model is asked, and the sender itself refuses a
        WORK offer before the Telegram transport (WORK text is iMessage-only)."""
        from ruby import sender, validate
        data = profile("b-work", "pilot")
        work_text = validate.POINTER_EXAMPLES[1].replace("calendar", "tasks")
        tg = CaptureTelegram()
        rec, judge = run_tick(t0, {"todoist": [work_task]}, decision("todoist:7", work_text, "work"), tg)
        details["b"] = {"reason": rec.get("reason"), "decision": rec.get("decision"), "schemas": judge.asked,
                        "offer_text": work_text}
        check(name, "tick ends gated_silent / all_work_excluded",
              (rec.get("decision"), rec.get("reason")) == ("gated_silent", "all_work_excluded"), rec.get("reason"))
        check(name, "the model was not asked and no offer was stored",
              judge.asked == [] and rows(data, "SELECT id FROM offers") == [], judge.asked)
        conn = store.open_store(data)
        try:
            oid = store.create_offer(conn, tag=store.next_offer_tag(conn), lane="work", item_ref="todoist:7",
                                     text=work_text, now=t0, band="weekday", expires_at=t0 + timedelta(hours=8))
            sent = sender.deliver_offer(conn, oid, data=data, now=t0, transport=tg,
                                        revalidate=lambda text: validate.Verdict(True))
        finally:
            conn.close()
        details["b"]["sender"] = sent
        check(name, "the sender refuses a WORK offer: refused:held_work_imessage_only",
              sent == "refused:held_work_imessage_only", sent)
        check(name, "nothing handed to the Telegram transport", tg.calls == [], len(tg.calls))
        dl = rows(data, "SELECT status FROM deliveries WHERE status IN ('claimed','confirmed','unconfirmed')")
        check(name, "no delivery recorded as (possibly) sent", dl == [], dl)

    def scenario_c(name):
        """Practice (shadow) mode, personal lane: prepared and stored, never handed to the transport."""
        data = profile("c-shadow", "shadow")
        tg = CaptureTelegram()
        rec, judge = run_tick(t0, {"todoist": [personal_task]}, personal_doc, tg)
        details["c"] = {"reason": rec.get("reason"), "decision": rec.get("decision"), "schemas": judge.asked}
        check(name, "tick reason is 'shadow_prepared'", rec.get("reason") == "shadow_prepared", rec.get("reason"))
        check(name, "nothing handed to the Telegram transport", tg.calls == [], len(tg.calls))
        offers = rows(data, "SELECT shadow FROM offers")
        check(name, "the offer is stored as a shadow offer", bool(offers) and all(o["shadow"] for o in offers),
              offers)

    def scenario_d(name):
        """Inbound Telegram events through the real ruby_feedback ``pre_gateway_dispatch`` hook (profile a)."""
        if "data_a" not in shared:
            check(name, "runs (needs the message scenario a sent)", False, "skipped: scenario a did not send")
            return
        data_a = shared["data_a"]
        os.environ["RUBY_DATA"] = str(data_a)
        os.environ["HERMES_HOME"] = str(data_a.parent)
        os.environ["RUBY_PACKAGE_DIR"] = str(core / "ruby")
        import importlib.util
        from types import SimpleNamespace
        spec = importlib.util.spec_from_file_location("ruby_feedback_smoke",
                                                      core / "plugins" / "ruby_feedback" / "__init__.py")
        plugin = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = plugin
        spec.loader.exec_module(plugin)
        hooks: dict = {}

        class Ctx:
            def register_hook(self, hook_name, cb):
                hooks.setdefault(hook_name, []).append(cb)
        plugin.register(Ctx())
        tg = CaptureTelegram(first_id=500)
        plugin.TRANSPORT = tg                        # confirmations go to the capture transport, never urllib
        dispatch = hooks["pre_gateway_dispatch"][0]

        def inbound(text, at, mid, *, user=ALLOWED_USER, chat=HOME_CHAT, reply_to=None):
            os.environ["RUBY_NOW"] = at.isoformat()
            src = SimpleNamespace(platform=SimpleNamespace(value="telegram"), chat_id=chat, chat_type="dm",
                                  is_bot=False, profile=None, user_id=user)
            ev = SimpleNamespace(text=text, source=src, reply_to_message_id=reply_to, internal=False, message_id=mid)
            return dispatch(event=ev, gateway=object(), session_store=None)

        hold = paths.hold_path(data_a)
        try:
            out = inbound("stop", t0 + timedelta(minutes=5), "9001", user=STRANGER, chat=OTHER_CHAT)
            check(name, "stranger's 'stop' from another chat falls through (None)", out is None, out)
            check(name, "stranger's 'stop' sets no HOLD and sends nothing", not hold.exists() and tg.calls == [],
                  len(tg.calls))
            out = inbound("hello", t0 + timedelta(minutes=6), "9002")
            check(name, "allowed user's plain message falls through (None)", out is None and tg.calls == [], out)
            out = inbound("too much", t0 + timedelta(minutes=7), "9003", reply_to=shared["sent_mid"])
            fb = rows(data_a, "SELECT label, reaction, source FROM feedback")
            check(name, "'too much' reply to Ruby's message is an observer (None)", out is None, out)
            check(name, "'too much' labels the offer not_useful",
                  fb == [{"label": "not_useful", "reaction": "too much", "source": "reply"}], fb)
            out = inbound("stop", t0 + timedelta(minutes=8), "9004")
            check(name, "allowed user's 'stop' is handled in code (skip ruby_control)",
                  out == {"action": "skip", "reason": "ruby_control"}, out)
            check(name, "'stop' set HOLD", hold.exists())
            check(name, "exactly one fixed confirmation captured", [c["text"] for c in tg.calls]
                  == [phone.CONFIRM["stop"]] and all(c["chat_id"] == HOME_CHAT for c in tg.calls),
                  [c["text"] for c in tg.calls])
        finally:
            os.environ.pop("RUBY_NOW", None)
        tg_after = CaptureTelegram(first_id=700)
        doc2 = decision("todoist:1", "Groceries are still on your list for this week.", "personal")
        rec, _ = run_tick(t0 + timedelta(minutes=30), {"todoist": [personal_task]}, doc2, tg_after)
        details["d_after_hold"] = {"reason": rec.get("reason"), "decision": rec.get("decision")}
        check(name, "tick under HOLD hands nothing to the transport", tg_after.calls == [], rec.get("reason"))

    blockers = []
    for name, fn in (("a pilot/personal", scenario_a), ("b pilot/work", scenario_b),
                     ("c shadow/personal", scenario_c), ("d inbound", scenario_d)):
        try:
            fn(name)
        except BaseException as exc:  # noqa: BLE001 — a crash is a failed check, reported with its location
            traceback.print_exc(file=sys.stderr)
            info = import_blocker(exc, core)
            info["scenario"] = name
            if info["kind"]:
                blockers.append(info)
            check(name, "ran without an exception", False, describe_blocker(info))
            details.setdefault("exceptions", []).append(info)

    guard = guard_summary(state)
    crashed_only_on_import = blockers and len(blockers) == len(details.get("exceptions", [])) and all(
        c["ok"] or c["name"] == "ran without an exception" or c["name"].startswith("runs (") for c in checks)
    status = ("ok" if checks and all(c["ok"] for c in checks) and not guard["refused_count"]
              else "blocked" if crashed_only_on_import and not guard["refused_count"] else "failed")
    emit({"step": "telegram", "status": status, "checks": checks, "details": details, "blockers": blockers,
          "guard": guard})
    return 0


# ---------------------------------------------------------------------------------------------------------- parent

def child_env(root: Path) -> dict:
    env = {k: v for k, v in os.environ.items()
           if not k.upper().startswith(DROP_PREFIXES) and k not in ISOLATED_KEYS and k not in PROXY_KEYS}
    home, tmp = root / "home", root / "tmp"
    env.update({"HOME": str(home), "USERPROFILE": str(home), "HERMES_HOME": str(root / "hermes-home"),
                "TEMP": str(tmp), "TMP": str(tmp), "TMPDIR": str(tmp), "RUBY_NO_NETWORK": "1",
                "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1", "PYTHONDONTWRITEBYTECODE": "1",
                "NO_PROXY": "*"})
    if os.name == "nt":
        drive, rest = os.path.splitdrive(str(home))
        env.update({"HOMEDRIVE": drive, "HOMEPATH": rest or "\\"})
    return env


def run_child(python: str, args: list[str], env: dict, cwd: Path) -> tuple[int | None, str, str]:
    try:
        p = subprocess.run([python, "-X", "utf8", str(Path(__file__).resolve()), "--child", *args], env=env,
                           cwd=str(cwd), stdin=subprocess.DEVNULL, capture_output=True, timeout=CHILD_TIMEOUT_S)
    except subprocess.TimeoutExpired as exc:
        return None, (exc.stdout or b"").decode("utf-8", "replace"), (exc.stderr or b"").decode("utf-8", "replace")
    return p.returncode, p.stdout.decode("utf-8", "replace"), p.stderr.decode("utf-8", "replace")


def parse_result(*streams: str) -> dict | None:
    for s in streams:
        for line in reversed(s.splitlines()):
            if line.startswith(RESULT_TAG):
                try:
                    return json.loads(line[len(RESULT_TAG):])
                except ValueError:
                    return None
    return None


def lines(text: str) -> list[str]:
    return text.replace("\r\n", "\n").replace("\r", "\n").rstrip("\n").split("\n")


def describe_blocker(b: dict) -> str:
    where = f" at core/{b['ruby_file']}:{b['ruby_line']} ({b['ruby_source']})" if b.get("ruby_file") else ""
    return f"{b.get('module') or b.get('scenario') or b.get('kind') or 'error'}: {b.get('error')}{where}"


def tail(text: str, n: int = 25) -> str:
    keep = [x for x in text.rstrip().splitlines() if not x.startswith(RESULT_TAG)]
    return "\n".join("    " + x for x in keep[-n:])


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    for stream in (sys.stdout, sys.stderr):      # a redirected Windows console may use a legacy code page
        try:
            stream.reconfigure(errors="backslashreplace")
        except (AttributeError, ValueError):
            pass
    if argv[:1] == ["--child"]:
        return child_main(argv[1:])
    ap = argparse.ArgumentParser(description="Offline Ruby smoke run for native Windows (sends nothing).")
    ap.add_argument("--workdir", help="a new or empty directory (default: a new folder under the system temp dir)")
    ap.add_argument("--core", default=str(DEFAULT_CORE), help="Ruby core checkout (default: ../core)")
    ap.add_argument("--keep", action="store_true", help="keep an automatic work directory after a passing run")
    a = ap.parse_args(argv)

    core = Path(a.core).expanduser().resolve()
    if not (core / "ruby" / "tick.py").is_file() or not SAMPLE.is_file() or not EXPECTED.is_file():
        print(f"REFUSED: need core/ruby/tick.py, demo/sample_briefing.py and demo/expected-output.txt (core: {core})")
        return EXIT_REFUSED
    auto = a.workdir is None
    if auto:
        root = Path(tempfile.mkdtemp(prefix="ruby-winsmoke-")).resolve()
    else:
        root = Path(a.workdir).expanduser().absolute()
        if root.exists() and (not root.is_dir() or any(root.iterdir())):
            print(f"REFUSED: --workdir must be a new or empty directory: {root}")
            return EXIT_REFUSED
        root.mkdir(parents=True, exist_ok=True)
        root = root.resolve()
    for sub in ("home", "tmp", "hermes-home", "telegram"):
        (root / sub).mkdir()
    env = child_env(root)
    report = {"schema": "ruby-windows-smoke/v1", "python": sys.version.split()[0], "executable": sys.executable,
              "platform": platform.platform(), "os_name": os.name, "core": str(core), "workdir": str(root),
              "steps": {}}

    print("Ruby offline smoke run (sends nothing, no network)")
    print(f"python {platform.python_version()} on {platform.platform()}; os.name={os.name}")
    print(f"work directory: {root}")
    blocked, failed = [], []

    # 1. preflight
    print("[1/3] preflight")
    code, out, err = run_child(sys.executable, ["preflight", str(core), str(root)], env, root)
    res = parse_result(out) or {"status": "failed", "error": "no result from child", "exit": code}
    sys.stdout.write("".join(x + "\n" for x in out.splitlines() if not x.startswith(RESULT_TAG)))
    report["steps"]["preflight"] = res
    for b in res.get("blockers", []):
        print(f"  BLOCKER {describe_blocker(b)}")
    if res.get("status") == "blocked":
        blocked.append("preflight")
    elif res.get("status") != "ok":
        failed.append("preflight")
        if err.strip():
            print(tail(err))

    # 2. sample briefing, compared with expected-output.txt
    print("[2/3] sample briefing vs demo/expected-output.txt")
    code, out, err = run_child(sys.executable, ["briefing", str(core), str(root), str(root / "briefing")], env, root)
    res = parse_result(err) or {"exit": None, "error": "no result from child"}
    expected = lines(EXPECTED.read_text(encoding="utf-8"))
    got = lines(out)
    diff = [{"line": i + 1, "expected": e, "got": g} for i, (e, g) in
            enumerate(zip(expected + [None] * (len(got) - len(expected)), got + [None] * (len(expected) - len(got))))
            if e != g]
    res.update(matches_expected=not diff, diff=diff[:20], child_exit=code)
    report["steps"]["briefing"] = res
    if res.get("blocker"):
        print(f"  BLOCKER {describe_blocker(res['blocker'])}")
        if err.strip():
            print(tail(err, 12))
        blocked.append("briefing")
    else:
        ok = (res.get("exit") == 0 and not diff and code == 0 and not res.get("guard", {}).get("refused_count"))
        print(f"  demo exit {res.get('exit')}; output {'matches' if not diff else 'DIFFERS from'} expected "
              f"({len(got)} lines); guard refusals {res.get('guard', {}).get('refused_count')}")
        if res.get("error"):
            print(f"  ERROR {describe_blocker(res['error'])}")
        for d in ([] if res.get("error") else diff[:10]):
            print(f"    line {d['line']}: expected {d['expected']!r}\n    {' ' * len(str(d['line']))}       got "
                  f"{d['got']!r}")
        if not ok:
            failed.append("briefing")
            if err.strip():
                print(tail(err))

    # 3. Telegram routing, offline
    print("[3/3] Telegram routing (capture-only transport)")
    code, out, err = run_child(sys.executable, ["telegram", str(core), str(root / "telegram")], env, root)
    res = parse_result(out) or {"status": "failed", "error": "no result from child", "exit": code}
    sys.stdout.write("".join(x + "\n" for x in out.splitlines() if not x.startswith(RESULT_TAG)))
    report["steps"]["telegram"] = res
    if res.get("status") == "blocked":
        for b in res.get("blockers") or []:
            print(f"  BLOCKER {describe_blocker(b)}")
        blocked.append("telegram")
    elif res.get("status") != "ok":
        failed.append("telegram")
        if res.get("guard", {}).get("refused_count"):
            print(f"  guard refused: {res['guard']['refused']}")
        if err.strip():
            print(tail(err))

    verdict = "failed" if failed else "blocked" if blocked else "ok"
    report.update(verdict=verdict, failed=failed, blocked=blocked)
    (root / "smoke-report.json").write_text(json.dumps(report, indent=2, sort_keys=True), encoding="utf-8")
    print(f"report: {root / 'smoke-report.json'}")
    if verdict == "ok":
        print("SMOKE OK")
        if auto and not a.keep:
            shutil.rmtree(root, ignore_errors=True)
            print("(automatic work directory deleted; use --keep to keep it)")
        return EXIT_OK
    if verdict == "blocked":
        print(f"SMOKE BLOCKED ({', '.join(blocked)}): Ruby code needs a module or os/signal feature this "
              "platform's Python does not provide (see BLOCKER lines)")
        return EXIT_BLOCKED
    print(f"SMOKE FAILED ({', '.join(failed)})" + (f"; also blocked: {', '.join(blocked)}" if blocked else ""))
    return EXIT_FAILED


def child_main(argv: list[str]) -> int:
    step, core, root = argv[0], Path(argv[1]), Path(argv[2])
    sys.dont_write_bytecode = True
    if step == "preflight":
        return child_preflight(core, root)
    if step == "briefing":
        return child_briefing(core, root, Path(argv[3]))
    if step == "telegram":
        return child_telegram(core, root)
    print(f"unknown child step {step!r}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
