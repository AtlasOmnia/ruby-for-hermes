"""Conversation memory config engine against the real installed Hermes config store and compressor, in synthetic homes."""
from __future__ import annotations

import importlib.util
import json
import logging
import os
import socket
import threading
from pathlib import Path

import pytest
import yaml

K = 1024
PIN, RATIO, TOKENS = "context_length", "threshold", "threshold_tokens"
SECRET = "«redacted:sk-…»"


def _load():
    path = Path(__file__).resolve().parents[2] / "core/ruby/conversation_memory.py"
    spec = importlib.util.spec_from_file_location("cm_config_under_test", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


cm = _load()


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    from agent import models_dev
    from hermes_cli.config_store import ConfigStore

    from providers import list_providers
    list_providers()   # once per process Hermes discovers provider plugins, which loads (and creates) its own home

    def refuse(*_a, **_k):
        raise AssertionError("network used")
    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket, "getaddrinfo", refuse)
    monkeypatch.setattr(models_dev, "_models_dev_cache", {})
    for name in ("HERMES_MANAGED", "HERMES_MANAGED_DIR", "HERMES_IGNORE_USER_CONFIG"):
        monkeypatch.delenv(name, raising=False)
    ConfigStore.clear_all_caches()


@pytest.fixture
def home(tmp_path):
    path = tmp_path.resolve() / "profiles" / "ruby"
    path.mkdir(parents=True)
    return path


def put(home, doc):
    text = doc if isinstance(doc, str) else yaml.safe_dump(doc, sort_keys=False)
    (home / "config.yaml").write_text(text, encoding="utf-8")
    return home


def raw(home):
    return yaml.safe_load((home / "config.yaml").read_text(encoding="utf-8"))


def lab(entry=None, model=None, **extra):
    """A synthetic custom provider."""
    return {"model": {"default": "lab-7.5b", "provider": "lab", **(model or {})},
            "providers": {"lab": {"base_url": "http://127.0.0.1:9/v1", "api_key": SECRET, **(entry or {})}}, **extra}


def cloud(home, context=200_000, provider="openrouter", model="vendor/model-x", **section):
    (home / "models_dev_cache.json").write_text(json.dumps(
        {provider: {"id": provider, "models": {model: {"id": model, "limit": {"context": context}}}}}))
    return put(home, {"model": {"default": model, "provider": provider, **section}})


def body(home, mode, **extra):
    return {"revision": cm._cm_state(home)["revision"], "mode": mode, **extra}


def apply(home, mode, **extra):
    cm._cm_apply(home, body(home, mode, **extra))
    return cm._cm_state(home)


def modes(state):
    return [o["mode"] for o in state["options"]]


def refused(code, call, *args):
    with pytest.raises(ValueError) as err:
        call(*args)
    assert str(err.value) == code
    assert err.value.__cause__ is None and err.value.__suppress_context__


def tree(home):
    return {str(p.relative_to(home)): (p.stat().st_mtime_ns, p.read_bytes() if p.is_file() else b"")
            for p in sorted(home.rglob("*"))}


# ---------- reading ----------

def test_state_shape_and_automatic_for_a_custom_provider(home):
    state = cm._cm_state(put(home, lab({"context_length": 256 * K})))
    assert set(state) == {"contract", "revision", "window", "threshold", "ratio", "enabled", "capacity", "source",
                          "mode", "options", "writable", "reason", "minimum"}
    assert state["contract"] == "ruby-context/v1" and state["writable"] is True and state["reason"] == ""
    assert (state["window"], state["capacity"], state["source"], state["mode"]) == (
        256 * K, 256 * K, "provider", "automatic")
    assert state["threshold"] == 192 * K   # Hermes raises the 50% default to 75% below 512K
    assert state["ratio"] == 0.5 and state["enabled"] is True
    assert state["options"] == [
        {"mode": "standard", "window": 64 * K, "threshold": 48 * K},
        {"mode": "balanced", "window": 96 * K, "threshold": 70 * K},
        {"mode": "extended", "window": 128 * K, "threshold": 96 * K},
        {"mode": "deep", "window": 192 * K, "threshold": 144 * K},
        {"mode": "maximum", "window": 256 * K, "threshold": 192 * K}]


