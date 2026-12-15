"""Hosted connector reads through the installed Hermes tool dispatch (Beta 4 transport).

:func:`read` runs one allowlisted connector read for an explicitly named account and returns the provider's data dict,
or raises :class:`~ruby.collectors.base.CollectorError` whose ``code`` is a short fixed string (never a provider
message, URL, account name or argument).

How a call travels (installed Hermes, ``tools/calls.py`` + ``tools/connectors``):

- ``tools.calls.handle_function_call(tool, args, enabled_toolsets=["connections"])``: the same entry the agent loop,
  ``execute_code`` RPC and connector batches use, so the hosted-scope allowlist, the ``connections`` toolset gate,
  ``tool_request`` middleware and plugin ``pre_tool_call`` policy (block / approve) all apply to Ruby's call.
- ``dispatch_connector_call`` -> ``run_remote``: fails closed when connectors are unavailable for the profile
  (``tools.connectors.enabled`` false, no entitlement) and never creates or refreshes an identity: with no Nous
  identity yet it answers ``NOT_SET_UP`` without a request. Ruby never calls ``manage_connections`` and never follows
  a ``connect_url``.
- Account binding: the account rides as the ``connector_alias`` argument (the only account selector Hermes exposes;
  the gateway strips and resolves it). The result must name the same account (``account``) or the read is refused;
  ``ALIAS_REQUIRED`` / ``ALIAS_UNKNOWN`` / ``CONNECTION_REQUIRED`` / ``CONNECTION_EXPIRED`` fail closed.
- Data-use: a result that carries data-use requirements (``no_training`` / ``zero_retention``) is refused, because
  Ruby cannot pass those guarantees on to what later reads its records.

Bounds: at most one dispatch in flight per allowlisted tool (so at most ``len(TOOLS)`` per process); the wait is
``min(timeout, MAX_TIMEOUT_S)``. A dispatch that outlives its wait is abandoned (Python cannot cancel it; Hermes bounds
each gateway request itself) and holds its tool's slot until it returns, so later reads of that tool fail
``transport_busy`` instead of piling up, while reads of the other tools (a calendar read during a stuck Gmail read) go
ahead. Arguments and the result string are size-capped.
Nothing here prints or logs; Hermes' warnings are kept off stderr by a ``NullHandler`` when the process has none.

A host without the data-use collector (``collect_data_use``) is never dispatched: ``data_use_unenforced``.

:func:`google_counts` is the one exception to the data-use refusal, for counts only: it runs a private built-in
reducer (``private_inbox`` / ``private_agenda``, fixed per source, never a caller callback) inside this module, hands it
a read handle bound to the section's tool and account that accepts a page only when its data-use set is exactly empty
or ``{"no_training"}``, and returns only validated bounded integers. Even those counts are restricted: they are meant
for direct local deterministic use, not for ordinary snapshots, records, models or delivery.

Profile binding, checked before any dispatch: ``HERMES_HOME`` must be an explicit absolute path (no surrounding
whitespace, no ``~`` / variables; Hermes would strip a blank value to the platform default profile) that is not the
platform default root, else ``profile_unbound``; and Ruby's data dir (``RUBY_DATA`` wins) must be
``<HERMES_HOME>/workspace`` once both are resolved, else ``profile_mismatch``, so the connector identity used is the
one of the profile whose records Ruby writes.
"""
from __future__ import annotations

import contextvars
import copy
import importlib
import json
import logging
import math
import os
import re
import sys
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path

from .. import paths
from . import base
from .base import CollectorError

TOOLS = frozenset({
    "connectors__gmail__FETCH_EMAILS",
    "connectors__googlecalendar__EVENTS_LIST",
    "connectors__todoist_mcp__FIND_TASKS",
})
TOOLSETS = ("connections",)
TASK_ID = "ruby-hosted-read"
MAX_TIMEOUT_S = 120.0
MAX_ACCOUNT_CHARS = 128
MAX_ARGUMENTS_BYTES = 16 * 1024
MAX_RESPONSE_CHARS = 4 * 1024 * 1024
# Arguments Ruby never forwards: the account selector is set from ``account`` only, and these trigger Hermes' file
# transfer paths (downloads to disk, the user's device).
RESERVED_ARGUMENTS = frozenset({"connector_alias", "pull_to", "device", "materialize"})

