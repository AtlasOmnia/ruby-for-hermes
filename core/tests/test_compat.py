"""Compat probes: does this Hermes still offer the surface Ruby depends on?

Ruby reaches into a few Hermes names at runtime (hook names, ``cron.scheduler``
private helpers) and assumes a tested Hermes version range. A Hermes update
that renames one of those must fail *loudly at install / verify time*, not
silently: a proactive assistant that stops receiving hooks looks exactly like
a quiet day. These tests pin the probes; ``test_channel7`` pins the probe
lists against the real plugin and the real Hermes import surface.
"""
from __future__ import annotations

import re
import sys
import types
from pathlib import Path

import pytest
import yaml

from ruby import compat

CORE = Path(__file__).resolve().parents[1]          # core/
ROOT = CORE.parent                                   # repo root


def _fake(name: str, **attrs) -> types.ModuleType:
    m = types.ModuleType(name)
    for k, v in attrs.items():
        setattr(m, k, v)
    return m


def _plugins(monkeypatch, valid) -> None:
    # fake only the child module: import_module consults sys.modules first,
    # and the real hermes_cli parent keeps sibling imports (plugins_manifest) working
    monkeypatch.setitem(sys.modules, "hermes_cli.plugins",
                        _fake("hermes_cli.plugins") if valid is None
                        else _fake("hermes_cli.plugins", VALID_HOOKS=set(valid)))


# ---------- hooks (hard) ----------
# asserted against hook_problems directly: hard_problems also runs the version
# probe, which must not leak environment state into hook expectations

def test_all_hooks_present_is_clean(monkeypatch):
    _plugins(monkeypatch, set(compat.RUBY_HOOKS) | {"other_hook"})
    assert compat.hook_problems() == []


def test_renamed_hook_is_a_hard_problem_naming_it(monkeypatch):
    _plugins(monkeypatch, set(compat.RUBY_HOOKS) - {"post_gateway_admission"})
    problems = compat.hook_problems()
    assert len(problems) == 1
    assert "post_gateway_admission" in problems[0]


def test_plugins_module_without_valid_hooks_is_a_hard_problem(monkeypatch):
    _plugins(monkeypatch, None)
    problems = compat.hook_problems()
    assert len(problems) == 1 and "VALID_HOOKS" in problems[0]


def test_unimportable_plugins_is_a_hard_problem(monkeypatch):
    monkeypatch.setitem(sys.modules, "hermes_cli.plugins", None)  # import_module raises ImportError
    problems = compat.hook_problems()
    assert len(problems) == 1 and "hermes_cli.plugins" in problems[0]


# ---------- version gate (hard) ----------

def _running(monkeypatch, version: str) -> None:
    pytest.importorskip("hermes_cli.plugins_manifest")
    import hermes_cli.plugins_manifest as pm
    monkeypatch.setattr(pm, "running_hermes_version", lambda: version)


def test_version_inside_gate_is_clean(monkeypatch):
    _running(monkeypatch, "1.0.4")
    assert compat.version_problems() == []


def test_version_above_gate_is_outside_tested_range(monkeypatch):
    _running(monkeypatch, "1.1.0")
    problems = compat.version_problems()
    assert len(problems) == 1
    assert compat.TESTED_HERMES_SPEC in problems[0] and "1.1.0" in problems[0]


def test_version_below_gate_is_a_hard_problem(monkeypatch):
    _running(monkeypatch, "0.9.3")
    assert len(compat.version_problems()) == 1


def test_missing_version_gate_api_is_a_hard_problem(monkeypatch):
    monkeypatch.setitem(sys.modules, "hermes_cli.plugins_manifest", None)
    problems = compat.version_problems()
    assert len(problems) == 1 and "plugins_manifest" in problems[0]


def test_older_version_still_blocks_writes(monkeypatch):
    _plugins(monkeypatch, compat.RUBY_HOOKS)
    _running(monkeypatch, "0.9.3")
    assert "0.9.3" in compat.hard_problems()[0]