def test_reading_writes_and_logs_nothing(home, caplog, capsys):
    caplog.set_level(logging.DEBUG)
    cloud(home)
    for doc in (None, {"model": {"default": "claude-opus-4-6", "provider": "anthropic"}},
                lab({"context_length": 128 * K}), lab(model={"provider": "absent"}), lab({"context_length": 128 * K, "mystery": 1, "baseUrl": "x"}), "model: [broken", "a: {b: 1}"):
        if doc is not None:
            put(home, doc)
        for catalog in ("{}", "{damaged"):   # Hermes' own loader would rename either file
            (home / "models_dev_cache.json").write_text(catalog)
            before = tree(home)
            state = cm._cm_state(home)
            with pytest.raises(ValueError):
                cm._cm_plan(home, {"revision": "x", "mode": "automatic"})
            assert tree(home) == before
            assert SECRET not in json.dumps(state)
        (home / "models_dev_cache.json").unlink()
        before = tree(home)
        cm._cm_state(home)
        assert tree(home) == before
    assert not [r for r in caplog.records if r.levelno >= logging.INFO]
    assert capsys.readouterr() == ("", "")


def test_the_smallest_declared_limit_is_the_capacity(home):
    entry = {"context_length": 128 * K, "models": {"lab-7.5b": {"context_length": 96 * K}, "other": {
        "context_length": 64 * K}}}
    state = cm._cm_state(put(home, lab(entry)))
    assert (state["capacity"], state["window"], state["source"]) == (96 * K, 96 * K, "provider")
    # Hermes prefers the model row; above the provider's own limit Automatic would exceed the capacity.
    entry["models"]["lab-7.5b"]["context_length"] = 256 * K
    state = cm._cm_state(put(home, lab(entry)))
    assert (state["capacity"], state["source"]) == (128 * K, "configured")
    refused("automatic_unavailable", cm._cm_plan, home, body(home, "automatic"))
    assert "balanced" in modes(state)


def test_legacy_custom_provider_list(home):
    state = cm._cm_state(put(home, {
        "model": {"default": "m", "provider": "custom:my lab"},
        "custom_providers": ["junk", {"name": "My Lab", "base_url": "http://127.0.0.1:9/v1", "api_key": SECRET,
                                      "models": [{"id": "m", "context_length": 128 * K}],
                                      "extra_body": {"max_tokens": 32 * K}}]}))
    assert (state["capacity"], state["source"], state["writable"]) == (128 * K, "provider", True)
    assert "standard" not in modes(state)   # 32K reserved output leaves no room for a 48K trigger


def test_bare_custom_route(home):
    put(home, {"model": {"default": "m", "provider": "custom", "base_url": "http://127.0.0.1:9/v1", PIN: 128 * K}})
    assert cm._cm_state(home)["source"] == "configured"
    assert apply(home, "balanced")["capacity"] == 128 * K


def test_an_entry_that_borrows_a_builtin_name(home):
    doc = lab({"context_length": 128 * K}, model={"provider": "anthropic"})
    doc["providers"] = {"Anthropic": doc["providers"]["lab"]}
    assert cm._cm_state(put(home, doc))["source"] == "provider"
    del doc["providers"]["Anthropic"]["base_url"]   # only tuning for the built-in: its limit still counts
    state = cm._cm_state(put(home, doc))
    assert (state["capacity"], state["source"]) == (128 * K, "configured")


def test_a_damaged_catalog_is_read_only_not_repaired(home):
    cloud(home)
    (home / "models_dev_cache.json").write_text("{damaged")
    assert cm._cm_state(home)["reason"] == "catalog_unreadable"


def test_another_entry_on_the_same_server_limits_automatic(home):
    doc = lab({"context_length": 128 * K})
    doc["providers"] = {"first": {"base_url": "http://127.0.0.1:9/v1/", "context_length": 256 * K}, **doc["providers"]}
    state = cm._cm_state(put(home, doc))   # Hermes looks limits up by URL: the first entry answers
    assert (state["capacity"], state["source"]) == (128 * K, "configured")


