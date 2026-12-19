"""Probes for the Hermes surface Ruby depends on at runtime.

A Hermes update can rename a hook Ruby registers, drop a private ``cron``
helper ``native_targets`` borrows, or move past the version Ruby was exercised
against. None of that raises where it matters: an unknown hook name is stored
with a warning and never fires, so Ruby would silently stop receiving events —
for a proactive assistant, absence of a signal looks like a quiet day. These
probes read that surface (nothing is called) so ``rubyctl`` can fail closed
before any install / upgrade / reschedule write and report in status / verify.

``hard_problems`` block writes; ``soft_problems`` only warn: the private
scheduler helpers are optional for installation, but without them native
target discovery returns no targets. It never substitutes another destination.
"""
from __future__ import annotations

import importlib
import sys
from pathlib import Path

# Hermes releases Ruby's live paths were exercised against. Refresh the upper
# bound only after ``rubyctl.py verify`` passes against a newer Hermes.
MIN_HERMES_SPEC = ">=1.0"  # loader requirement, not a ceiling
TESTED_HERMES_SPEC = MIN_HERMES_SPEC + ",<1.1"

# Hooks ruby_feedback registers (core/plugins/ruby_feedback/__init__.py);
# tests/test_channel7.py loads the real plugin and pins this tuple against it.
RUBY_HOOKS = ("gateway_platform_event", "pre_gateway_dispatch", "post_gateway_admission", "pre_llm_call")

# Private cron attributes core/ruby/native_targets.py borrows for native
# delivery targets. Underscore names carry no stability promise — watch them.
SCHEDULER_ATTRS = ("_get_hermes_home", "_fire_secret_scope")
DELIVERY_FUNCS = ("cron_delivery_targets", "resolve_cron_destination")


def _prepare(agent_dir: Path | None) -> None:
    if agent_dir is not None:
        p = str(agent_dir)
        if p not in sys.path:
            sys.path.insert(0, p)


def _import(dotted: str):
    # import_module consults sys.modules first, so tests can inject fakes.
    return importlib.import_module(dotted)


def hook_problems(agent_dir: Path | None = None) -> list[str]:
    """Why Hermes would not fire Ruby's hooks (empty = every hook is known)."""
    _prepare(agent_dir)
    try:
        plugins = _import("hermes_cli.plugins")
    except Exception as exc:  # noqa: BLE001 — no importable plugin surface: cannot vouch
        return [f"hermes_cli.plugins cannot be imported ({type(exc).__name__}); "
                "Ruby cannot check its hook names against this Hermes."]
    valid = getattr(plugins, "VALID_HOOKS", None)
    if valid is None:
        return ["hermes_cli.plugins exposes no VALID_HOOKS; Ruby cannot check its hook names."]
    missing = [h for h in RUBY_HOOKS if h not in set(valid)]
    if missing:
        return [f"this Hermes does not know Ruby's hooks: {', '.join(missing)} — ruby_feedback would "
                "silently stop receiving events. Nothing was changed. Update Ruby to a version "
                "tested against this Hermes."]
    return []


def _version_problems(agent_dir: Path | None, spec: str) -> list[str]:
    """Why this Hermes is outside the requested range (empty = inside).

    Uses Hermes' own gate (``requires_hermes_error``) so rubyctl and the plugin
    loader can never disagree about what the pin means."""
    _prepare(agent_dir)
    try:
        pm = _import("hermes_cli.plugins_manifest")
    except Exception as exc:  # noqa: BLE001 — pre-gate Hermes cannot vouch for its version either
        return [f"hermes_cli.plugins_manifest cannot be imported ({type(exc).__name__}); "
                "Ruby cannot check the Hermes version against its tested range."]
    try:
        err = pm.requires_hermes_error({"requires_hermes": spec})
    except Exception as exc:  # noqa: BLE001 — a gate that throws is not a pass
        return [f"the Hermes version gate failed ({type(exc).__name__}: {exc}); Ruby cannot vouch for it."]
    if err is None:
        return []
    if spec == MIN_HERMES_SPEC:
        return [f"Ruby requires Hermes {spec}: {err}. Nothing was changed. Update Hermes."]
    return [f"Hermes is outside Ruby's tested range ({spec}): {err}. Compatibility is unverified."]


def version_problems(agent_dir: Path | None = None) -> list[str]:
    """Report tested-range drift separately from the loader's minimum."""
    return _version_problems(agent_dir, TESTED_HERMES_SPEC)


def hard_problems(agent_dir: Path | None = None) -> list[str]:
    """Problems that must block any Ruby write to the Hermes scheduler."""
    return hook_problems(agent_dir) + _version_problems(agent_dir, MIN_HERMES_SPEC)


def soft_problems(agent_dir: Path | None = None) -> list[str]:
    """After hard checks pass, warn on untested versions and degraded delivery."""
    return version_problems(agent_dir) + scheduler_problems(agent_dir)


def scheduler_problems(agent_dir: Path | None = None) -> list[str]:
    """Check native discovery separately from tested-version warnings."""
    _prepare(agent_dir)
    out: list[str] = []
    try:
        sch = _import("cron.scheduler")
    except Exception as exc:  # noqa: BLE001
        return out + [f"cron.scheduler cannot be imported ({type(exc).__name__}); native delivery targets unavailable."]
    for attr in SCHEDULER_ATTRS:
        if not callable(getattr(sch, attr, None)):
            out.append(f"cron.scheduler lacks {attr}(); native delivery targets unavailable.")
    try:
        sd = _import("cron.scheduler_delivery")
    except Exception as exc:  # noqa: BLE001
        out.append(f"cron.scheduler_delivery cannot be imported ({type(exc).__name__}); "
                   "native delivery targets unavailable.")
        return out
    for fn in DELIVERY_FUNCS:
        if not callable(getattr(sd, fn, None)):
            out.append(f"cron.scheduler_delivery lacks {fn}(); native delivery targets unavailable.")
    return out