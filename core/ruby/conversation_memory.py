"""Ruby's local Conversation Memory adapter. Only an exact, verified copy runs in the profile interpreter.

Uses Hermes' native ConfigStore for edits. The desktop plugin guards the private request, and supplies no model
credentials, paths from request bodies, or shell arguments. Direct local execution has the OS user's own rights.
"""
# ---------- conversation memory: config engine (contract ruby-context/v1) ----------
#
# Reads and changes three Hermes settings of one profile: ``model.context_length`` (the window),
# ``compression.threshold`` (ratio) and ``compression.threshold_tokens`` (token trigger). Hermes' own ConfigStore does
# every write; nothing here writes YAML. No caller checks: the routes authenticate and pin the profile.
#
# capacity = the smallest limit known without the current override:
#   provider    context_length of the provider entry / its model row Hermes routes ``model.provider`` to
#   model       an explicit model_overrides row, or Hermes' own offline catalog (exact provider + model id only)
#   configured  no limit that Automatic can rely on: the explicit window itself (or the ceiling recorded when this
#               engine lowered it) is the maximum, or the declared limits disagree with what Hermes would pick
#   unknown     nothing known: read-only
# Automatic is offered exactly when source is ``provider`` or ``model``. None of these prove VRAM or server capacity.

_CM_CONTRACT = "ruby-context/v1"
_CM_PIN = "model.context_length"
_CM_RATIO = "compression.threshold"
_CM_TOKENS = "compression.threshold_tokens"
# Hermes' namespace for this plugin's settings: {route, ceiling, window}; counts only while route and window match.
_CM_RECORD = "plugins.entries.ruby-controls.settings.conversation_memory"
_CM_PRESETS = (("light", 32, 24), ("standard", 64, 48), ("balanced", 96, 70), ("extended", 128, 96), ("deep", 192, 144))
_CM_MANUAL_RATIO = 0.9
_CM_MIN_WINDOW = 8192
_CM_MIN_THRESHOLD = 4096
_CM_MAX_BYTES = 4 * 1024 * 1024
# Providers whose real window is account- or route-specific and can be lower than the public catalog's.
_CM_NO_CATALOG = frozenset({"openai-codex", "nous", "copilot", "copilot-acp", "github-copilot", "gmi", "commandcode",
                            "commandcode-anthropic", "kimi", "kimi-coding", "kimi-coding-cn", "moonshot", "qwen-oauth",
                            "xai-oauth", "minimax-oauth", "custom", "lmstudio"})
# Every code this engine can report or raise. Anything else (a host error may quote a value) becomes unsupported_host.
_CM_CODES = frozenset({
    "unsafe_path", "config_missing", "config_unreadable", "config_read_only", "config_changed", "bad_config",
    "config_aliases", "config_ignored", "managed", "unsupported_host", "unsupported_engine", "compression_disabled",
    "model_unset", "provider_unresolved", "route_ambiguous", "capacity_unknown", "catalog_unreadable",
    "below_host_minimum",
    "invalid_payload", "stale_revision", "unsupported_mode", "automatic_unavailable", "invalid_window",
    "invalid_threshold", "threshold_not_effective", "config_busy", "write_failed", "verify_failed"})


def _cm_code(exc, default="unsupported_host"):
    code = str(exc) if isinstance(exc, ValueError) else ""
    return code if code in _CM_CODES else default


def _cm_count(value):
    """A positive int or None; anything else Hermes might coerce or ignore is refused."""
    if value is None:
        return None
    if type(value) is not int or value <= 0:
        raise ValueError("bad_config")
    return value


def _cm_section(doc, key):
    value = doc.get(key)
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ValueError("bad_config")
    return value


