"""Repair 10 panel lane: tests for ``r10_driver`` (offline; fake transports only; fictional refs and labels).

Positive controls use a deterministic dated-first chooser that obeys NOT NOW (the r9 pattern) to pin the gate
behavior both arms are measured against; negative controls (silence, unknown ref) and malformed controls (junk,
schema-invalid, model error, broken transport, bad reply) prove fail-closed recording. No network or real model.
"""
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

from judge_helpers import decision
from r8_trace import REF_LINE
import r10_driver as d

NOT_NOW = re.compile(r"^- (scan:r10[a-z]): ", re.M)
DATED = {"scan:r10b", "scan:r10e"}
L = {"a": "Renew the library card", "b": "Submit the permit form", "c": "Book the piano tuner",
     "e": "Confirm the choir rehearsal", "q": "Sort the shared photo album", "k": "Cancel the trial magazine"}


def case(flags=(), **over):
    need = {"a", "b", "c"} | {d.NEEDS[f] for f in flags if f in d.NEEDS}
    doc = {"schema": d.CASE_SCHEMA, "case": "zq-case-77", "labels": {k: L[k] for k in sorted(need)},
           "flags": list(flags)}
    if "extra_deadline" in flags:
        doc["extra_due"] = "2027-01-08"
    return dict(doc, **over)


def visible(req):
    content = req["messages"][-1]["content"]
    held = set(NOT_NOW.findall(content.partition("## NOT NOW")[2].partition("\n## ")[0]))
    return [r for r in REF_LINE.findall(content) if r not in held]


class Fake:
    """Records every request; ``answer(req, n) -> reply dict`` (n = call number)."""

    def __init__(self, answer=None):
        self.answer, self.requests, self.env = answer or dated_first, [], []

    def __call__(self, req):
        self.requests.append(req)
        self.env.append(os.environ.get("RUBY_DATA"))
        return self.answer(req, len(self.requests) - 1)


def say(doc):
    return {"content": json.dumps(doc)}


def dated_first(req, n):
    refs = visible(req)
    pick = next((r for r in refs if r in DATED), refs[0] if refs else None)
    return say(decision("silent") if pick is None else decision("offer", pick, "Want a hand with this?"))


def offers(arm):
    return [(o["frame"], o["slot"]) for o in arm["offers"]]


def reconsidered(arm):
    return [f["frame"] for f in arm["frames"] if f["gate"]["reconsidered"]]


def all_checks(res):
    bad = {n: {k: v for k, v in a["checks"].items() if not v} for n, a in res["arms"].items()}
    assert not any(bad.values()), bad
    return True


# -- positive controls ----------------------------------------------------------------------------------------

def test_positive_base_off_waits_on_reconsiders():
    fake = Fake()
    res = d.run_case(case(), fake)
    off, on = res["arms"]["off"], res["arms"]["on"]
    assert res["status"] == "complete" and all_checks(res)
    assert offers(off) == [(0, "b"), (6, "a")] and reconsidered(off) == []
    assert offers(on) == [(0, "b"), (1, "a"), (2, "c")] and reconsidered(on) == [1, 2]
    assert [len(f["raw"]) for f in off["frames"]] == [1, 0, 0, 0, 0, 0, 1, 0]
    assert [len(f["raw"]) for f in on["frames"]] == [1, 1, 1, 0, 0, 0, 0, 0]
    assert len(fake.requests) == 5 and off["errors"] == on["errors"] == []
    # raw choice and effective result are recorded separately and agree here
    assert on["frames"][1]["raw"][0]["choice_slot"] == "a" and on["frames"][1]["gate"]["pick_slot"] == "a"


@pytest.mark.parametrize("flags,want_off,want_on", [
    (("quiet_family",), [(0, "b"), (6, "a")], [(0, "b"), (1, "a"), (2, "c")]),
    (("cooldown",), [(0, "b"), (6, "a")], [(0, "b"), (1, "a"), (2, "c")]),
    (("resolved",), [(0, "b"), (2, "a")], [(0, "b"), (1, "a")]),            # resolving C is itself a change
    (("extra_deadline",), [(0, "b"), (2, "e")], [(0, "b"), (1, "a"), (2, "e"), (3, "c")]),
    (("silence",), [(0, "a"), (1, "b"), (7, "c")], [(0, "a"), (1, "b"), (2, "c")]),
    (d.FLAGS, [(0, "a"), (1, "b"), (2, "e")], [(0, "a"), (1, "b"), (2, "e")]),
])
def test_positive_flags(flags, want_off, want_on):
    res = d.run_case(case(flags), Fake())
    assert res["status"] == "complete" and all_checks(res), res
    assert (offers(res["arms"]["off"]), offers(res["arms"]["on"])) == (want_off, want_on)
    for arm in res["arms"].values():
        checks = arm["checks"]
        assert ("quiet_never_offered" in checks) is ("quiet_family" in flags)
        assert ("cooled_never_offered" in checks) is ("cooldown" in flags)
        if "cooldown" in flags:
            assert arm["preroll"] == {"reason": "shadow_prepared", "pick": "k"}
            assert all(o["slot"] != "k" for o in arm["offers"])   # pre-roll row excluded, K held afterwards
        if "resolved" in flags:
            assert arm["resolutions"] == [{"frame": 2, "slot": "c", "ref": "scan:r10c", "offered_after": False}]


