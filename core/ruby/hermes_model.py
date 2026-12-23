"""Beta 6 model4: an explicit Hermes model route (local or cloud) for ``router.Router`` (``"client": "hermes"``).

Ruby never sees a URL, key or token here. The host (the Hermes plugin runtime) injects, in memory and in code:

- ``llm``: the profile-bound Hermes LLM facade. Its ``complete`` must have the shape of Hermes'
  ``agent.plugin_llm.PluginLlm.complete(messages, *, provider, model, temperature, max_tokens, timeout, purpose)``
  returning an object with ``text``, ``provider``, ``model`` and ``usage`` (``input_tokens``, ``output_tokens``,
  ``cost_usd``). Hermes owns routing and authentication; Ruby passes only the reviewed route id and the exact model
  id. privacy10: Ruby never passes ``profile=`` (Hermes would forward it to the endpoint as
  ``metadata.auth_profile``; it selects no credential), so the consent's ``account`` is a label kept in Ruby only.
- ``inventory``: a zero-argument callable returning the profile's current ``provider_choices.discover`` inventory.
  It is re-read before and after every request, so a route removed or changed in Hermes is refused immediately.
- ``choice_current``: a zero-argument callable telling whether the user's saved Ruby model choice is still exactly
  this consent (revocation on Ruby's side, immediately effective).
- ``ledger``: the request / token / cost budget store (:class:`FileLedger` for a durable one, :class:`MemoryLedger`
  in tests). There is no default.

Nothing here comes from a configuration string: ``router.json`` only names the route alias, account alias and model,
and :class:`HermesModel` must match them exactly. There is no fallback of any kind, no automatic cloud, no GPU /
slot requirement for a cloud route and no idle claim: an idle-dependent gate (``Router.wait_ready``) opens only when
the consent explicitly includes the ``dream`` scope.
"""
from __future__ import annotations

import contextlib
import hashlib
import json
import math
import os
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from . import provider_choices, win_io

SCOPES = ("judge", "dream")       # what a consent may cover; the caller names its purpose on every request
# The overnight dream's own purpose. It is never part of a check-in consent: the older ``dream`` scope above was shown
# without the overnight warning, so it does not open the dream.
OVERNIGHT = "overnight"
OVERNIGHT_SCOPES = frozenset({OVERNIGHT})
LEDGER_SCHEMA = "ruby-hermes-ledger/v1"
LEDGER_DAYS_KEPT = 3
MAX_REQUESTS_PER_DAY = 10_000
MAX_TOKENS_PER_DAY = 20_000_000
MAX_COST_USD_PER_DAY = 1_000.0
_LABEL = re.compile(r"[a-z0-9][a-z0-9_.-]{0,79}")
_MODEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/@+-]{0,199}")
_SHA = re.compile(r"[0-9a-f]{64}")
_GRANT = re.compile(r"[0-9a-f]{32}")
MAX_LEDGER_BYTES = 262_144


class Refused(Exception):
    """A content-free refusal code (``revoked``, ``quota_requests``, ...)."""


@dataclass(frozen=True)
class Limits:
    """Per UTC day, per consent. A cloud route needs a positive cost cap and per-request reserve (charged up front,
    trued up to the host's reported cost; an unreported cost keeps the reserve). A local route has no cost."""
    max_requests_per_day: int
    max_tokens_per_day: int
    max_cost_usd_per_day: float = 0.0
    reserve_usd_per_request: float = 0.0

    def check(self, location: str) -> None:
        for v, hi in ((self.max_requests_per_day, MAX_REQUESTS_PER_DAY), (self.max_tokens_per_day, MAX_TOKENS_PER_DAY)):
            if isinstance(v, bool) or not isinstance(v, int) or not 1 <= v <= hi:
                raise ValueError("invalid limits")
        for v in (self.max_cost_usd_per_day, self.reserve_usd_per_request):
            if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) \
                    or not 0 <= v <= MAX_COST_USD_PER_DAY:
                raise ValueError("invalid limits")
        if location == "cloud" and not (0 < self.reserve_usd_per_request <= self.max_cost_usd_per_day):
            raise ValueError("cloud route needs a cost cap and a per-request reserve")
        if location == "local" and (self.max_cost_usd_per_day or self.reserve_usd_per_request):
            raise ValueError("local route has no cost")


