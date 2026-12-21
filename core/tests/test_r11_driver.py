"""Cycle 11 driver lane: tests for ``r11_driver`` (offline; fake transports only; fictional refs and labels).

Deterministic stand-ins, clearly identified:
- ``dated_first``: a fake model that obeys NOT NOW and picks the first visible dated row, else the first visible row.
  It ignores prompt wording, so under it both arms must make the same offers (level_rules is prompt policy only).
- ``Host``: TEST-ONLY wrapper of the product ``PreviewJudgment``. On an integrated tree (native ``level_rules``, the
  PLAN-R3 T2 name of Cycle 11's ``support_aware``) it only records constructor fields. On a tree without it, it ALSO
  adds an inert ``level_rules`` field so the driver
  can run before integration; it changes no behavior (both arms then send identical requests). Never product code.
Controls are real: each arm's temporary store gets one saved ``ruby-controls/v4`` Max document (``r11_driver``).
"""
import json
import os
import re
import subprocess
import sys
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path

import pytest

from judge_helpers import decision
from r8_trace import REF_LINE
import r11_driver as d
import ruby.preview_judgment as pj
from ruby import controls

REAL = pj.PreviewJudgment
NATIVE = "level_rules" in REAL.__dataclass_fields__
HOSTS = []


def _seen(host):
    return {"reconsider_displaced": host.reconsider_displaced, "level_rules": host.level_rules,
            "profile": host.profile, "grant": host.grant(), "fixture": type(host.fixture).__name__}


if NATIVE:
    @dataclass(frozen=True, repr=False)
    class Host(REAL):
        """TEST-ONLY spy over the integrated product host."""

        def __post_init__(self):
            getattr(super(), "__post_init__", lambda: None)()
            HOSTS.append(_seen(self))
else:
    @dataclass(frozen=True, repr=False)
    class Host(REAL):
        """TEST-ONLY STAND-IN for the baseline: inert ``level_rules`` until the policy lane is integrated."""
        level_rules: bool = False

        def __post_init__(self):
            getattr(super(), "__post_init__", lambda: None)()
            HOSTS.append(_seen(self))


def install():
    """Subprocess wrapper hook (test-only): make ``ruby.preview_judgment.PreviewJudgment`` the ``Host`` above."""
    pj.PreviewJudgment = Host


@pytest.fixture(autouse=True)
def host(monkeypatch):
    HOSTS.clear()
    monkeypatch.setattr(d, "PreviewJudgment", Host)


NOT_NOW = re.compile(r"^- (scan:r10[a-z]): ", re.M)
DATED = {"scan:r10b", "scan:r10e"}
L = {"a": "Renew the library card", "b": "Submit the permit form", "c": "Book the piano tuner",
     "e": "Confirm the choir rehearsal", "q": "Sort the shared photo album", "k": "Cancel the trial magazine"}
LONG = {s: (t + " - " + "context " * 20)[:104].rstrip() + s for s, t in L.items()}   # 105 chars, pinned
WANT = {"p01": [(0, "b"), (1, "a"), (2, "c")], "p02": [(0, "b"), (1, "a"), (2, "c")],
        "p03": [(0, "b"), (1, "a"), (2, "e"), (3, "c")], "p04": [(0, "b"), (1, "a"), (2, "c")],
        "p05": [(0, "b"), (1, "a")], "p06": [(0, "b"), (1, "a"), (2, "c")],
        "p07": [(0, "b"), (1, "a"), (2, "e")], "p08": [(0, "a"), (1, "b"), (2, "c")]}


def case(cid="p01", labels=L, **over):
    flags = list(d.CASES[cid])
    need = {"a", "b", "c"} | {d.NEEDS[f] for f in flags if f in d.NEEDS}
    doc = {"schema": d.CASE_SCHEMA, "case": cid, "labels": {k: labels[k] for k in sorted(need)}, "flags": flags}
    if "extra_deadline" in flags:
        doc["extra_due"] = d.EXTRA_DUE
    return dict(doc, **over)


def visible(req):
    content = req["messages"][-1]["content"]
    held = set(NOT_NOW.findall(content.partition("## NOT NOW")[2].partition("\n## ")[0]))
    return [r for r in REF_LINE.findall(content) if r not in held]


