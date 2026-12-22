"""Beta 6 provider5: the explicit, persistent host binding for the Hermes model route (see docs/HERMES-MODEL.md).

``hermes_model.HermesModel`` is one in-memory capability; this module makes it reusable across fresh tick processes
and a long-running host alike:

- :func:`routes_from_hermes_config` classifies the profile's Hermes model routes against a reviewed catalog and
  feeds ``provider_choices.discover``. privacy10: every offered adapter names and binds the endpoint the profile
  configures now (:func:`route_endpoint`; unsafe or ambiguous provenance is not offered). A route is ``local`` only
  with an explicit reviewed assurance of one exact loopback endpoint that the Hermes LLM transport dials without a
  proxy; an address alone is never local. Hermes' own "local endpoint" test (LAN, Tailscale, ``*.local``,
  unqualified hosts, ``process://`` providers) is not "on this computer", and a hosted provider is never local.
- :class:`ConsentStore` keeps one explicit model consent per data dir, owner-only and atomic. Each grant gets a fresh
  random id; only the current grant is current, so a revoked, superseded or never-granted ``Consent`` object (or a
  copy of one) is refused even when its descriptor matches a later grant. A pre-privacy10 (v1) grant, which bound no
  endpoint, is never current (``consent_outdated``) and is recorded as ended on the next write.
- :func:`build_model` / :func:`router_factory` build the ``HermesModel`` / ``Router`` from the stored consent, the
  durable ``FileLedger`` budget and the injected host capabilities. Nothing is selected or granted here, nothing falls
  back, and no host means an actionable ``unavailable`` state, never a fake.
"""
from __future__ import annotations

import ipaddress
import json
import os
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Mapping
from urllib.parse import urlsplit

from . import hermes_model as hm
from . import provider_choices, win_io

CONSENT_FILE = "hermes-model-consent.json"
DREAM_CONSENT_FILE = "hermes-dream-consent.json"   # the overnight dream's own permission (DreamConsentStore)
LEDGER_FILE = "hermes-model-ledger.json"
CONSENT_SCHEMA = "ruby-hermes-consent/v2"   # privacy10: the route record binds the endpoint
CONSENT_SCHEMA_V1 = "ruby-hermes-consent/v1"   # pre-privacy10: read only to invalidate its grant explicitly
MAX_CONSENT_BYTES = 65_536
MAX_REVOKED = 64
MAX_REVIEWED = 64
_LABEL = re.compile(r"[a-z0-9][a-z0-9_.-]{0,79}")
_BINDING = re.compile(r"[a-z0-9][a-z0-9_.-]{0,79}(:[a-z0-9][a-z0-9_.-]{0,79})?")
PROXY_KEYS = ("HTTPS_PROXY", "HTTP_PROXY", "ALL_PROXY", "https_proxy", "http_proxy", "all_proxy")


# ---------- reviewed catalog and route classification ----------

@dataclass(frozen=True)
class ReviewedRoute:
    """One reviewed model route: Ruby alias, the Hermes provider id passed to ``PluginLlm.complete(provider=)``
    (``openrouter``, ``custom``, ``custom:<name>``, ...) and the reviewed processing location.

    privacy10: ``local`` is an explicit reviewed assurance, never inferred from an address. A local route must name
    the exact endpoint descriptor it was reviewed for (``endpoint``, a loopback URL); it is local only while the
    profile's current endpoint is exactly that one. A ``cloud`` route ("potentially remote") needs no endpoint here:
    its live endpoint is read from the profile on every inventory and bound into the adapter."""
    key: str
    binding: str
    location: str
    endpoint: str = ""

    def __post_init__(self):
        if not (isinstance(self.key, str) and _LABEL.fullmatch(self.key) and isinstance(self.binding, str)
                and _BINDING.fullmatch(self.binding) and self.location in ("local", "cloud")
                and isinstance(self.endpoint, str)
                and (not self.endpoint or provider_choices.ENDPOINT.fullmatch(self.endpoint))):
            raise ValueError("invalid reviewed route")

    def adapter(self, endpoint: str = "") -> provider_choices.Adapter:
        return provider_choices.Adapter("model", self.key, self.binding, frozenset({"chat"}), self.location,
                                        endpoint)


