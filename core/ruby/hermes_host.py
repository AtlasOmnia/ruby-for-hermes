"""Beta 6 host7: the real Hermes host behind the scheduled tick and the Controls setup inventory.

Two entry points, both built only from the installed Hermes the interpreter already imports (never a path, module or
object named by the environment, a file or a message):

* :func:`setup_inventory` ``(home) -> dict`` -- the ``fn(home)`` for ``controls/dashboard/plugin_api.set_provider_host``.
* :func:`build_host` ``(data) -> provider_runtime.RuntimeHost`` -- what :func:`main` (the ``[ruby] Tick`` no-agent
  cron script, ``ruby_tick.py``) passes to ``tick.run(host=...)``.

Both answer from the same reduced inventory, so a choice saved in setup resolves identically in the tick:

* **Profile identity.** Only a Hermes profile whose identity Hermes itself verifies is served: ``home`` must be the
  process's own Hermes home (the registry gates and the Kanban board read that home), ``profile_name_for_home`` must
  name it, ``hermes_cli.profiles.profile_exists`` must hold and ``get_profile_dir(name)`` must resolve to it. A custom
  home, another profile's home, a deleted or ghost profile is refused (:class:`HostUnavailable`).
* **tasks.** The reviewed catalog is the one Ruby ships, ``task_sources.HERMES_KANBAN_ADAPTER`` (``kanban_list``). The
  tool counts as available only when the live ``tools.registry.registry`` holds it as a Hermes built-in in its
  reviewed toolset and its own ``check_fn`` passes now (the profile enabled the ``kanban`` toolset). Reads go through
  ``registry.dispatch`` (Hermes' hosted-scope refusal and argument validation) with the mapping's fixed arguments
  only, after the same availability check, for the verified profile as the only account.
* **model** (model8). The reviewed model route of the profile's own Hermes model config (:func:`reviewed_models`,
  classified by ``model_binding.routes_from_hermes_config``) is offered in setup and in the tick inventory, always as
  ``hermes-cloud`` ("treated as remote", privacy10): an address, even loopback, never proves local compute, and Ruby
  ships no reviewed local assurance for a Hermes route. Its adapter names and binds the provider id and the endpoint
  the profile configures now (``model_binding.route_endpoint``), re-read on every request. Only the
  Ruby Hermes plugin ``ruby_model`` can *use* it: Hermes builds ``ctx.llm`` (``agent.plugin_llm.PluginLlm``, bound to
  the plugin id and the ``plugins.entries.ruby_model.llm`` trust policy) only inside a ``PluginContext``. So
  :func:`main` (the no-agent cron script) hands a tick with a saved model choice to the plugin's CLI command
  ``hermes ruby-model tick`` in this same process (:func:`_delegate`, Hermes' own ``hermes_cli.main.main``), and the
  plugin calls :func:`serve` with its ``ctx.llm``. :func:`serve` accepts only the host-issued facade for that plugin
  (:func:`_verified_llm`); a plugin that is not enabled, runs isolated or is not loaded leaves the model role without a
  capability (refused ``host_capability_missing``), never another provider.
* **messages.** Not offered: Hermes has no reviewed send / membership bridge for ``channel_adapter.HostGateway``
  (docs/PROVIDER-RUNTIME.md, docs/CHANNEL-ADAPTERS.md).

Hermes may load profile providers while importing its built-in tools and enabled plugins when resolving
platform toolsets. A lookup is not a grant. Ruby uses the host's own availability checks and does not
select a provider or write Ruby settings here.
"""
from __future__ import annotations

import contextlib
import json
import os
import sys
from pathlib import Path

from . import model_binding, provider_choices, task_sources   # provider_runtime / paths: tick side only