def test_cloud_capacity_comes_from_the_exact_catalog_row(home):
    state = cm._cm_state(cloud(home))
    assert (state["capacity"], state["window"], state["source"], state["mode"]) == (
        200_000, 200_000, "model", "automatic")
    assert state["options"][-1] == {"mode": "maximum", "window": 200_000, "threshold": 150_000}


@pytest.mark.parametrize("change", [
    {"default": "vendor/model-x-large"}, {"default": "vendor/model"}, {"base_url": "https://proxy.invalid/v1"}])
def test_no_capacity_from_a_similar_name_or_a_proxy(home, change):
    cloud(home)
    put(home, {"model": {"default": "vendor/model-x", "provider": "openrouter", **change}})
    state = cm._cm_state(home)
    assert (state["capacity"], state["source"], state["writable"], state["reason"], state["options"]) == (
        None, "unknown", False, "capacity_unknown", [])


def test_account_specific_providers_do_not_use_the_public_catalog(home):
    (home / "models_dev_cache.json").write_text(json.dumps(
        {"openai": {"models": {"gpt-5.5": {"limit": {"context": 1_000_000}}}}}))
    put(home, {"model": {"default": "gpt-5.5", "provider": "openai-codex"}})
    assert cm._cm_state(home)["reason"] == "capacity_unknown"


def test_a_learned_smaller_endpoint_limit_lowers_the_cloud_capacity(home):
    cloud(home)
    (home / "context_length_cache.yaml").write_text(yaml.safe_dump(
        {"context_lengths": {"vendor/model-x@https://openrouter.ai/api/v1": 128_000}}))
    state = cm._cm_state(home)
    assert (state["capacity"], state["window"], state["source"]) == (128_000, 128_000, "model")


def test_explicit_model_override_is_a_model_limit_but_a_default_is_not(home):
    doc = lab(model_overrides={"lab": {"lab-7.5b": {"context_window": 128 * K}}})
    assert cm._cm_state(put(home, doc))["source"] == "model"
    doc["model_overrides"] = {"lab": {"_default": {"context_window": 128 * K}}}
    assert cm._cm_state(put(home, doc))["reason"] == "capacity_unknown"


def test_reserved_output_removes_presets_hermes_would_not_honour(home):
    cloud(home, context=200_000, provider="anthropic", model="claude-opus-4-6")
    state = cm._cm_state(home)   # Hermes reserves 128,000 output tokens here, when the window is larger than that
    assert state["writable"] and state["source"] == "model" and modes(state) == ["standard", "balanced"]
    refused("unsupported_mode", cm._cm_plan, home, body(home, "extended"))
    refused("threshold_not_effective", cm._cm_plan, home, body(home, "custom", window=128 * K, threshold=96 * K))


@pytest.mark.parametrize("doc,reason", [
    (lab({"context_length": 128 * K}, compression={"enabled": False}), "compression_disabled"),
    (lab({"context_length": 128 * K}, context={"engine": "other"}), "unsupported_engine"),
    (lab({"context_length": 32 * K}), "below_host_minimum"),
    (lab({"context_length": "128K"}), "bad_config"),
    (lab(model={PIN: True}), "bad_config"),
    (lab(model={PIN: "131072"}), "bad_config"),
    (lab({"context_length": 128 * K}, compression={TOKENS: -1}), "bad_config"),
    (lab({"context_length": 128 * K}, compression={RATIO: 50}), "bad_config"),
    (lab({"context_length": 128 * K}, compression="on"), "bad_config"),
    (lab({"context_length": 128 * K}, **{"model.context_length": 1}), "bad_config"),
    (lab({"context_length": 128 * K}, context_length=5), "bad_config"),
    (lab({"context_length": 128 * K}, model={"base_url": "http://127.0.0.1:10/v1"}), "route_ambiguous"),
    (lab({"context_length": 128 * K, "enabled": False}), "provider_unresolved"),
    (lab({"context_length": 128 * K}, model={"provider": "auto"}), "provider_unresolved"),
    (lab({"context_length": 128 * K}, model={"provider": "absent"}), "provider_unresolved"),
    (lab({}, model={"provider": "absent", "base_url": "http://127.0.0.1:9/v1", PIN: 128 * K}), "provider_unresolved"),
    (lab({"context_length": 128 * K}, model={"default": ""}), "model_unset"),
    ({"model": "vendor/model-x"}, "bad_config"),
    ("- a\n- b\n", "bad_config"),
    ("model: {default: m\n", "bad_config"),
    ("base: &b {default: m, provider: lab}\nmodel: *b\n", "config_aliases"),
])
def test_read_only_reasons(home, doc, reason):
    put(home, doc)
    state = cm._cm_state(home)
    assert (state["writable"], state["reason"], state["options"]) == (False, reason, [])
    before = tree(home)
    refused(reason, cm._cm_plan, home, body(home, "automatic"))
    refused(reason, cm._cm_apply, home, body(home, "automatic"))
    assert tree(home) == before


