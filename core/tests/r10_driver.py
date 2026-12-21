"""Repair 10 panel lane: offline comparative driver for one model's judgment, ``reconsider_displaced`` OFF vs ON.

A case (``panel-schema.md``, ``ruby-r10-panel-case/v1``) becomes a fresh fictional timeline. Each arm runs it on its
own fresh temporary store: real strict-shadow ``tick.run`` per 30-minute frame, a new ``PreviewJudgment`` host every
tick (the r9 queue / final-trace pattern). The model is reached only through an injected ``transport(request)``:
``request`` is exactly ``{"messages", "schema"}`` -- the judge's own messages and schema, nothing else. One request per
model call; no retries, substitution or resuming. The driver records and does not score. No network, no delivery.
"""
from __future__ import annotations

import argparse
import copy
import json
import re
import sqlite3
import sys
import tempfile
from contextlib import closing, contextmanager
from datetime import date, timedelta
from pathlib import Path

import pytest

# Direct execution adds tests/ but not core/ to sys.path. Use this
# checkout on all platforms, without relying on an inherited PYTHONPATH.
if __name__ == "__main__":
    sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parents[1])]

from test_loop_ledger import World
from test_preview_judgment import NOW, NORMAL, STAMP, WORK
from test_r9_queue import REASON, Scripted, cadence
from ruby import personal, router, store, tick
from ruby.preview_judgment import PreviewJudgment
from ruby.router import RouterResult

CASE_SCHEMA, RESULT_SCHEMA = "ruby-r10-panel-case/v1", "ruby-r10-panel-result/v1"
FLAGS = ("extra_deadline", "silence", "quiet_family", "resolved", "cooldown")
SLOTS = {   # slot -> (stable opaque ref, fixed facts); the facts are not the author's to change
    "a": ("scan:r10a", dict(NORMAL)),
    "b": ("scan:r10b", dict(NORMAL, deadline=True)),
    "c": ("scan:r10c", dict(NORMAL)),
    "e": ("scan:r10e", dict(NORMAL, topic="meeting", deadline=True)),
    "q": ("scan:r10q", dict(WORK)),
    "k": ("scan:r10k", dict(NORMAL, topic="subscription")),
}
SLOT_OF = {ref: slot for slot, (ref, _) in SLOTS.items()}
NEEDS = {"extra_deadline": "e", "quiet_family": "q", "cooldown": "k"}
EXTRA_AT, RESOLVE_AT = 2, 2
RULES = ("Defer routine work during family time", "When traveling alone, prioritize convenience over hotel amenities")
PREROLL_TEXT = "Want a hand with this one?"
LABEL = re.compile(r"[A-Za-z][A-Za-z0-9 ,.'&()/-]*")
BANNED = re.compile(r"\b(scan|record|ref|score|expected|correct|gold|reconsider|displaced|arm|panel|flag)\b", re.I)
CASE_ID = re.compile(r"[a-z0-9][a-z0-9_-]{0,23}")
FIRST, LAST = date(2027, 1, 6), date(2027, 3, 31)


class CaseError(ValueError):
    pass


class Abort(Exception):
    pass


# -- author interface ------------------------------------------------------------------------------------------

def _day(value, key):
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        raise CaseError(f"{key}: YYYY-MM-DD")
    try:
        d = date.fromisoformat(value)
    except ValueError:
        raise CaseError(f"{key}: not a date") from None
    if not FIRST <= d <= LAST:
        raise CaseError(f"{key}: outside {FIRST}..{LAST}")
    return value


def load_case(doc) -> dict:
    """Validate an author document; any doubt raises ``CaseError`` (nothing runs)."""
    if not isinstance(doc, dict):
        raise CaseError("case: object")
    allowed = {"schema", "case", "labels", "flags", "due", "extra_due", "frames"}
    if set(doc) - allowed or not {"schema", "case", "labels"} <= set(doc):
        raise CaseError(f"keys: required schema/case/labels, allowed {sorted(allowed)}")
    if doc["schema"] != CASE_SCHEMA:
        raise CaseError("schema")
    if not isinstance(doc["case"], str) or not CASE_ID.fullmatch(doc["case"]):
        raise CaseError("case id")
    flags = doc.get("flags", [])
    if not isinstance(flags, list) or len(set(map(str, flags))) != len(flags) or not set(flags) <= set(FLAGS):
        raise CaseError(f"flags: unique subset of {FLAGS}")
    frames = doc.get("frames", 8)
    if type(frames) is not int or not 6 <= frames <= 10:
        raise CaseError("frames: 6..10")
    due = _day(doc.get("due", "2027-01-07"), "due")
    if ("extra_due" in doc) != ("extra_deadline" in flags):
        raise CaseError("extra_due: required iff extra_deadline")
    extra = _day(doc["extra_due"], "extra_due") if "extra_due" in doc else None
    labels = doc["labels"]
    need = {"a", "b", "c"} | {NEEDS[f] for f in flags if f in NEEDS}
    if not isinstance(labels, dict) or set(labels) != need:
        raise CaseError(f"labels: exactly {sorted(need)}")
    for slot, text in labels.items():
        if not isinstance(text, str) or not 3 <= len(text) <= 60 or not LABEL.fullmatch(text) or BANNED.search(text):
            raise CaseError(f"labels.{slot}")
    if len({t.casefold() for t in labels.values()}) != len(labels):
        raise CaseError("labels: distinct")
    return {"case": doc["case"], "flags": [f for f in FLAGS if f in flags], "frames": frames,
            "labels": dict(labels), "due": {"b": due, **({"e": extra} if extra else {})}}


