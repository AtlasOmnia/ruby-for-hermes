"""Checker for the Hermes-compat CI matrix workflow (red/green seam for CI YAML).

CI YAML cannot fail a local pytest run, so this script is the red loop:
it asserts the workflow exists and pins the properties the compat campaign
depends on. Exit 0 = workflow is correct; exit 1 = what is wrong, one line each.
"""
from __future__ import annotations

import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = ROOT / ".github" / "workflows" / "hermes-compat.yml"


def problems() -> list[str]:
    if not WORKFLOW.exists():
        return [f"missing workflow: {WORKFLOW}"]
    wf = yaml.safe_load(WORKFLOW.read_text())
    out: list[str] = []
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
    if "NousResearch/hermes-agent" not in text:
        out.append("no step checks out NousResearch/hermes-agent")
    if "${{ matrix.hermes_ref }}" not in text:
        out.append("the Hermes checkout must use ref ${{ matrix.hermes_ref }}")
    if "fetch-depth: 0" not in text:
        out.append("the Hermes checkout needs fetch-depth: 0 (shallow main has no tags -> "
                   "running_hermes_version() is 'unknown' and the version gate goes vacuous)")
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
             if case.get("classname", "").split(".")[-1] == "test_channel7"]
    if not cases:
        return ["no test_channel7 cases in pytest report"]
    return [f"gateway test did not pass: {case.get('name')}" for case in cases
            if any(case.find(tag) is not None for tag in ("skipped", "failure", "error"))]


if __name__ == "__main__":
    bad = problems()
    if len(sys.argv) > 1:
        bad.extend(gateway_problems(Path(sys.argv[1])))
    for p in bad:
        print(f"CHECK FAILED: {p}")
    sys.exit(1 if bad else 0)