def test_newer_host_warns_but_missing_hook_still_blocks(monkeypatch):
    import rubyctl
    _plugins(monkeypatch, compat.RUBY_HOOKS)
    _running(monkeypatch, "1.1.0")
    _cron(monkeypatch, None, None)  # even the early scheduler failure must keep the warning
    assert compat.hard_problems() == []
    lines = rubyctl.compat_warning_lines(Path("/unused"))
    assert any(line.startswith("WARNING:") and "1.1.0" in line and
               compat.TESTED_HERMES_SPEC in line and "Nothing was changed" not in line for line in lines)
    assert any("cron.scheduler" in line for line in lines)
    _plugins(monkeypatch, set(compat.RUBY_HOOKS) - {"pre_llm_call"})
    assert "pre_llm_call" in compat.hard_problems()[0]


def test_missing_gate_blocks_even_with_all_hooks(monkeypatch):
    _plugins(monkeypatch, compat.RUBY_HOOKS)
    monkeypatch.setitem(sys.modules, "hermes_cli.plugins_manifest", None)
    assert "plugins_manifest" in compat.hard_problems()[0]


# ---------- scheduler private symbols (soft) ----------

@pytest.fixture
def tested_version(monkeypatch):
    # Isolate scheduler diagnostics from host availability and version drift.
    monkeypatch.setattr(compat, "version_problems", lambda agent_dir: [])


def _cron(monkeypatch, scheduler_attrs: dict | None, delivery_attrs: dict | None) -> None:
    monkeypatch.setitem(sys.modules, "cron", _fake("cron"))
    monkeypatch.setitem(sys.modules, "cron.scheduler",
                        None if scheduler_attrs is None else _fake("cron.scheduler", **scheduler_attrs))
    monkeypatch.setitem(sys.modules, "cron.scheduler_delivery",
                        None if delivery_attrs is None else _fake("cron.scheduler_delivery", **delivery_attrs))


def test_scheduler_symbols_present_is_clean(monkeypatch, tested_version):
    _cron(monkeypatch, {a: (lambda: None) for a in compat.SCHEDULER_ATTRS},
          {f: (lambda: None) for f in compat.DELIVERY_FUNCS})
    assert compat.soft_problems() == []


def test_missing_private_scheduler_symbol_is_reported(monkeypatch, tested_version):
    attrs = {a: (lambda: None) for a in compat.SCHEDULER_ATTRS}
    del attrs["_fire_secret_scope"]
    _cron(monkeypatch, attrs, {f: (lambda: None) for f in compat.DELIVERY_FUNCS})
    problems = compat.soft_problems()
    assert len(problems) == 1 and "_fire_secret_scope" in problems[0]


def test_unimportable_scheduler_is_reported(monkeypatch, tested_version):
    _cron(monkeypatch, None, None)
    problems = compat.soft_problems()
    assert len(problems) == 1 and "cron.scheduler" in problems[0]


def test_probe_tuples_match_what_native_targets_borrows():
    """The soft tests build fakes from these tuples, so nothing pins the tuples
    themselves: this is the channel7-style pin against the real borrower."""
    src = (CORE / "ruby" / "native_targets.py").read_text()
    borrowed = set(re.findall(r"sch\.(_\w+)", src)) | set(re.findall(r"sd\.(\w+)", src))
    assert borrowed, "native_targets borrows no scheduler symbols any more — update compat.py"
    assert borrowed == set(compat.SCHEDULER_ATTRS) | set(compat.DELIVERY_FUNCS), \
        f"native_targets borrows {sorted(borrowed)}, compat.py pins " \
        f"{sorted(set(compat.SCHEDULER_ATTRS) | set(compat.DELIVERY_FUNCS))}"


# ---------- status / verify wiring ----------

def test_soft_warnings_flow_into_status_output(monkeypatch, tested_version):
    pytest.importorskip("rubyctl")
    import rubyctl
    _cron(monkeypatch, {a: (lambda: None) for a in compat.SCHEDULER_ATTRS}, None)  # delivery unimportable
    lines = rubyctl.compat_warning_lines(Path("/unused"))
    assert len(lines) == 1 and lines[0].startswith("WARNING:") and "scheduler_delivery" in lines[0]


def test_status_branch_prints_compat_warnings():
    """The status/verify branch must keep calling the helper (source pin: deleting
    the loop would silently drop degraded-delivery warnings from every report)."""
    import rubyctl
    src = Path(rubyctl.__file__).read_text()
    assert "for line in compat_warning_lines(agent_dir()):" in src


# ---------- rubyctl wiring ----------