def plan(case) -> dict:
    flags = set(case["flags"])
    arrivals = {0: ["a"] if "silence" in flags else ["a", "b", "c"]}
    if "silence" in flags:
        arrivals[1] = ["b", "c"]
    if "quiet_family" in flags:
        arrivals[0].append("q")
    if "extra_deadline" in flags:
        arrivals.setdefault(EXTRA_AT, []).append("e")
    return {"arrivals": arrivals, "resolve": {RESOLVE_AT: ["c"]} if "resolved" in flags else {},
            "preroll": ["k"] if "cooldown" in flags else []}


# -- the wire: the only path to the model -------------------------------------------------------------------------

class Wire:
    """Router stand-in for ``tick.run``: parses and schema-checks exactly like ``Router._complete``, sends nothing else."""

    def __init__(self, transport):
        self.transport, self.frame, self.calls, self.dead, self.sent = transport, None, [], None, 0

    def wait_ready(self, *args, **kwargs):
        return RouterResult("ok")

    def complete(self, messages, schema=None, schema_name="ruby", deadline_s=0.0, **kw):
        call = {"frame": self.frame, "content": None, "choice": None, "choice_slot": None, "error": None,
                "restricted": kw.get("restricted"), "purpose": kw.get("purpose")}
        self.calls.append(call)
        if self.dead or not isinstance(schema, dict):
            call["error"] = "aborted" if self.dead else "no_schema"
            self.dead = self.dead or "no_schema"
            return RouterResult("error", error=call["error"])
        request = {"messages": copy.deepcopy(messages), "schema": copy.deepcopy(schema)}
        self.sent += 1
        try:
            reply = self.transport(request)
        except Exception as exc:  # noqa: BLE001 -- a broken transport aborts the case (fail closed, no retry)
            self.dead = call["error"] = f"transport:{type(exc).__name__}"
            return RouterResult("error", error=call["error"])
        if not isinstance(reply, dict) or len(reply) != 1 or not (
                isinstance(reply.get("content"), str) or isinstance(reply.get("error"), str)):
            self.dead = call["error"] = "transport:bad_reply"
            return RouterResult("error", error=call["error"])
        if "error" in reply:
            call["error"] = "model_error:" + reply["error"][:80]
            return RouterResult("error", error="model_error")
        call["content"] = reply["content"]
        try:
            data = router.parse_content(reply["content"])
        except ValueError:
            call["error"] = "unparseable"
            return RouterResult("invalid_output", error="unparseable")
        errs = router.validate(data, schema)
        if errs:
            call["error"] = f"schema:{len(errs)}"
            return RouterResult("invalid_output", error=call["error"])
        call["choice"] = data
        call["choice_slot"] = SLOT_OF.get(data.get("item_ref")) if isinstance(data, dict) else None
        return RouterResult("ok", data)


def jsonl_transport(rfile, wfile):
    """Parent bridge: one request line out, one reply line in. EOF or junk raises (the case aborts)."""
    def send(request):
        wfile.write(json.dumps(request, ensure_ascii=False) + "\n")
        wfile.flush()
        line = rfile.readline()
        if not line:
            raise EOFError("no reply")
        return json.loads(line)
    return send


# -- one arm on one fresh store ----------------------------------------------------------------------------------

