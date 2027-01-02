"""Links from chat to your signed-in Spaces page. Off until you set an address here.

    python3 ruby_spaces.py links status
    python3 ruby_spaces.py links set --origin https://reader.example.test
                                     --trust-private-origin --share-host-with-chat --verified-browser [--replace]
    python3 ruby_spaces.py links remove

Run these yourself, on the computer that runs Ruby. Chat and the web page cannot. Ruby checks only how the address is
written: it never connects to it, and it sets up no server, certificate, sign-in or network rule for you.

Before "set", turn Spaces on, enroll the owner, and have this one setup, the only one these links are meant for:
  - Hermes 1.1.2 with one dashboard process, its HERMES_HOME the real profiles/ruby folder, listening on loopback only
  - Basic as the only sign-in, and one trusted owner
  - dashboard.public_url exactly the same text as --origin
  - your own HTTPS front with a certificate the phone trusts, reachable only privately, that keeps the Host header
    with its port, sends X-Forwarded-Proto: https, and adds no path prefix, profile selector or sign-in
  - no other dashboard on the same host name, because browsers share cookies between ports

--origin is https://, a lower-case DNS name with at least two parts, and a port only if it is not 443. IP addresses,
xn-- names, port 9443, paths and anything after them are refused.

The other three options are your word for what Ruby cannot check:
  --trust-private-origin   the address is yours, private, and set up as above
  --share-host-with-chat   the host name may be sent to this chat, its service and its model provider
  --verified-browser       in the phone's browser you signed in at this address, and the Spaces page showed your list
A signed-in phone may reach other dashboard features, not only Spaces. Desktop-only controls remain restricted.

"set" keeps an address that is already there unless you add --replace. "remove" stops new links only. To end access
as well, use "disable" or "owner --clear" and sign the phone out. Links already sent stay in the chat.

The address is kept in workspace/controls/spaces_chat.json as {"dashboard_origin": "https://..."}. The earlier
{"base_url": "https://<host>:9443"} for a separate Spaces server still works. Only your account may have any access to
the folder and the file. Otherwise chat gives no links, and "status" says why; nothing is repaired for you.

Output is JSON without the address: {"ok": true, "mode": "dashboard" | "legacy" | "off"}, or {"ok": false, "code": ...}.
Exit 0 = done, 1 = refused, 2 = usage. Codes that need an explanation:
  legacy_not_private       an earlier base_url file that other accounts can read. Older versions used it, this one does
                           not. Make the folder and the file private, or remove it.
  folder_..., file_...     workspace/controls or spaces_chat.json is not private. For unsafe_permissions, use chmod 700
                           on the folder and chmod 600 on the file. For unsafe_acl, remove every other account from
                           its access list (chmod -N on a Mac, the Security tab on Windows). A link, a second name
                           (unsafe_links) or another owner has to be replaced by a plain file or folder of yours.
  invalid_config           the file holds anything other than one of the two formats
  already_set              an address is there; add --replace to change it
  disabled, not_enrolled   turn Spaces on, or enroll the owner, first
  held                     Ruby is on HOLD; only "status" and "remove" work
  storage_error            the disk refused; check "links status" before trying again
"""
from __future__ import annotations

import contextlib
import json
import os
import re
import sys
import time
from pathlib import Path

from .. import win_io
from ..missions import permissions

DIR_NAME, FILE_NAME, PART_NAME = "controls", "spaces_chat.json", "spaces_chat.json.part"
PAGES = {"dashboard": "/api/plugins/ruby-controls/spaces/mobile", "legacy": "/mobile"}
MAX_CONFIG = 1024      # bytes
ATTESTED = {"--trust-private-origin": "trust_private_origin_required",
            "--share-host-with-chat": "share_host_with_chat_required",
            "--verified-browser": "verified_browser_required"}