def test_rubyctl_blocks_writes_when_a_hook_is_gone(monkeypatch, tmp_path):
    """``hermes_incompatibility`` gates every install / upgrade / reschedule write;
    a renamed hook must flow through it like a bad cron signature does."""
    pytest.importorskip("cron.jobs")   # hermes_incompatibility probes the real cron store first
    import rubyctl
    monkeypatch.setenv("HERMES_HOME", str(tmp_path))   # cron_api mutates it; let monkeypatch restore
    _plugins(monkeypatch, set(compat.RUBY_HOOKS) - {"gateway_platform_event"})
    reason = rubyctl.hermes_incompatibility({"profile": tmp_path})
    assert reason is not None and "gateway_platform_event" in reason


# ---------- manifests ----------

MANIFESTS = [CORE / "plugins" / "ruby_feedback" / "plugin.yaml",
             CORE / "plugins" / "ruby_model" / "plugin.yaml",
             ROOT / "controls" / "plugin.yaml"]


def test_every_manifest_pins_only_the_minimum():
    for path in MANIFESTS:
        meta = yaml.safe_load(path.read_text())
        assert meta.get("requires_hermes") == compat.MIN_HERMES_SPEC == ">=1.0", f"{path} requires_hermes"


def test_ruby_feedback_declares_every_hook_it_registers():
    meta = yaml.safe_load((CORE / "plugins" / "ruby_feedback" / "plugin.yaml").read_text())
    assert set(meta["provides_hooks"]) == set(compat.RUBY_HOOKS)


@pytest.mark.parametrize("missing", ["_fire_secret_scope", "resolve_cron_destination"])
def test_native_discovery_offers_no_fallback(monkeypatch, tested_version, missing):
    scheduler = dict.fromkeys(compat.SCHEDULER_ATTRS, lambda: None)
    delivery = dict.fromkeys(compat.DELIVERY_FUNCS, lambda: None)
    del (scheduler if missing in scheduler else delivery)[missing]
    _cron(monkeypatch, scheduler, delivery)
    warning, = compat.soft_problems()
    assert missing in warning and "native delivery targets unavailable" in warning
    assert "configured delivery" not in warning


def test_host_scheduler_surface():
    import os
    if not os.environ.get("HERMES_AGENT_DIR"):
        pytest.skip("requires a Hermes checkout")
    assert compat.scheduler_problems(Path(os.environ["HERMES_AGENT_DIR"])) == []


@pytest.mark.parametrize("old,new", [
    ("schedule:", "push:"), ("workflow_dispatch:", "pull_request:"),
    ("actions/checkout@v4\n        with:", "actions/other@v4\n        with:"),
    ("path: hermes-agent", "path: wrong"),
    ("fetch-depth: 0", "fetch-depth: 1\n      - run: 'echo fetch-depth: 0'"),
    ("ref: ${{ matrix.hermes_ref }}", "ref: main\n          note: ${{ matrix.hermes_ref }}"),
])
def test_workflow_rejects_broken_matrix(monkeypatch, tmp_path, old, new):
    from scripts import check_compat_workflow as check
    source = check.WORKFLOW.read_text()
    assert old in source
    broken = tmp_path / "workflow.yml"
    broken.write_text(source.replace(old, new))
    monkeypatch.setattr(check, "WORKFLOW", broken)
    assert check.problems()


def test_compat_workflow_requires_gateway_execution(tmp_path):
    from scripts import check_compat_workflow as check
    assert check.problems() == []
    report = tmp_path / "compat.xml"

    def problems(cases):
        report.write_text(f"<testsuites><testsuite>{''.join(cases)}</testsuite></testsuites>")
        return check.gateway_problems(report)

    assert problems([])
    assert problems(['<testcase classname="tests.test_channel7" name="test_unrelated"/>'])
    cases = [f'<testcase classname="tests.test_channel7" name="{name}"/>'
             for name in check.GATEWAY_CASES]
    assert len(cases) == 17
    assert not problems(cases)
    assert problems(cases[:-1])
    assert problems(cases + cases[:1])
    assert problems(cases[:-1] + [cases[-1].replace('name="', 'name="other_')])
    for tag in ("skipped", "failure", "error"):
        assert problems(cases[:-1] + [cases[-1].replace('/>', f'><{tag}/></testcase>')])