def _loopback(host: str) -> bool:
    host = host.strip("[]").lower()
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _no_proxy_covers(host: str, env: Mapping[str, str]) -> bool:
    """Conservative NO_PROXY match: ``*``, the exact host, or a loopback CIDR containing it. Anything Ruby cannot
    match here counts as proxied (Hermes' matcher may bypass more; never less for these forms)."""
    host = host.strip("[]").lower()
    entries = [e for k in ("NO_PROXY", "no_proxy") for e in re.split(r"[\s,]+", str(env.get(k) or "")) if e]
    for e in entries:
        e = e.lower()
        if e == "*" or e.strip("[]") == host or e.rsplit(":", 1)[0].strip("[]") == host:
            return True
        try:
            if ipaddress.ip_address(host) in ipaddress.ip_network(e, strict=False):
                return True
        except ValueError:
            continue
    return False


# Environment variables Hermes 759a620 reads to override a hosted provider's base URL
# (``ProviderConfig.base_url_env_var``) where the name is not ``<PROVIDER_ID>_BASE_URL``. Ruby cannot tell which one Hermes honours for a given credential, so
# any of them being set without a matching ``model.base_url`` refuses the route (``endpoint_ambiguous``): fail closed.
BASE_URL_VARS = {"openai-api": ("OPENAI_BASE_URL",), "lmstudio": ("LM_BASE_URL",), "zai": ("GLM_BASE_URL",),
                 "kimi-coding": ("KIMI_BASE_URL",), "alibaba": ("DASHSCOPE_BASE_URL",), "huggingface": ("HF_BASE_URL",),
                 "tencent-tokenhub": ("TOKENHUB_BASE_URL",), "tencent-tokenplan": ("TOKENPLAN_BASE_URL",),
                 "ollama-cloud": ("OLLAMA_BASE_URL",)}
MAX_ENDPOINT = 300


def endpoint_descriptor(url) -> tuple[str | None, str | None]:
    """``(descriptor, None)`` for a URL Ruby may name and bind, else ``(None, "endpoint_unsafe")``.

    The descriptor is ``scheme://host[:port][/path]`` (scheme and host lower-cased, trailing ``/`` dropped). A URL with
    user info, a query or a fragment may carry a credential, so it is refused rather than shown or stored; so is any
    scheme other than http/https, a missing host, a malformed port, whitespace or control characters."""
    if not isinstance(url, str):
        return None, "endpoint_unsafe"
    url = url.strip()
    if not url or len(url) > MAX_ENDPOINT or any(ord(ch) < 33 or ord(ch) == 127 for ch in url):
        return None, "endpoint_unsafe"
    try:
        parts = urlsplit(url)
        host, port = parts.hostname, parts.port
    except ValueError:
        return None, "endpoint_unsafe"
    if parts.scheme.lower() not in ("http", "https") or not host or parts.username is not None \
            or parts.password is not None or "@" in parts.netloc or parts.query or parts.fragment or "?" in url \
            or "#" in url:
        return None, "endpoint_unsafe"
    host = host.lower()
    netloc = (f"[{host}]" if ":" in host else host) + (f":{port}" if port is not None else "")
    desc = f"{parts.scheme.lower()}://{netloc}{parts.path.rstrip('/')}"
    if not provider_choices.ENDPOINT.fullmatch(desc):
        return None, "endpoint_unsafe"
    return desc, None


def _override_vars(binding: str) -> tuple:
    own = re.sub(r"[^A-Z0-9]", "_", binding.upper()) + "_BASE_URL"
    return (own, *BASE_URL_VARS.get(binding, ()))