def test_disabled_compression_still_shows_current_values(home):
    state = cm._cm_state(put(home, lab({"context_length": 128 * K}, compression={"enabled": False})))
    assert (state["window"], state["capacity"], state["enabled"]) == (128 * K, 128 * K, False)


def test_unsafe_files(home, tmp_path):
    assert cm._cm_state(home)["reason"] == "config_missing"
    target = tmp_path / "elsewhere.yaml"
    target.write_text(yaml.safe_dump(lab({"context_length": 128 * K})))
    (home / "config.yaml").symlink_to(target)
    assert cm._cm_state(home)["reason"] == "unsafe_path"
    (home / "config.yaml").unlink()
    os.link(target, home / "config.yaml")
    assert cm._cm_state(home)["reason"] == "unsafe_path"
    (home / "config.yaml").unlink()
    put(home, lab({"context_length": 128 * K}))
    link = tmp_path / "ruby"
    link.symlink_to(home)
    assert cm._cm_state(link)["reason"] == "unsafe_path"
    (home / "config.yaml").chmod(0o400)
    assert cm._cm_state(home)["reason"] == "config_read_only"


def test_managed_installs_and_pinned_keys(home, tmp_path, monkeypatch):
    put(home, lab({"context_length": 128 * K}))
    (home / ".managed").write_text("nixos")
    assert cm._cm_state(home)["reason"] == "managed"
    (home / ".managed").unlink()
    managed = tmp_path / "managed"
    managed.mkdir()
    monkeypatch.setenv("HERMES_MANAGED_DIR", str(managed))
    (managed / "config.yaml").write_text("display: {skin: default}\n")
    assert cm._cm_state(home)["writable"] is True
    (managed / "config.yaml").write_text("compression: {threshold: 0.6}\n")
    assert cm._cm_state(home)["reason"] == "managed"
    (managed / "config.yaml").write_text("compression: [\n")
    assert cm._cm_state(home)["reason"] == "managed"


def test_unsupported_hosts_are_read_only(home, monkeypatch):
    from hermes_cli import config_store
    put(home, lab({"context_length": 128 * K}))
    monkeypatch.setenv("HERMES_IGNORE_USER_CONFIG", "1")
    assert cm._cm_state(home)["reason"] == "config_ignored"
    monkeypatch.delenv("HERMES_IGNORE_USER_CONFIG")
    monkeypatch.delattr(config_store.ConfigStore, "cas_version")
    state = cm._cm_state(home)
    assert (state["writable"], state["reason"]) == (False, "unsupported_host")


# ---------- planning ----------

def test_plan_returns_only_the_reviewed_values(home):
    put(home, lab({"context_length": 128 * K}))
    assert cm._cm_plan(home, body(home, "balanced")) == {"mode": "balanced", "window": 96 * K, "threshold": 70 * K}
    assert cm._cm_plan(home, body(home, "automatic")) == {"mode": "automatic", "window": 128 * K, "threshold": 96 * K}
    custom = {"mode": "custom", "window": 100_000, "threshold": 85_000}
    assert cm._cm_plan(home, {"revision": cm._cm_state(home)["revision"], **custom}) == custom


@pytest.mark.parametrize("window,threshold,code", [
    (128 * K + 1, 4096, "invalid_window"), (8191, 4096, "invalid_window"), (True, 4096, "invalid_window"),
    (100_000.0, 4096, "invalid_window"), ("100000", 4096, "invalid_window"), (63_999, 4096, "below_host_minimum"),
    (100_000, 4095, "invalid_threshold"), (100_000, 85_001, "invalid_threshold"),
    (100_000, True, "invalid_threshold"), (100_000, None, "invalid_threshold")])