def _cm_bytes(home):
    """config.yaml's bytes: a plain single-link file in a real directory, never through a link."""
    import os
    import stat

    def linkish(st):
        return stat.S_ISLNK(st.st_mode) or bool(getattr(st, "st_file_attributes", 0) & 0x400)

    path = home / "config.yaml"
    try:
        if not home.is_absolute() or ".." in home.parts:
            raise ValueError("unsafe_path")
        st = home.lstat()
        if linkish(st) or not stat.S_ISDIR(st.st_mode):
            raise ValueError("unsafe_path")
        st = path.lstat()
        if linkish(st) or not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
            raise ValueError("unsafe_path")
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0))
        with os.fdopen(fd, "rb") as f:
            opened = os.fstat(f.fileno())
            if not stat.S_ISREG(opened.st_mode) or (opened.st_ino, opened.st_dev) != (st.st_ino, st.st_dev):
                raise ValueError("unsafe_path")
            data = f.read(_CM_MAX_BYTES + 1)
    except FileNotFoundError:
        raise ValueError("config_missing") from None
    except OSError:
        raise ValueError("config_unreadable") from None
    if len(data) > _CM_MAX_BYTES:
        raise ValueError("bad_config")
    return data


def _cm_raw(data):
    """The user's own document. Parsed here first: Hermes' loader logs and copies a file it cannot parse."""
    import yaml
    loader = getattr(yaml, "CSafeLoader", yaml.SafeLoader)
    try:
        text = data.decode("utf-8-sig")
        doc = yaml.load(text, Loader=loader)  # noqa: S506 - safe loader
        aliased = "*" in text and any(isinstance(e, yaml.AliasEvent) for e in yaml.parse(text, Loader=loader))
    except Exception:  # noqa: BLE001 - the error text quotes the file
        raise ValueError("bad_config") from None
    if not isinstance(doc, dict) or not isinstance(doc.get("model"), dict):
        raise ValueError("bad_config")
    if aliased:   # one edit could change a second place
        raise ValueError("config_aliases")
    # An older root-level value or a literal dotted key would shadow, or receive, a write meant for the nested key.
    if doc.get("context_length") is not None or any(
            str(k).startswith(("model.", "compression.", "plugins.")) for k in doc):
        raise ValueError("bad_config")
    _cm_section(doc, "compression")
    entry = doc
    for key in ("plugins", "entries", "ruby-controls", "settings"):
        entry = _cm_section(entry, key)
    return doc, entry.get("conversation_memory")


def _cm_providers(cfg):
    """``(view, rows)``: the provider entries reduced to routing and limit fields (no key, header or unknown field goes
    any further), and the same entries as configured, under the same keys and positions."""
    def models(value):
        rows = value.items() if isinstance(value, dict) else (
            (r.get("id") or r.get("name"), r) for r in value if isinstance(r, dict)) if isinstance(value, list) else ()
        return {k: {"context_length": r["context_length"]} for k, r in rows
                if isinstance(k, str) and isinstance(r, dict) and r.get("context_length") is not None}

    def entry(value):
        from urllib.parse import urlsplit
        out = {k: value[k] for k in ("name", "enabled", "api_mode", "transport", "base_url", "url", "api")
               if value.get(k) is not None}
        for camel, snake in (("baseUrl", "base_url"), ("apiMode", "api_mode")):
            if snake not in out and value.get(camel) is not None:
                out[snake] = value[camel]
        for key in ("base_url", "url", "api"):
            try:
                parts = urlsplit(out[key].strip()) if isinstance(out.get(key), str) else None
            except ValueError:
                parts = None
            if parts is None or not parts.scheme or not parts.netloc:
                out.pop(key, None)
        limit = value.get("context_length", value.get("contextLength"))
        if limit is not None:
            out["context_length"] = limit
        rows = models(value.get("models"))
        return {**out, "models": rows} if rows else out

    legacy = cfg.get("custom_providers")
    if legacy is not None and not isinstance(legacy, list):
        raise ValueError("bad_config")
    rows = {"providers": {str(k): v for k, v in _cm_section(cfg, "providers").items() if isinstance(v, dict)},
            "custom_providers": [v for v in legacy or () if isinstance(v, dict)]}
    return {"providers": {k: entry(v) for k, v in rows["providers"].items()},
            "custom_providers": [entry(v) for v in rows["custom_providers"]]}, rows