# Reviewed task tools: binding -> (mapping, the Hermes toolset that registers it).
REVIEWED_TASKS = {task_sources.HERMES_KANBAN_LIST.binding: (task_sources.HERMES_KANBAN_LIST, "kanban")}
CATALOG = (task_sources.HERMES_KANBAN_ADAPTER,)
TIMEOUT_S = 20.0
# model8: the plugin whose host-issued ``ctx.llm`` serves the model role, and its CLI command.
PLUGIN = "ruby_model"
PLUGIN_COMMAND = "ruby-model"
CLOUD_MODEL_KEY = "hermes-cloud"   # privacy10: the only Hermes route offered; LOCAL_MODEL ("hermes-local") is gone
_UNFIXED_PROVIDERS = frozenset({"", "auto"})   # Hermes picks the route itself: never a reviewed route
_served = False   # set by :func:`serve`: the plugin ran this process's tick (read by :func:`_delegate`)


class HostUnavailable(Exception):
    """No verified Hermes host here; ``code`` is content-free."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


class ToolRefused(Exception):
    """Hermes refused or failed the reviewed read (the collector records only this class name)."""


def _profile_api():
    """Resolve identity without bootstrapping tools or creating profile markers."""
    try:
        import hermes_constants
        from hermes_cli import profiles
    except Exception:  # noqa: BLE001 -- standalone Ruby (no Hermes on this interpreter's path)
        raise HostUnavailable("hermes_unavailable") from None
    root = Path(hermes_constants.__file__).resolve().parent
    if Path(profiles.__file__).resolve().parents[1] != root:
        raise HostUnavailable("hermes_mixed")
    return hermes_constants, profiles


def _hermes():
    hermes_constants, profiles = _profile_api()
    # Importing built-ins can initialize SOUL.md. Never let that establish identity.
    home = hermes_constants.get_hermes_home()
    name = verify_profile(home)
    try:
        import tools.kanban_tools  # noqa: F401 -- registers the built-in Kanban tools
        from tools.registry import registry
    except Exception:  # noqa: BLE001
        raise HostUnavailable("hermes_unavailable") from None
    root = Path(hermes_constants.__file__).resolve().parent
    if verify_profile(home) != name:
        raise HostUnavailable("profile_unverified")
    for mod in (tools.kanban_tools, tools.registry, profiles):
        if Path(mod.__file__).resolve().parents[1] != root:   # one Hermes install, not a shadowing copy
            raise HostUnavailable("hermes_mixed")
    return hermes_constants, profiles, registry


def verify_profile(home) -> str:
    """The Hermes profile name of ``home`` when Hermes verifies it as this process's live profile home."""
    hc, profiles = _profile_api()
    try:
        home = Path(home)
        if not home.is_absolute():
            raise HostUnavailable("profile_unverified")
        real = home.resolve(strict=True)
        if real != Path(hc.get_hermes_home()).resolve(strict=True):
            raise HostUnavailable("profile_not_process_home")
        name = hc.profile_name_for_home(home)
        if not isinstance(name, str) or not provider_choices._LABEL.fullmatch(name) \
                or not profiles.profile_exists(name) or Path(profiles.get_profile_dir(name)).resolve() != real:
            raise HostUnavailable("profile_unverified")
    except HostUnavailable:
        raise
    except Exception:  # noqa: BLE001 -- missing directory, unreadable root ...: unverifiable
        raise HostUnavailable("profile_unverified") from None
    return name


class _ToolView:
    """``get_all_tool_names`` of the reviewed task tools Hermes exposes to this profile right now."""

    def __init__(self, names):
        self._names = sorted(names)

    def get_all_tool_names(self):
        return list(self._names)


def _exposed(registry, binding: str) -> bool:
    reviewed = REVIEWED_TASKS.get(binding)
    try:
        entry = registry.get_entry(binding)
        if reviewed is None or entry is None or entry.toolset != reviewed[1] or not registry.is_builtin(entry):
            return False
        check = entry.check_fn
        return callable(check) and bool(check())
    except Exception:  # noqa: BLE001 -- a failing gate exposes nothing
        return False


def _tools(registry) -> _ToolView:
    return _ToolView(b for b in REVIEWED_TASKS if _exposed(registry, b))


