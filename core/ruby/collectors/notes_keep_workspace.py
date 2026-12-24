"""Google Keep for Google Workspace accounts, live and read-only (issue #40, review revA1 F2).

Google offers the Keep API only to Workspace administrators: "The Google Keep API is a RESTful API used to create apps
allowing enterprise administrators to manage Google Keep notes" (developers.google.com/workspace/keep/api/guides). The
sign-in it permits is a service account that a super administrator has given domain-wide delegation
(developers.google.com/identity/protocols/oauth2/service-account). Personal accounts cannot use it; they keep the
Google Takeout copy (``notes_keep``).

What the person gives Ruby (Controls stores only these two, never the key's content): ``key_file``, the service-account
key file the administrator handed over (it must be private to this user), and ``mailbox``, the one Workspace address
whose notes are read. The administrator authorizes the scope ``https://www.googleapis.com/auth/keep.readonly`` only.

One read, inside one disposable worker process (:func:`_worker`, the same pattern as ``notes_mcp``), so the key and
the access token never reach the process that runs the tick:

1. the key file is read with the private-file check (``missions.permissions.read_private_file``);
2. a JWT (RS256, ``sub`` = the mailbox, ``scope`` = ``keep.readonly``, one hour) is signed with the ``cryptography``
   package Hermes' own environment ships (attached like ``notes_mcp``'s SDK; nothing is installed) and exchanged at
   ``https://oauth2.googleapis.com/token``: the only POST;
3. ``GET https://keep.googleapis.com/v1/notes`` with ``filter=updateTime > "<since>"`` and ``pageSize``, following
   ``nextPageToken`` for at most :data:`MAX_PAGES` pages.

Only those two fixed addresses are ever used (:func:`_send`); a redirect is never followed (``redirect_refused``);
each answer is at most :data:`MAX_BYTES`; the whole read shares one deadline (``timeout_s``). Trashed notes are
skipped; a checklist becomes its lines (``[x]`` / ``[ ]``, nested items indented). Google's API gives no labels, so
under the notes contract every note has no folder and counts as work (or is not read when ``unmapped_lane`` is
``ignore``).

A failed, refused, cut-off or unexpected read raises :class:`~ruby.collectors.base.CollectorError` with a fixed code
(never ``[]``); codes and errors carry no key, token, address or note text. Tested only against invented answers:
the live service has not been called.
"""
from __future__ import annotations

import base64
import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlencode, urlsplit

from . import base, notes_contract

KIND = "keepworkspace"
TOKEN_URL = "https://oauth2.googleapis.com/token"
LIST_URL = "https://keep.googleapis.com/v1/notes"
SCOPE = "https://www.googleapis.com/auth/keep.readonly"
GRANT = "urn:ietf:params:oauth:grant-type:jwt-bearer"
PAGE_SIZE = 100
MAX_PAGES = 5
MAX_BYTES = 4_000_000
MAX_KEY_BYTES = 16384
MAILBOX_RE = re.compile(r"[A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9-]{1,63}(?:\.[A-Za-z0-9-]{1,63})+", re.ASCII)
DECLARATION = notes_contract.Declaration(
    KIND, True, "note title and text (checklists as lines)", "time the note was last changed",
    "the note's name in Google Keep", None,
    "a refused key or sign-in, a failed or unfinished list, or an unexpected answer fails the read")
_STAMP = re.compile(r"(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)(?:\.(\d{1,9}))?(Z|[+-]\d\d:\d\d)", re.ASCII)


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _when(value) -> datetime:
    m = _STAMP.fullmatch(value) if isinstance(value, str) else None
    if m is None:
        raise base.CollectorError("bad_output")
    frac = (m.group(2) or "0")[:6].ljust(6, "0")
    zone = "+00:00" if m.group(3) == "Z" else m.group(3)
    return datetime.fromisoformat(f"{m.group(1)}.{frac}{zone}").astimezone(timezone.utc)