def _cm_route(cfg):
    """Where Hermes sends the default model, and every limit declared for it, without credentials or network."""
    from hermes_cli.auth import _plugin_aliases, _registry_lookup
    from hermes_cli.config_providers import get_compatible_custom_providers, get_custom_provider_context_length
    from hermes_cli.route_identity import normalize_route_base_url
    from hermes_cli.runtime_provider import _detect_api_mode_for_url
    from hermes_cli.runtime_provider_custom import _select_named_custom_provider
    section = _cm_section(cfg, "model")
    model, provider = section.get("default"), section.get("provider")
    if not isinstance(model, str) or not model.strip():
        raise ValueError("model_unset")
    if not isinstance(provider, str) or provider.strip().lower() in ("", "auto", "moa"):
        raise ValueError("provider_unresolved")
    model, provider = model.strip(), provider.strip()
    if str(section.get("openai_runtime") or "").strip().lower() == "codex_app_server":
        raise ValueError("unsupported_engine")   # Codex compacts there, not Hermes
    view, rows = _cm_providers(cfg)
    url = section.get("base_url") or ""
    if not isinstance(url, str):
        raise ValueError("bad_config")
    declared, sent, mode = [], None, section.get("api_mode")
    own = next((v for k, v in view["providers"].items() if k.strip().lower() == provider.lower()), {})
    if str(own.get("enabled", True)).strip().lower() in ("false", "0", "no", "off"):
        raise ValueError("provider_unresolved")
    # Hermes' own name resolution (resolve_provider), without its unknown-name diagnostics: those load and back up
    # the config. An entry is asked for as custom:<name> unless the bare name is a built-in's.
    bare = provider.lower().replace(" ", "-")
    canonical = _plugin_aliases().get(bare, bare)
    builtin = canonical == "openrouter" or _registry_lookup(canonical) is not None
    shadowed = bare == "custom" or bare.startswith("custom:") or (builtin and canonical == bare)
    found = _select_named_custom_provider(bare if shadowed else "custom:" + bare, config=view,
                                          resolve_credentials=False)
    if found:
        if not found[1]:
            raise ValueError("route_ambiguous")
        entry, path = found
        # Hermes applies model.context_length only on the route model.base_url names.
        if url and normalize_route_base_url(url) != normalize_route_base_url(entry.get("base_url")):
            raise ValueError("route_ambiguous")
        url, own = entry.get("base_url") or "", view[path[0]][path[1]]
        mode = entry.get("api_mode")
        body = rows[path[0]][path[1]].get("extra_body")
        for key in ("max_tokens", "max_completion_tokens", "max_output_tokens"):
            if isinstance(body, dict) and type(body.get(key)) is int and body[key] > 0:
                sent = max(sent or 0, body[key])
        canonical, custom = "custom", True
    else:
        custom = not builtin
        if custom and (canonical != "custom" or not url):
            raise ValueError("provider_unresolved")
    for limit in (own.get("context_length"), (own.get("models") or {}).get(model, {}).get("context_length")):
        if _cm_count(limit):
            declared.append(limit)
    compatible = get_compatible_custom_providers(view)
    native = get_custom_provider_context_length(model, url, custom_providers=compatible) if url else None
    return {"model": model, "provider": canonical, "name": provider, "url": url, "custom": custom, "sent": sent,
            "mode": mode or (_detect_api_mode_for_url(url) if url else None), "declared": declared, "native": native}


def _cm_catalog(home, cfg, route):
    """``[(limit, kind), ...]`` in Hermes' own order of preference, from configuration and offline metadata only."""
    import json
    from agent import models_dev
    if not models_dev._models_dev_cache:
        # Hermes renames a damaged catalog file the first time anything loads it; a read here must not.
        try:
            intact = models_dev._validate_registry(json.loads((home / "models_dev_cache.json").read_bytes()))
        except FileNotFoundError:
            intact = True
        except (OSError, ValueError):
            intact = False
        if not intact:
            raise ValueError("catalog_unreadable")
    found = []
    override = models_dev._explicit_model_override(route["provider"], route["model"], config=cfg,
                                                   override_provider=route["name"])
    if override is not None and override.get("context_window") is not None:
        found.append((_cm_count(override["context_window"]), "model"))
    if route["native"]:
        found.append((route["native"], "provider"))
    if route["custom"] or route["provider"] in _CM_NO_CATALOG:
        return found
    from agent.agent_init import _provider_default_routes
    from agent.model_metadata import _endpoint_scoped_context_length, get_cached_context_length
    from hermes_cli.model_normalize import normalize_model_for_provider
    from hermes_cli.route_identity import normalize_route_base_url
    from providers import get_provider_profile
    routes = _provider_default_routes(route["provider"])
    if route["url"]:
        if normalize_route_base_url(route["url"]) not in routes:
            return found   # a proxy: the vendor's catalog says nothing about it
        routes = {route["url"]}
    names = list(dict.fromkeys((normalize_model_for_provider(route["model"], route["provider"]), route["model"])))
    profile = get_provider_profile(route["provider"])
    for limit in (*(_endpoint_scoped_context_length(names[0], r) for r in sorted(routes)),
                  profile.get_model_context_length(names[0]) if profile else None,
                  *(get_cached_context_length(names[0], r) for r in sorted(routes))):
        if type(limit) is int and limit > 0:
            found.append((limit, "model"))
    rows = models_dev._get_provider_models(route["provider"], config=cfg) or {}
    row = next((rows[n] for n in names if n in rows), None)   # the exact id: no family or alias guess
    limit = models_dev._extract_context(row) if isinstance(row, dict) else None
    if limit:
        found.append((limit, "model"))
    return found


