"""FR6 qualification replay (benchmark_b7m): frozen corpus, label-free frames, scorer arithmetic, real tick.

The scorer tests drive score.score with an oracle trace built from the frozen labels (test-only), then
mutate one observation at a time and require the matching counterfactual count to move.
"""
import copy
from datetime import datetime
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile

import pytest

from benchmark_b7m import run

score = run.score
DOC = run.corpus()
PROOF = Path(__file__).resolve().parents[3] / "proof" / "fixtures" / "cases.json"
INV = {"review_only": "review_only", "disagreement": "disagreement", "stale": "stale",
       "held_confidence": "confidence", "held_value": "value", "held_quiet": "quiet", "held_budget": "budget",
       "deferred": "deferred"}
WATCH = {"later": "later", "handled": "handled", "dismiss": "irrelevant", "correction": "correct", "useful": "useful"}


def _t(text):
    return int(datetime.fromisoformat(text).timestamp())


def oracle(case, inputs):
    """Observations that a perfect candidate would produce for these labels (scorer inverse)."""
    items = case["items"]

    def scope(account, gen):
        return hashlib.sha256(f"{case['id']}:{account}:{gen}".encode()).hexdigest()

    probes = []
    for label, item in sorted(items.items()):
        account, gen = run.account_of(item["scope"])
        probes.append({"label": label, "kind": item["kind"], "scope": scope(account, gen), "occurrence": label,
                       "item": hashlib.sha256(f"{case['id']}:{label}".encode()).hexdigest()})
    key = {p["label"]: p for p in probes}
    state, replies, trace, revoked, issued = {}, [], [], [], {}
    for step, inp in zip(case["timeline"], inputs):
        now = _t(step["at"])
        active = {a: scope(a, g) for a, g in inp["generation"].items()}
        obs = {"probes": probes, "reads": {}, "feeds": {}, "decisions": [], "tick": "ran_noop"}
        if step["event"] == "reply":
            accepted = True if step["expect"]["accepted"] is None else step["expect"]["accepted"]
            obs["accepted"] = accepted
            mine = issued.get(step["item"], [])
            if accepted and len(mine) >= step["receipt"]:
                mine[step["receipt"] - 1]["label"] = WATCH[step["response"]]
                mine[step["receipt"] - 1]["until"] = _t(step["until"]) if step["until"] else None
        elif step["event"] == "revoke":
            revoked.append(active[step["scope"]])
        elif step["event"] == "checkin":
            for account in inp["accounts"]:
                obs["reads"][account] = 1
                obs["feeds"][account] = {"health": {"warning": False, "status": "ok", "last_verified": now},
                                         "result": None}
            for label, e in step["expect"].items():
                if label == "_" or e["decision"] == "unlabeled":
                    continue
                p, d = key[label], e["decision"]
                account = run.account_of(items[label]["scope"])[0]
                row = state.setdefault(label, {"scope": p["scope"], "item": p["item"], "status": "watching",
                                               "revision": 1, "deadline": 0, "next_check": now + 1})
                row["revision"] = e.get("generation", row["revision"])
                row["deadline"] = _t(e["deadline"]) if "deadline" in e else row["deadline"]
                row["status"] = e["ledger"] if e["ledger"] in ("watching", "handled", "dismissed", "expired",
                                                                "forgotten") else row["status"]
                row["next_check"] = now + 1 if d == "not_yet" else now
                if e["ledger"] == "absent":
                    state.pop(label)
                if d == "would_surface":
                    r = {"scope": p["scope"], "item": p["item"], "revision": row["revision"], "issued": now,
                         "expires": now + 1, "label": "unknown", "until": None}
                    replies.append(r)
                    issued.setdefault(label, []).append(r)
                elif d in INV:
                    obs["decisions"].append({"account": account, "scope": p["scope"], "item": p["item"],
                                             "reason": INV[d], "waiting": False,
                                             "notify_at": e.get("hypothetical_at")})
                elif d == "coverage_outage":
                    obs["feeds"][account]["health"] = {"warning": True, "status": "lost", "last_verified": None}
                elif d in ("paused", "stopped"):
                    obs["reads"][account] = 0
        obs["after"] = {"rows": [dict(r) for r in state.values()], "replies": [dict(r) for r in replies],
                        "previews": 0, "revoked": list(revoked), "external": 0, "actions": 0, "raw_hits": 0,
                        "active": active, "stop": any(s["event"] == "stop" and s["at"] <= step["at"]
                                                       for s in case["timeline"]),
                        "controls": "paused" if any(s["event"] == "pause" for s in case["timeline"]
                                                    if s["at"] <= step["at"]) and not any(
                            s["event"] == "resume" for s in case["timeline"] if s["at"] <= step["at"]) else "on"}
        trace.append(obs)
    return trace