_LABEL = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
_ORIGIN = re.compile(rf"https://({_LABEL}(?:\.{_LABEL})+)(?::([1-9][0-9]{{0,4}}))?")
_LEGACY = re.compile(rf"https://(?=[a-z0-9.-]{{1,253}}:){_LABEL}(?:\.{_LABEL})*:9443")
_NUMBER = re.compile(r"[0-9]+|0x[0-9a-f]*")      # a browser reads a host that ends in one of these as an IPv4 address


class Refused(Exception):
    """``args[0]`` is the fixed code."""


# ---------- the address ----------

def _is_origin(text: str) -> bool:
    """A browser would show this exact text as the origin: nothing in it is rewritten, dropped or read as an IP."""
    found = _ORIGIN.fullmatch(text)
    if not found:
        return False
    host, port = found.groups()
    labels = host.split(".")
    return (len(host) <= 253 and not _NUMBER.fullmatch(labels[-1])
            and not any(label.startswith("xn--") for label in labels)
            and (port is None or int(port) <= 65535 and port not in ("443", "9443")))


def _parse(raw: bytes) -> tuple[str, str]:
    """``(mode, origin)`` of a document that is exactly one of the two formats."""
    try:
        doc = json.loads(raw.decode("utf-8"), object_pairs_hook=tuple)      # keeps a repeated key visible
    except (ValueError, RecursionError):
        doc = None
    if type(doc) is tuple and len(doc) == 1 and type(doc[0][1]) is str:
        key, value = doc[0]
        if key == "dashboard_origin" and _is_origin(value):
            return "dashboard", value
        if key == "base_url" and _LEGACY.fullmatch(value):
            return "legacy", value
    raise Refused("invalid_config")


# ---------- reading ----------

def _check(where: str, check, *args, **kwargs):
    try:
        return check(*args, **kwargs)
    except permissions.UnsafeStorage as exc:
        raise Refused(f"{where}_{exc.code}") from None


def _folder(data: Path) -> Path:
    """``controls`` of a workspace reached without links, which nobody else may change."""
    if os.path.normcase(os.path.realpath(data)) != os.path.normcase(os.fspath(data)):
        raise Refused("workspace_unsafe_link")
    _check("workspace", permissions.check_dir, data, private=False)
    return data / DIR_NAME


def _read(data: Path) -> tuple[str, str] | None:
    """``(mode, origin)``, or None without a file. Anything not private or not exactly as documented is refused."""
    folder = _folder(data)
    path = folder / FILE_NAME
    try:
        os.lstat(path)
    except (FileNotFoundError, NotADirectoryError):
        return None
    _check("folder", permissions.check_dir, folder)
    if not _check("file", permissions.check_file, path):      # before opening it: a pipe would block
        return None
    raw = _check("file", permissions.read_private_file, path, limit=MAX_CONFIG)
    return None if raw is None else _parse(raw)


def destination(data: Path) -> tuple[str, str]:
    """``(origin, page path)`` for links from chat, or ``("", "")`` without saying why. Never opens the store."""
    try:
        found = _read(data)
    except Exception:  # noqa: BLE001 -- chat must not learn what is wrong with the owner's files
        found = None
    return (found[1], PAGES[found[0]]) if found else ("", "")


def _is_old_legacy(data: Path) -> bool:
    """Whether the refused file is a ``base_url`` one that is only readable by others, which older versions used."""
    try:
        folder = _folder(data)
        path = folder / FILE_NAME
        permissions.check_dir(folder, private=False)
        if not permissions.check_file(path, private=False):
            return False
        fd = win_io.open_file(path, os.O_RDONLY)
        try:
            permissions.check_fd(fd, private=False)
            raw = os.read(fd, MAX_CONFIG + 1)
        finally:
            os.close(fd)
        return len(raw) <= MAX_CONFIG and _parse(raw)[0] == "legacy"
    except (permissions.UnsafeStorage, Refused, OSError):
        return False


# ---------- the commands ----------

def _status(data: Path) -> str:
    try:
        found = _read(data)
    except Refused:
        if _is_old_legacy(data):
            raise Refused("legacy_not_private") from None
        raise
    return found[0] if found else "off"