# Gateway / Hermes error codes -> Ruby codes. Anything else is ``provider_error``.
ERROR_CODES = {
    "CONNECTION_REQUIRED": "connection_required",
    "CONNECTION_EXPIRED": "connection_expired",
    "ALIAS_REQUIRED": "account_ambiguous",
    "ALIAS_UNKNOWN": "account_unknown",
    "TOOL_NOT_ALLOWED": "tool_not_allowed",
    "TOOL_NOT_FOUND": "tool_unavailable",
    "INVALID_ARGUMENTS": "arguments_rejected",
    "PROVIDER_RATE_LIMITED": "rate_limited",
    "PROVIDER_TIMEOUT": "provider_timeout",
    "POLICY_UNAVAILABLE": "policy_unavailable",
    "INTERRUPTED": "interrupted",
}
# A provider-side result envelope (``{"successful", "data", "error"}``) is unwrapped only when it has no other keys.
_ENVELOPE_KEYS = frozenset({"successful", "data", "error", "log_id", "logId"})

# One slot per tool, held by the running dispatch thread and released when it returns (even after a timeout).
_slots = {tool: threading.Lock() for tool in sorted(TOOLS)}


def read(tool, arguments, *, account, timeout) -> dict:
    """One hosted read: the provider's data dict, or :class:`CollectorError`. See the module docstring."""
    if not isinstance(tool, str) or tool not in TOOLS:
        raise CollectorError("tool_not_allowed")
    account = _account(account)
    wait = _timeout(timeout)
    args = _arguments(arguments)
    args["connector_alias"] = account
    _profile()
    raw, data_use = _run(tool, args, wait)
    return _unwrap(raw, data_use, account)


# ---------------------------------------------------------------- protected counts

# source -> (private built-in reducer module, the one tool it may read, output field -> lowest valid value)
COUNTS = {
    "mail": ("private_inbox", "connectors__gmail__FETCH_EMAILS", {"unread": 0, "starred": 0}),
    "calendar": ("private_agenda", "connectors__googlecalendar__EVENTS_LIST", {"busy": 0, "next_minutes": -1}),
}
COUNT_POLICIES = (frozenset(), frozenset({"no_training"}))   # the only per-page data-use sets google_counts accepts
COUNT_MAX = 100_000
MINUTES_MAX = 168 * 60          # the connector window maximum (168 h) in minutes
COUNT_MAX_PAGES = 20
_ALIAS = re.compile(r"[a-z0-9][a-z0-9-]{0,31}")   # = collectors.config connector account alias
_CODE = re.compile(r"[a-z][a-z0-9_]{0,39}")


def google_counts(source, section, now) -> dict:
    """Bounded integer counts for ``source`` (``mail``: ``unread`` / ``starred``; ``calendar``: ``busy`` /
    ``next_minutes``) from its private built-in reducer, or :class:`CollectorError`. See the module docstring."""
    spec = COUNTS.get(source) if isinstance(source, str) else None
    if spec is None:
        raise CollectorError("source_unsupported")
    module, tool, fields = spec
    base.admit(section)
    account, budget = _count_section(section)
    if not isinstance(now, datetime) or now.utcoffset() is None:
        raise CollectorError("config_invalid")
    _profile()
    reduce = _reducer(module)
    sec = _detached(section)
    page = _CountRead(tool, account, budget)
    try:
        out, failed = _reduce(reduce, sec, now, page)
    finally:
        page.closed = True
    if page.failure is not None:      # a refused page fails the count even if the reducer caught the error
        raise CollectorError(page.failure)
    if failed is not None:
        raise CollectorError(failed)
    if page.pages == 0:
        raise CollectorError("no_pages")
    if time.monotonic() > page.deadline:
        raise CollectorError("timeout")
    return _counts(out, fields)


def _count_section(section) -> tuple[str, float]:
    if (not isinstance(section, dict) or section.get("provider") != "hermes"
            or section.get("enabled", True) is not True):
        raise CollectorError("config_invalid")
    account, lane, budget = section.get("account"), section.get("connector_lane"), section.get("timeout_s")
    if not isinstance(account, str) or not _ALIAS.fullmatch(account) or lane not in base.LANES:
        raise CollectorError("config_invalid")
    if (isinstance(budget, bool) or not isinstance(budget, (int, float)) or not math.isfinite(budget)
            or not 0 < budget <= MAX_TIMEOUT_S):
        raise CollectorError("config_invalid")
    return account, float(budget)


def _reducer(name: str):
    try:
        module = importlib.import_module(f"{__package__}.{name}")
    except Exception:  # noqa: BLE001 — absent or broken reducer: no count
        module = None
    reduce = getattr(module, "reduce", None)
    if not callable(reduce):
        raise CollectorError("reducer_unavailable")
    return reduce


def _detached(section) -> dict:
    try:
        sec = copy.deepcopy(section)
    except Exception:  # noqa: BLE001
        sec = None
    if not isinstance(sec, dict):
        raise CollectorError("config_invalid")
    return sec


