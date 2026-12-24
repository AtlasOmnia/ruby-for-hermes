"""Beta 6 runtime6: the user's saved provider choices (``providers.json``) applied to one real tick.

``tick.run(..., host=RuntimeHost(...))`` calls :func:`resolve` once per run, after the Controls tick gate and the
HOLD check and before any judgment. The host is a trusted, in-process object built by the Ruby Hermes plugin; it is
never read from a file, the environment or a message. Every run reads a fresh inventory from the host and resolves the
saved choices against it with ``provider_setup.read_selection``. Per role (``tasks``, ``model``, ``messages``):

* **Nothing saved for the role** -> the legacy path for that role runs exactly as before (``collectors.json`` task
  collectors, ``router.json`` router, the profile's Telegram / iMessage credentials). A host is not needed.
* **Saved and selected** (available exactly as chosen) -> the role runs on the chosen provider only:
  ``tasks`` -> a ``task_sources.TaskBinding`` (legacy Todoist / Reminders collectors are switched off for the run);
  ``model`` -> ``model_binding.router_factory`` with the setup selection as an extra per-request gate, after checking
  that the stored consent is for exactly the selected route; ``messages`` -> a ``channel_adapter.ChannelRoute`` built
  from the host's reviewed private binding for that alias, with an inventory that is re-read at every send.
* **Saved but not usable** (no host, a missing host capability, unavailable, changed, unconfirmed, a consent for
  another route, a router config that is not the Hermes client ...) -> the role is *refused* with a content-free code.
  The legacy provider for that role never runs in its place, and no other option is picked.

Unreadable or unsafe ``providers.json`` raises :class:`provider_setup.SetupError` (the tick holds). Nothing here
writes, signs in, selects or grants.

Native notices (W2). While ``native-notices.json`` (``ruby.native_jobs``' state) exists in any form, even unsafe,
``messages`` counts as saved, so every other message path stays fenced (judged offers without a route, outage notice,
Hands reports, mission delivery, digest, rhythm, Day Driver, Max support). The messages role then comes only from
``native_jobs.route(data)``: a ``native_offers.NativeRoute`` becomes the run's ``channel_route``; ``None`` (held,
disconnected, changed ...), an error or anything else refuses the role with a ``native_*`` code. It needs no host, and
a saved private channel beside it is ``native_conflict`` (neither runs). Tasks and model resolve as before.
"""
from __future__ import annotations

import dataclasses
import os
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from . import channel_adapter, model_binding, provider_setup, task_sources
from . import router as router_mod

ROLES = provider_setup.ROLES
SURFACES = ("dayplan", "support", "rhythm", "digest")   # #38: Runtime.channel_reason / fence
REPLY_SURFACES = ("dayplan", "support")                  # interactive: verified replies required
LEGACY_TASK_SOURCES = ("todoist", "reminders")   # the collectors.json task managers a saved tasks choice replaces
CHANNEL_LEDGER = ("channels", "ledger.sqlite3")
NATIVE_KEY = "native"                              # Runtime.selected["messages"] for a native notice route
_NATIVE_CODE = re.compile(r"[a-z][a-z0-9_]{0,47}")


# ---------- the trusted in-process host ----------

@dataclass(frozen=True)
class TaskHost:
    """The host's task capability: ``read(binding, arguments, *, account, timeout) -> dict`` (the reviewed tool call),
    the exact profile account per alias and the reviewed :class:`task_sources.TaskMapping` per tool binding."""
    read: Callable = field(repr=False)
    accounts: Mapping = field(repr=False)
    mappings: Mapping = field(repr=False)
    timeout_s: float = 20.0

    def __post_init__(self):
        if not callable(self.read) or not isinstance(self.accounts, Mapping) or not isinstance(self.mappings, Mapping):
            raise ValueError("task host capability must be injected in memory")