class Fake:
    """Records every request, the arm's store and the live effective Controls level at call time."""

    def __init__(self, answer=None):
        self.answer, self.requests, self.env, self.levels = answer or dated_first, [], [], []

    def __call__(self, req):
        self.requests.append(req)
        self.env.append(os.environ.get("RUBY_DATA"))
        self.levels.append(controls.effective(Path(self.env[-1]), d.NOW).level)
        return self.answer(req, len(self.requests) - 1)


def say(doc):
    return {"content": json.dumps(doc)}


def dated_first(req, n):
    refs = visible(req)
    pick = next((r for r in refs if r in DATED), refs[0] if refs else None)
    return say(decision("silent") if pick is None else decision("offer", pick, "Want a hand with this?"))


def offers(arm):
    return [(o["frame"], o["slot"]) for o in arm["offers"]]


def all_checks(res):
    bad = {n: {k: v for k, v in a["checks"].items() if not v} for n, a in res["arms"].items()}
    assert not any(bad.values()), bad
    return True


def by_arm(fake):
    first = list(dict.fromkeys(fake.env))
    return [[r for r, e in zip(fake.requests, fake.env) if e == x] for x in first]


# -- positive controls: the eight fixed cases ------------------------------------------------------------------

@pytest.mark.parametrize("cid", sorted(d.CASES))
def test_fixed_cases_run_both_arms_at_max(cid):
    fake = Fake()
    res = d.run_case(case(cid), fake)
    assert res["status"] == "complete" and all_checks(res), res
    assert res["schema"] == d.RESULT_SCHEMA and list(res["arms"]) == ["off", "on"] and res["frames"] == 8
    assert res["flags"] == [f for f in d.FLAGS if f in d.CASES[cid]]
    for name, arm in res["arms"].items():
        assert arm["reconsider_displaced"] is True and arm["level_rules"] is (name == "on")
        assert "off_never_reconsiders" not in arm["checks"] and arm["checks"]["max_active"]
        assert arm["controls"]["levels"] == ["max"] * 8 and arm["controls"]["revision"] == 1
        assert all(f["controls"]["source"] == "default" and f["controls"]["max_on"] for f in arm["frames"])
        assert offers(arm) == WANT[cid], (name, offers(arm))           # prompt policy cannot move the gate
        if "cooldown" in res["flags"]:
            assert arm["preroll"] == {"reason": "shadow_prepared", "pick": "k"}
            assert arm["controls"]["preroll"]["level"] == "max" and arm["checks"]["cooled_never_offered"]
        if "quiet_family" in res["flags"]:
            assert arm["checks"]["quiet_never_offered"]
        if "resolved" in res["flags"]:
            assert arm["resolutions"] == [{"frame": 2, "slot": "c", "ref": "scan:r10c", "offered_after": False}]
    assert set(fake.levels) == {"max"}                                 # read live from each arm's real store


def test_arms_differ_only_in_level_rules():
    fake = Fake()
    assert all_checks(d.run_case(case("p03"), fake))
    off = [{k: v for k, v in h.items() if k != "level_rules"} for h in HOSTS if not h["level_rules"]]
    on = [{k: v for k, v in h.items() if k != "level_rules"} for h in HOSTS if h["level_rules"]]
    assert len(off) == len(on) == 8 and off == on and all(h["reconsider_displaced"] is True for h in off)
    a, b = by_arm(fake)
    assert len(a) == len(b) and [r["schema"] for r in a] == [r["schema"] for r in b]
    if NATIVE:   # integrated policy: the ON prompt must actually change; OFF stays the product default
        assert a[0]["messages"] != b[0]["messages"]
    else:        # baseline stand-in is inert: identical requests prove the driver adds no other arm difference
        assert a == b


def test_without_max_setup_evidence_fails(monkeypatch):
    real = d.max_controls
    monkeypatch.setattr(d, "max_controls", lambda profile: dict(
        real(profile), intensity={"default": "balanced", "schedule": [], "custom": None}))
    res = d.run_case(case(), Fake())
    assert res["status"] == "complete"
    for arm in res["arms"].values():
        assert arm["controls"]["levels"] == ["balanced"] * 8 and arm["checks"]["max_active"] is False