def route_endpoint(binding: str, config: dict, custom: list, env: Mapping[str, str]) -> tuple[str | None, str | None]:
    """``(endpoint descriptor, None)`` of a Hermes route as this profile configures it now, else ``(None, problem)``.

    Provenance, read without any credential: ``custom`` -> ``model.base_url`` (``OPENAI_BASE_URL`` set to anything
    else is ``endpoint_ambiguous``); ``custom:<name>`` -> that ``custom_providers`` entry's single ``base_url``; any
    other provider id -> ``hermes:<id>`` only. Named providers may ignore configured URLs and use unexpected
    aliases; any configured endpoint or base URL environment override refuses the hosted route.
    Unsafe URLs are ``endpoint_unsafe``; a missing route is ``route_missing``."""
    main = config.get("model") if isinstance(config.get("model"), dict) else {}
    if binding == "custom" or binding.startswith("custom:"):
        if binding == "custom":
            if str(main.get("provider") or "").strip().lower() != "custom":
                return None, "route_missing"
            url = str(main.get("base_url") or "").strip()
            if not url:
                return None, "route_missing"
        else:
            name = binding.split(":", 1)[1]
            hits = [e for e in custom if isinstance(e, dict) and name in {
                str(e.get("provider_key") or "").strip().lower(), str(e.get("name") or "").strip().lower()}]
            if not hits:
                return None, "route_missing"
            urls = {str(e.get("base_url") or "").strip().rstrip("/") for e in hits}
            if len(urls) != 1 or not next(iter(urls)):
                return None, "route_ambiguous"
            url = next(iter(urls))
        desc, problem = endpoint_descriptor(url)
        if problem:
            return None, problem
        if binding == "custom":
            override = str(env.get("OPENAI_BASE_URL") or "").strip()
            if override and endpoint_descriptor(override)[0] != desc:
                return None, "endpoint_ambiguous"
        return desc, None
    if str(main.get("provider") or "").strip().lower() != binding:
        return None, "route_missing"   # only the profile's configured main provider is offered as a hosted route
    # Named providers may ignore model.base_url. Hermes also accepts registry aliases
    # and OAuth-specific overrides. No hosted override is safe to infer or ignore.
    if str(main.get("base_url") or "").strip():
        return None, "endpoint_ambiguous"
    if any(str(value or "").strip() for key, value in env.items()
           if key.upper().endswith("_BASE_URL") or key.upper() in _override_vars(binding)):
        return None, "endpoint_ambiguous"
    return f"hermes:{binding}", None


def classify(route: ReviewedRoute, config: dict, custom: list, env: Mapping[str, str]) -> tuple[str | None, str | None]:
    """``(location, None)`` when the reviewed location holds for this profile now, else ``(None, problem)``.

    ``cloud`` ("potentially remote") holds whenever the route resolves to a safe endpoint. ``local`` holds only for a
    route with an explicit reviewed endpoint assurance (``route.endpoint``) equal to the current endpoint, on a
    literal loopback address that the Hermes transport dials without a proxy. A loopback address alone never makes a
    route local: a local server may forward requests (Ollama ``*-cloud`` models, LiteLLM-style proxies)."""
    endpoint, problem = route_endpoint(route.binding, config, custom, env)
    if problem:
        return None, problem
    if route.location == "cloud":
        return "cloud", None
    if not route.endpoint or endpoint.startswith("hermes:"):
        return None, "local_unproven"   # no reviewed local assurance; a hosted provider never computes here
    if endpoint != route.endpoint:
        return None, "endpoint_changed"   # the assurance covers one exact endpoint, not the alias
    host = urlsplit(endpoint).hostname or ""
    if not _loopback(host):
        return None, "local_unproven"   # LAN / Tailscale / mDNS / container / process:// are not "this computer"
    if any(str(env.get(k) or "").strip() for k in PROXY_KEYS) and not _no_proxy_covers(host, env):
        return None, "local_via_proxy"   # Hermes' transport would dial the loopback URL through that proxy
    return "local", None


def routes_from_hermes_config(config: dict, reviewed, *, custom_providers: list, env: Mapping[str, str]) -> dict:
    """``{"model_routes": {binding: location}, "adapters": [Adapter], "issues": {key: code}}`` for
    ``provider_choices.discover``. ``custom_providers`` is Hermes' ``get_compatible_custom_providers(config)``.

    privacy10: each usable route's adapter carries the endpoint descriptor read from the profile *now*
    (:func:`route_endpoint`), so a consent or selection made for one endpoint never matches another. Routes with a
    problem get no adapter (only an issue code)."""
    reviewed = tuple(reviewed)
    if len(reviewed) > MAX_REVIEWED or not all(isinstance(r, ReviewedRoute) for r in reviewed):
        raise ValueError("invalid reviewed catalog")
    if not isinstance(config, dict) or not isinstance(custom_providers, list):
        raise ValueError("invalid host config")
    routes, issues, adapters = {}, {}, []
    by_binding: dict[str, set] = {}
    for r in reviewed:
        by_binding.setdefault(r.binding, set()).add(r.location)
    for r in reviewed:
        if len(by_binding[r.binding]) > 1:
            issues[r.key] = "binding_conflict"   # one Hermes route cannot be reviewed as both local and cloud
            continue
        location, problem = classify(r, config, custom_providers, env)
        if problem:
            issues[r.key] = problem
            continue
        routes[r.binding] = location
        adapters.append(r.adapter(route_endpoint(r.binding, config, custom_providers, env)[0]))
    return {"model_routes": routes, "adapters": adapters, "issues": issues}