def valid_scopes(scopes) -> bool:
    """A check-in consent (a subset of ``SCOPES``) or the overnight one, never both in one consent."""
    return isinstance(scopes, frozenset) and bool(scopes) and (scopes <= set(SCOPES) or scopes == OVERNIGHT_SCOPES)


@dataclass(frozen=True)
class Consent:
    """One explicit, scoped choice. Any change of route descriptor (including its endpoint), label, model, profile,
    scopes or limits changes the disclosure and needs a new consent. ``account`` is the user's label for this choice,
    kept in Ruby (``router.json``, the ledger key); it is never sent to Hermes or the provider."""
    route: provider_choices.Adapter
    account: str
    model: str
    profile: str
    scopes: frozenset
    limits: Limits
    disclosure_sha256: str
    grant: str = ""   # provider5: the random id ``model_binding.ConsentStore.grant`` issued; "" = never granted

    def check(self) -> None:
        if not isinstance(self.grant, str) or (self.grant and not _GRANT.fullmatch(self.grant)):
            raise ValueError("invalid consent grant")
        if not isinstance(self.route, provider_choices.Adapter) or self.route.role != "model":
            raise ValueError("invalid consent route")
        if not self.route.endpoint:   # privacy10: a consent always names and binds where the requests go
            raise ValueError("invalid consent route endpoint")
        if not all(isinstance(x, str) and _LABEL.fullmatch(x) for x in (self.account, self.profile)):
            raise ValueError("invalid consent account or profile")
        if not isinstance(self.model, str) or not _MODEL.fullmatch(self.model):
            raise ValueError("invalid consent model")
        if not valid_scopes(self.scopes):
            raise ValueError("invalid consent scopes")
        if self.scopes == OVERNIGHT_SCOPES and self.route.location != "cloud":
            raise ValueError("an overnight consent treats its route as remote")
        if not isinstance(self.limits, Limits):
            raise ValueError("invalid consent limits")
        self.limits.check(self.route.location)
        if not isinstance(self.disclosure_sha256, str) or not _SHA.fullmatch(self.disclosure_sha256):
            raise ValueError("invalid disclosure hash")
        if self.disclosure_sha256 != disclosure_sha256(self.route, self.account, self.model, self.profile,
                                                       self.scopes, self.limits):
            raise ValueError("consent does not match the shown disclosure")

    @property
    def key(self) -> str:
        """Content-free ledger key of this exact consent."""
        r = self.route
        ident = "|".join((r.key, r.binding, r.location, self.account, self.model, self.profile,
                          ",".join(sorted(self.scopes)), r.endpoint))
        return hashlib.sha256(ident.encode()).hexdigest()[:32]


def endpoint_text(endpoint: str) -> str:
    """How a route's endpoint descriptor is named to the user (no credential is ever part of it)."""
    if endpoint.startswith("hermes:"):
        return f"Hermes' built-in endpoint for provider {endpoint.split(':', 1)[1]}"
    return endpoint or "not recorded"