def _cm_trigger(snap, window, ratio, tokens, *, planning=False):
    """The token count at which Hermes' own compressor would compact with these settings."""
    from types import SimpleNamespace
    from agent.agent_init import ContextCompressor, _compression_threshold, _compressor_max_tokens
    from providers import get_provider_profile
    route = snap["route"]
    profile = None if route["custom"] else get_provider_profile(route["provider"])
    mode = route["mode"] or getattr(profile, "api_mode", None) or "chat_completions"
    sent = route["sent"] or (profile.get_max_tokens(route["model"]) if profile else None)
    agent = SimpleNamespace(model=route["model"], provider=route["provider"], base_url=route["url"],
                            api_mode=mode, max_tokens=None)
    if ContextCompressor.__module__ == "agent.context_compressor":
        # Hermes 1.1.2: the compressor sees the agent's cap, not request-body overrides or the
        # Anthropic wire default. Report its actual trigger, but keep those reservations as
        # additional bounds on new manual choices. Never fall back on a broken newer import.
        reserved = _compressor_max_tokens(agent)
        if planning:
            if mode == "anthropic_messages":
                from agent.anthropic_adapter import _resolve_anthropic_messages_max_tokens
                sent = _resolve_anthropic_messages_max_tokens(sent, route["model"])
            # The compressor ignores a cap as large as the window. A second cap must
            # never displace a smaller, effective native reservation.
            if sent and sent < window and (not reserved or reserved >= window or sent > reserved):
                reserved = sent
    else:
        from agent.compaction.output_reservation import destination_output_cap
        reserved = destination_output_cap(route["provider"], route["model"], route["url"], mode, sent)
    percent, _ = _compression_threshold(agent, {**snap["compression"], "threshold": ratio})
    per_model = {str(k): float(v) for k, v in _cm_section(snap["compression"], "model_thresholds").items()
                 if type(v) in (int, float)}
    return int(ContextCompressor(
        model=route["model"], threshold_percent=percent, quiet_mode=True, base_url=route["url"],
        config_context_length=window, provider=route["provider"], api_mode=mode, model_thresholds=per_model,
        max_tokens=reserved, threshold_tokens_cap=tokens).threshold_tokens)