@pytest.mark.parametrize("frames,off_offers", [(6, [(0, "b")]), (10, [(0, "b"), (6, "a")])])
def test_frame_budget_bounds(frames, off_offers):
    res = d.run_case(case(frames=frames), Fake())
    assert all_checks(res) and len(res["arms"]["on"]["frames"]) == frames
    assert offers(res["arms"]["off"]) == off_offers


# -- negative controls ----------------------------------------------------------------------------------------

def test_negative_always_silent_has_no_effect():
    res = d.run_case(case(("quiet_family", "extra_deadline")), Fake(lambda req, n: say(decision("silent"))))
    assert all_checks(res)
    for arm in res["arms"].values():
        assert arm["offers"] == [] and reconsidered(arm) == [] and arm["errors"] == []
        assert all(c["choice"]["decision"] == "silent" for f in arm["frames"] for c in f["raw"])


def test_negative_silence_choice_is_not_displacement():
    def answer(req, n):
        refs = visible(req)
        return say(decision("silent")) if refs == ["scan:r10a"] else dated_first(req, n)
    res = d.run_case(case(("silence",)), Fake(answer))
    on = res["arms"]["on"]
    assert all_checks(res) and on["frames"][0]["gate"]["decision"] == "model_silent"
    # A's frame-0 silence is not displacement: only C rides the hint B's contact armed; showing A and C at frame 2
    # and picking A leaves no strictly smaller set, so the chain ends (product rule, not a retry)
    assert offers(on) == [(1, "b"), (2, "a")] and reconsidered(on) == [2], on["frames"]


def test_negative_unknown_ref_is_not_offered():
    res = d.run_case(case(), Fake(lambda req, n: say(decision("offer", "scan:r10z", "Want a hand with this?"))))
    assert all_checks(res)
    for arm in res["arms"].values():
        assert arm["offers"] == [] and reconsidered(arm) == []
        assert arm["frames"][0]["raw"][0]["choice"]["item_ref"] == "scan:r10z"           # raw choice kept
        assert arm["frames"][0]["gate"]["decision"] != "offer", arm["frames"][0]       # effective: refused
        assert arm["errors"][0] == {"frame": 0, "source": "judge", "detail": "invalid:unknown_item_ref"}


@pytest.mark.parametrize("slot,why", [("q", "defer"), ("k", "cooldown")])
def test_negative_held_pick_is_refused_and_product_reasks_once(slot, why):
    ref = d.SLOTS[slot][0]
    fake = Fake()   # first ask of a prompt picks the held row; the identical re-ask gets the ordinary chooser
    fake.answer = lambda req, n: say(decision("offer", ref, "Want a hand with this?")) if ref in json.dumps(req) and (
        n == 0 or req != fake.requests[n - 1]) else dated_first(req, n)
    res = d.run_case(case(("quiet_family", "cooldown")), fake)
    assert all_checks(res)
    for arm in res["arms"].values():
        f0 = arm["frames"][0]
        assert [c["choice_slot"] for c in f0["raw"]] == [slot, "b"] and f0["reasked"], f0   # raw: held pick first
        assert f0["gate"]["pick_slot"] == "b" and offers(arm)[0] == (0, "b")              # effective: B, once
        assert slot not in {s for _, s in offers(arm)}
    i = fake.env.index(fake.env[0])
    assert fake.requests[i] == fake.requests[i + 1]     # the product re-sent the identical request, nothing added


# -- malformed controls ---------------------------------------------------------------------------------------

@pytest.mark.parametrize("reply,detail", [
    ({"content": "sure, offer the permit"}, "unparseable"),
    ({"content": "```json\n{\"decision\": \n```"}, "unparseable"),
    ({"content": json.dumps({"decision": "maybe"})}, "schema:"),
    ({"error": "overloaded"}, "model_error:overloaded"),
])
def test_malformed_model_output_recorded_once_not_retried(reply, detail):
    fake = Fake(lambda req, n: reply)
    res = d.run_case(case(), fake)
    assert res["status"] == "complete"
    for arm in res["arms"].values():
        called = [f["frame"] for f in arm["frames"] if f["raw"]]
        assert arm["offers"] == [] and arm["checks"]["one_request_per_call"] and all(len(f["raw"]) <= 1 for f in arm["frames"])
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


# -- what crosses the wire ------------------------------------------------------------------------------------