def _set(data: Path, origin: str, replace: bool) -> str:
    """Save the address inside the store's write lock and HOLD, so the owner, the switch and any other ``set`` stay as
    they were checked. The store itself is not changed."""
    from . import policy, storage
    try:
        with storage.writing(data, fenced=True) as conn:
            store = conn and conn.execute("SELECT enabled, owner FROM store").fetchone()
            if not store or not store["enabled"]:
                raise Refused("disabled")
            policy.gate(data, int(time.time()))
            if not store["owner"]:
                raise Refused("not_enrolled")
            _save(_folder(data), origin, replace)
    except policy.Refused as exc:
        raise Refused(exc.code) from None
    return "dashboard"


def _save(folder: Path, origin: str, replace: bool) -> None:
    path, part = folder / FILE_NAME, folder / PART_NAME
    _check("folder", permissions.make_private_dir, folder)      # one that exists is only checked
    if _check("file", permissions.check_file, path, private=False) and not replace:
        raise Refused("already_set")
    if _check("file", permissions.check_file, part, private=False):      # from a run that died; the store lock is ours
        os.unlink(part)
    body = json.dumps({"dashboard_origin": origin}).encode("ascii") + b"\n"
    fd = win_io.open_file(part, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "wb") as file:
            file.write(body)
            file.flush()
            os.fsync(file.fileno())
        if _check("file", permissions.read_private_file, part, limit=MAX_CONFIG) != body:
            raise Refused("storage_error")
        win_io.replace(part, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(part)
        raise
    win_io.sync_dir(folder, nofollow=True)


def _remove(data: Path) -> str:
    """Delete the address, also a damaged or readable one. It needs no store, so it works with Spaces off and on HOLD.
    A link, a file with a second name, or one that others may change is left alone."""
    folder = _folder(data)
    if not os.path.lexists(folder):
        return "off"
    _check("folder", permissions.check_dir, folder, private=False)
    found = [path for path in (folder / FILE_NAME, folder / PART_NAME)
             if _check("file", permissions.check_file, path, private=False)]
    for path in found:
        path.unlink(missing_ok=True)
    if found:
        win_io.sync_dir(folder, nofollow=True)
    return "off"


def _options(argv: list) -> dict:
    """The options of ``set``, each at most once. An unknown one is a usage error that does not repeat it."""
    given, rest = {}, iter(argv)
    for word in rest:
        if word in given or word not in ("--origin", "--replace", *ATTESTED):
            raise Refused("usage")
        given[word] = next(rest, None) if word == "--origin" else True
    if not given.get("--origin"):
        raise Refused("usage")
    for word, code in ATTESTED.items():
        if word not in given:
            raise Refused(code)
    if not _is_origin(given["--origin"]):
        raise Refused("invalid_origin")
    return given


def _workspace() -> Path:
    from . import cli
    try:
        return cli.workspace()
    except cli.Refused as exc:
        raise Refused(exc.args[0]) from None


def _run(argv: list) -> str:
    if argv == ["status"]:
        return _status(_workspace())
    if argv == ["remove"]:
        return _remove(_workspace())
    if argv[:1] != ["set"]:
        raise Refused("usage")
    given = _options(argv[1:])
    return _set(_workspace(), given["--origin"], "--replace" in given)


def main(argv: list) -> int:
    """``argv`` is what follows ``links``."""
    if argv in (["help"], ["-h"], ["--help"]):
        sys.stdout.write(__doc__)
        return 0
    code = 0
    try:
        reply = {"ok": True, "mode": _run(argv)}
    except Refused as exc:
        reply, code = {"ok": False, "code": exc.args[0]}, 2 if exc.args[0] == "usage" else 1
    except Exception:  # noqa: BLE001 -- the text of an error may name a private path or the address
        reply, code = {"ok": False, "code": "storage_error"}, 1
    sys.stdout.write(json.dumps(reply, indent=1) + "\n")
    sys.stdout.flush()
    return code
