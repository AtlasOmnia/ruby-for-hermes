"""Checker for the Hermes-compat CI matrix workflow (red/green seam for CI YAML).

CI YAML cannot fail a local pytest run, so this script is the red loop:
it asserts the workflow exists and pins the properties the compat campaign
depends on. Exit 0 = workflow is correct; exit 1 = what is wrong, one line each.
"""
from __future__ import annotations

from collections import Counter
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = ROOT / ".github" / "workflows" / "hermes-compat.yml"


GATEWAY_CASES = (
    "test_plugin_registers_real_hermes_hooks_and_manifest_declares_them",
    "test_bound_owner_reply_is_noted_pre_auth_admitted_post_auth_and_labelled_once[discord]",
    "test_bound_owner_reply_is_noted_pre_auth_admitted_post_auth_and_labelled_once[matrix]",
    "test_unauthorized_or_unbound_senders_never_label",
    "test_pre_auth_note_alone_never_labels_and_never_skips",
    "test_text_rewritten_between_the_hooks_is_ambiguous",
    "test_control_words_from_the_bound_owner_are_handled_without_any_authority",
    "test_plain_text_from_the_owner_reaches_the_normal_turn",
    "test_shipped_package_has_no_host_and_records_nothing",
    "test_missing_host_membership_read_refuses",
    "test_revocations_refuse_and_never_fall_back",
    "test_choice_unavailable_in_hermes_refuses",
    "test_saved_channel_fences_legacy_telegram_feedback_but_keeps_stop",
    "test_unreadable_choices_fence_legacy_paths",
    "test_telegram_events_never_match_a_channel_delivery",
    "test_foreign_delivery_is_exact_per_transport",
    "test_output_reply_admitted_once_without_agent",
)


def problems() -> list[str]:
    if not WORKFLOW.exists():
        return [f"missing workflow: {WORKFLOW}"]
    wf = yaml.safe_load(WORKFLOW.read_text())
    out: list[str] = []
    triggers = wf.get("on", wf.get(True))  # PyYAML also reads unquoted on as True
    if not isinstance(triggers, dict) or triggers.get("schedule") != [{"cron": "17 6 * * 1"}]:
        out.append("missing weekly schedule")
    if not isinstance(triggers, dict) or "workflow_dispatch" not in triggers:
        out.append("missing manual workflow_dispatch trigger")
    job = (wf.get("jobs") or {}).get("compat") or {}
    matrix = ((job.get("strategy") or {}).get("matrix") or {}).get("hermes_ref") or []
    if "v1.0.4" not in matrix or "main" not in matrix:
        out.append(f"matrix.hermes_ref must cover a pinned tag and main, got {matrix}")
    if (job.get("strategy") or {}).get("fail-fast") is not False:
        out.append("strategy.fail-fast must be false (one Hermes version going red must not hide the other)")
    if (wf.get("permissions") or job.get("permissions")) != {"contents": "read"}:
        out.append("permissions must be least-privilege {contents: read} (workflow reads no secrets, writes nothing)")
    steps = job.get("steps") or []
    text = yaml.safe_dump(steps)
    checkouts = [step for step in steps if step.get("uses", "").startswith("actions/checkout@")
                 and "if" not in step]
    if not any(not step.get("with") for step in checkouts):
        out.append("missing Ruby checkout")
    expected = {"repository": "NousResearch/hermes-agent", "ref": "${{ matrix.hermes_ref }}",
                "path": "hermes-agent", "fetch-depth": 0}
    if not any(step.get("with") == expected for step in checkouts):
        out.append("Hermes checkout must use the matrix ref, path hermes-agent and fetch-depth: 0")
    if "pip install ./hermes-agent" in text or "pip install -e ./hermes-agent" in text:
        out.append("Hermes must not be pip-installed (setup.py blocks wheel builds); use PYTHONPATH")
    if not any("uv sync" in step.get("run", "") and "--no-install-project" in step["run"]
               and "--frozen" in step["run"] for step in steps):
        out.append("install the locked Hermes dependencies without building Hermes")
    test_steps = [s for s in steps if "pytest" in str(s.get("run", ""))]
    if not test_steps:
        out.append("no pytest step")
    else:
        run = test_steps[-1]["run"]
        if 'python -c \'import sys; from ruby.compat import scheduler_problems; sys.exit("\\n".join(scheduler_problems()) or 0)\'' not in run.splitlines():
            out.append("missing real scheduler probe")
        step_text = yaml.safe_dump(test_steps[-1])   # env: block counts as much as the run line
        for needle in ("RUBY_NO_NETWORK", "PYTHONPATH", "HERMES_AGENT_DIR", "tests/test_compat.py",
                       "tests/test_channel7.py", "tests/test_group_admin.py", "--junitxml=compat.xml",
                       "python scripts/check_compat_workflow.py compat.xml"):
            if needle not in (step_text if needle == "RUBY_NO_NETWORK" else run):
                out.append(f"pytest step missing {needle}")
    return out


def gateway_problems(report: Path) -> list[str]:
    """A successful pytest exit can mean every gateway test was skipped."""
    cases = [case for case in ET.parse(report).iter("testcase")
             if case.get("classname") == "tests.test_channel7"]
    counts = Counter(case.get("name", "") for case in cases)
    errors = [f"gateway test expected once: {name} (got {counts[name]})"
              for name in GATEWAY_CASES if counts[name] != 1]
    errors.extend(f"unexpected gateway test: {name}" for name in counts if name not in GATEWAY_CASES)
    errors.extend(f"gateway test did not pass: {case.get('name')}" for case in cases
                  if any(case.find(tag) is not None for tag in ("skipped", "failure", "error")))
    return errors


if __name__ == "__main__":
    bad = problems()
    if len(sys.argv) > 1:
        bad.extend(gateway_problems(Path(sys.argv[1])))
    for p in bad:
        print(f"CHECK FAILED: {p}")
    sys.exit(1 if bad else 0)