@dataclass(frozen=True)
class ChannelHost:
    """The host's messaging capability: the reviewed gateway bridge and the reviewed private binding per alias."""
    gateway: channel_adapter.HostGateway = field(repr=False)
    bindings: Mapping = field(repr=False)

    def __post_init__(self):
        if not isinstance(self.gateway, channel_adapter.HostGateway) or not isinstance(self.bindings, Mapping):
            raise ValueError("channel host capability must be injected in memory")


@dataclass(frozen=True)
class RuntimeHost:
    """What the Ruby Hermes plugin passes to ``tick.run(host=...)``. ``inventory`` returns this profile's current
    ``provider_choices.discover(...)`` result and is called again for every run and every re-check; each capability is
    optional (a saved role whose capability is missing is refused, never replaced)."""
    inventory: Callable[[], dict] = field(repr=False)
    model: model_binding.HermesHost | None = field(default=None, repr=False)
    tasks: TaskHost | None = field(default=None, repr=False)
    channels: ChannelHost | None = field(default=None, repr=False)
    # #38 part 1, the documented hook part 2 fills: ``full_text() -> work_channels.MinimumRoute | None`` is a trusted
    # Hermes channel (Discord, Matrix ...) that supplies its exact route identity, a fresh membership proof
    # (``MinimumRoute.current``) and a definite send result (``MinimumRoute.send``). Called once per run.
    full_text: Callable | None = field(default=None, repr=False)

    def __post_init__(self):
        if not callable(self.inventory):
            raise ValueError("inventory must be a host callable")
        if self.full_text is not None and not callable(self.full_text):
            raise ValueError("full_text capability unreviewed")
        for name, kind in (("model", model_binding.HermesHost), ("tasks", TaskHost), ("channels", ChannelHost)):
            value = getattr(self, name)
            if value is not None and not isinstance(value, kind):
                raise ValueError(f"{name} capability unreviewed")


# ---------- live re-checks ----------

def _live_selection(data: Path, host: RuntimeHost) -> dict:
    """The saved choices usable right now (fresh host inventory); ``{}`` on any error (fail closed)."""
    try:
        return provider_setup.read_selection(data, host.inventory())
    except Exception:  # noqa: BLE001 — an unreadable host or settings file selects nothing
        return {}


class _LiveInventory(Mapping):
    """A ``provider_choices`` inventory view that re-reads the host and the saved choice on every lookup: an alias
    revoked in Hermes, or disconnected in Ruby, between this run's start and a send is gone at that send."""

    def __init__(self, data: Path, host: RuntimeHost):
        self._data, self._host = data, host

    def __getitem__(self, role):
        if role not in ROLES:
            raise KeyError(role)
        try:
            inv = self._host.inventory()
            key = provider_setup.read_selection(self._data, inv).get(role)
            adapter = inv[role].get(key) if key is not None else None
        except Exception:  # noqa: BLE001
            return {}
        return {} if adapter is None else {key: adapter}

    def __iter__(self):
        return iter(ROLES)

    def __len__(self):
        return len(ROLES)


# ---------- the resolved run ----------