# ---------- model (model8) ----------

def reviewed_models(config, custom_providers, env) -> tuple:
    """The reviewed route for this profile's main Hermes model (``model.provider``): ``hermes-cloud`` for that provider
    id, including ``custom`` on a loopback endpoint (privacy10: a loopback server may forward requests, so it is
    potentially remote, with the cost cap, cloud confirmation and WORK / local-only privacy rule). Nothing when Hermes
    picks the provider itself (``auto`` / unset) or the id is not a plain route id. ``custom_providers`` and ``env``
    are unused here (kept for the call shape); ``model_binding.routes_from_hermes_config`` checks the endpoint."""
    main = config.get("model") if isinstance(config, dict) else None
    provider = str(main.get("provider") or "").strip().lower() if isinstance(main, dict) else ""
    if provider in _UNFIXED_PROVIDERS:
        return ()
    try:
        return (model_binding.ReviewedRoute(CLOUD_MODEL_KEY, provider, "cloud"),)
    except ValueError:
        return ()


def _config_api():
    """Hermes' own readers of this process's profile config (same install as :func:`_hermes`)."""
    hc, _, _ = _hermes()
    try:
        from hermes_cli import config
    except Exception:  # noqa: BLE001
        raise HostUnavailable("hermes_unavailable") from None
    if Path(config.__file__).resolve().parents[1] != Path(hc.__file__).resolve().parent:
        raise HostUnavailable("hermes_mixed")
    return config.load_config_readonly, config.get_compatible_custom_providers


def _model_state():
    """``(reviewed, routes_doc)`` for the profile's model config right now (``model_binding.routes_from_hermes_config``).
    Any host error is no model route."""
    try:
        read, custom = _config_api()
        cfg = read() or {}
        providers, env = list(custom(cfg)), dict(os.environ)
        reviewed = reviewed_models(cfg, providers, env)
        return reviewed, model_binding.routes_from_hermes_config(cfg, reviewed, custom_providers=providers, env=env)
    except Exception:  # noqa: BLE001
        return (), {"model_routes": {}, "adapters": [], "issues": {"*": "host_unreadable"}}


def _verified_llm(llm):
    """``llm`` when it is exactly what Hermes' ``PluginContext.llm`` issues to the ``ruby_model`` plugin: the installed
    ``agent.plugin_llm.PluginLlm`` (no subclass) bound to that plugin id, with Hermes' own per-call trust policy loader
    and no injected caller (so never ``make_plugin_llm_for_test`` or a stand-in). Raises :class:`HostUnavailable`."""
    hc, _, _ = _hermes()
    try:
        from agent import plugin_llm
    except Exception:  # noqa: BLE001
        raise HostUnavailable("hermes_unavailable") from None
    if Path(plugin_llm.__file__).resolve().parents[1] != Path(hc.__file__).resolve().parent:
        raise HostUnavailable("hermes_mixed")
    if (type(llm) is not plugin_llm.PluginLlm or getattr(llm, "_plugin_id", None) != PLUGIN
            or getattr(llm, "_policy_loader", None) is not plugin_llm._resolve_trust_policy
            or getattr(llm, "_sync_caller", None) is not None or getattr(llm, "_async_caller", None) is not None):
        raise HostUnavailable("llm_unverified")
    return llm


def setup_inventory(home) -> dict:
    """``set_provider_host`` answer for ``home``: ``{"registry", "gateway", "model_routes", "adapters", "profile"}``.
    Raises :class:`HostUnavailable` for an unverifiable profile (Controls then offers nothing)."""
    name = verify_profile(home)
    _, _, registry = _hermes()
    _, got = _model_state()
    routes = got["model_routes"]
    models = [a for a in got["adapters"] if routes.get(a.binding) == a.location]   # offered only while usable
    return {"registry": _tools(registry), "gateway": None, "model_routes": routes, "adapters": [*CATALOG, *models],
            "profile": name}