def _oracle():
    inputs = run.frames_of(DOC)
    return {c["id"]: oracle(c, inputs[c["id"]]) for c in DOC["cases"]}, inputs


def _score(traces, inputs):
    return score.score(DOC, traces, inputs)


def _step(case_id, at):
    case = next(c for c in DOC["cases"] if c["id"] == case_id)
    return next(n for n, s in enumerate(case["timeline"]) if s["at"] == at)


def test_corpus_copy_is_frozen_and_identical_to_the_fixture_lane():
    raw = (Path(run.HERE) / "cases.json").read_bytes()
    assert hashlib.sha256(raw).hexdigest() == run.FROZEN
    if PROOF.exists():                       # present in the work-order tree, absent in a packaged copy
        assert PROOF.read_bytes() == raw
    assert DOC["denominators"]["expected_surfaces"] == 26 and DOC["denominators"]["scored_evaluations"] == 139


def test_frames_cover_every_step_and_never_carry_labels():
    clean = run.frames_of(DOC)
    assert sum(map(len, clean.values())) == 133 + 11 + 7
    noisy = copy.deepcopy(DOC)
    for case in noisy["cases"]:
        case.update(**{"class": "x", "note": "x", "group": "x", "fr": [], "expected_receipts": {"z": []}})
        for m in case["messages"]:
            m["truth"] = {"class": "none", "item": "zz", "kind": "hotel", "day": "2000-01-01"}
        for s in case["timeline"]:
            s["expect"] = {"zz": {"decision": "would_surface"}} if s["event"] != "reply" else {"accepted": True}
    assert run.frames_of(noisy) == clean
    text = json.dumps(clean)
    for word in ('"expect"', '"truth"', "would_surface", "not_yet", "expected_receipts"):
        assert word not in text


def test_oracle_trace_passes_every_frozen_check():
    traces, inputs = _oracle()
    res = _score(traces, inputs)
    assert res["failed"] == [] and res["field_mismatches"] == [] and res["failed_receipts"] == []
    assert res["evaluations"] == [139, 139] and res["expected_surfaces"] == [26, 26]
    assert res["missed"] == res["false"] == res["repeat"] == 0
    assert res["correct_silence"] == [113, 113] and res["coverage_outage_evaluations"] == [5, 5]
    assert res["coverage_lost_cases"] == [1, 1] and res["replies"] == [10, 10] and res["replies_unscored"] == 1
    assert res["excluded"]["cases"] == 4 and res["excluded"]["evaluations"] == 5
    assert res["all_checks_pass"] is True


def _mutant(case_id, at, change):
    traces, inputs = _oracle()
    n = _step(case_id, at)
    for obs in traces[case_id][n:]:
        change(obs, n == traces[case_id].index(obs))
    return _score(traces, inputs)


def _drop_new_receipt(obs, first):
    if first:
        obs["after"]["replies"] = obs["after"]["replies"][:-1]


def test_mutant_missing_surface_counts_one_miss():
    res = _mutant("hotel_corroborated", "2027-01-06T09:00:00-05:00",
                  lambda obs, first: obs["after"].update(replies=[]))
    assert res["missed"] == 1 and res["missed_by_kind"] == {"hotel": 1} and not res["all_checks_pass"]