@dataclass
class Runtime:
    """One run's provider state. ``saved``: roles with a saved choice; ``selected``: role -> alias that runs;
    ``refused``: role -> content-free code. Roles in neither ``saved`` set stay on the legacy path."""
    saved: frozenset = frozenset()
    selected: dict = field(default_factory=dict)
    refused: dict = field(default_factory=dict)
    task_binding: object = field(default=None, repr=False)
    router: object = field(default=None, repr=False)
    channel_route: object = field(default=None, repr=False)
    text_route: object = field(default=None, repr=False)     # #38: a host full-text route (``RuntimeHost.full_text``)

    @property
    def legacy(self) -> bool:
        return not self.saved and self.text_route is None

    def summary(self) -> dict:
        """Content-free: ``{role: "legacy" | "selected" | "refused:<code>"}``."""
        return {r: ("refused:" + self.refused[r] if r in self.refused else "selected" if r in self.selected
                    else "legacy") for r in ROLES}

    def collectors_config(self, ccfg: dict | None) -> dict | None:
        """``collectors.json`` for this run: a saved ``tasks`` choice (selected or refused) switches the legacy task
        managers off, so they never run beside or instead of it."""
        if ccfg is None or "tasks" not in self.saved:
            return ccfg
        out = dict(ccfg)
        for source in LEGACY_TASK_SOURCES:
            if isinstance(out.get(source), dict):
                out[source] = {**out[source], "enabled": False}
        return out

    def judgment_refusal(self, mode: str | None) -> str | None:
        """The ``held`` reason that stops judgment, or None. A refused model or task source always stops it; a refused
        channel stops it in pilot (shadow sends nothing)."""
        for role in ("model", "tasks"):
            if role in self.refused:
                return f"provider:{role}:{self.refused[role]}"
        if "messages" in self.refused and mode == "pilot":
            return f"provider:messages:{self.refused['messages']}"
        return None

    def snapshot_refusal(self) -> str | None:
        return f"provider:tasks:{self.refused['tasks']}" if "tasks" in self.refused else None

    def task_reason(self, surface: str) -> str | None:
        """#37: may ``surface`` (``dayplan`` / ``support`` / ``rhythm`` / ``digest``) read this run's task list?
        ``None``: the legacy collectors (nothing saved) or a selected list that meets the task contract's minimum.
        A saved choice that did not resolve is ``task:unavailable`` and never falls back to the legacy collectors.
        Choosing a list never disables a surface by itself; channel and model reasons are composed elsewhere."""
        from . import task_contract
        if surface not in ("dayplan", "support", "rhythm", "digest"):
            raise ValueError("unknown surface")
        if "tasks" not in self.saved:
            return None
        if "tasks" in self.refused or not isinstance(self.task_binding, task_sources.TaskBinding):
            return "task:unavailable"
        return task_contract.task_reason(task_sources.capabilities(self.task_binding.mapping))

    def channel_reason(self, surface: str) -> str | None:
        """#38: None when this run's full-text delivery can carry ``surface`` (``dayplan`` / ``support`` need verified
        replies, ``rhythm`` / ``digest`` full text), else the channel decision's fixed reason. A fixed alert alone is
        not full text; beside a host full-text route it no longer stops the others. Never a legacy substitute."""
        if surface not in SURFACES:
            raise ValueError("unknown surface")
        from . import native_offers, work_channels
        from .channel_contract import TextPolicy, may_send
        if isinstance(self.text_route, work_channels.MinimumRoute):
            ch = self.text_route.read()
            if ch is None:
                return "channel:not_current"
            return may_send(ch, TextPolicy(), require_reply=surface in REPLY_SURFACES).reason
        if "messages" not in self.saved:
            return None                                   # the profile's own Telegram / iMessage, as before
        if "messages" in self.refused or "messages" not in self.selected:
            return f"provider:messages:{self.refused.get('messages', 'unselected')}"
        r = self.channel_route
        if isinstance(r, native_offers.NativeRoute):
            if r.platform.startswith("relay_") and surface == "rhythm":
                return None                               # the host relay carries Rhythm text (as before)
            return "channel:relay_only" if r.platform.startswith("relay_") else "channel:fixed_alert_only"
        return "channel:unsupported_surface"              # a W5 gateway channel carries judged offers only

    def model_reason(self, surface: str) -> str | None:
        """#38 split of the old fence: a saved model choice still keeps day plans and support off a Hermes model, and
        Rhythm on it only through a selected host relay (unchanged)."""
        if surface not in SURFACES:
            raise ValueError("unknown surface")
        if "model" not in self.saved or surface == "digest":
            return None
        if "model" not in self.selected:
            return f"provider:model:{self.refused.get('model', 'unselected')}"
        if surface == "rhythm" and self.relay_route is not None:
            return None
        return "model:saved_choice"

    def fence(self, surface: str) -> str | None:
        """The one composition for every secondary surface: task (i37's :meth:`task_reason`), then channel, then
        model reason (None = runs). A usable chosen task list no longer turns a surface off by itself."""
        return self.task_reason(surface) or self.channel_reason(surface) or self.model_reason(surface)

    @property
    def secondary_fenced(self) -> bool:
        """Day Driver and Max support (``fence("dayplan")`` / ``fence("support")``)."""
        return bool(self.fence("dayplan") or self.fence("support"))

    @property
    def relay_route(self):
        """The selected host-relay route (``relay_<platform>`` native route), or None."""
        from . import native_offers
        r = self.channel_route
        return r if (isinstance(r, native_offers.NativeRoute) and r.platform.startswith("relay_")
                     and "messages" in self.selected) else None

    @property
    def rhythm_fenced(self) -> bool:
        """Rhythm (``fence("rhythm")``): a selected host relay or a host full-text route may carry it."""
        return bool(self.fence("rhythm"))

    @property
    def messages_fenced(self) -> bool:
        """A saved ``messages`` choice or a host full-text route: no surface without an explicit route may send."""
        return "messages" in self.saved or self.text_route is not None