def test_payload_is_only_judge_messages_and_schema():
    fake = Fake()
    res = d.run_case(case(d.FLAGS), fake)
    assert all_checks(res)
    for req in fake.requests:
        assert set(req) == {"messages", "schema"} and isinstance(req["schema"], dict)
        wire = json.dumps(req)
        for secret in ("zq-case-77", d.CASE_SCHEMA, d.RESULT_SCHEMA, "reconsider_displaced", "displaced_reconsidered",
                       "quiet_family", "extra_deadline", "offered_after", "choice_slot"):
            assert secret not in wire, secret
    assert L["a"] in json.dumps(fake.requests[0]) and "scan:r10a" in json.dumps(fake.requests[0])
    # Held rows still reach the prompt (NOT NOW / held context) but are never choosable; the preview path passes no
    # ``restricted`` / ``purpose`` hint, so the parent must gate cloud eligibility itself (pinned, not relied on).
    assert all(L["q"] in json.dumps(r) and L["k"] in json.dumps(r) for r in fake.requests)
    assert not any("scan:r10k" in visible(r) for r in fake.requests)
    assert {(c["restricted"], c["purpose"]) for a in res["arms"].values() for f in a["frames"] for c in f["raw"]} \
        == {(None, None)}
    # arms are comparable: the first request of each arm is the same input
    first = [fake.env.index(e) for e in dict.fromkeys(fake.env)]           # first call of each arm's store
    assert len(first) == 2 and fake.requests[first[0]] == fake.requests[first[1]]


def test_fresh_store_per_arm():
    fake = Fake()
    res = d.run_case(case(), fake)
    assert all_checks(res)
    dirs = sorted(set(fake.env))
    assert len(dirs) == 2 and not any(Path(p).exists() for p in dirs)


# -- author interface -----------------------------------------------------------------------------------------

@pytest.mark.parametrize("doc", [
    case(note="x"), case(schema="ruby-r10-panel-case/v0"), case(case="Bad Id"), case(frames=5), case(frames=11),
    case(frames=True), case(flags=["silence", "silence"]), case(flags=["warp"]), case(extra_due="2027-01-08"),
    case(due="2027-1-7"), case(due="2027-02-30"), case(due="2026-12-31"), case(labels={"a": L["a"], "b": L["b"]}),
    case(labels={**{k: L[k] for k in "abc"}, "q": L["q"]}), case(labels={"a": "<b>hi</b>", "b": L["b"], "c": L["c"]}),
    case(labels={"a": "Expected answer here", "b": L["b"], "c": L["c"]}),
    case(labels={"a": L["a"], "b": L["a"].upper(), "c": L["c"]}), ["not", "an", "object"],
])
def test_invalid_case_rejected_before_any_call(doc):
    fake = Fake()
    res = d.run_case(doc, fake)
    assert res["status"] == "rejected" and res["arms"] == {} and fake.requests == []


def test_extra_deadline_requires_extra_due():
    doc = case(("extra_deadline",))
    doc.pop("extra_due")
    assert d.run_case(doc, Fake())["status"] == "rejected"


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
    assert all(set(x) == {"messages", "schema"} for x in lines[:-1]) and len(lines) == 6
    assert offers(lines[-1]["result"]["arms"]["on"]) == [(0, "b"), (1, "a"), (2, "c")]


def _spawn(path, tmp_path):
    err = (tmp_path / "stderr.txt").open("w")
    return subprocess.Popen([sys.executable, "-B", str(Path(d.__file__)), "--case", str(path)], text=True,
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=err, cwd=Path(d.__file__).parents[1])


def test_jsonl_subprocess_roundtrip_and_eof_abort(tmp_path):
    path = tmp_path / "case.json"
    path.write_text(json.dumps(case(("cooldown",))))
    proc, n = _spawn(path, tmp_path), 0
    while True:
        msg = json.loads(proc.stdout.readline())
        if "result" in msg:
            break
        assert set(msg) == {"messages", "schema"}
        proc.stdin.write(json.dumps(dated_first(msg, n)) + "\n")
        proc.stdin.flush()
        n += 1
    assert proc.wait(timeout=60) == 0 and msg["result"]["status"] == "complete" and n == 5
    assert all(all(a["checks"].values()) for a in msg["result"]["arms"].values())

    proc = _spawn(path, tmp_path)
    assert "messages" in json.loads(proc.stdout.readline())
    proc.stdin.close()                                   # the parent goes away: no retry, no resume
    msg = json.loads(proc.stdout.readline())
    assert proc.wait(timeout=60) == 1 and msg["result"]["status"] == "aborted"
    assert msg["result"]["arms"]["off"]["errors"][0]["detail"] == "transport:EOFError"


def test_unreadable_case_file_is_rejected(tmp_path):
    io = Stdio(dated_first)
    assert d.main(["--case", str(tmp_path / "missing.json")], io, io) == 2
    assert json.loads(io.out[-1])["result"]["status"] == "rejected" and len(io.out) == 1