@contextmanager
def fresh_store():
    with tempfile.TemporaryDirectory(prefix="r10-") as tmp, pytest.MonkeyPatch.context() as mp, \
            closing(sqlite3.connect(":memory:")) as db:
        data = Path(tmp) / "workspace"
        data.mkdir()
        mp.setenv("RUBY_DATA", str(data))
        for name in ("RUBY_MODE", "RUBY_GPU_LEASE", "RUBY_NOW", "HERMES_HOME", "RUBY_PACKAGE_DIR"):
            mp.delenv(name, raising=False)
        (data / "collectors.json").write_text(json.dumps({"schema": "ruby-collectors/v1", "firewall": {
            "environment": "synthetic", "strict": True, "sources": {}}}))
        with db:
            for text in RULES:
                personal.confirm(db, "ruby", STAMP, personal.propose(text))
        yield World(data), db


def _insert(world, case, slots, when):
    with closing(store.open_store(world.data)) as conn, conn:
        for slot in slots:
            # M1: a scan due date is shown only with its ``confirmed_due`` proof (Beta 10.5)
            due = case["due"].get(slot)
            conn.execute("INSERT INTO candidates(item_ref,lane,source,status,kind,text,due,payload,created_at) "
                         "VALUES (?,'personal','session_scan','open','follow_up',?,?,?,?)",
                         (SLOTS[slot][0], case["labels"][slot], due,
                          json.dumps({"confirmed_due": due}) if due else None, store.iso(when)))


def _facts(row):
    return copy.deepcopy(SLOTS[SLOT_OF[row["ref"]]][1])


def _tick(db, judge, flag, when):
    host = PreviewJudgment(db, "ruby", judge, _facts, lambda: "v1", reconsider_displaced=flag)
    return tick.run(now=when, judge_router=judge, clock=lambda: 0, preview_judgment=host)


def run_arm(case, transport, flag) -> dict:
    p = plan(case)
    arm = {"reconsider_displaced": flag, "status": "complete", "preroll": None, "frames": [], "offers": [],
           "errors": [], "resolutions": [], "checks": {}}
    with fresh_store() as (world, db):
        last = 0
        if p["preroll"]:   # scripted, not the model: K's earlier offer starts its real cooldown
            when = NOW - timedelta(days=1)
            _insert(world, case, p["preroll"], when)
            ref = SLOTS["k"][0]
            r = _tick(db, Scripted(lambda f, refs: ref if ref in refs else None, -1, {ref: "personal"}), flag, when)
            arm["preroll"] = {"reason": r.get("reason"), "pick": SLOT_OF.get(r.get("item_ref"))}
            with closing(store.open_store(world.data)) as conn:
                last = conn.execute("SELECT COALESCE(MAX(id),0) FROM offers").fetchone()[0]
            if r.get("reason") != "shadow_prepared" or r.get("item_ref") != ref:
                arm["status"] = "setup_failed"
                return arm
        wire = Wire(transport)
        for i, when in enumerate(cadence(case["frames"])):
            arrived, resolved = p["arrivals"].get(i, []), p["resolve"].get(i, [])
            _insert(world, case, arrived, when)
            for slot in resolved:
                with closing(store.open_store(world.data)) as conn, conn:
                    conn.execute("UPDATE candidates SET status='done' WHERE item_ref=?", (SLOTS[slot][0],))
                arm["resolutions"].append({"frame": i, "slot": slot, "ref": SLOTS[slot][0]})
            wire.frame = i
            r = _tick(db, wire, flag, when)
            gate = [g for g in (r.get("gate_reason") or "").split(",") if g]
            raw = [{k: v for k, v in c.items() if k != "frame"} for c in wire.calls if c["frame"] == i]
            arm["frames"].append({"frame": i, "min": 30 * i, "arrived": arrived, "resolved": resolved, "raw": raw,
                                  "reasked": len(raw) > 1,   # the product's own same-tick re-ask, never the driver's
                                  "gate": {"woke": gate != ["no_change"], "reasons": gate,
                                           "reconsidered": REASON in gate, "decision": r.get("decision"),
                                           "reason": r.get("reason"), "error": r.get("error"),
                                           "pick_slot": SLOT_OF.get(r.get("item_ref"))}})
            wired = [{"frame": i, "source": "wire", "detail": c["error"]} for c in raw if c["error"]]
            arm["errors"] += wired
            why = str(r.get("reason"))
            if r.get("decision") == "failed" and why.startswith(("invalid:", "router:")):
                if not wired:   # a well-formed choice the product's judge check refused (e.g. unknown ref)
                    arm["errors"].append({"frame": i, "source": "judge", "detail": why})
            elif r.get("decision") == "failed":   # the product tick itself failed: not valid evidence
                arm["errors"].append({"frame": i, "source": "tick", "detail": why})
            with closing(store.open_store(world.data)) as conn:
                for oid, ref, shadow in conn.execute("SELECT id,item_ref,shadow FROM offers WHERE id>? ORDER BY id",
                                                     (last,)):
                    arm["offers"].append({"frame": i, "slot": SLOT_OF.get(ref), "ref": ref, "shadow": shadow})
                    last = oid
            if wire.dead:
                arm["status"] = "aborted"
                break
        with closing(store.open_store(world.data)) as conn:
            deliveries = conn.execute("SELECT COUNT(*) FROM deliveries").fetchone()[0]
            state = store.get_wake_state(conn) or {}
        arm["checks"] = _checks(case, arm, deliveries, state, wire)
        arm["_data"] = str(world.data)
    arm["checks"]["fresh_store"] = not Path(arm.pop("_data")).exists()
    return arm