def _cm_options(snap):
    """Presets Hermes accepts at this capacity and would really compact at their stated threshold."""
    cap = snap["capacity"]
    if cap is None:
        return []
    named = [(m, w * 1024, t * 1024) for m, w, t in _CM_PRESETS] + [("maximum", cap, cap * 3 // 4)]
    out = []
    for mode, window, threshold in named:
        if not snap["floor"] <= window <= cap or any((o["window"], o["threshold"]) == (window, threshold) for o in out):
            continue
        if _cm_trigger(snap, window, _CM_MANUAL_RATIO, threshold, planning=True) == threshold:
            out.append({"mode": mode, "window": window, "threshold": threshold})
    return out


def _cm_fill(home, snap):
    """Everything known about the current settings, step by step: a refusal keeps what was already read."""
    import hashlib
    import json
    import os
    from agent.agent_init import _cfg_flag
    from agent.model_metadata import MINIMUM_CONTEXT_LENGTH
    from hermes_cli import managed_scope
    from hermes_cli.config import DEFAULT_CONFIG
    from hermes_cli.config_backend import ConfigLockedError, supports_file_tooling, user_config_ignored
    from hermes_cli.config_store import ConfigStore, check_key_write_locks
    from hermes_constants import get_managed_system
    from plugins.context_engine import BUILTIN_ENGINE, configured_engine
    if user_config_ignored():
        raise ValueError("config_ignored")
    if not supports_file_tooling():
        raise ValueError("unsupported_host")
    data = _cm_bytes(home)
    raw, record = _cm_raw(data)
    store = ConfigStore.for_home(home)
    try:
        policy = managed_scope.load_managed_config(strict=True)
    except Exception:  # noqa: BLE001
        raise ValueError("managed") from None
    snap["version"] = store.cas_version()
    cfg = store.read("merged", on_error="raise", backup=False)
    if _cm_bytes(home) != data or store.cas_version() != snap["version"]:
        raise ValueError("config_changed")
    snap["raw"], snap["has_record"] = raw, record is not None
    snap["compression"] = compression = _cm_section(cfg, "compression")
    snap["default_ratio"] = float(DEFAULT_CONFIG["compression"]["threshold"])
    ratio = compression.get("threshold", snap["default_ratio"])
    if type(ratio) not in (int, float) or not 0 < ratio <= 1:
        raise ValueError("bad_config")
    snap["ratio"] = float(ratio)
    snap["enabled"] = bool(_cfg_flag(compression, "enabled", True))
    snap["tokens"] = _cm_count(compression.get("threshold_tokens"))
    snap["pin"] = snap["window"] = pin = _cm_count(_cm_section(cfg, "model").get("context_length"))
    if configured_engine(cfg) != BUILTIN_ENGINE:
        raise ValueError("unsupported_engine")
    snap["route"] = route = _cm_route(cfg)
    snap["floor"] = _CM_MIN_WINDOW if route["provider"] == "lmstudio" else max(_CM_MIN_WINDOW, MINIMUM_CONTEXT_LENGTH)
    snap["route_id"] = hashlib.sha256(
        json.dumps([route["provider"], route["name"].lower(), route["model"], route["url"]]).encode()).hexdigest()
    limits = _cm_catalog(home, cfg, route)
    native = limits[0][0] if limits else None
    known = [n for n, _ in limits] + route["declared"]
    snap["independent"] = bool(known)
    if known:
        snap["capacity"] = min(known)
        if native is not None and native <= snap["capacity"]:
            snap["native"], snap["source"] = native, limits[0][1]
        else:
            snap["source"] = "configured"
    elif pin:
        snap["capacity"], snap["source"] = pin, "configured"
        if (isinstance(record, dict) and record.get("route") == snap["route_id"] and record.get("window") == pin
                and type(record.get("ceiling")) is int and record["ceiling"] >= pin):
            snap["capacity"] = record["ceiling"]
    snap["window"] = pin or native
    if snap["window"]:
        snap["threshold"] = _cm_trigger(snap, snap["window"], snap["ratio"], snap["tokens"])
    snap["options"] = _cm_options(snap)
    if pin is None and snap["tokens"] is None and snap["ratio"] == snap["default_ratio"]:
        snap["mode"] = "automatic"
    elif snap["ratio"] == _CM_MANUAL_RATIO:
        snap["mode"] = next((o["mode"] for o in snap["options"]
                             if (o["window"], o["threshold"]) == (pin, snap["tokens"])), "custom")
    # The derived limits too: a catalog refresh between review and confirm must not change what was reviewed.
    snap["revision"] = hashlib.sha256(json.dumps(
        ["cm1", hashlib.sha256(data).hexdigest(), policy, snap["capacity"], snap["source"], snap["window"],
         snap["threshold"], snap["options"]], sort_keys=True, default=str).encode()).hexdigest()
    if get_managed_system(home) is not None:
        raise ValueError("managed")
    if not os.access(home / "config.yaml", os.W_OK):
        raise ValueError("config_read_only")
    try:
        check_key_write_locks(home, sets=(_CM_PIN, _CM_RATIO, _CM_TOKENS, _CM_RECORD))
    except ConfigLockedError:
        raise ValueError("managed") from None
    if not snap["enabled"]:
        raise ValueError("compression_disabled")
    if snap["capacity"] is None:
        raise ValueError("capacity_unknown")
    if snap["capacity"] < snap["floor"]:
        raise ValueError("below_host_minimum")


def _cm_snapshot(home):
    """The engine's full view, never raising: ``reason`` is why it is read-only, empty when it can be changed."""
    import hashlib
    snap = {"revision": "", "window": None, "threshold": None, "ratio": 0.5, "enabled": False, "capacity": None,
            "source": "unknown", "mode": "custom", "options": [], "reason": "", "native": None}
    try:
        from hermes_cli.config_store import without_config_backups
        from hermes_constants import reset_hermes_home_override, set_hermes_home_override
        token = set_hermes_home_override(home)
        try:
            with without_config_backups():
                _cm_fill(home, snap)
        finally:
            reset_hermes_home_override(token)
    except (Exception, SystemExit) as exc:  # noqa: BLE001 - a host without these APIs is read-only, not an error
        snap["reason"] = _cm_code(exc)
        snap["options"] = []
    if not snap["revision"]:
        snap["revision"] = hashlib.sha256(("cm1-read-only:" + snap["reason"]).encode()).hexdigest()
    return snap


def _cm_state(home: "Path") -> dict:
    """The GET body without ``ok`` and ``usage``. Writes nothing."""
    snap = _cm_snapshot(home)
    keys = ("revision", "window", "threshold", "ratio", "enabled", "capacity", "source", "mode", "options")
    return {"contract": _CM_CONTRACT, **{k: snap[k] for k in keys}, "writable": not snap["reason"],
            "reason": snap["reason"], "minimum": snap.get("floor", 64000)}


def _cm_choose(snap, doc):
    """One validated choice against one snapshot."""
    if not isinstance(doc, dict) or not isinstance(doc.get("revision"), str) or not isinstance(doc.get("mode"), str):
        raise ValueError("invalid_payload")
    mode = doc["mode"]
    if set(doc) != ({"revision", "mode", "window", "threshold"} if mode == "custom" else {"revision", "mode"}):
        raise ValueError("invalid_payload")
    if snap["reason"]:
        raise ValueError("stale_revision" if snap["reason"] == "config_changed" else snap["reason"])
    if doc["revision"] != snap["revision"]:
        raise ValueError("stale_revision")
    if mode == "automatic":
        if snap["native"] is None:
            raise ValueError("automatic_unavailable")
        return {"mode": mode, "window": snap["native"],
                "threshold": _cm_trigger(snap, snap["native"], snap["default_ratio"], None)}
    if mode != "custom":
        option = next((o for o in snap["options"] if o["mode"] == mode), None)
        if option is None:
            raise ValueError("unsupported_mode")
        return dict(option)
    window, threshold = doc["window"], doc["threshold"]
    if type(window) is not int or not _CM_MIN_WINDOW <= window <= snap["capacity"]:
        raise ValueError("invalid_window")
    if window < snap["floor"]:
        raise ValueError("below_host_minimum")
    if type(threshold) is not int or not _CM_MIN_THRESHOLD <= threshold <= window * 85 // 100:
        raise ValueError("invalid_threshold")
    if _cm_trigger(snap, window, _CM_MANUAL_RATIO, threshold, planning=True) != threshold:
        raise ValueError("threshold_not_effective")   # reserved output or a per-model ratio would trigger earlier
    return {"mode": mode, "window": window, "threshold": threshold}


def _cm_plan(home: "Path", doc: dict) -> dict:
    """``{mode, window, threshold}`` for ``{revision, mode[, window, threshold]}``; ValueError(code) otherwise."""
    from hermes_constants import reset_hermes_home_override, set_hermes_home_override
    snap = _cm_snapshot(home)
    token = set_hermes_home_override(home)
    try:
        return _cm_choose(snap, doc)
    except Exception as exc:  # noqa: BLE001
        raise ValueError(_cm_code(exc)) from None
    finally:
        reset_hermes_home_override(token)


def _cm_rest(raw):
    """The user's document without the settings this engine owns, to prove that nothing else changed."""
    import copy
    doc = copy.deepcopy(raw)
    for dotted in (_CM_PIN, _CM_RATIO, _CM_TOKENS, _CM_RECORD):
        *parents, leaf = dotted.split(".")
        chain = [doc]
        for key in parents:
            child = chain[-1].get(key)
            if not isinstance(child, dict):
                break
            chain.append(child)
        else:
            chain[-1].pop(leaf, None)
        for depth in range(len(chain) - 1, 0, -1):   # an emptied or newly created parent is not a change
            if not chain[depth]:
                chain[depth - 1].pop(parents[depth - 1], None)
    return {k: v for k, v in doc.items() if v is not None or k not in ("compression", "plugins")}


def _cm_apply(home: "Path", doc: dict, *, reviewed=None, until=None) -> None:
    """Re-check ``doc`` (the previewed body) under Hermes' config locks, write once, read back. ValueError(code)."""
    import math
    import time
    initial = _cm_plan(home, doc)   # refuse before a lock file is created
    if reviewed is not None or until is not None:
        if (reviewed != initial or type(until) not in (int, float) or not math.isfinite(until)
                or time.monotonic() >= until):
            raise ValueError("stale_revision")
    from hermes_cli.config import user_config_edit
    from hermes_cli.config_backend import CONFIG_MUTATION_LOCK, ConfigLockedError, ConfigVersionConflictError
    from hermes_cli.config_store import ConfigStore
    from hermes_constants import reset_hermes_home_override, set_hermes_home_override
    token = set_hermes_home_override(home)
    try:
        with CONFIG_MUTATION_LOCK, user_config_edit(home / "config.yaml"):
            snap = _cm_snapshot(home)
            plan = _cm_choose(snap, doc)
            sets, unsets = {}, [_CM_RECORD] if snap["has_record"] else []
            if plan["mode"] == "automatic":
                unsets += [_CM_PIN, _CM_RATIO, _CM_TOKENS]
                want = (None, snap["default_ratio"], None)
            else:
                want = (plan["window"], _CM_MANUAL_RATIO, plan["threshold"])
                sets = dict(zip((_CM_PIN, _CM_RATIO, _CM_TOKENS), want))
                if not snap["independent"]:   # the old window was the only ceiling: keep it, for this route only
                    unsets = []
                    sets[_CM_RECORD] = {"route": snap["route_id"], "ceiling": snap["capacity"],
                                        "window": plan["window"]}
            store = ConfigStore.for_home(home)
            # Lock acquisition and replanning can outlast the reviewed proposal.
            if plan != initial or (until is not None and time.monotonic() >= until):
                raise ValueError("stale_revision")
            try:
                store.patch_keys(
                    set_keys=sets, unset_keys=unsets, expected_version=snap["version"])
            except ConfigVersionConflictError:
                raise ValueError("stale_revision") from None
            except ConfigLockedError:
                raise ValueError("managed") from None
            except (Exception, SystemExit):  # noqa: BLE001
                raise ValueError("write_failed") from None
            after = _cm_snapshot(home)
            if (after["reason"] or (after["pin"], after["ratio"], after["tokens"]) != want
                    or (after["window"], after["threshold"]) != (plan["window"], plan["threshold"])
                    or after["capacity"] != snap["capacity"] or _cm_rest(after["raw"]) != _cm_rest(snap["raw"])):
                raise ValueError("verify_failed")
    except TimeoutError:
        raise ValueError("config_busy") from None
    except (Exception, SystemExit) as exc:  # noqa: BLE001
        raise ValueError(_cm_code(exc, "write_failed")) from None
    finally:
        reset_hermes_home_override(token)


def _main():
    import json
    import os
    import sys
    import time
    from pathlib import Path
    home = Path(os.environ["HERMES_HOME"])
    if not sys.flags.isolated or home.name != "ruby" or home.parent.name != "profiles" or not home.is_absolute():
        return 2
    sys.path.insert(0, sys.argv[1])  # installed Hermes code, from the verified parent interpreter
    try:
        request = json.loads(sys.stdin.buffer.read(16385))
        op = request["op"]
        if op == "confirm":
            if _cm_plan(home, request["doc"]) != request["plan"] or time.monotonic() >= request["until"]:
                raise ValueError("stale_revision")
            _cm_apply(home, request["doc"], reviewed=request["plan"], until=request["until"])
        if op not in ("preview", "state", "confirm"):
            return 2
        result = _cm_plan(home, request["doc"]) if op == "preview" else _cm_state(home)
        out = {"result": result}
    except Exception as exc:
        out = {"error": _cm_code(exc, "verify_failed")}
    print(json.dumps(out, ensure_ascii=True, allow_nan=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(_main())