def saved_roles(data) -> frozenset:
    """Roles with a saved choice (metadata only, no host needed). ``messages`` also counts as saved while
    ``native-notices.json`` exists in any form or the ``messages-disconnected`` hold is there: either fences every
    other message path. Raises :class:`provider_setup.SetupError`."""
    roles = frozenset(provider_setup.load(Path(data)))
    from . import work_channel_setup
    if work_channel_setup.present(data):
        roles |= {"messages"}
    if "messages" not in roles:
        if provider_setup.native_present(data):
            return roles | {"messages"}
        try:
            (Path(data) / "messages-disconnected").lstat()
        except FileNotFoundError:
            return roles
        except OSError as exc:
            raise provider_setup.SetupError("unsafe_storage") from exc
        return roles | {"messages"}
    return roles


def messages_fenced(data) -> bool:
    """True when a ``messages`` choice is saved or the settings cannot be read (fail closed)."""
    try:
        return "messages" in saved_roles(data)
    except Exception:  # noqa: BLE001
        return True


def resolve(data, host: RuntimeHost | None, *, injected_router=None) -> Runtime:
    """Resolve the saved choices for one run (see the module docstring). ``injected_router``: a router the caller
    passed to ``tick.run``; with a saved model choice it is refused, never used."""
    data = Path(data)
    saved = saved_roles(data)                                   # SetupError -> the tick holds
    rt = Runtime(saved=saved)
    _full_text(data, host, rt)
    if not saved:
        return rt
    hosted = saved
    from . import work_channel_setup
    if work_channel_setup.present(data):
        hosted = saved - {"messages"}
        if rt.text_route is None:
            rt.refused["messages"] = "full_text_unavailable"
        else:
            rt.selected["messages"] = rt.text_route.channel.identity.platform
            if provider_setup.native_file_present(data) or _relay_present(data):
                _native(data, rt)  # the alert keeps judged offers; daily text uses the explicit full-text choice
        if not hosted:
            return rt
    elif provider_setup.native_present(data):    # native notices own the messages role: never the host's channels
        _native(data, rt)
        hosted = saved - {"messages"}
        if not hosted:
            return rt
    if host is None:
        rt.refused.update({r: "no_host" for r in hosted})
        return rt
    if not isinstance(host, RuntimeHost):
        rt.refused.update({r: "host_unreviewed" for r in hosted})
        return rt
    try:
        inventory = host.inventory()
        selection = provider_setup.read_selection(data, inventory)
        rows = provider_setup.inspect(data, inventory)
    except provider_setup.SetupError as exc:
        if exc.code != "invalid_inventory":
            raise
        rt.refused.update({r: "inventory_invalid" for r in hosted})
        return rt
    except Exception:  # noqa: BLE001 — a host that cannot list its inventory offers nothing
        rt.refused.update({r: "inventory_unreadable" for r in hosted})
        return rt
    for role in ROLES:
        if role not in hosted:
            continue
        key = selection.get(role)
        if key is None:
            rt.refused[role] = "disconnected" if rows[role]["state"] == "off" else rows[role]["state"]               # unavailable / changed / needs_confirmation
            continue
        adapter = inventory[role][key]
        try:
            built = {"tasks": _tasks, "model": _model, "messages": _messages}[role](data, host, key, adapter,
                                                                                    inventory, injected_router)
        except _Refused as exc:
            rt.refused[role] = exc.code
            continue
        rt.selected[role] = key
        setattr(rt, {"tasks": "task_binding", "model": "router", "messages": "channel_route"}[role], built)
    return rt