def load_key(path) -> dict:
    """The service-account key: ``{"email", "pem"}``. The file must be private to this user."""
    from ..missions import permissions
    if not isinstance(path, str) or not Path(path).is_absolute():
        raise base.CollectorError("key_missing")
    try:
        raw = permissions.read_private_file(Path(path), limit=MAX_KEY_BYTES)
    except permissions.UnsafeStorage:
        raise base.CollectorError("key_not_private") from None
    except (OSError, ValueError):
        raise base.CollectorError("key_unreadable") from None
    if raw is None:
        raise base.CollectorError("key_missing")
    try:
        doc = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError, RecursionError):
        raise base.CollectorError("key_invalid") from None
    if (not isinstance(doc, dict) or doc.get("type") != "service_account"
            or not isinstance(doc.get("client_email"), str) or not MAILBOX_RE.fullmatch(doc["client_email"])
            or not isinstance(doc.get("private_key"), str) or "PRIVATE KEY-----" not in doc["private_key"]):
        raise base.CollectorError("key_invalid")
    return {"email": doc["client_email"], "pem": doc["private_key"].encode("ascii", "replace")}


def rs256(pem: bytes, data: bytes) -> bytes:
    """RSASSA-PKCS1-v1_5 with SHA-256, the only signature Google's token service accepts, with the ``cryptography``
    package of Hermes' own environment."""
    try:
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import padding, rsa
    except ImportError:
        raise base.CollectorError("signing_unavailable") from None
    try:
        key = serialization.load_pem_private_key(pem, password=None)
    except (ValueError, TypeError):
        raise base.CollectorError("key_invalid") from None
    if not isinstance(key, rsa.RSAPrivateKey):
        raise base.CollectorError("key_invalid")
    return key.sign(data, padding.PKCS1v15(), hashes.SHA256())


def assertion(key: dict, mailbox: str, now: datetime, sign) -> str:
    issued = int(now.timestamp())
    head = _b64(json.dumps({"alg": "RS256", "typ": "JWT"}, separators=(",", ":")).encode())
    claims = _b64(json.dumps({"iss": key["email"], "sub": mailbox, "scope": SCOPE, "aud": TOKEN_URL,
                              "iat": issued, "exp": issued + 3600}, separators=(",", ":")).encode())
    signature = sign(key["pem"], f"{head}.{claims}".encode("ascii"))
    return f"{head}.{claims}.{_b64(signature)}"


def _send(request, method, url, body, headers, *, deadline, clock=time.monotonic):
    """The only way out: POST to the token address, GET on the notes list, nothing else. Returns the JSON answer."""
    parts = urlsplit(url)
    allowed = (("POST", "https", "oauth2.googleapis.com", "/token", ""),
               ("GET", "https", "keep.googleapis.com", "/v1/notes", parts.query))
    if (method, parts.scheme, parts.netloc, parts.path, parts.query) not in allowed or parts.fragment:
        raise base.CollectorError("address_refused")
    left = deadline - clock()
    if left <= 0:
        raise base.CollectorError("timeout")
    try:
        status, raw = request(method, url, body=body, headers=headers, timeout=min(left, 15.0),
                              max_bytes=MAX_BYTES + 1)
    except Exception:  # noqa: BLE001 — never the message: it may hold the token or the address
        raise base.CollectorError("network_failed") from None
    if 300 <= status < 400:
        raise base.CollectorError("redirect_refused" if method == "GET" else "token_failed")
    if len(raw) > MAX_BYTES:
        raise base.CollectorError("response_too_large")
    return status, raw


def _json(raw):
    try:
        doc = json.loads(raw.decode("utf-8") or "null")
    except (ValueError, UnicodeDecodeError, RecursionError):
        raise base.CollectorError("bad_output") from None
    if not isinstance(doc, dict):
        raise base.CollectorError("bad_output")
    return doc


def _token(request, key, mailbox, now, sign, deadline, clock):
    body = urlencode({"grant_type": GRANT, "assertion": assertion(key, mailbox, now, sign)}).encode("ascii")
    status, raw = _send(request, "POST", TOKEN_URL, body, {"Content-Type": "application/x-www-form-urlencoded",
                                                           "Accept": "application/json"},
                        deadline=deadline, clock=clock)
    if status in (400, 401, 403):
        raise base.CollectorError("token_refused")
    if status != 200:
        raise base.CollectorError("token_failed")
    try:
        doc = _json(raw)
    except base.CollectorError:
        raise base.CollectorError("token_failed") from None
    token = doc.get("access_token")
    if not isinstance(token, str) or not token or len(token) > 4096 or not token.isprintable() or " " in token \
            or str(doc.get("token_type", "Bearer")).lower() != "bearer":
        raise base.CollectorError("token_failed")
    return token