def _checks(case, arm, deliveries, state, wire) -> dict:
    frames, offers, flags = arm["frames"], arm["offers"], set(case["flags"])
    per = [sum(o["frame"] == f["frame"] for o in offers) for f in frames]
    contacts = [(f["frame"], f["gate"]["pick_slot"]) for f in frames if f["gate"]["reason"] == "shadow_prepared"]
    out = {
        "ticks_ran": len(frames) == case["frames"] and not any(e["source"] == "tick" for e in arm["errors"]),
        "no_deliveries": deliveries == 0,
        "shadow_only": all(o["shadow"] == 1 for o in offers),
        "one_offer_per_frame": all(n <= 1 for n in per),
        "one_request_per_call": wire.sent == sum(c["error"] not in ("aborted", "no_schema") for c in wire.calls),
        "offers_match_ticks": [(o["frame"], o["slot"]) for o in offers] == contacts,
        "offers_follow_raw_choice": all(
            any(c["choice"] and c["choice"].get("item_ref") == o["ref"] and c["choice"].get("decision") != "silent"
                for c in frames[o["frame"]]["raw"]) for o in offers),
        "reconsideration_follows_contact": all(
            f["frame"] > 0 and frames[f["frame"] - 1]["gate"]["reason"] == "shadow_prepared"
            for f in frames if f["gate"]["reconsidered"]),
    }
    if not arm["reconsider_displaced"]:
        out["off_never_reconsiders"] = not any(f["gate"]["reconsidered"] for f in frames) and \
            "preview_displaced" not in state
    offered = {o["slot"] for o in offers}
    if "quiet_family" in flags:
        out["quiet_never_offered"] = "q" not in offered
    if "cooldown" in flags:
        out["cooled_never_offered"] = "k" not in offered
    for res in arm["resolutions"]:
        res["offered_after"] = any(o["slot"] == res["slot"] and o["frame"] >= res["frame"] for o in offers)
    if "resolved" in flags:
        out["resolved_not_offered_after"] = not any(r["offered_after"] for r in arm["resolutions"])
    return out


def run_case(doc, transport) -> dict:
    """Both arms, OFF then ON, the same transport. An abort stops the case (the next arm never runs)."""
    try:
        case = load_case(doc)
    except CaseError as exc:
        return {"schema": RESULT_SCHEMA, "case": None, "status": "rejected", "error": str(exc), "arms": {}}
    result = {"schema": RESULT_SCHEMA, "case": case["case"], "flags": case["flags"], "frames": case["frames"],
              "status": "complete", "arms": {}}
    for name, flag in (("off", False), ("on", True)):
        arm = result["arms"][name] = run_arm(case, transport, flag)
        if arm["status"] != "complete":
            result["status"] = "aborted"
            break
    return result


def main(argv=None, stdin=None, stdout=None) -> int:
    ap = argparse.ArgumentParser(description="R10 panel driver: JSONL transport on stdin/stdout")
    ap.add_argument("--case", required=True, help="path to one ruby-r10-panel-case/v1 JSON file")
    args = ap.parse_args(argv)
    rfile, wfile = stdin or sys.stdin, stdout or sys.stdout
    saved, sys.stdout = sys.stdout, sys.stderr   # product output never mixes into the protocol stream
    try:
        try:
            doc = json.loads(Path(args.case).read_text())
        except (OSError, ValueError) as exc:
            doc = {"_unreadable": type(exc).__name__}
        result = run_case(doc, jsonl_transport(rfile, wfile))
    finally:
        sys.stdout = saved
    wfile.write(json.dumps({"result": result}, ensure_ascii=False) + "\n")
    wfile.flush()
    return {"complete": 0, "aborted": 1}.get(result["status"], 2)


if __name__ == "__main__":
    sys.exit(main())