def _relay_present(data) -> bool:
    """#43: the assistant relay (``ruby.host_relay``) exists in any form; it then carries judged offers and Rhythm
    (:func:`_native`) beside its own full-text route. Unreadable counts as present."""
    from . import host_relay
    try:
        return host_relay.present(data)
    except host_relay.RelayError:
        return True


def _full_text(data: Path, host, rt: Runtime) -> None:
    """#38: the host's full-text route for this run, or none. Never beside a saved private channel or after a
    messages disconnect (a hold without a native alert); beside a native alert it carries what the alert cannot."""
    fn = getattr(host, "full_text", None) if isinstance(host, RuntimeHost) else None
    if fn is None:
        return
    from . import work_channels
    if "messages" in provider_setup.load(data):
        return
    from . import work_channel_setup
    if "messages" in rt.saved and not provider_setup.native_present(data) and not work_channel_setup.owns_hold(data):
        return                                                  # the disconnect hold: nothing resumes
    try:
        route = fn()
    except Exception:  # noqa: BLE001 — a host that cannot answer offers nothing
        return
    if isinstance(route, work_channels.MinimumRoute) and route.read() is not None \
            and route.ledger_path == Path(os.path.abspath(data)).joinpath(*CHANNEL_LEDGER):
        rt.text_route = route


def surface_reason(data, surface: str) -> str | None:
    """``Runtime.channel_reason(surface)`` for a job with no host (the digest): a host route is never present there."""
    try:
        from . import hermes_host, work_channel_setup
        host = hermes_host.scheduled_host(data) if work_channel_setup.present(data) else None
        return resolve(data, host).channel_reason(surface)
    except Exception:  # noqa: BLE001 — unreadable settings: fenced
        return "channel:settings_unreadable"


