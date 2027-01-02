"""Ruby Spaces: the Ruby Controls child bridge and the local operator commands.

    HERMES_HOME=<...>/profiles/ruby python3 ruby_spaces.py COMMAND

    python3 ruby_spaces.py status | enable | disable
    python3 ruby_spaces.py owner --provider P --user-id U [--issuer I] [--org-id O]
                                                      (the one signed-in browser account that may open Spaces;
                                                       issuer and org id must match that sign-in, empty if it has none)
    python3 ruby_spaces.py owner --clear
    python3 ruby_spaces.py grant  --id ID --rev N --source goals|research      (show that source in one Space)
    python3 ruby_spaces.py revoke --id ID --rev N --source goals|research
    python3 ruby_spaces.py list [--archived]
    python3 ruby_spaces.py show --id ID [--offset N]
    python3 ruby_spaces.py export --id ID             (the layout only, never the entries)
    python3 ruby_spaces.py describe --text TEXT                     (review a new Space)
    python3 ruby_spaces.py redesign --id ID --rev N --text TEXT     (review a changed layout)
    python3 ruby_spaces.py preview < change.json                    (review any other change, one JSON object)
    python3 ruby_spaces.py confirm --token T          (apply exactly what the review showed)
    python3 ruby_spaces.py cancel  --token T
    python3 ruby_spaces.py links status | remove
    python3 ruby_spaces.py links set --origin https://HOST[:PORT] --trust-private-origin --share-host-with-chat
                                     --verified-browser [--replace]
                                                      (links from chat to your signed-in Spaces page, off until set;
                                                       remove stops new links only, not access to the page)

Spaces is off until ``enable`` or a confirmed first creation in local Ruby Controls.
Commands print ASCII JSON; exit 0 = done, 1 = refused with a fixed code, 2 = usage.

With no arguments the entry is the Ruby Controls child instead: one ``{actor, caller, session, event, request}``
object on stdin, one JSON reply on stdout, exit 0 for refusals too. That side is ``web`` or ``desktop`` only and has no
operator commands. For first_confirm/first_cancel only, the trusted desktop parent can attach ``first_review``
outside the request. Both use ``$HERMES_HOME/workspace`` of a physical ``profiles/ruby`` folder and nothing else.
"""
from __future__ import annotations

import argparse
import importlib
import json
import math
import os
import re
import secrets
import stat
import sys
import time
from pathlib import Path

from .contract import Context

MAX_REQUEST = 48 * 1024                 # contract: UTF-8 bytes of the request as compact JSON
MAX_STDIN = 3 * MAX_REQUEST + 4096      # the same request with every character ``\u``-escaped, plus the envelope
MAX_RESPONSE = 1024 * 1024
BRIDGE_ACTORS = ("desktop", "web")
BRIDGE_OPS = ("assistant", "news", "status", "list", "show", "export", "preview", "confirm", "cancel")
ENVELOPE = {"actor", "caller", "session", "event", "request"}
SOURCES = ("goals", "research")
_OPAQUE = re.compile(r"[!-~]{1,256}")
_CODE = re.compile(r"[a-z][a-z0-9_:]{0,63}")


class Refused(Exception):
    """``args[0]`` is the fixed code."""


def _bad_number(_text):
    raise ValueError("number")


def _finite(text: str) -> float:
    value = float(text)
    if not math.isfinite(value):
        raise ValueError("number")
    return value


def _unique(pairs: list) -> dict:
    out = dict(pairs)
    if len(out) != len(pairs):
        raise ValueError("duplicate key")
    return out


def _read_json():
    raw = sys.stdin.buffer.read(MAX_STDIN + 1)
    if len(raw) > MAX_STDIN:
        raise Refused("too_large")
    try:
        return json.loads(raw.decode("utf-8"), object_pairs_hook=_unique, parse_constant=_bad_number,
                          parse_float=_finite)
    except (ValueError, RecursionError):
        raise Refused("bad_json") from None