def _reduce(reduce, sec: dict, now, page) -> tuple:
    """``(output, None)`` or ``(None, fixed code)``; the reducer's exception (and its text) is dropped here."""
    try:
        return reduce(sec, now, read=page), None
    except CollectorError as exc:
        code = exc.code
    except Exception:  # noqa: BLE001
        code = None
    return None, code if isinstance(code, str) and _CODE.fullmatch(code) else "reducer_failed"


def _counts(out, fields: dict) -> dict:
    if not isinstance(out, dict) or set(out) != set(fields):
        raise CollectorError("reducer_output_invalid")
    result = {}
    for name, low in fields.items():
        value = out[name]
        high = MINUTES_MAX if name == "next_minutes" else COUNT_MAX
        if type(value) is not int or not low <= value <= high:
            raise CollectorError("reducer_output_invalid")
        result[name] = value
    return result


class _CountRead:
    """The read handle a reducer gets: its source's one tool and the section's account only, at most
    :data:`COUNT_MAX_PAGES` pages within the section's ``timeout_s``, and each page's data-use set exactly empty or
    ``{"no_training"}``. The first refusal is kept in ``failure``; dead once :func:`google_counts` returns."""

    def __init__(self, tool: str, account: str, budget: float):
        self.tool, self.account = tool, account
        self.deadline = time.monotonic() + budget
        self.pages = 0
        self.failure = None
        self.closed = False

    def __call__(self, tool, arguments, *, account, timeout) -> dict:
        try:
            return self._page(tool, arguments, account, timeout)
        except CollectorError as exc:
            code = exc.code
        if self.failure is None and not self.closed:
            self.failure = code
        raise CollectorError(code)

    def _page(self, tool, arguments, account, timeout) -> dict:
        if self.closed:
            raise CollectorError("read_closed")
        if self.failure is not None:   # after a refused page nothing more is read
            raise CollectorError(self.failure)
        if not isinstance(tool, str) or tool != self.tool:
            raise CollectorError("tool_not_allowed")
        if not isinstance(account, str) or account != self.account:
            raise CollectorError("account_mismatch")
        wait = _timeout(timeout)
        args = _arguments(arguments)
        if self.pages >= COUNT_MAX_PAGES:
            raise CollectorError("too_many_pages")
        remaining = self.deadline - time.monotonic()
        if remaining <= 0:
            raise CollectorError("timeout")
        args["connector_alias"] = self.account
        _profile()
        self.pages += 1
        raw, data_use = _run(self.tool, args, min(wait, remaining))
        if type(data_use) is not frozenset or not all(isinstance(flag, str) for flag in data_use):
            raise CollectorError("data_use_unenforced")
        if data_use not in COUNT_POLICIES:
            raise CollectorError("data_use_restricted")
        return _decode(raw, self.account)


# ---------------------------------------------------------------- input checks

def _account(account) -> str:
    if (not isinstance(account, str) or not account or account != account.strip() or len(account) > MAX_ACCOUNT_CHARS
            or not account.isprintable()):
        raise CollectorError("account_invalid")
    return account


def _timeout(timeout) -> float:
    if isinstance(timeout, bool) or not isinstance(timeout, (int, float)):
        raise CollectorError("timeout_invalid")
    value = float(timeout)
    if not math.isfinite(value) or value <= 0:
        raise CollectorError("timeout_invalid")
    return min(value, MAX_TIMEOUT_S)


def _arguments(arguments) -> dict:
    """A detached JSON copy of the caller's arguments (never mutated, never shared with the dispatch thread)."""
    if not isinstance(arguments, dict) or any(not isinstance(k, str) for k in arguments):
        raise CollectorError("arguments_invalid")
    if any(k.casefold() in RESERVED_ARGUMENTS for k in arguments):
        raise CollectorError("arguments_invalid")
    try:
        text = json.dumps(arguments, allow_nan=False, ensure_ascii=False)
    except (TypeError, ValueError, RecursionError):
        text = None
    if text is None or len(text.encode("utf-8")) > MAX_ARGUMENTS_BYTES:
        raise CollectorError("arguments_invalid")
    return json.loads(text)


def _profile() -> None:
    """Refuse unless the process is bound to one explicit profile (see the module docstring)."""
    home = os.environ.get("HERMES_HOME", "")
    if not home or home != home.strip() or not home.isprintable() or not os.path.isabs(home) or os.path.expandvars(home) != home:
        raise CollectorError("profile_unbound")
    try:
        bound = Path(home).resolve()
        root = _platform_root().resolve()
        data = paths.data_dir().resolve()
    except (OSError, RuntimeError, ValueError):
        bound = root = data = None
    if bound is None or bound == root:
        raise CollectorError("profile_unbound")
    if data != bound / "workspace":
        raise CollectorError("profile_mismatch")


