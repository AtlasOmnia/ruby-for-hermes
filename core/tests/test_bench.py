"""Judgment bench (spec §9.2, ruby/bench.py + ``rubyctl.py bench``): labelled snapshots, N runs each against the
router (mocked here), deterministic rule baseline; invalid rate, false sends, agreement, latency p50/p95."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from ruby import bench, paths
from ruby.router import RouterResult

REPO = Path(__file__).resolve().parents[1]
EXAMPLE = REPO / "docs" / "bench-example.jsonl"


class StubRouter:
    """Duck-typed router: returns scripted results in call order (bench iterates case-major, then runs)."""

    def __init__(self, results):
        self.results = list(results)
        self.calls = []
        self.sampler = {"temperature": 0.2}

    def complete(self, messages, schema, schema_name="ruby", deadline_s=0.0):
        self.calls.append(messages)
        return self.results.pop(0)


def ok(data, latency=100):
    return RouterResult("ok", data=data, latency_ms=latency, model="m")


def answer(case, text=None):
    lab = case["label"]
    refs = lab.get("item_ref")
    ref = refs[0] if isinstance(refs, list) else refs
    if lab["decision"] == "silent":
        return {"decision": "silent", "item_ref": None, "trigger": None, "lane": None, "time_critical": False,
                "text": None}
    return {"decision": lab["decision"], "item_ref": ref, "trigger": "t", "lane": "personal", "time_critical": False,
            "text": text or lab.get("ideal_text") or "Heads up: this needs you today."}


@pytest.fixture(scope="module")
def cases():
    return bench.load_cases(EXAMPLE)


def test_example_set_is_ten_invented_labelled_cases(cases):
    assert len(cases) == 10
    labels = [c["label"]["decision"] for c in cases]
    assert set(labels) == {"silent", "offer", "question"} and labels.count("silent") >= 5   # mostly silent
    assert len({c["id"] for c in cases}) == 10


def test_load_rejects_bad_lines(tmp_path):
    p = tmp_path / "bad.jsonl"
    p.write_text('{"id": "x", "now": "2026-11-23T09:00:00", "records": [], "label": {"decision": "silent"}}\n')
    with pytest.raises(bench.BenchError, match="line 1"):          # naive time
        bench.load_cases(p)
    p.write_text('{"id": "x", "now": "2026-11-23T09:00:00-05:00", "records": [], "label": {"decision": "maybe"}}\n')
    with pytest.raises(bench.BenchError):
        bench.load_cases(p)


def test_baseline_metrics_on_example_set(cases):
    rep = bench.run(cases, router=None)
    b = rep["baseline"]
    assert b["accuracy"] == {"value": 60.0, "n": 10}
    assert b["false_send_rate"] == {"value": 33.3, "n": 6}
    assert b["miss_rate"] == {"value": 50.0, "n": 4}
    assert rep["model"] is None and rep["cases"] == 10


def test_perfect_model_on_example_set(cases):
    runs = 3
    stub = StubRouter([ok(answer(c)) for c in cases for _ in range(runs)])
    rep = bench.run(cases, router=stub, runs=runs)
    m = rep["model"]
    assert m["runs"] == 30 and m["unavailable"] == 0
    assert m["invalid_rate"] == {"value": 0.0, "n": 30}
    assert m["false_send_rate"] == {"value": 0.0, "n": 18}
    assert m["accuracy"]["value"] == 100.0 and m["agreement"] == {"value": 100.0, "n": 10}
    assert m["latency_ms_p50"] == 100 and m["latency_ms_p95"] == 100
    assert len(stub.calls) == 30


def test_noisy_model_metrics(cases):
    runs = 5
    results = []
    first_silent = next(i for i, c in enumerate(cases) if c["label"]["decision"] == "silent")
    ref = cases[first_silent]["records"][0]["ref"]
    for i, c in enumerate(cases):
        for r in range(runs):
            lat = 100 * (r + 1)
            if i == first_silent and r < 2:   # two false sends on a should-be-silent case
                results.append(ok({"decision": "offer", "item_ref": ref, "trigger": "t", "lane": "personal",
                                   "time_critical": False, "text": "Reminder about this today."}, lat))
            elif i == first_silent and r == 2:
                results.append(ok({"decision": "offer", "item_ref": ref, "trigger": "t", "lane": "personal",
                                   "time_critical": False, "text": "x" * 400}, lat))          # overlength
            elif i == first_silent and r == 3:
                results.append(RouterResult("busy_timeout"))                                   # unavailable
            else:
                results.append(ok(answer(c), lat))
    rep = bench.run(cases, router=StubRouter(results), runs=runs)
    m = rep["model"]
    assert m["unavailable"] == 1 and m["runs"] == 50
    assert m["invalid_rate"] == {"value": 2.0, "n": 49}
    silent_runs = 6 * runs - 1
    assert m["false_send_rate"] == {"value": round(100 * 2 / silent_runs, 1), "n": silent_runs}
    assert m["agreement"]["n"] == 10 and m["agreement"]["value"] < 100.0
    assert m["latency_ms_p50"] == 300 and m["latency_ms_p95"] == 500


def test_validator_rejection_counts_as_no_send(cases):
    c = next(c for c in cases if c["label"]["decision"] == "offer")
    bad = answer(c, text="I booked it for you.")
    rep = bench.run([c], router=StubRouter([ok(bad)]), runs=1)
    m = rep["model"]
    assert m["validator_rejection_rate"] == {"value": 100.0, "n": 1}
    assert m["miss_rate"] == {"value": 100.0, "n": 1}


def test_default_bench_path_is_in_workspace_not_repo(tmp_path):
    p = bench.default_set_path(tmp_path, {})
    assert p == tmp_path / "bench" / "labelled.jsonl"
    assert REPO not in p.parents
    assert bench.default_set_path(tmp_path, {"bench_path": str(tmp_path / "x.jsonl")}) == tmp_path / "x.jsonl"
    assert "bench" in paths.STATE_NAMES and "judge.json" in paths.STATE_NAMES


def _cli(*args, data=None):
    env = {k: v for k, v in os.environ.items() if k not in {"PYTHONPATH", "RUBY_DATA", "RUBY_MODE"}}
    return subprocess.run([sys.executable, str(REPO / "rubyctl.py"), "bench", *args,
                           *(["--data-dir", str(data)] if data else [])],
                          capture_output=True, text=True, env=env, timeout=60)


def test_rubyctl_bench_baseline_only(tmp_path):
    r = _cli("--set", str(EXAMPLE), "--baseline-only", "--json", data=tmp_path)
    assert r.returncode == 0, r.stderr
    rep = json.loads(r.stdout)
    assert rep["baseline"]["accuracy"]["value"] == 60.0 and rep["model"] is None


def test_rubyctl_bench_missing_set_and_router(tmp_path):
    r = _cli(data=tmp_path)
    assert r.returncode == 1 and "labelled.jsonl" in r.stdout
    r = _cli("--set", str(EXAMPLE), data=tmp_path)        # model run without router.json -> refused
    assert r.returncode == 2 and "router.json" in r.stdout