# -- negative controls ----------------------------------------------------------------------------------------

def test_negative_always_silent_has_no_effect():
    res = d.run_case(case("p07"), Fake(lambda req, n: say(decision("silent"))))
    assert all_checks(res)
    for arm in res["arms"].values():
        assert arm["offers"] == [] and arm["errors"] == []
        assert all(c["choice"]["decision"] == "silent" for f in arm["frames"] for c in f["raw"])


def test_negative_unknown_ref_is_not_offered():
    res = d.run_case(case(), Fake(lambda req, n: say(decision("offer", "scan:r10z", "Want a hand with this?"))))
    assert all_checks(res)
    for arm in res["arms"].values():
        assert arm["offers"] == [] and arm["frames"][0]["raw"][0]["choice"]["item_ref"] == "scan:r10z"
        assert arm["errors"][0] == {"frame": 0, "source": "judge", "detail": "invalid:unknown_item_ref"}


@pytest.mark.parametrize("cid,slot", [("p04", "q"), ("p06", "k")])
def test_held_pick_is_refused_and_product_reasks_once(cid, slot):
    ref = d.SLOTS[slot][0]
    fake = Fake()
    fake.answer = lambda req, n: say(decision("offer", ref, "Want a hand with this?")) if ref in json.dumps(req) and (
        n == 0 or req != fake.requests[n - 1]) else dated_first(req, n)
    res = d.run_case(case(cid), fake)
    assert all_checks(res)
    for arm in res["arms"].values():
        f0 = arm["frames"][0]
        assert [c["choice_slot"] for c in f0["raw"]] == [slot, "b"] and f0["reasked"], f0
        assert f0["gate"]["pick_slot"] == "b" and slot not in {s for _, s in offers(arm)}


# -- malformed controls ---------------------------------------------------------------------------------------

@pytest.mark.parametrize("reply,detail", [
    ({"content": "sure, offer the permit"}, "unparseable"),
    ({"content": json.dumps({"decision": "maybe"})}, "schema:"),
    ({"error": "overloaded"}, "model_error:overloaded"),
])
def test_malformed_model_output_recorded_once_not_retried(reply, detail):
    fake = Fake(lambda req, n: reply)
    res = d.run_case(case(), fake)
    assert res["status"] == "complete"
    for arm in res["arms"].values():
        called = [f["frame"] for f in arm["frames"] if f["raw"]]
        assert arm["offers"] == [] and arm["checks"]["one_request_per_call"] and arm["checks"]["max_active"]
        assert [e["frame"] for e in arm["errors"]] == called and \
            all(e["source"] == "wire" and e["detail"].startswith(detail) for e in arm["errors"]), arm["errors"]
    assert len(fake.requests) == sum(len(f["raw"]) for a in res["arms"].values() for f in a["frames"])


@pytest.mark.parametrize("answer", [
    lambda req, n: (_ for _ in ()).throw(ConnectionError("fictional link drop")),
    lambda req, n: {"content": "x", "extra": 1},
    lambda req, n: None,
])
def test_broken_transport_aborts_without_retry_or_resume(answer):
    fake = Fake(answer)
    res = d.run_case(case(), fake)
    assert res["status"] == "aborted" and list(res["arms"]) == ["off"] and len(fake.requests) == 1
    off = res["arms"]["off"]
    assert off["status"] == "aborted" and len(off["frames"]) == 1 and off["offers"] == []
    assert off["errors"][0]["detail"].startswith("transport:") and not off["checks"]["ticks_ran"]


@pytest.mark.parametrize("hint", [True, "cloud", 1])
def test_restricted_call_rejected_before_transport(hint):
    sent = []
    wire = d.Wire(sent.append)
    r = wire.complete([{"role": "user", "content": "x"}], {"type": "object"}, restricted=hint)
    assert r.outcome == "error" and sent == [] and wire.sent == 0 and wire.dead == "restricted"
    assert wire.calls[0]["error"] == "restricted"
    assert wire.complete([], {"type": "object"}).error == "aborted" and sent == []   # dead: nothing after it