def _lines(items, depth=0) -> list[str]:
    if not isinstance(items, list):
        raise base.CollectorError("bad_output")
    out = []
    for it in items:
        if not isinstance(it, dict):
            raise base.CollectorError("bad_output")
        text = (it.get("text") or {}).get("text", "") if isinstance(it.get("text") or {}, dict) else None
        if not isinstance(text, str):
            raise base.CollectorError("bad_output")
        out.append("  " * depth + ("[x] " if it.get("checked") is True else "[ ] ") + text)
        if depth == 0 and it.get("childListItems") is not None:
            out += _lines(it["childListItems"], 1)
    return out


def _item(n) -> dict | None:
    if not isinstance(n, dict):
        raise base.CollectorError("bad_output")
    if n.get("trashed") is True or n.get("trashTime"):
        return None
    name, title, body = n.get("name"), n.get("title", ""), n.get("body") or {}
    if not isinstance(name, str) or not re.fullmatch(r"notes/[A-Za-z0-9._~-]{1,200}", name):
        raise base.CollectorError("bad_output")
    if not isinstance(title, str) or not isinstance(body, dict):
        raise base.CollectorError("bad_output")
    if isinstance(body.get("list"), dict):
        text = "\n".join(_lines(body["list"].get("listItems") or []))
    else:
        text = (body.get("text") or {}).get("text", "") if isinstance(body.get("text") or {}, dict) else None
        if not isinstance(text, str):
            raise base.CollectorError("bad_output")
    return {"id": name, "title": title, "text": text, "modified": _when(n.get("updateTime")), "folder": None}


def read_items(cfg: dict, now: datetime, *, request, sign, clock=time.monotonic) -> list[dict]:
    """One complete read for the configured mailbox (see the module docstring); raises on any failure."""
    mailbox = cfg.get("mailbox")
    if not isinstance(mailbox, str) or not MAILBOX_RE.fullmatch(mailbox):
        raise base.CollectorError("mailbox_invalid")
    key = load_key(cfg.get("key_file"))
    deadline = clock() + float(cfg.get("timeout_s", 30))
    token = _token(request, key, mailbox, now, sign, deadline, clock)
    since = (now - timedelta(hours=float(cfg.get("since_h", 24)))).astimezone(timezone.utc)
    query = {"pageSize": PAGE_SIZE, "filter": f'updateTime > "{since.strftime("%Y-%m-%dT%H:%M:%SZ")}"'}
    items, page = [], None
    for _ in range(MAX_PAGES):
        url = LIST_URL + "?" + urlencode({**query, **({"pageToken": page} if page else {})})
        status, raw = _send(request, "GET", url, None, {"Authorization": f"Bearer {token}",
                                                        "Accept": "application/json"},
                            deadline=deadline, clock=clock)
        if status in (401, 403):
            raise base.CollectorError("list_refused")
        if status != 200:
            raise base.CollectorError("list_failed")
        doc = _json(raw)
        notes = doc.get("notes", [])
        if not isinstance(notes, list):
            raise base.CollectorError("bad_output")
        items += [it for it in (_item(n) for n in notes) if it is not None]
        page = doc.get("nextPageToken")
        if not page:
            return items
        if not isinstance(page, str) or len(page) > 2048:
            raise base.CollectorError("bad_output")
    raise base.CollectorError("too_many_notes")       # never a cut-off list


# ---------------------------------------------------------------- the worker (one disposable process)

_PASS_ENV = ("HOME", "USERPROFILE", "LOCALAPPDATA", "SYSTEMROOT", "SystemRoot", "TEMP", "TMP", "TMPDIR",
             "DEVELOPER_DIR", "HERMES_HOME", "HERMES_AGENT_DIR")