def _inventory(home) -> dict:
    doc = setup_inventory(home)
    return provider_choices.discover(registry=doc["registry"], gateway=doc["gateway"],
                                     model_routes=doc["model_routes"], adapters=doc["adapters"])


def _reader(registry, profile: str):
    def read(binding, arguments, *, account, timeout):
        reviewed = REVIEWED_TASKS.get(binding)
        if reviewed is None or account != profile or dict(arguments) != dict(reviewed[0].arguments):
            raise PermissionError("unreviewed read")
        if not _exposed(registry, binding):
            raise ToolRefused("tool unavailable")
        out = registry.dispatch(binding, dict(arguments))
        try:
            doc = json.loads(out) if isinstance(out, str) else out
        except ValueError:
            raise ToolRefused("bad answer") from None
        if not isinstance(doc, dict) or "error" in doc:
            raise ToolRefused("refused")
        return doc
    return read


def _recovery_target():
    # Use the same readers as the installed auxiliary client's recovery ladder.
    # Missing or incompatible host API => no permission to send.
    from agent import auxiliary_client as aux
    return aux._read_main_provider(), aux._read_main_model()


def build_host(data, *, llm=None, plugin_profile=None):
    """The trusted ``provider_runtime.RuntimeHost`` for one tick over ``data`` (``<profile home>/workspace``). With
    ``llm`` (only :func:`serve` passes it: the ``ruby_model`` plugin's ``ctx.llm`` and ``ctx.profile_name``) the host
    also carries the model capability for that verified profile. Raises :class:`HostUnavailable`."""
    from . import paths, provider_runtime
    data = Path(os.path.abspath(data))
    if data.name != "workspace":
        raise HostUnavailable("workspace_mismatch")
    home = paths.profile_home(data)
    profile = verify_profile(home)
    _, _, registry = _hermes()
    model = None
    if llm is not None:
        if plugin_profile != profile:
            raise HostUnavailable("plugin_profile_mismatch")   # the plugin context is bound to another profile
        read, custom = _config_api()
        reviewed, _ = _model_state()
        model = model_binding.HermesHost(profile=profile, llm=_verified_llm(llm), read_config=lambda: read() or {},
                                         custom_providers=custom, env=lambda: dict(os.environ), reviewed=reviewed,
                                         recovery_target=_recovery_target)
    tasks = provider_runtime.TaskHost(read=_reader(registry, profile),
                                      accounts={a.key: profile for a in CATALOG if a.role == "tasks"},
                                      mappings={b: m for b, (m, _) in REVIEWED_TASKS.items()}, timeout_s=TIMEOUT_S)
    from . import work_channel_setup

    def full_text():
        # #43: while the assistant relay is set up it is the full-text route (verified replies), never another one
        if _relay_present(data):
            from . import relay_assistant
            return relay_assistant.text_route(data)
        return work_channel_setup.route(data)
    return provider_runtime.RuntimeHost(inventory=lambda: _inventory(home), tasks=tasks, model=model,
                                        full_text=full_text)


def _relay_present(data) -> bool:
    """#43: a host relay exists in any form (unreadable counts as present: no other route then)."""
    from . import host_relay
    try:
        return host_relay.present(data)
    except host_relay.RelayError:
        return True


def scheduled_host(data):
    """The host for a scheduled tick, or None. With nothing saved Hermes is not even imported (standalone legacy);
    unreadable settings are left to the tick (it holds ``providers_invalid``); an unverifiable host is None, so every
    saved role is refused ``no_host``. It never carries the model capability (see :func:`serve`)."""
    from . import provider_runtime
    try:
        if not provider_runtime.saved_roles(data):
            return None
    except Exception:  # noqa: BLE001
        return None
    try:
        return build_host(data)
    except HostUnavailable:
        return None


def _model_saved(data) -> bool:
    from . import provider_runtime
    try:
        return "model" in provider_runtime.saved_roles(data)
    except Exception:  # noqa: BLE001 -- unreadable settings: the tick holds them itself
        return False