def disclosure(route, account: str, model: str, profile: str, scopes, limits: Limits) -> str:
    """The data-sharing and cost text shown once per selected scope; the consent stores its hash. privacy10: it names
    the Hermes provider id and the endpoint, so a different provider or endpoint is a different confirmation."""
    endpoint = endpoint_text(getattr(route, "endpoint", ""))
    if frozenset(scopes) == OVERNIGHT_SCOPES:
        return _overnight_disclosure(route, endpoint, account, model, profile, limits)
    if route.location == "local":
        where = (f"at {endpoint}, a reviewed local endpoint on this computer through Hermes. Local processing rests "
                 "on that review of this exact endpoint, not on its address")
    else:
        where = (f"wherever {endpoint} sends it, through Hermes; the provider receives the request. Ruby cannot "
                 "verify where a server computes, even one on this computer, so the cloud rules below apply")
    cost = ("No cost is charged by Ruby for a local route." if route.location == "local" else
            f"Cloud use is limited to {limits.max_cost_usd_per_day:.2f} USD per UTC day; each request reserves "
            f"{limits.reserve_usd_per_request:.4f} USD until Hermes reports its cost.")
    uses = ", ".join(sorted(scopes))
    data = ("The snapshot Ruby judges (calendar, task, mail summaries and learned facts it shows the model) is sent."
            if route.location == "local" else
            "Left out: items marked WORK or local-only, work mail and notes Ruby may only point to, items without a "
            "lane, patterns learned from WORK, and items in which Ruby recognises a password, key or other secret. "
            "Ruby's earlier messages about an item, with your replies and what changed since, are left out when they "
            "may hold work content or such a secret. The rest is sent. Ruby cannot recognise every secret. A request "
            "that would still hold WORK-lane or local-only content is refused.")
    return "\n".join([
        f"Model choice: route {route.key} ({'reviewed local' if route.location == 'local' else 'treated as remote'}), "
        f"Hermes provider {route.binding}, endpoint {endpoint}, model {model}, profile {profile}.",
        f"Label {account}: kept in Ruby only. It is not sent and does not choose an account; Hermes uses the "
        f"credentials it already has for provider {route.binding} in profile {profile}.",
        f"Used for: {uses}. Processing happens {where}.",
        data,
        "The request may include calendar, task and mail summaries, learned facts, your steering instructions, "
        "preferences and pattern hints. Summaries can include mail account descriptions, sender domains, calendar "
        "names and event identifiers. Limits count Ruby requests, not retries by Hermes or the provider.",
        f"Limits: {limits.max_requests_per_day} requests and {limits.max_tokens_per_day} tokens per UTC day. {cost}",
        "No other model, route, provider or endpoint is used if this one is unavailable. Turning the choice off, "
        "removing the route in Hermes or changing its provider or endpoint stops requests before the next one is "
        "sent.",
    ])


def _overnight_disclosure(route, endpoint: str, account: str, model: str, profile: str, limits: Limits) -> str:
    """What the overnight permission is granted for (:func:`disclosure` with ``OVERNIGHT_SCOPES``)."""
    return "\n".join([
        "WARNING: OVERNIGHT CONTENT MAY LEAVE THIS COMPUTER. This is off by default and separate from the permission "
        "for check-ins.",
        f"Model choice: route {route.key} (treated as remote), Hermes provider {route.binding}, endpoint {endpoint}, "
        f"model {model}, profile {profile}. Label {account} is kept in Ruby only.",
        f"While you sleep, Ruby's overnight dream sends requests through Hermes wherever {endpoint} sends them; the "
        "provider receives them. Ruby cannot verify where a server computes, even one on this computer, and cannot "
        "tell whether it is busy.",
        "Sent: learned facts from the day, open follow-ups found in your conversations or handed to Ruby by other "
        "tools, titles and dates of open personal and business tasks, titles and times of the coming days of personal "
        "and business calendar events, evenings with nothing scheduled, and general patterns of when a message helped.",
        "Never sent: items marked WORK or local-only, items without a lane, patterns learned from WORK, items in which "
        "Ruby recognises a password, key or other secret, and the opt-in context store. Ruby cannot recognise every "
        "secret.",
        f"Limits for the dream alone, added to the check-in limits: {limits.max_requests_per_day} requests, "
        f"{limits.max_tokens_per_day} tokens and {limits.max_cost_usd_per_day:.2f} USD per UTC day; each request "
        f"reserves {limits.reserve_usd_per_request:.4f} USD until Hermes reports its cost. Limits count Ruby "
        "requests, not retries by Hermes or the provider, which can send the same content again. If Ruby is stopped "
        "during a request, its next run that night can send the same content again; each of these counts toward the "
        "limits.",
        "No other model, route, provider or endpoint is used if this one is unavailable. Revoking this permission, "
        "turning the model choice off or changing its provider, endpoint or model in Hermes stops requests before "
        "the next one is sent. A request already sent cannot be taken back.",
    ])


def disclosure_sha256(route, account, model, profile, scopes, limits) -> str:
    return hashlib.sha256(disclosure(route, account, model, profile, scopes, limits).encode()).hexdigest()


def network_disabled() -> bool:
    return os.environ.get("RUBY_NO_NETWORK") == "1"


# ---------- budget ledgers ----------

def _private_fd(fd: int, code: str) -> None:
    """The descriptor is a regular file owned by this user and private to it (POSIX mode and, on macOS, ACLs; on
    Windows the owner, DACL and single hard link read from the handle)."""
    from .missions import permissions  # local import: the shared owner-only checks
    try:
        permissions.check_fd(fd, private=True)
    except (permissions.UnsafeStorage, OSError):
        raise Refused(code) from None