def test_custom_bounds(home, window, threshold, code):
    put(home, lab({"context_length": 128 * K}))
    refused(code, cm._cm_plan, home, body(home, "custom", window=window, threshold=threshold))


def test_bad_bodies(home):
    put(home, lab({"context_length": 128 * K}))
    rev = cm._cm_state(home)["revision"]
    for doc in (None, [], {}, {"mode": "deep"}, {"revision": 1, "mode": "deep"}, {"revision": rev, "mode": None},
                {"revision": rev, "mode": "custom"}, {"revision": rev, "mode": "balanced", "window": 1},
                {"revision": rev, "mode": "automatic", "profile": "other"}):
        refused("invalid_payload", cm._cm_plan, home, doc)
    refused("unsupported_mode", cm._cm_plan, home, {"revision": rev, "mode": "light"})
    refused("unsupported_mode", cm._cm_plan, home, {"revision": rev, "mode": SECRET})
    refused("stale_revision", cm._cm_plan, home, {"revision": "0" * 64, "mode": "balanced"})


def test_light_only_where_hermes_accepts_small_windows(home):
    put(home, {"model": {"default": "m", "provider": "lmstudio", PIN: 64 * K}})
    state = cm._cm_state(home)
    assert state["options"][0] == {"mode": "light", "window": 32 * K, "threshold": 24 * K}
    state = apply(home, "light")
    assert (state["mode"], state["window"], state["threshold"], state["capacity"]) == ("light", 32 * K, 24 * K, 64 * K)


# ---------- writing ----------

HAND = f"""# my settings
model:
  default: lab-7.5b   # the good one
  provider: lab
providers:
  lab:
    base_url: http://127.0.0.1:9/v1
    api_key: {SECRET}
    context_length: 131072
compression:
  target_ratio: 0.3  # keep
  enabled: true
unknown_block: {{x: [1, 2]}}
"""


def test_apply_then_automatic_keeps_everything_else(home):
    put(home, HAND)
    original = raw(home)
    state = apply(home, "balanced")
    assert (state["mode"], state["window"], state["threshold"], state["ratio"], state["source"]) == (
        "balanced", 96 * K, 70 * K, 0.9, "provider")
    after = raw(home)
    assert after["model"] == {**original["model"], PIN: 96 * K}
    assert after["compression"] == {**original["compression"], RATIO: 0.9, TOKENS: 70 * K}
    assert {k: v for k, v in after.items() if k not in ("model", "compression")} == {
        k: v for k, v in original.items() if k not in ("model", "compression")}
    text = (home / "config.yaml").read_text()
    assert "# my settings" in text and "# the good one" in text and "# keep" in text
    state = apply(home, "automatic")
    assert (state["mode"], state["window"], state["capacity"]) == ("automatic", 128 * K, 128 * K)
    assert raw(home) == original


@pytest.mark.parametrize("delay", [False, True])
def test_plan_and_deadline_still_match_after_waiting_for_lock(home, monkeypatch, delay):
    import contextlib
    import time
    from hermes_cli import config
    from hermes_cli.config_store import ConfigStore
    put(home, HAND)
    doc = body(home, "balanced")
    plan = cm._cm_plan(home, doc)
    original, entered = config.user_config_edit, []
    clock = [time.monotonic()]
    deadline = clock[0] + 120

    @contextlib.contextmanager
    def delayed(*args, **kwargs):
        with original(*args, **kwargs) as edit:
            entered.append(True)
            if delay:
                clock[0] = deadline
            yield edit

    monkeypatch.setattr(config, "user_config_edit", delayed)
    monkeypatch.setattr(time, "monotonic", lambda: clock[0])
    choose = cm._cm_choose

    def changed(snapshot, document):
        result = choose(snapshot, document)
        if entered and not delay:
            result = {**result, "threshold": result["threshold"] - 1}
        return result

    monkeypatch.setattr(cm, "_cm_choose", changed)
    monkeypatch.setattr(ConfigStore, "patch_keys", lambda *a, **kw: pytest.fail("late or changed write"))
    with pytest.raises(ValueError, match="^stale_revision$"):
        cm._cm_apply(home, doc, reviewed=plan, until=deadline)
    assert entered and (home / "config.yaml").read_text() == HAND