def serve(llm, *, profile) -> int:
    """The ``ruby_model`` plugin's ``hermes ruby-model tick``: one tick whose host carries ``llm`` (its ``ctx.llm``)
    for ``profile`` (its ``ctx.profile_name``). An unverifiable host, facade or profile is no host (every saved role is
    refused ``no_host``); the tick is never run on another provider. Prints nothing."""
    global _served
    from . import paths, tick
    _served = True
    data = paths.data_dir()
    try:
        host = build_host(data, llm=llm, plugin_profile=profile) if _model_saved(data) else scheduled_host(data)
    except HostUnavailable:
        host = None
    tick.run(host=host)
    return 0


def serve_dream(llm, *, profile) -> int:
    """The ``ruby_model`` plugin's ``hermes ruby-model dream``: one overnight fire with ``llm`` for ``profile``, as
    :func:`serve`. The dream itself checks that the user gave it its own permission. Prints nothing."""
    global _served
    from . import dream, paths
    _served = True
    try:
        host = build_host(paths.data_dir(), llm=llm, plugin_profile=profile)
    except HostUnavailable:
        host = None
    dream.run(host=host)
    return 0


def _delegate(command: str = "tick") -> int | None:
    """Run ``hermes ruby-model <command>`` (``tick`` or ``dream``) in this process through Hermes' own CLI
    entry point (``hermes_cli.main.main``, the ``hermes`` console script): Hermes discovers and gates plugins, and only an enabled, loaded ``ruby_model``
    gets the command and its ``ctx.llm``. Returns the exit code when the plugin served the tick, else ``None`` (the
    command is not registered: plugin not enabled, failed, or ``plugins.isolation: host``). Hermes' stdout is kept off
    the cron output."""
    global _served
    hc, _, _ = _hermes()
    try:
        from hermes_cli import main as cli
    except Exception:  # noqa: BLE001
        return None
    if Path(cli.__file__).resolve().parents[1] != Path(hc.__file__).resolve().parent:
        return None
    _served, argv, code = False, sys.argv, 0
    sys.argv = ["hermes", PLUGIN_COMMAND, command]
    try:
        with contextlib.redirect_stdout(sys.stderr):
            cli.main()
    except SystemExit as exc:
        code = exc.code if isinstance(exc.code, int) else 1
    finally:
        sys.argv = argv
    return code if _served else None


def _pinned(delegate) -> int | None:
    """``delegate()`` with lazy installs and project plugins off: the scheduled command may load plugins, but never
    download dependencies or project plugins. ``None`` when no verified Hermes served it."""
    previous = {k: os.environ.get(k) for k in ("HERMES_DISABLE_LAZY_INSTALLS", "HERMES_ENABLE_PROJECT_PLUGINS")}
    try:
        os.environ["HERMES_DISABLE_LAZY_INSTALLS"] = "1"
        os.environ.pop("HERMES_ENABLE_PROJECT_PLUGINS", None)
        return delegate()
    except HostUnavailable:
        return None
    finally:
        for key, value in previous.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def dream_main() -> int:
    """``[ruby] Dream`` once the user let the overnight dream use the saved model choice: one fire through the
    ``ruby_model`` plugin. When the plugin does not serve it, the night runs without a model and records why."""
    from . import dream, paths
    code = _pinned(lambda: _delegate("dream"))
    if code is None:
        dream.run(host=scheduled_host(paths.data_dir()))
    return code or 0


def main() -> int:
    """``[ruby] Tick`` (no-agent cron): one tick with the host this process can verify. A saved model choice runs
    through the ``ruby_model`` plugin (:func:`_delegate`); when the plugin does not serve it, the tick runs without a
    model capability, so the saved model role is refused. Prints nothing."""
    from . import paths, tick
    data = paths.data_dir()
    if _model_saved(data):
        code = _pinned(lambda: _delegate())
        if code is not None:
            return code
    tick.run(host=scheduled_host(data))
    return 0