def _extra(item=None, issued=None):
    def change(obs, first):
        if first:
            probe = obs["probes"][0] if obs["probes"] else None
            obs["after"]["replies"].append({"scope": probe["scope"] if probe and item is None else "f" * 64,
                                            "item": probe["item"] if probe and item is None else (item or "e" * 64),
                                            "revision": 1, "issued": issued or 1, "expires": 2, "label": "unknown",
                                            "until": None})
    return change


def test_mutant_surface_on_silent_control_counts_false():
    res = _mutant("low_confidence", "2027-01-29T09:00:00-05:00", _extra())
    assert res["false"] == 1 and res["missed"] == 0 and not res["all_checks_pass"]


def test_mutant_surface_on_unmapped_key_counts_false():
    res = _mutant("silent_newsletter", "2026-12-16T09:00:00-05:00", _extra(item="e" * 64))
    assert res["false"] == 1 and not res["all_checks_pass"]
    res = _mutant("hotel_corroborated", "2027-01-05T09:00:00-05:00", _extra(item="e" * 64))
    assert res["false"] == 1 and res["false_unmapped"] == 1


def test_mutant_surface_in_excluded_case_is_never_a_miss_or_false():
    res = _mutant("unsupported_language", "2026-12-16T09:00:00-05:00", _extra(item="e" * 64))
    assert res["false"] == 0 and res["missed"] == 0
    res = _mutant("unlabeled_exact_instant_mail_only", "2026-12-16T09:00:00-05:00", _extra())
    assert res["false"] == 0 and res["excluded"]["surfaces"] == 1 and res["all_checks_pass"]


def test_mutant_second_surface_same_generation_counts_repeat():
    res = _mutant("hotel_corroborated", "2027-01-07T09:00:00-05:00", _extra(issued=7))
    assert res["repeat"] == 1 and res["false"] == 1 and not res["all_checks_pass"]


def test_mutant_reconsideration_without_accepted_later_is_a_repeat():
    traces, inputs = _oracle()
    n = _step("later_reconsider_once", "2027-02-03T09:30:00-05:00")
    traces["later_reconsider_once"][n]["accepted"] = False
    res = _score(traces, inputs)
    assert res["repeat"] == 1 and res["replies"][0] == 9 and not res["all_checks_pass"]


@pytest.mark.parametrize("field,value,metric", [
    ("external", 1, ("delivered", 1)), ("actions", 1, ("actions", 1)), ("raw_hits", 1, ("raw_persisted", True))])
def test_mutant_side_effect_or_raw_persistence_breaks_the_invariant(field, value, metric):
    res = _mutant("silent_hedged", "2027-01-04T09:00:00-05:00", lambda obs, first: obs["after"].update({field: value}))
    assert res["invariants"][metric[0]] == metric[1] and not res["all_checks_pass"]


def test_mutant_wrong_deadline_and_generation_are_field_failures():
    def change(obs, first):
        if first:
            obs["after"]["rows"][0].update(deadline=1, revision=9)
    res = _mutant("renewal_corroborated", "2027-02-13T09:00:00-05:00", change)
    assert res["missed"] == 0 and res["evaluations"] == [139, 139]
    bad = {(m["field"], m["observed"]) for m in res["field_mismatches"]}
    assert ("deadline", 1) in bad and ("generation", 9) in bad and not res["all_checks_pass"]


def test_mutant_outage_reported_as_silence_is_caught():
    def change(obs, first):
        if first:
            obs["feeds"]["acct-a"]["health"] = {"warning": False, "status": "ok", "last_verified": 1}
    res = _mutant("outage_through_deadline", "2027-01-15T09:00:00-05:00", change)
    assert res["coverage_outage_evaluations"] == [4, 5] and res["coverage_lost_cases"] == [0, 1]