def _platform_root() -> Path:
    """Hermes' platform default home (the default profile), as ``hermes_constants`` derives it."""
    suffix = os.environ.get("HERMES_DATA_DIR_SUFFIX", "")
    if sys.platform == "win32":
        local = os.environ.get("LOCALAPPDATA", "").strip()
        return (Path(local) if local else Path.home() / "AppData" / "Local") / ("hermes" + suffix)
    return Path.home() / (".hermes" + suffix)


# ---------------------------------------------------------------- dispatch

def _run(tool: str, args: dict, wait: float):
    deadline = time.monotonic() + wait
    slot = _slots[tool]
    if not slot.acquire(timeout=wait):
        raise CollectorError("transport_busy")
    box: dict = {}
    done = threading.Event()

    def work() -> None:
        try:
            if time.monotonic() >= deadline:
                box["code"] = "timeout"
                return
            box["value"] = _host_dispatch(tool, args)
        except CollectorError as exc:
            box["code"] = exc.code
        except BaseException:  # noqa: BLE001 — host failures become a fixed code; their text may carry content
            box["code"] = "dispatch_failed"
        finally:
            slot.release()
            done.set()

    context = contextvars.copy_context()
    try:
        threading.Thread(target=context.run, args=(work,), name="ruby-hosted-read", daemon=True).start()
        started = True
    except RuntimeError:
        started = False
    if not started:
        slot.release()
        raise CollectorError("dispatch_failed")
    if not done.wait(max(0, deadline - time.monotonic())):
        raise CollectorError("timeout")
    if "code" in box:
        raise CollectorError(box["code"])
    return box["value"]


def _agent_dir() -> Path:
    return Path(os.environ.get("HERMES_AGENT_DIR") or (Path.home() / ".hermes" / "hermes-agent"))


def _host():
    """``(handle_function_call, collect_data_use)`` from the installed Hermes (``HERMES_AGENT_DIR`` or
    ``~/.hermes/hermes-agent``, first on ``sys.path`` as :func:`ruby.ideas.cron_api` does)."""
    root = logging.getLogger()
    if not root.handlers:   # Hermes logs warnings; never let them reach this process's stderr
        root.addHandler(logging.NullHandler())
    agent = str(_agent_dir())
    if agent not in sys.path:
        sys.path.insert(0, agent)
    try:
        from tools.calls import handle_function_call  # noqa: WPS433 (installed host dispatch)
        from tools.connectors.data_use import collect_data_use  # noqa: WPS433
    except Exception:  # noqa: BLE001 — any import failure: no host
        handle_function_call = collect_data_use = None
    if handle_function_call is None:
        raise CollectorError("host_unavailable")
    return handle_function_call, collect_data_use


def _host_dispatch(tool: str, args: dict):
    """``(result string, data-use requirements)`` from one policed host dispatch."""
    handle, collect = _host()
    if collect is None:   # no data-use collection: the requirement could not be seen, so nothing is dispatched
        raise CollectorError("data_use_unenforced")
    with collect() as sink:
        raw = handle(tool, args, task_id=TASK_ID, tool_call_id=f"ruby-{uuid.uuid4().hex}",
                     enabled_toolsets=list(TOOLSETS))
        return raw, frozenset(sink)


# ---------------------------------------------------------------- result

def _unwrap(raw, data_use, account: str) -> dict:
    if data_use:
        raise CollectorError("data_use_restricted")
    return _decode(raw, account)


def _decode(raw, account: str) -> dict:
    if not isinstance(raw, str):
        raise CollectorError("malformed_response")
    if len(raw) > MAX_RESPONSE_CHARS:
        raise CollectorError("response_too_large")
    try:
        doc = json.loads(raw)
    except (ValueError, RecursionError):
        doc = None   # raised below, outside the handler: the decode error holds the raw text
    if not isinstance(doc, dict):
        raise CollectorError("malformed_response")
    if "error" in doc:
        raise CollectorError(_error_code(doc["error"]))
    if "response" not in doc or set(doc) - {"response", "account"}:
        raise CollectorError("malformed_response")
    if doc.get("account") != account:
        raise CollectorError("account_mismatch")
    data = _provider_data(doc["response"])
    if not isinstance(data, dict):
        raise CollectorError("malformed_response")
    return data


def _error_code(error) -> str:
    if isinstance(error, dict):
        code = error.get("code")
        return ERROR_CODES.get(code, "provider_error") if isinstance(code, str) else "provider_error"
    return "dispatch_refused"   # a Hermes policy refusal (plugin block, hosted scope, toolset) is plain text


def _provider_data(data):
    if isinstance(data, dict) and "successful" in data and set(data) <= _ENVELOPE_KEYS:
        if data["successful"] is not True or data.get("error") or "data" not in data:
            raise CollectorError("provider_error")
        return data["data"]
    return data