# ---------- injected host capabilities ----------

@dataclass(frozen=True)
class HermesHost:
    """What the Ruby Hermes plugin injects, all in code. ``llm`` is ``ctx.llm`` (``agent.plugin_llm.PluginLlm``);
    ``read_config`` returns the profile's Hermes config (``hermes_cli.config.load_config_readonly``);
    ``custom_providers`` is ``hermes_cli.config.get_compatible_custom_providers``; ``env`` returns the environment the
    Hermes LLM transport reads proxies from; ``reviewed`` is the reviewed route catalog; ``selected`` (optional) returns
    the setup selection's model key (setup5 ``read_selection(...)["model"]``), an extra gate, never a selector."""
    profile: str
    llm: object
    read_config: Callable[[], dict]
    custom_providers: Callable[[dict], list]
    env: Callable[[], Mapping[str, str]]
    reviewed: tuple = field(default_factory=tuple)
    selected: Callable[[], str | None] | None = None
    # Live plugin deployments must also verify the destination of Hermes' recovery path.
    recovery_target: Callable[[], tuple[str, str]] | None = None

    def __post_init__(self):
        if not (isinstance(self.profile, str) and _LABEL.fullmatch(self.profile)):
            raise ValueError("invalid host profile")
        if not callable(getattr(self.llm, "complete", None)):
            raise ValueError("llm capability required")
        if not all(callable(f) for f in (self.read_config, self.custom_providers, self.env)):
            raise ValueError("host callables required")
        if self.selected is not None and not callable(self.selected):
            raise ValueError("selected must be callable")
        if not isinstance(self.reviewed, tuple) or not all(isinstance(r, ReviewedRoute) for r in self.reviewed):
            raise ValueError("reviewed routes required")


def host_routes(host: HermesHost) -> dict:
    """Re-read the host config now. Any host error is no routes (fail closed), with one ``host_unreadable`` issue."""
    try:
        cfg = host.read_config()
        return routes_from_hermes_config(cfg, host.reviewed, custom_providers=list(host.custom_providers(cfg)),
                                         env=dict(host.env()))
    except Exception:  # noqa: BLE001
        return {"model_routes": {}, "adapters": [r.adapter() for r in host.reviewed],
                "issues": {"*": "host_unreadable"}}


def host_inventory(host: HermesHost) -> dict:
    """The existing ``provider_choices.discover`` contract over the current host routes (model role only)."""
    got = host_routes(host)
    return provider_choices.discover(registry=None, gateway=None, model_routes=got["model_routes"],
                                     adapters=got["adapters"])


# ---------- consent store ----------

def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _record(c: hm.Consent) -> dict:
    r, lim = c.route, c.limits
    return {"grant": c.grant, "route": {"key": r.key, "binding": r.binding, "location": r.location,
                                        "features": sorted(r.features), "endpoint": r.endpoint},
            "account": c.account, "model": c.model, "profile": c.profile, "scopes": sorted(c.scopes),
            "limits": {"max_requests_per_day": lim.max_requests_per_day, "max_tokens_per_day": lim.max_tokens_per_day,
                       "max_cost_usd_per_day": lim.max_cost_usd_per_day,
                       "reserve_usd_per_request": lim.reserve_usd_per_request},
            "disclosure_sha256": c.disclosure_sha256}


def _consent(rec) -> hm.Consent:
    """Strict rebuild of a stored record (ValueError on anything unexpected)."""
    keys = {"grant", "route", "account", "model", "profile", "scopes", "limits", "disclosure_sha256", "granted_at"}
    if not isinstance(rec, dict) or set(rec) != keys:
        raise ValueError("bad record")
    r, lim = rec["route"], rec["limits"]
    if not isinstance(r, dict) or set(r) != {"key", "binding", "location", "features", "endpoint"} \
            or not isinstance(r["features"], list) or not isinstance(rec["scopes"], list):
        raise ValueError("bad record")
    if not isinstance(lim, dict) or set(lim) != {"max_requests_per_day", "max_tokens_per_day", "max_cost_usd_per_day",
                                                  "reserve_usd_per_request"}:
        raise ValueError("bad record")
    route = provider_choices.Adapter("model", r["key"], r["binding"], frozenset(r["features"]), r["location"],
                                     r["endpoint"])
    c = hm.Consent(route=route, account=rec["account"], model=rec["model"], profile=rec["profile"],
                   scopes=frozenset(rec["scopes"]), limits=hm.Limits(**lim),
                   disclosure_sha256=rec["disclosure_sha256"], grant=rec["grant"])
    if not c.grant:
        raise ValueError("bad record")
    return c