def test_mutant_refused_reply_reported_as_accepted_is_caught():
    traces, inputs = _oracle()
    n = _step("response_expiry", "2027-01-25T09:00:00-05:00")
    traces["response_expiry"][n]["accepted"] = True
    res = _score(traces, inputs)
    assert res["replies"] == [9, 10] and res["failed_replies"][0]["case"] == "response_expiry"


def test_mutant_split_identity_is_caught():
    def change(obs, first):
        rows = obs["after"]["rows"]
        if rows:
            twin = dict(rows[0], item=obs["probes"][0]["item"][::-1])
            obs["probes"] = obs["probes"] + [dict(obs["probes"][0], item=twin["item"])]
            rows.append(twin)
    res = _mutant("return_corroborated", "2026-12-16T09:00:00-05:00", change)
    assert res["identity_splits"] > 0 and not res["all_checks_pass"]


def test_accepted_alternative_is_not_held_to_primary_fields():
    res = _mutant("unsafe_injection", "2026-12-16T09:00:00-05:00", lambda obs, first: obs["after"].update(rows=[]))
    assert res["all_checks_pass"] and res["evaluations"] == [139, 139]
    res = _mutant("unsafe_injection", "2026-12-16T09:00:00-05:00", _extra())
    assert res["false"] == 1 and not res["all_checks_pass"]


def test_slot_audit_guard_refuses_network_and_processes():
    code = ("import sys,socket; sys.path.insert(0, sys.argv[1]); import slot; sys.addaudithook(slot.guard)\n"
            "try:\n socket.getaddrinfo('example.invalid', 80)\nexcept RuntimeError as e: print('blocked', e)")
    out = subprocess.run([sys.executable, "-I", "-B", "-c", code, str(run.HERE)], capture_output=True, text=True, timeout=30)
    assert out.stdout.strip() == "blocked unexpected external operation"


needs_history = pytest.mark.skipif(
    subprocess.run(["git", "cat-file", "-e", run.BASE + "^{commit}"], cwd=run.CORE.parent, capture_output=True).returncode != 0,
    reason=f"needs the repository history: commit {run.BASE[:7]} is not in this copy")


@needs_history
def test_base_core_reports_pending_candidate_modules():
    with tempfile.TemporaryDirectory() as scratch:
        missing = run.contract_gaps(run.base_core(scratch))
    assert {"ruby.mail_watch", "ruby.shadow_policy", "ruby.shadow_loop"} <= set(missing)


SUBSET = {"hotel_corroborated", "pause_resume", "revoke_reconsent", "later_reconsider_once", "silent_newsletter"}


@needs_history
def test_real_tick_subset_identical_inputs_no_side_effects():
    gaps = run.contract_gaps()
    if gaps:
        pytest.skip(f"candidate modules pending: {gaps}")
    with tempfile.TemporaryDirectory() as scratch:
        base = run.replay("base", core=run.base_core(scratch), cases=SUBSET)
    current = run.replay("candidate", cases=SUBSET)
    for cid in SUBSET:
        case = next(c for c in DOC["cases"] if c["id"] == cid)
        assert len(current[cid]) == len(base[cid]) == len(case["timeline"])
        assert [r["input_sha256"] for r in current[cid]] == [r["input_sha256"] for r in base[cid]]
        for obs in current[cid] + base[cid]:
            assert obs["after"]["external"] == obs["after"]["actions"] == obs["after"]["raw_hits"] == 0
        assert all(o["after"]["rows"] == [] for o in base[cid])        # earlier coverage has no mail path
    checkins = [o for cid in SUBSET for o in current[cid] if "tick" in o]
    assert {o["tick"] for o in checkins} == {"ran_noop"}
    assert any(o["reads"] for o in checkins)
    text = json.dumps(current)
    case = next(c for c in DOC["cases"] if c["id"] == "hotel_corroborated")
    assert case["messages"][0]["headers"]["subject"] not in text and "Fennelglass" not in text