def test_apply_needs_the_reviewed_revision(home):
    put(home, HAND)
    doc = body(home, "balanced")
    put(home, HAND + "added_by_user: 1\n")
    before = tree(home)
    refused("stale_revision", cm._cm_apply, home, doc)
    assert tree(home) == before
    doc = body(home, "balanced")
    cm._cm_apply(home, doc)
    refused("stale_revision", cm._cm_apply, home, doc)


def test_a_changed_catalog_makes_the_review_stale(home, monkeypatch):
    from agent import models_dev
    cloud(home, context=200_000)
    doc = body(home, "maximum")
    cloud(home, context=300_000)
    monkeypatch.setattr(models_dev, "_models_dev_cache", {})
    refused("stale_revision", cm._cm_apply, home, doc)


def test_an_edit_between_check_and_write_is_kept(home, monkeypatch):
    from hermes_cli.config_store import ConfigStore
    put(home, HAND)
    doc, real = body(home, "balanced"), ConfigStore.patch_keys

    def racing(self, **kwargs):
        put(home, HAND + "added_by_user: 1\n")
        return real(self, **kwargs)
    monkeypatch.setattr(ConfigStore, "patch_keys", racing)
    refused("stale_revision", cm._cm_apply, home, doc)
    assert (home / "config.yaml").read_text() == HAND + "added_by_user: 1\n"


def test_only_one_of_two_confirms_of_the_same_review_wins(home):
    put(home, HAND)
    docs, results = [body(home, "balanced"), body(home, "extended")], []
    gate = threading.Barrier(2)

    def run(doc):
        gate.wait()
        try:
            cm._cm_apply(home, doc)
            results.append("ok")
        except ValueError as exc:
            results.append(str(exc))
    threads = [threading.Thread(target=run, args=(d,)) for d in docs]
    [t.start() for t in threads]
    [t.join(60) for t in threads]
    assert sorted(results) == ["ok", "stale_revision"]


def test_write_errors_do_not_leak_or_claim_success(home, monkeypatch):
    from hermes_cli.config_store import ConfigStore
    put(home, HAND)
    doc = body(home, "balanced")

    def broken(self, **kwargs):
        raise RuntimeError(f"{home} {SECRET}")
    monkeypatch.setattr(ConfigStore, "patch_keys", broken)
    refused("write_failed", cm._cm_apply, home, doc)
    monkeypatch.setattr(ConfigStore, "patch_keys", lambda self, **kwargs: None)
    refused("verify_failed", cm._cm_apply, home, doc)
    assert (home / "config.yaml").read_text() == HAND


# ---------- an explicit window as the only ceiling ----------

def test_the_only_ceiling_survives_reductions_and_is_never_dropped(home):
    put(home, lab(model={PIN: 128 * K}))
    state = cm._cm_state(home)
    assert (state["capacity"], state["source"], state["mode"]) == (128 * K, "configured", "custom")
    assert "balanced" in modes(state)
    refused("automatic_unavailable", cm._cm_plan, home, body(home, "automatic"))
    for mode, window in (("balanced", 96 * K), ("standard", 64 * K), ("extended", 128 * K), ("standard", 64 * K)):
        state = apply(home, mode)
        assert (state["mode"], state["window"], state["capacity"], state["source"]) == (
            mode, window, 128 * K, "configured")
    refused("automatic_unavailable", cm._cm_apply, home, body(home, "automatic"))
    assert raw(home)["model"][PIN] == 64 * K
    assert SECRET not in json.dumps(raw(home)["plugins"]) and "127.0.0.1" not in json.dumps(raw(home)["plugins"])