def _invalidated_v1(doc: dict) -> dict:
    """A pre-privacy10 (v1) consent file as v2 state with its grant explicitly ended. A v1 grant bound neither the
    endpoint nor the disclosure that names the provider and endpoint, so it is never current again: ``load`` refuses
    it (``consent_outdated``) until the user confirms the new disclosure, and the next write drops it for good. Only
    the grant id is kept (as revoked); a malformed v1 record is unreadable, as before."""
    cur = doc["current"]
    revoked = list(doc["revoked"])
    if cur is not None:
        keys = {"grant", "route", "account", "model", "profile", "scopes", "limits", "disclosure_sha256", "granted_at"}
        if not isinstance(cur, dict) or set(cur) != keys or not isinstance(cur["grant"], str) \
                or not hm._GRANT.fullmatch(cur["grant"]) or not isinstance(cur["profile"], str):
            raise ValueError("bad record")
        revoked.append(cur["grant"])
    return {"schema": CONSENT_SCHEMA, "seq": doc["seq"], "current": None, "revoked": revoked,
            "_outdated": cur["profile"] if cur is not None else None}


class ConsentStore:
    """``<data>/hermes-model-consent.json``: one current model consent plus a bounded list of ended grant ids.

    Owner-only, serialised by an exclusive lock (``flock`` on POSIX, ``LockFileEx`` on Windows), atomically replaced;
    unreadable / unsafe (linked, reparse point, shared) / malformed state refuses (``consent_unreadable`` /
    ``consent_unsafe``) and is never reset. Only :meth:`grant` creates a current consent, and only for the exact
    disclosure text the user confirmed."""

    FILE = CONSENT_FILE

    def __init__(self, data_dir):
        self.path = Path(data_dir) / self.FILE

    def _locked(self, fn):
        with hm._exclusive(self.path, "consent_unsafe"):
            state = self._read()
            out, changed = fn(state)
            if changed:
                state.pop("_outdated", None)
                state["revoked"] = state["revoked"][-MAX_REVOKED:]
                hm._atomic_private_write(self.path, json.dumps(state, sort_keys=True).encode(), "consent_unsafe")
            return out

    def _read(self) -> dict:
        try:
            fd = win_io.open_file(self.path, os.O_RDONLY)
        except FileNotFoundError:
            return {"schema": CONSENT_SCHEMA, "seq": 0, "current": None, "revoked": []}
        except OSError:
            raise hm.Refused("consent_unsafe") from None
        try:
            hm._private_fd(fd, "consent_unsafe")
            raw = os.read(fd, MAX_CONSENT_BYTES + 1)
        except OSError:
            raise hm.Refused("consent_unreadable") from None
        finally:
            os.close(fd)
        try:
            if len(raw) > MAX_CONSENT_BYTES:
                raise ValueError("too large")
            doc = json.loads(raw.decode("utf-8"))
            if not isinstance(doc, dict) or set(doc) != {"schema", "seq", "current", "revoked"} \
                    or doc["schema"] not in (CONSENT_SCHEMA, CONSENT_SCHEMA_V1) or type(doc["seq"]) is not int \
                    or doc["seq"] < 0 or not isinstance(doc["revoked"], list) \
                    or not all(isinstance(g, str) and hm._GRANT.fullmatch(g) for g in doc["revoked"]):
                raise ValueError("bad state")
            if doc["schema"] == CONSENT_SCHEMA_V1:
                return _invalidated_v1(doc)
            if doc["current"] is not None:
                _consent(doc["current"])
        except (ValueError, TypeError, KeyError):
            raise hm.Refused("consent_unreadable") from None
        return doc

    def grant(self, *, route, account: str, model: str, profile: str, scopes, limits: hm.Limits,
              confirmed_sha256: str, inventory: dict, now: datetime | None = None) -> hm.Consent:
        """The setup confirm step: save the consent the user just confirmed. ``confirmed_sha256`` is the hash of the
        ``hermes_model.disclosure`` text that was shown; the route must be available in ``inventory`` right now."""
        scopes = frozenset(scopes)
        want = hm.disclosure_sha256(route, account, model, profile, scopes, limits)
        if confirmed_sha256 != want:
            raise ValueError("the shown disclosure was not confirmed")
        got = provider_choices.resolve(inventory, role="model", key=route.key, feature="chat",
                                       cloud_consent=route if route.location == "cloud" else None)
        if got != route:
            raise ValueError("route unavailable")
        now = now or _utc_now()
        if not isinstance(now, datetime) or now.tzinfo is None:
            raise ValueError("aware time required")
        consent = hm.Consent(route=route, account=account, model=model, profile=profile, scopes=scopes,
                             limits=limits, disclosure_sha256=want, grant=os.urandom(16).hex())
        consent.check()

        def apply(state):
            cur = state["current"]
            if state.get("_outdated") not in (None, profile):
                raise hm.Refused("profile_mismatch")
            if cur is not None:
                if cur["profile"] != profile:
                    raise hm.Refused("profile_mismatch")
                state["revoked"].append(cur["grant"])   # superseded: the old object is never current again
            state["current"] = dict(_record(consent), granted_at=now.astimezone(timezone.utc).isoformat())
            state["seq"] += 1
            return consent, True
        return self._locked(apply)

    def revoke(self) -> bool:
        """Turn the model choice off. Effective before the next request of every process holding the consent."""
        def apply(state):
            cur = state["current"]
            if cur is None:
                outdated = state.get("_outdated") is not None
                if outdated:
                    state["seq"] += 1   # persist the explicit end of the v1 grant
                return outdated, outdated
            state["revoked"].append(cur["grant"])
            state["current"] = None
            state["seq"] += 1
            return True, True
        return self._locked(apply)

    def load(self, profile: str) -> hm.Consent:
        """The current consent for ``profile``; ``Refused(no_choice | profile_mismatch | consent_stale | ...)``."""
        def get(state):
            cur = state["current"]
            if cur is None and state.get("_outdated") is not None:
                raise hm.Refused("consent_outdated" if state["_outdated"] == profile else "profile_mismatch")
            if cur is None:
                raise hm.Refused("no_choice")
            if cur["profile"] != profile:
                raise hm.Refused("profile_mismatch")
            c = _consent(cur)
            try:
                c.check()
            except ValueError:   # the disclosure text (or a rule) changed since it was confirmed
                raise hm.Refused("consent_stale") from None
            return c, False
        return self._locked(get)

    def is_current(self, consent: hm.Consent) -> bool:
        """True only for the exact current grant: never for a revoked, superseded or never-granted consent."""
        def get(state):
            cur = state["current"]
            ok = (cur is not None and bool(consent.grant) and consent.grant not in state["revoked"]
                  and {k: v for k, v in cur.items() if k != "granted_at"} == _record(consent))
            return ok, False
        return self._locked(get)