def workspace() -> Path:
    """``$HERMES_HOME/workspace`` of the ``ruby`` profile, reached without links. Never created, no fallback."""
    home = Path(os.environ.get("HERMES_HOME", ""))
    if not home.is_absolute() or ".." in home.parts or (home.parent.name, home.name) != ("profiles", "ruby"):
        raise Refused("wrong_profile")
    data = home / "workspace"
    try:
        for path in (*reversed(data.parents), data):
            st = path.lstat()
            # lstat: a symlink is not a directory; a Windows junction is one, with the reparse attribute.
            if not stat.S_ISDIR(st.st_mode) or getattr(st, "st_file_attributes", 0) & 0x400:
                raise Refused("unsafe_path")
    except FileNotFoundError:
        raise Refused("no_workspace") from None
    except OSError:
        raise Refused("unsafe_path") from None
    return data


def _call(ctx: Context, request: dict) -> dict:
    try:
        size = len(json.dumps(request, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8"))
    except (TypeError, ValueError, RecursionError):
        raise Refused("bad_request") from None
    if size > MAX_REQUEST:
        raise Refused("too_large")
    try:
        reply = importlib.import_module(".service", __package__).handle(ctx, request)
    except Exception:  # noqa: BLE001 -- the text of a store error may name private paths or content
        raise Refused("spaces_unavailable") from None
    if isinstance(reply, dict) and reply.get("ok") is True:
        return reply
    code = reply.get("code") if isinstance(reply, dict) and reply.get("ok") is False else None
    raise Refused(code if isinstance(code, str) and _CODE.fullmatch(code) else "spaces_unavailable")


def _refusal(exc: Refused) -> dict:
    return {"ok": False, "code": exc.args[0]}


def _bridge(data: Path, envelope: dict) -> dict:
    if not isinstance(envelope, dict) or not isinstance(envelope.get("request"), dict):
        raise Refused("bad_request")
    op = envelope["request"].get("op")
    first = envelope.get("actor") == "desktop" and op in ("first_preview", "first_confirm", "first_cancel")
    attached = first and op != "first_preview" and set(envelope) == ENVELOPE | {"first_review"}
    if set(envelope) != ENVELOPE and not attached:
        raise Refused("bad_request")
    if envelope["actor"] not in BRIDGE_ACTORS:
        raise Refused("actor_not_allowed")
    identity = [envelope[key] for key in ("caller", "session", "event")]
    if not all(isinstance(value, str) and _OPAQUE.fullmatch(value) for value in identity):
        raise Refused("bad_context")
    if not first and op not in BRIDGE_OPS:
        raise Refused("op_not_allowed")
    ctx = Context(data, envelope["actor"], *identity, clock=lambda: int(time.time()),
                  first_review=envelope.get("first_review"))
    return _call(ctx, envelope["request"])


def bridge(data: Path, envelope: dict) -> dict:
    """Answer one Controls request. ``data`` and the envelope's identity come from the authenticated parent process."""
    try:
        return _bridge(data, envelope)
    except Refused as exc:
        return _refusal(exc)


class _Parser(argparse.ArgumentParser):
    def error(self, message):  # argparse's own text would echo the arguments
        raise Refused("usage")


def _number(least: int):
    def parse(text: str) -> int:
        if not text.isascii() or not text.isdigit() or len(text) > 9 or int(text) < least:
            raise ValueError
        return int(text)
    return parse


def _text(value: str) -> str:
    if not value.strip():
        raise ValueError
    return value


def _parser() -> argparse.ArgumentParser:
    parser = _Parser(prog="ruby_spaces.py", add_help=False, allow_abbrev=False)
    commands = parser.add_subparsers(dest="cmd", required=True)

    def command(name: str, *required: str):
        sub = commands.add_parser(name, add_help=False, allow_abbrev=False)
        for key in required:
            extra = {"rev": {"type": _number(1)}, "source": {"choices": SOURCES}}.get(key, {"type": _text})
            sub.add_argument("--" + key, required=True, **extra)
        return sub

    for name in ("status", "enable", "disable", "preview"):
        command(name)
    owner = command("owner")
    for key in ("provider", "issuer", "org-id", "user-id"):
        owner.add_argument("--" + key)
    owner.add_argument("--clear", action="store_true")
    command("grant", "id", "rev", "source")
    command("revoke", "id", "rev", "source")
    command("list").add_argument("--archived", action="store_true", default=None)
    command("show", "id").add_argument("--offset", type=_number(0))
    command("export", "id")
    command("describe", "text")
    command("redesign", "id", "rev", "text")
    command("confirm", "token")
    command("cancel", "token")
    return parser


def _identity(given: dict):
    parts = [given.get(key) for key in ("provider", "issuer", "org_id", "user_id")]
    if given["clear"]:
        if any(part is not None for part in parts):
            raise Refused("usage")
        return None
    if not (parts[0] or "").strip() or not (parts[3] or "").strip():
        raise Refused("usage")
    return [part or "" for part in parts]


def _request(argv: list) -> dict:
    # A URL-safe random token can start with a dash, which argparse treats as an option.
    if (len(argv) == 3 and argv[0] in ("confirm", "cancel") and argv[1] == "--token"
            and re.fullmatch(r"-[A-Za-z0-9_-]{42}", argv[2])):
        argv = [argv[0], "--token=" + argv[2]]
    given = {key: value for key, value in vars(_parser().parse_args(argv)).items() if value is not None}
    cmd = given.pop("cmd")
    if cmd == "owner":
        return {"op": cmd, "identity": _identity(given)}
    if cmd in ("describe", "redesign"):
        return {"op": "preview", "change": {"kind": cmd, **given}}
    if cmd == "preview":
        change = _read_json()
        if not isinstance(change, dict):
            raise Refused("bad_request")
        return {"op": cmd, "change": change}
    return {"op": cmd, **given}


def _operator(argv: list) -> dict:
    request = _request(argv)
    # One fixed local identity, so a later ``confirm`` matches its preview; every run is a new event.
    return _call(Context(workspace(), "operator", "local-operator", "local-cli", secrets.token_hex(16),
                         clock=lambda: int(time.time())), request)


def _encode(doc: dict) -> bytes:
    """One line within the response limit: ASCII when it fits, else the same JSON as plain UTF-8."""
    for ascii_only in (True, False):
        try:
            body = json.dumps(doc, ensure_ascii=ascii_only, allow_nan=False, separators=(",", ":")).encode("utf-8")
        except (TypeError, ValueError, RecursionError):
            raise Refused("spaces_unavailable") from None
        if len(body) < MAX_RESPONSE:
            return body + b"\n"
    raise Refused("response_too_large")


def _write(body: bytes) -> None:
    sys.stdout.buffer.write(body)
    sys.stdout.buffer.flush()


def _child() -> int:
    try:
        body = _encode(_bridge(workspace(), _read_json()))
    except Refused as exc:
        body = _encode(_refusal(exc))
    _write(body)
    return 0


def main(argv: list) -> int:
    if argv in (["help"], ["-h"], ["--help"]) or (not argv and sys.stdin.isatty()):
        _write(__doc__.encode("ascii"))
        return 0 if argv else 2
    if not argv:
        return _child()
    if argv[:1] == ["news-run"]:
        return importlib.import_module(".worker", __package__).main(argv[1:])
    if argv[:1] == ["links"]:       # here only: the Controls child has neither this module nor a way to ask for it
        try:
            return importlib.import_module(".links", __package__).main(argv[1:])
        except Exception:  # noqa: BLE001 -- the text may name the address or a private path
            _write(_encode({"ok": False, "code": "links_unavailable"}))
            return 1
    try:
        body, code = json.dumps(_operator(argv), indent=1).encode("ascii") + b"\n", 0
    except Refused as exc:
        body, code = _encode(_refusal(exc)), 2 if exc.args[0] == "usage" else 1
    _write(body)
    return code