@contextlib.contextmanager
def _exclusive(path: Path, code: str):
    """Hold the exclusive cross-process lock on ``<path>.lock``: an owner-only regular file opened without following
    a link or other reparse point (:func:`ruby.win_io.open_file`), then ``flock`` on POSIX or ``LockFileEx`` on
    Windows (:func:`ruby.win_io.lock`), released when the block ends. An unsafe lock file refuses with ``code``."""
    try:
        fd = win_io.open_file(str(path) + ".lock", os.O_RDWR | os.O_CREAT, 0o600)
    except OSError:
        raise Refused(code) from None
    try:
        _private_fd(fd, code)
        win_io.lock(fd, exclusive=True, blocking=True)
        try:
            yield
        finally:
            if win_io.IS_WINDOWS:   # POSIX releases on close, as before; Windows unlocks explicitly first
                with contextlib.suppress(OSError):   # closing the handle below releases the lock as well
                    win_io.unlock(fd)
    finally:
        os.close(fd)


def _atomic_private_write(path: Path, data: bytes, code: str) -> None:
    """Owner-only temp file created exclusively, never through a planted link or reparse point, checked private on
    its descriptor before any byte is written (Windows applies no mode bits, so the inherited DACL must already be
    owner-only, else ``code``), fsynced, then renamed over ``path`` (:func:`ruby.win_io.replace`: ``os.replace``;
    write-through ``MoveFileExW`` on Windows). Any failure removes the temp file and leaves ``path`` as it was."""
    tmp = path.with_name(path.name + ".tmp")
    try:
        os.unlink(tmp)   # a leftover from a crash (or a planted link) is removed, never followed
    except FileNotFoundError:
        pass
    fd = win_io.open_file(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        try:
            _private_fd(fd, code)
            view = memoryview(data)
            while view:
                view = view[os.write(fd, view):]
            os.fsync(fd)
        finally:
            os.close(fd)
        win_io.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


def _charge(state: dict, key: str, day: str, tokens: int, cost: float, limits: Limits) -> None:
    row = state.setdefault(day, {}).setdefault(key, {"requests": 0, "tokens": 0, "cost": 0.0})
    if row["requests"] + 1 > limits.max_requests_per_day:
        raise Refused("quota_requests")
    if row["tokens"] + tokens > limits.max_tokens_per_day:
        raise Refused("quota_tokens")
    if cost and row["cost"] + cost > limits.max_cost_usd_per_day + 1e-12:
        raise Refused("quota_cost")
    row["requests"] += 1
    row["tokens"] += tokens
    row["cost"] = round(row["cost"] + cost, 9)


def _adjust(state: dict, key: str, day: str, tokens: int, cost: float) -> None:
    row = state.setdefault(day, {}).setdefault(key, {"requests": 0, "tokens": 0, "cost": 0.0})
    row["tokens"] = max(0, row["tokens"] + tokens)
    row["cost"] = max(0.0, round(row["cost"] + cost, 9))


class MemoryLedger:
    """In-process ledger (tests, single process). A tick is one process, so production needs :class:`FileLedger`."""

    def __init__(self):
        self.state: dict = {}

    def charge(self, key, day, *, tokens, cost, limits):
        trial = json.loads(json.dumps(self.state))
        _charge(trial, key, day, tokens, cost, limits)
        self.state = trial

    def adjust(self, key, day, *, tokens, cost):
        _adjust(self.state, key, day, tokens, cost)

    def usage(self, key, day) -> dict:
        return dict(self.state.get(day, {}).get(key, {"requests": 0, "tokens": 0, "cost": 0.0}))


class FileLedger:
    """Durable owner-only JSON ledger under an exclusive lock (``flock`` on POSIX, ``LockFileEx`` on Windows); atomic
    replace; bounded to the last few days. An unreadable, malformed, oversized, linked (symlink, junction or other
    reparse point) or not owner-only file refuses (``ledger_unreadable`` / ``ledger_unsafe``) instead of resetting
    the budget. POSIX and native Windows (:mod:`ruby.win_io`)."""

    def __init__(self, path):
        self.path = Path(path)

    def _locked(self, fn):
        with _exclusive(self.path, "ledger_unsafe"):
            state = self._read()
            out = fn(state)
            if out is not None:
                return out
            for day in sorted(state)[:-LEDGER_DAYS_KEPT]:
                state.pop(day)
            self._write(state)
            return None

    def _read(self) -> dict:
        try:
            fd = win_io.open_file(self.path, os.O_RDONLY)
        except FileNotFoundError:
            return {}
        except OSError:   # a link / reparse point (ELOOP) or an unreadable file never means a fresh budget
            raise Refused("ledger_unsafe") from None
        try:
            _private_fd(fd, "ledger_unsafe")
            raw = os.read(fd, MAX_LEDGER_BYTES + 1)
        except OSError:
            raise Refused("ledger_unreadable") from None
        finally:
            os.close(fd)
        if len(raw) > MAX_LEDGER_BYTES:
            raise Refused("ledger_unreadable")
        try:
            doc = json.loads(raw.decode("utf-8"))
        except ValueError:
            raise Refused("ledger_unreadable") from None
        if not isinstance(doc, dict) or doc.get("schema") != LEDGER_SCHEMA or not isinstance(doc.get("days"), dict):
            raise Refused("ledger_unreadable")
        return doc["days"]

    def _write(self, state: dict) -> None:
        _atomic_private_write(self.path, json.dumps({"schema": LEDGER_SCHEMA, "days": state}, sort_keys=True).encode(),
                              "ledger_unsafe")

    def charge(self, key, day, *, tokens, cost, limits):
        self._locked(lambda s: _charge(s, key, day, tokens, cost, limits))

    def adjust(self, key, day, *, tokens, cost):
        self._locked(lambda s: _adjust(s, key, day, tokens, cost))

    def usage(self, key, day) -> dict:
        found = {}
        self._locked(lambda s: found.update(s.get(day, {}).get(key, {"requests": 0, "tokens": 0, "cost": 0.0})) or 0)
        return found


# ---------- the injected binding ----------

def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


class HermesModel:
    """The host capability for one explicit consent. Construction validates shape only; every request re-checks."""

    def __init__(self, *, consent: Consent, profile: str, llm, inventory, choice_current, ledger, now=_utc_now):
        if not isinstance(consent, Consent):
            raise ValueError("consent required")
        consent.check()
        if profile != consent.profile:
            raise ValueError("capability is bound to another profile")
        if not callable(getattr(llm, "complete", None)):
            raise ValueError("llm capability required")
        for f in (inventory, choice_current, now):
            if not callable(f):
                raise ValueError("host callables required")
        if not (callable(getattr(ledger, "charge", None)) and callable(getattr(ledger, "adjust", None))):
            raise ValueError("ledger required")
        self.consent, self.profile, self.llm = consent, profile, llm
        self._inventory, self._choice_current, self.ledger, self._now = inventory, choice_current, ledger, now

    @property
    def location(self) -> str:
        return self.consent.route.location

    def day(self) -> str:
        t = self._now()
        if not isinstance(t, datetime) or t.tzinfo is None:
            raise Refused("clock_invalid")
        return t.astimezone(timezone.utc).date().isoformat()

    def refusal(self) -> str | None:
        """Immediate checks before (and after) any request: network switch, Ruby-side choice, Hermes inventory."""
        if network_disabled():
            return "no_network"
        try:
            if self._choice_current() is not True:
                return "revoked"
        except Exception:  # noqa: BLE001 — an unanswerable revocation check fails closed
            return "revoked"
        c = self.consent
        try:
            got = provider_choices.resolve(self._inventory(), role="model", key=c.route.key, feature="chat",
                                           cloud_consent=c.route if c.route.location == "cloud" else None)
        except Exception:  # noqa: BLE001 — route gone, changed or now needs another consent
            return "route_unavailable"
        if got != c.route:
            return "route_unavailable"
        return None

    def call(self, messages, *, temperature, max_tokens, timeout, purpose):
        c = self.consent
        # privacy10: no ``profile=``. The label stays in Ruby; Hermes picks the credentials for the provider itself.
        return self.llm.complete(messages, provider=c.route.binding, model=c.model, temperature=temperature,
                                 max_tokens=max_tokens, timeout=timeout, purpose=f"ruby:{purpose}")