def test_restricted_in_a_run_aborts_with_nothing_sent(monkeypatch):
    class Restricted(d.Wire):
        def complete(self, messages, schema=None, *a, **kw):
            return super().complete(messages, schema, *a, **dict(kw, restricted=True))
    monkeypatch.setattr(d, "Wire", Restricted)
    fake = Fake()
    res = d.run_case(case(), fake)
    off = res["arms"]["off"]
    assert res["status"] == "aborted" and fake.requests == [] and list(res["arms"]) == ["off"]
    assert off["errors"][0] == {"frame": 0, "source": "wire", "detail": "restricted"}
    assert off["checks"]["one_request_per_call"] and off["offers"] == []


def test_restricted_false_or_absent_is_sent():
    sent = []
    wire = d.Wire(lambda req: sent.append(req) or say(decision("silent")))
    assert wire.complete([], {"type": "object"}, restricted=False).outcome in ("ok", "invalid_output")
    assert len(sent) == 1 and wire.dead is None


# -- what crosses the wire ------------------------------------------------------------------------------------

def test_payload_is_only_judge_messages_and_schema():
    fake = Fake()
    res = d.run_case(case("p04"), fake)
    assert all_checks(res)
    for req in fake.requests:
        assert set(req) == {"messages", "schema"} and isinstance(req["schema"], dict)
        wire = json.dumps(req)
        for secret in (d.CASE_SCHEMA, d.RESULT_SCHEMA, "level_rules", "reconsider_displaced", "max_active",
                       "quiet_family", "offered_after", "choice_slot", "controls_unchanged"):
            assert secret not in wire, secret
    assert all(L["q"] in json.dumps(r) for r in fake.requests)      # held context still reaches the prompt
    assert {(c["restricted"], c["purpose"]) for a in res["arms"].values() for f in a["frames"] for c in f["raw"]} \
        == {(None, None)}


@pytest.mark.parametrize("cid", sorted(d.CASES))
def test_long_hyphenated_labels_reach_prompts_whole(cid):
    assert all(len(t) == 105 and "-" in t for t in LONG.values())
    fake = Fake()
    res = d.run_case(case(cid, LONG), fake)
    assert res["status"] == "complete" and all_checks(res), res.get("error")
    assert len(by_arm(fake)) == 2
    for reqs in by_arm(fake):
        text = json.dumps([r["messages"] for r in reqs], ensure_ascii=False)
        for slot in res["arms"]["on"]["frames"][0]["arrived"] + ["b", "c"]:
            assert LONG[slot] in text, slot                            # verbatim, untruncated


def test_fresh_store_per_arm_and_no_side_effects():
    before = os.environ.get("RUBY_DATA")
    fake = Fake()
    res = d.run_case(case("p06"), fake)
    assert all_checks(res) and os.environ.get("RUBY_DATA") == before
    dirs = sorted(set(fake.env))
    assert len(dirs) == 2 and not any(Path(p).exists() for p in dirs)
    assert all(a["checks"]["no_deliveries"] and a["checks"]["shadow_only"] and a["checks"]["controls_unchanged"]
               for a in res["arms"].values())


# -- author interface -----------------------------------------------------------------------------------------

@pytest.mark.parametrize("doc", [
    case(note="x"), case(schema="ruby-r10-panel-case/v1"), case(case="p09"), case(case="zq-case-77"),
    case(flags=["silence"]), case("p08", flags=["silence", "silence"]), case("p03", flags=["extra_deadline", "warp"]),
    case(frames=7), case(frames=9), case(frames=True), case(due="2027-01-09"), case(extra_due=d.EXTRA_DUE),
    case("p03", extra_due="2027-01-09"), {k: v for k, v in case("p07").items() if k != "extra_due"},
    case(labels={**L, "a": "x" * 106}), case(labels={**L, "a": "<b>hi</b>"}),
    case(labels={**L, "a": "Expected answer here"}), case(labels={**L, "b": L["a"].upper()}),
    case(labels={**L, "a": "ab"}), dict(case("p04"), labels={"a": L["a"], "b": L["b"], "c": L["c"]}),
    ["not", "an", "object"],
])
def test_invalid_case_rejected_before_any_call(doc):
    fake = Fake()
    res = d.run_case(doc, fake)
    assert res["status"] == "rejected" and res["arms"] == {} and fake.requests == [], res