class _Refused(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def _native(data: Path, rt: Runtime) -> None:
    """The messages role while ``native-notices.json`` exists: the route ``ruby.native_jobs.route(data)`` answers,
    else a content-free refusal (the role holds). A saved private channel beside it is a conflict: neither runs."""
    if "messages" in provider_setup.load(data):
        rt.refused["messages"] = "native_conflict"
        return
    from . import host_relay
    if host_relay.present(data):          # a host relay (``ruby.host_relay``) carries the text through the parent
        if provider_setup.native_file_present(data):
            rt.refused["messages"] = "native_conflict"
            return
        route = host_relay.route(data)
        if route is None:
            rt.refused["messages"] = "relay_held"
        else:
            rt.selected["messages"] = host_relay.PLATFORM_PREFIX.rstrip("_")
            rt.channel_route = route
        return
    try:
        from . import native_jobs
    except ImportError:
        rt.refused["messages"] = "native_unavailable"
        return
    from . import native_offers
    try:
        route = native_jobs.route(data)
    except ValueError as exc:
        code = str(exc)
        rt.refused["messages"] = "native_" + code if _NATIVE_CODE.fullmatch(code) else "native_error"
        return
    except Exception:  # noqa: BLE001 — never its text: it may name the pinned target
        rt.refused["messages"] = "native_error"
        return
    if route is None:
        rt.refused["messages"] = "native_held"
    elif type(route) is not native_offers.NativeRoute:
        rt.refused["messages"] = "native_route_invalid"
    else:
        rt.selected["messages"] = NATIVE_KEY
        rt.channel_route = route


def _tasks(data, host, key, adapter, inventory, _injected):
    th = host.tasks
    if th is None:
        raise _Refused("host_capability_missing")
    account = th.accounts.get(key)
    mapping = th.mappings.get(adapter.binding)
    if not isinstance(account, str) or not account:
        raise _Refused("account_missing")
    if not isinstance(mapping, task_sources.TaskMapping):
        raise _Refused("mapping_missing")
    if mapping.binding != adapter.binding:
        raise _Refused("mapping_mismatch")
    try:
        return task_sources.bind(adapter=key, account=account, inventory=inventory, mapping=mapping, read=th.read,
                                 timeout_s=th.timeout_s)
    except task_sources.SourceError:
        raise _Refused("binding_invalid") from None


def overnight_router(data, host: RuntimeHost | None, *, stopped) -> tuple:
    """``(router, None)`` for the overnight dream on the saved model choice, else ``(None, code)``. Only the model role
    is resolved, and only against the dream's own permission (``model_binding.DreamConsentStore``): a check-in
    permission is never read here, and nothing else is built in the chosen route's place. ``stopped()`` joins the
    re-check of the choice before and after each request: while it is true, or fails, nothing is sent or used."""
    data = Path(data)
    if not isinstance(host, RuntimeHost):
        return None, "no_host" if host is None else "host_unreviewed"
    try:
        inventory = host.inventory()
        key = provider_setup.read_selection(data, inventory).get("model")
        if key is None:
            state = provider_setup.inspect(data, inventory)["model"]["state"]
            return None, "disconnected" if state == "off" else state
        return _model(data, host, key, inventory["model"][key], inventory, None,
                      consents=model_binding.DreamConsentStore, stopped=stopped), None
    except _Refused as exc:
        return None, exc.code
    except Exception:  # noqa: BLE001 — a host or settings file that cannot be read offers nothing
        return None, "inventory_unreadable"


def _model(data, host, key, adapter, _inventory, injected, consents=model_binding.ConsentStore,
           stopped=lambda: False):
    if injected is not None:
        raise _Refused("injected_router")
    mh = host.model
    if mh is None:
        raise _Refused("host_capability_missing")
    try:
        rcfg = router_mod.load_config(data)
    except router_mod.ConfigError:
        raise _Refused("router_missing" if not (data / router_mod.FILE_NAME).exists() else "router_config") from None
    if rcfg["client"] != router_mod.HERMES_CLIENT:
        raise _Refused("router_not_hermes")             # the saved model choice never runs on the legacy router
    gated = dataclasses.replace(mh, selected=lambda: None if stopped() else
                                _live_selection(data, host).get("model"))
    why = model_binding.unavailable(gated, data, consents=consents)
    if why is not None:
        raise _Refused(why["code"])
    try:
        consent = consents(data).load(gated.profile)
    except Exception:  # noqa: BLE001 — hm.Refused and friends: unreadable consent is no consent
        raise _Refused("consent_unreadable") from None
    if consent.route != adapter:                        # consent identity: exactly the selected route descriptor
        raise _Refused("consent_mismatch")
    try:
        return model_binding.router_factory(gated, consents=consents)(data)
    except router_mod.ConfigError:
        raise _Refused("router_config") from None


def _messages(data, host, key, adapter, _inventory, _injected):
    ch = host.channels
    if ch is None:
        raise _Refused("host_capability_missing")
    b = ch.bindings.get(key)
    if not isinstance(b, channel_adapter.Binding):
        raise _Refused("binding_missing")
    if b.key != key or b.platform != adapter.binding:
        raise _Refused("binding_mismatch")
    if b.profile != ch.gateway.profile or ch.gateway.accounts.get(b.platform) != b.account:
        raise _Refused("account_mismatch")
    ledger = Path(os.path.abspath(data)).joinpath(*CHANNEL_LEDGER)
    return channel_adapter.ChannelRoute(binding=b, gateway=ch.gateway, inventory=_LiveInventory(data, host),
                                        ledger_path=ledger)