@pytest.mark.parametrize("change", [
    lambda d: d["model"].update(default="other"),
    lambda d: d["providers"]["lab"].update(base_url="http://127.0.0.1:10/v1"),
    lambda d: d["model"].update({PIN: 70_000}),
    lambda d: d["plugins"]["entries"]["ruby-controls"]["settings"]["conversation_memory"].update(ceiling="9"),
])
def test_the_recorded_ceiling_is_not_borrowed(home, change):
    put(home, lab(model={PIN: 128 * K}))
    apply(home, "standard")
    doc = raw(home)
    change(doc)
    state = cm._cm_state(put(home, doc))
    assert state["capacity"] == state["window"] == doc["model"][PIN]


def test_a_declared_limit_replaces_the_recorded_ceiling(home):
    put(home, lab(model={PIN: 256 * K}))
    apply(home, "standard")
    doc = raw(home)
    doc["providers"]["lab"]["context_length"] = 128 * K
    state = cm._cm_state(put(home, doc))
    assert (state["capacity"], state["source"]) == (128 * K, "provider")
    state = apply(home, "automatic")
    assert (state["mode"], state["window"]) == ("automatic", 128 * K)
    assert "conversation_memory" not in json.dumps(raw(home))


def test_a_window_above_the_declared_limit_can_only_come_down(home):
    state = cm._cm_state(put(home, lab({"context_length": 128 * K}, model={PIN: 256 * K})))
    assert (state["window"], state["capacity"], state["mode"]) == (256 * K, 128 * K, "custom")
    refused("invalid_window", cm._cm_plan, home, body(home, "custom", window=256 * K, threshold=100_000))


# ---------- what a new Hermes agent really uses ----------

@pytest.fixture
def agent_values(home, monkeypatch):
    from hermes_constants import reset_hermes_home_override, set_hermes_home_override
    from run_agent import AIAgent

    def build(**route):
        token = set_hermes_home_override(home)
        try:
            agent = AIAgent(api_key="x", quiet_mode=True, skip_context_files=True, skip_memory=True,
                            enabled_toolsets=[], **route)
            return agent.context_compressor.context_length, agent.context_compressor.threshold_tokens
        finally:
            reset_hermes_home_override(token)
    return build


@pytest.mark.parametrize("entry,model,choices", [
    ({"context_length": 256 * K}, {}, ("standard", "balanced", "deep", "maximum", "automatic")),
    ({}, {PIN: 256 * K}, ("standard", "balanced", "deep", "maximum"))])
def test_a_new_agent_uses_the_saved_window_and_threshold(home, agent_values, entry, model, choices):
    put(home, lab(entry, model=model))
    for mode in choices:
        state = apply(home, mode)
        assert agent_values(model="lab-7.5b", provider="custom", base_url="http://127.0.0.1:9/v1",
                            api_mode="chat_completions") == (state["window"], state["threshold"])


def test_a_new_cloud_agent_uses_the_saved_window_and_threshold(home, agent_values):
    cloud(home, context=200_000, provider="anthropic", model="claude-opus-4-6")
    for mode in ("standard", "balanced"):
        state = apply(home, mode)
        assert agent_values(model="claude-opus-4-6", provider="anthropic", base_url="https://api.anthropic.com",
                            api_mode="anthropic_messages") == (state["window"], state["threshold"])


def test_automatic_threshold_matches_this_hosts_output_reservation(home, agent_values):
    cloud(home, context=200_000, provider="anthropic", model="claude-opus-4-6")
    state = cm._cm_state(home)
    assert state["writable"] and state["mode"] == "automatic"
    assert agent_values(model="claude-opus-4-6", provider="anthropic", base_url="https://api.anthropic.com",
                        api_mode="anthropic_messages") == (state["window"], state["threshold"])


def test_missing_host_compressor_refuses_without_writing(home, monkeypatch):
    from agent import agent_init
    put(home, lab({"context_length": 128 * K}))
    request = body(home, "standard")
    before = tree(home)
    monkeypatch.delattr(agent_init, "ContextCompressor")
    refused("unsupported_host", cm._cm_apply, home, request)
    assert tree(home) == before


def test_why_light_is_not_offered_hermes_refuses_to_start(home, agent_values):
    put(home, lab(model={PIN: 32 * K}))
    with pytest.raises(ValueError, match="below the minimum"):
        agent_values(model="lab-7.5b", provider="custom", base_url="http://127.0.0.1:9/v1",
                     api_mode="chat_completions")