class DreamConsentStore(ConsentStore):
    """``<data>/hermes-dream-consent.json``: the same store and rules for the overnight dream's own permission. Only a
    consent for exactly ``hermes_model.OVERNIGHT_SCOPES`` counts, so no check-in consent can stand in for it."""

    FILE = DREAM_CONSENT_FILE

    def grant(self, *, scopes, **kw) -> hm.Consent:
        if frozenset(scopes) != hm.OVERNIGHT_SCOPES:
            raise ValueError("the dream permission covers the overnight dream only")
        return super().grant(scopes=scopes, **kw)

    def load(self, profile: str) -> hm.Consent:
        consent = super().load(profile)
        if consent.scopes != hm.OVERNIGHT_SCOPES:
            raise hm.Refused("consent_unreadable")
        return consent


def overnight_granted(data_dir) -> bool:
    """Is there a dream permission to use, or a damaged one to report? False when it was never given or has ended.
    Needs no host, and opens nothing when the file is absent."""
    if not os.path.lexists(Path(data_dir) / DREAM_CONSENT_FILE):
        return False
    try:
        return DreamConsentStore(data_dir)._locked(lambda state: (state["current"] is not None, False))
    except (hm.Refused, OSError):
        return True


# ---------- the binding and the router factory ----------

def _same_target(host, consent):
    if host.recovery_target is None:  # standalone adapter without a recovery ladder
        return True
    try:
        expected = (consent.route.binding, consent.model)
        main = host.read_config()["model"]
        return (main.get("provider"), main.get("default")) == expected and host.recovery_target() == expected
    except Exception:
        return False