_ENTRY = ("import sys; sys.path.insert(0, sys.argv[1]); from ruby.collectors import notes_keep_workspace as m; "
          "m._main()")
_CODE = re.compile(r"[a-z][a-z0-9_]{0,39}", re.ASCII)


def _request(method, url, *, body=None, headers=None, timeout, max_bytes):
    from .. import outbound_http
    return outbound_http.request(method, url, body=body, headers=headers, timeout=timeout, max_bytes=max_bytes,
                                 follow_redirects=False)


def _worker(cfg: dict, now: datetime) -> list[dict]:
    key_file, mailbox = cfg.get("key_file"), cfg.get("mailbox")
    if not isinstance(key_file, str) or not Path(key_file).is_absolute():
        raise base.CollectorError("key_missing")
    if not isinstance(mailbox, str) or not MAILBOX_RE.fullmatch(mailbox):
        raise base.CollectorError("mailbox_invalid")
    if os.getenv("RUBY_NO_NETWORK") == "1":
        raise base.CollectorError("network_off")
    from .. import paths
    env = {k: v for k, v in os.environ.items() if k in _PASS_ENV}
    env["HERMES_AGENT_DIR"] = str(paths.hermes_agent_dir())
    env["HERMES_DISABLE_LAZY_INSTALLS"] = "1"
    seconds = float(cfg.get("timeout_s", 30))
    req = {"key_file": key_file, "mailbox": mailbox, "now": now.isoformat(),
           "cfg": {"since_h": cfg.get("since_h", 24), "timeout_s": seconds}}
    try:
        proc = subprocess.run([sys.executable, "-I", "-B", "-c", _ENTRY, str(Path(__file__).resolve().parents[2])],
                              input=json.dumps(req), capture_output=True, text=True, env=env, timeout=seconds + 10)
    except subprocess.TimeoutExpired:
        raise base.CollectorError("timeout") from None
    except OSError:
        raise base.CollectorError("worker_unavailable") from None
    if proc.returncode != 0 or len(proc.stdout) > 2 * MAX_BYTES * MAX_PAGES:
        raise base.CollectorError("keep_failed")          # stderr is never read: nothing of it is kept or shown
    try:
        out = json.loads(proc.stdout)
    except ValueError:
        raise base.CollectorError("bad_output") from None
    if isinstance(out, dict) and isinstance(out.get("error"), str) and _CODE.fullmatch(out["error"]):
        raise base.CollectorError(out["error"])
    if not isinstance(out, dict) or not isinstance(out.get("items"), list):
        raise base.CollectorError("bad_output")
    return out["items"]


def _main() -> None:   # the worker process (``python -I -B -c`` from :func:`_worker`)
    import logging
    logging.disable(logging.CRITICAL)
    out, sys.stdout = sys.stdout, sys.stderr
    try:
        agent = os.environ.get("HERMES_AGENT_DIR")
        if agent:
            sys.path.insert(0, agent)
            from .. import paths
            try:
                paths.attach_hermes_packages(Path(agent))
            except Exception:  # noqa: BLE001 — packages already on this Python, or signing reports unavailable
                pass
        request = json.loads(sys.stdin.read(65536))
        now = datetime.fromisoformat(request["now"])
        cfg = {**request.get("cfg", {}), "key_file": request["key_file"], "mailbox": request["mailbox"]}
        items = read_items(cfg, now, request=_request, sign=rs256)
        result = {"items": [{**it, "modified": it["modified"].isoformat()} for it in items]}
    except base.CollectorError as exc:
        result = {"error": exc.code if _CODE.fullmatch(str(exc.code)) else "keep_failed"}
    except Exception:  # noqa: BLE001 — no message, path, key, token or note text ever leaves the worker
        result = {"error": "keep_failed"}
    finally:
        sys.stdout = out
    out.write(json.dumps(result, ensure_ascii=False))


class KeepWorkspace:
    declaration = DECLARATION

    def read(self, cfg: dict, now: datetime) -> list[dict]:
        return _worker(cfg, now)


def reader() -> KeepWorkspace:
    return KeepWorkspace()