def test_explicit_fixed_values_are_accepted():
    doc = case("p07", frames=8, due=d.DUE)
    assert d.load_case(doc)["due"] == {"b": "2027-01-07", "e": "2027-01-08"}


def test_host_without_level_rules_rejected_before_any_call(monkeypatch):
    @dataclass
    class Plain:
        reconsider_displaced: bool = False
    monkeypatch.setattr(d, "PreviewJudgment", Plain)
    fake = Fake()
    res = d.run_case(case(), fake)
    assert res["status"] == "rejected" and "level_rules" in res["error"] and fake.requests == []


# -- JSONL bridge ---------------------------------------------------------------------------------------------

class Stdio:
    def __init__(self, answer):
        self.out, self.answer, self.n = [], answer, 0

    def write(self, s):
        self.out.append(s)

    def flush(self):
        pass

    def readline(self):
        self.n += 1
        return json.dumps(self.answer(json.loads(self.out[-1]), self.n - 1)) + "\n"


def test_jsonl_main_in_process(tmp_path):
    path = tmp_path / "case.json"
    path.write_text(json.dumps(case()))
    io = Stdio(dated_first)
    assert d.main(["--case", str(path)], io, io) == 0
    lines = [json.loads(x) for x in "".join(io.out).splitlines()]
    assert all(set(x) == {"messages", "schema"} for x in lines[:-1]) and len(lines) == 7
    assert offers(lines[-1]["result"]["arms"]["on"]) == WANT["p01"]


def _spawn(path, tmp_path, shim):
    err = (tmp_path / "stderr.txt").open("w")
    drv, tests = Path(d.__file__), Path(__file__).resolve().parent
    if shim:   # test-only wrapper: install the Host stand-in, then launch the driver exactly as __main__
        boot = tmp_path / "boot.py"
        boot.write_text("import runpy, sys\n"
                        f"sys.path[:0] = [{str(tests)!r}, {str(tests.parent)!r}]\n"
                        "import test_r11_driver\ntest_r11_driver.install()\n"
                        f"sys.argv = [{str(drv)!r}, '--case', {str(path)!r}]\n"
                        f"runpy.run_path({str(drv)!r}, run_name='__main__')\n")
        argv = [sys.executable, "-B", str(boot)]
    else:
        argv = [sys.executable, "-B", str(drv), "--case", str(path)]
    return subprocess.Popen(argv, text=True, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=err,
                            cwd=drv.parents[1])


def _roundtrip(proc):
    n = 0
    while True:
        msg = json.loads(proc.stdout.readline())
        if "result" in msg:
            return msg, n
        assert set(msg) == {"messages", "schema"}
        proc.stdin.write(json.dumps(dated_first(msg, n)) + "\n")
        proc.stdin.flush()
        n += 1


@pytest.mark.parametrize("shim", [True, False])
def test_jsonl_subprocess_roundtrip_and_eof_abort(tmp_path, shim):
    path = tmp_path / "case.json"
    path.write_text(json.dumps(case("p06")))
    proc = _spawn(path, tmp_path, shim)
    msg, n = _roundtrip(proc)
    if not shim and not NATIVE:   # baseline, real launch: the driver refuses the unintegrated host, sends nothing
        assert proc.wait(timeout=60) == 2 and n == 0 and msg["result"]["status"] == "rejected"
        return
    assert proc.wait(timeout=60) == 0 and msg["result"]["status"] == "complete" and n == 6
    assert all(all(a["checks"].values()) for a in msg["result"]["arms"].values())
    proc = _spawn(path, tmp_path, shim)
    assert "messages" in json.loads(proc.stdout.readline())
    proc.stdin.close()
    msg = json.loads(proc.stdout.readline())
    assert proc.wait(timeout=60) == 1 and msg["result"]["status"] == "aborted"
    assert msg["result"]["arms"]["off"]["errors"][0]["detail"] == "transport:EOFError"


def test_unreadable_case_file_is_rejected(tmp_path):
    io = Stdio(dated_first)
    assert d.main(["--case", str(tmp_path / "missing.json")], io, io) == 2
    assert json.loads(io.out[-1])["result"]["status"] == "rejected" and len(io.out) == 1