def unavailable(host: HermesHost | None, data_dir, *, consents=ConsentStore) -> dict | None:
    """``None`` when a router can be built now, else ``{"state": "unavailable" | "off" | "stale", "code": ...,
    "action": ...}`` with one actionable step. Content-free (aliases and codes only)."""
    if host is None:
        return {"state": "unavailable", "code": "no_host",
                "action": "Run Ruby inside its Hermes plugin so Hermes can supply the model route."}
    try:
        consent = consents(data_dir).load(host.profile)
    except hm.Refused as exc:
        code = str(exc)
        if code == "no_choice":
            return {"state": "off", "code": code, "action": "Choose a model in Ruby setup and confirm its disclosure."}
        if code == "consent_stale":
            return {"state": "stale", "code": code, "action": "Review the model disclosure again and confirm it."}
        if code == "consent_outdated":
            return {"state": "stale", "code": code,
                    "action": "Ruby's model permission now names the provider and endpoint; review the new disclosure "
                              "and confirm it again."}
        return {"state": "unavailable", "code": code, "action": "Repair or remove the Ruby model choice file."}
    if not _same_target(host, consent):
        return {"state": "stale", "code": "main_model_changed",
                "action": "Confirm the exact default model and provider of this Hermes profile."}
    issues = host_routes(host)["issues"]
    issue = issues.get(consent.route.key) or issues.get("*")
    try:
        got = provider_choices.resolve(host_inventory(host), role="model", key=consent.route.key, feature="chat",
                                       cloud_consent=consent.route if consent.route.location == "cloud" else None)
    except ValueError:
        got = None
    if got != consent.route:
        return {"state": "stale", "code": issue or "route_changed", "route": consent.route.key,
                "action": "The chosen route changed or is missing in Hermes; choose and confirm a model again."}
    return None


def build_model(host: HermesHost, data_dir, *, now=_utc_now, consents=ConsentStore) -> hm.HermesModel:
    """The ``HermesModel`` for the stored consent: durable ledger, current-grant check and live host inventory."""
    if not isinstance(host, HermesHost):
        raise hm.Refused("no_host")
    data_dir = Path(data_dir)
    store = consents(data_dir)
    consent = store.load(host.profile)

    def choice_current() -> bool:
        if not store.is_current(consent) or not _same_target(host, consent):
            return False
        return host.selected is None or host.selected() == consent.route.key

    return hm.HermesModel(consent=consent, profile=host.profile, llm=host.llm,
                          inventory=lambda: host_inventory(host), choice_current=choice_current,
                          ledger=hm.FileLedger(data_dir / LEDGER_FILE), now=now)


def router_factory(host: HermesHost | None, *, now=_utc_now, consents=ConsentStore):
    """``make(data_dir) -> Router`` for ``router.json`` ``"client": "hermes"``, the shape of ``tick._make_router``.
    No host, no consent or a stale one is a ``router.ConfigError`` (ticks record ``config_invalid``); a route removed
    or a choice revoked later is a per-request refusal. The host is never asked to pick another route."""
    from . import paths, router as router_mod

    def make(data_dir) -> router_mod.Router:
        data_dir = Path(data_dir)
        rcfg = router_mod.load_config(data_dir)
        if rcfg["client"] != router_mod.HERMES_CLIENT:
            raise router_mod.ConfigError("router_factory only builds the hermes client")
        why = unavailable(host, data_dir, consents=consents)
        if why is not None and why["state"] != "stale":
            raise router_mod.ConfigError(f"hermes model {why['state']}: {why['code']}")
        try:
            model = build_model(host, data_dir, now=now, consents=consents)
        except (hm.Refused, ValueError) as exc:
            raise router_mod.ConfigError(f"hermes model unavailable: {exc}") from None
        return router_mod.Router(rcfg, gpu_lease=router_mod.file_gpu_lease(paths.gpu_lease_path(data_dir)),
                                 hermes=model)
    return make
