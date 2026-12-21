"""Cycle 11 driver lane: offline paired driver for one model's judgment, ``level_rules`` OFF vs ON.
(PLAN-R3 T2: the host field ``support_aware`` became ``level_rules``; ON now judges with Max's complete rules.)

Reuses the R10 panel driver (``r10_driver``) for the wire, the plan, the store and the checks. Differences only:
- both arms run ``reconsider_displaced=True``; the arms differ ONLY in ``PreviewJudgment(level_rules=...)``;
- each arm's fresh temporary store gets the same real, saved ``ruby-controls/v4`` document whose effective level is
  ``max`` for every frame (test-only synthetic setup; nothing is injected into the judge -- the product reads it);
- per-arm evidence: ``level_rules`` and the effective Controls level read at every frame;
- a call carrying a ``restricted`` hint is refused BEFORE the transport and aborts the case;
- fixed cases ``p01``..``p08`` (fixed flags, dates, slots and 8 frames); labels may be up to 105 characters.
``driver-schema.md`` at the cycle root is the author contract. Records, never scores. No network, no delivery.
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from contextlib import closing, contextmanager
from datetime import timedelta
from pathlib import Path

if __name__ == "__main__":
    sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parents[1])]

import r10_driver as r10
from r10_driver import BANNED, FLAGS, LABEL, NEEDS, SLOT_OF, SLOTS, CaseError, jsonl_transport, plan
from test_preview_judgment import NOW
from test_r9_queue import REASON, Scripted, cadence
from ruby import controls, hours as H, store, tick
from ruby.preview_judgment import PreviewJudgment
from ruby.router import RouterResult

CASE_SCHEMA, RESULT_SCHEMA = "ruby-r11-panel-case/v1", "ruby-r11-panel-result/v2"   # v2 (T2): arm key level_rules
ARMS = (("off", False), ("on", True))          # arm name -> level_rules; reconsider_displaced is True in both
CASES = {"p01": (), "p02": (), "p03": ("extra_deadline",), "p04": ("quiet_family",), "p05": ("resolved",),
         "p06": ("cooldown",), "p07": ("extra_deadline", "resolved"), "p08": ("silence",)}
FRAMES, DUE, EXTRA_DUE = 8, "2027-01-07", "2027-01-08"
LABEL_MIN, LABEL_MAX = 3, 105
SETUP_AT = NOW - timedelta(days=2)             # Controls are saved before the pre-roll (NOW - 1 day) and frame 0
MAX_HOURS = {"timezone": "America/New_York", "days": {d: {"start": "08:00", "end": "22:00"} for d in H.DAYS},
             "evening_from": "19:00", "quiet_extra": [], "busy_suppression": False}


# -- author interface ------------------------------------------------------------------------------------------

def load_case(doc) -> dict:
    """R10 keys and rules; fixed ids/flags/dates/frames; labels 3..105 chars. Any doubt raises ``CaseError``."""
    if not isinstance(doc, dict):
        raise CaseError("case: object")
    allowed = {"schema", "case", "labels", "flags", "due", "extra_due", "frames"}
    if set(doc) - allowed or not {"schema", "case", "labels"} <= set(doc):
        raise CaseError(f"keys: required schema/case/labels, allowed {sorted(allowed)}")
    if doc["schema"] != CASE_SCHEMA:
        raise CaseError("schema")
    if not isinstance(doc["case"], str) or doc["case"] not in CASES:
        raise CaseError(f"case id: one of {sorted(CASES)}")
    flags = doc.get("flags", [])
    if not isinstance(flags, list) or not all(isinstance(f, str) for f in flags) or len(set(flags)) != len(flags) \
            or set(flags) != set(CASES[doc["case"]]):
        raise CaseError(f"flags: {doc['case']} is exactly {list(CASES[doc['case']])}")
    frames = doc.get("frames", FRAMES)
    if type(frames) is not int or frames != FRAMES:
        raise CaseError(f"frames: {FRAMES}")
    if doc.get("due", DUE) != DUE:
        raise CaseError(f"due: fixed {DUE}")
    if ("extra_due" in doc) != ("extra_deadline" in flags):
        raise CaseError("extra_due: required iff extra_deadline")
    if "extra_due" in doc and doc["extra_due"] != EXTRA_DUE:
        raise CaseError(f"extra_due: fixed {EXTRA_DUE}")
    labels = doc["labels"]
    need = {"a", "b", "c"} | {NEEDS[f] for f in flags if f in NEEDS}
    if not isinstance(labels, dict) or set(labels) != need:
        raise CaseError(f"labels: exactly {sorted(need)}")
    for slot, text in labels.items():
        if not isinstance(text, str) or not LABEL_MIN <= len(text) <= LABEL_MAX or not LABEL.fullmatch(text) \
                or BANNED.search(text):
            raise CaseError(f"labels.{slot}")
    if len({t.casefold() for t in labels.values()}) != len(labels):
        raise CaseError("labels: distinct")
    return {"case": doc["case"], "flags": [f for f in FLAGS if f in flags], "frames": FRAMES,
            "labels": dict(labels), "due": {"b": DUE, **({"e": EXTRA_DUE} if "extra_due" in doc else {})}}


# -- the wire -------------------------------------------------------------------------------------------------

class Wire(r10.Wire):
    """R10 wire, plus: a ``restricted`` hint (anything but None/False) is refused before the transport; fail closed."""

    def complete(self, messages, schema=None, schema_name="ruby", deadline_s=0.0, **kw):
        hint = kw.get("restricted")
        if not (hint is None or hint is False):
            self.calls.append({"frame": self.frame, "content": None, "choice": None, "choice_slot": None,
                               "error": "restricted", "restricted": hint, "purpose": kw.get("purpose")})
            self.dead = self.dead or "restricted"
            return RouterResult("error", error="restricted")
        return super().complete(messages, schema, schema_name, deadline_s, **kw)


# -- synthetic real Controls: Max for every frame (test-only setup) ----------------------------------------------

def max_controls(profile: str) -> dict:
    return {"schema": controls.SCHEMA_V4, "profile": profile,
            "intensity": {"default": "max", "schedule": [], "custom": None}, "override": None,
            "hours": json.loads(json.dumps(MAX_HOURS)), "follow_through": {}}


def setup_max(data: Path) -> dict:
    """Save through the real preview -> digest -> save path (the UI's), into this arm's temporary store only."""
    doc = max_controls(controls.profile_of(data))
    dg = controls.preview(data, doc, now=SETUP_AT)["digest"]
    return controls.save(data, doc, base_revision=controls.read_revision(data), now=SETUP_AT, digest=dg)


def level_at(data: Path, when) -> dict:
    eff = controls.effective(data, when)       # read the effective level the product reads; never a second level
    return {"level": eff.level, "source": eff.level_source, "max_on": eff.max_on, "revision": eff.revision,
            "digest": eff.digest}


@contextmanager
def fresh_store():
    with r10.fresh_store() as (world, db):
        saved = setup_max(world.data)
        yield world, db, saved


def host_ok() -> bool:
    return "level_rules" in getattr(PreviewJudgment, "__dataclass_fields__", {})


def _tick(db, judge, level_rules, when):
    host = PreviewJudgment(db, "ruby", judge, r10._facts, lambda: "v1", reconsider_displaced=True,
                           level_rules=level_rules)
    return tick.run(now=when, judge_router=judge, clock=lambda: 0, preview_judgment=host)


# -- one arm on one fresh store ----------------------------------------------------------------------------------

def run_arm(case, transport, level_rules) -> dict:
    p = plan(case)
    arm = {"reconsider_displaced": True, "level_rules": level_rules, "status": "complete", "preroll": None,
           "controls": None, "frames": [], "offers": [], "errors": [], "resolutions": [], "checks": {}}
    with fresh_store() as (world, db, saved):
        arm["controls"] = {"revision": saved["revision"], "digest": saved["digest"], "levels": []}
        last = 0
        if p["preroll"]:   # scripted, not the model: K's earlier offer starts its real cooldown
            when = NOW - timedelta(days=1)
            r10._insert(world, case, p["preroll"], when)
            ref = SLOTS["k"][0]
            arm["controls"]["preroll"] = level_at(world.data, when)
            r = _tick(db, Scripted(lambda f, refs: ref if ref in refs else None, -1, {ref: "personal"}),
                      level_rules, when)
            arm["preroll"] = {"reason": r.get("reason"), "pick": SLOT_OF.get(r.get("item_ref"))}
            with closing(store.open_store(world.data)) as conn:
                last = conn.execute("SELECT COALESCE(MAX(id),0) FROM offers").fetchone()[0]
            if r.get("reason") != "shadow_prepared" or r.get("item_ref") != ref:
                arm["status"] = "setup_failed"
                return arm
        wire = Wire(transport)
        for i, when in enumerate(cadence(case["frames"])):
            arrived, resolved = p["arrivals"].get(i, []), p["resolve"].get(i, [])
            r10._insert(world, case, arrived, when)
            for slot in resolved:
                with closing(store.open_store(world.data)) as conn, conn:
                    conn.execute("UPDATE candidates SET status='done' WHERE item_ref=?", (SLOTS[slot][0],))
                arm["resolutions"].append({"frame": i, "slot": slot, "ref": SLOTS[slot][0]})
            wire.frame = i
            lvl = level_at(world.data, when)
            r = _tick(db, wire, level_rules, when)
            gate = [g for g in (r.get("gate_reason") or "").split(",") if g]
            raw = [{k: v for k, v in c.items() if k != "frame"} for c in wire.calls if c["frame"] == i]
            arm["frames"].append({"frame": i, "min": 30 * i, "arrived": arrived, "resolved": resolved, "raw": raw,
                                  "reasked": len(raw) > 1, "controls": lvl,
                                  "gate": {"woke": gate != ["no_change"], "reasons": gate,
                                           "reconsidered": REASON in gate, "decision": r.get("decision"),
                                           "reason": r.get("reason"), "error": r.get("error"),
                                           "pick_slot": SLOT_OF.get(r.get("item_ref"))}})
            arm["controls"]["levels"].append(lvl["level"])
            wired = [{"frame": i, "source": "wire", "detail": c["error"]} for c in raw if c["error"]]
            arm["errors"] += wired
            why = str(r.get("reason"))
            if r.get("decision") == "failed" and why.startswith(("invalid:", "router:")):
                if not wired:
                    arm["errors"].append({"frame": i, "source": "judge", "detail": why})
            elif r.get("decision") == "failed":
                arm["errors"].append({"frame": i, "source": "tick", "detail": why})
            with closing(store.open_store(world.data)) as conn:
                for oid, ref, shadow, final_text in conn.execute("SELECT id,item_ref,shadow,text FROM offers WHERE id>? ORDER BY id",
                                                     (last,)):
                    arm["offers"].append({"frame": i, "slot": SLOT_OF.get(ref), "ref": ref, "shadow": shadow, "final_text": final_text})
                    last = oid
            if wire.dead:
                arm["status"] = "aborted"
                break
        with closing(store.open_store(world.data)) as conn:
            deliveries = conn.execute("SELECT COUNT(*) FROM deliveries").fetchone()[0]
            state = store.get_wake_state(conn) or {}
        arm["checks"] = _checks(case, arm, deliveries, state, wire, level_at(world.data, cadence(case["frames"])[-1]))
        arm["_data"] = str(world.data)
    arm["checks"]["fresh_store"] = not Path(arm.pop("_data")).exists()
    return arm


def _checks(case, arm, deliveries, state, wire, after) -> dict:
    out = r10._checks(case, arm, deliveries, state, wire)    # no off_never_reconsiders: both arms reconsider
    out["one_request_per_call"] = wire.sent == sum(c["error"] not in ("aborted", "no_schema", "restricted")
                                                   for c in wire.calls)
    ctl = arm["controls"]
    seen = [f["controls"] for f in arm["frames"]] + ([ctl["preroll"]] if "preroll" in ctl else [])
    out["max_active"] = len(arm["frames"]) == case["frames"] and all(
        c["level"] == "max" and c["max_on"] and c["revision"] == ctl["revision"] and c["digest"] == ctl["digest"]
        for c in seen)
    out["controls_unchanged"] = after["revision"] == ctl["revision"] and after["digest"] == ctl["digest"]
    return out


def run_case(doc, transport) -> dict:
    """Both arms, OFF then ON, the same transport. An abort stops the case (the next arm never runs)."""
    try:
        case = load_case(doc)
    except CaseError as exc:
        return {"schema": RESULT_SCHEMA, "case": None, "status": "rejected", "error": str(exc), "arms": {}}
    if not host_ok():   # the integrated PreviewJudgment is required; fail closed before any call
        return {"schema": RESULT_SCHEMA, "case": None, "status": "rejected",
                "error": "host: PreviewJudgment has no level_rules", "arms": {}}
    result = {"schema": RESULT_SCHEMA, "case": case["case"], "flags": case["flags"], "frames": case["frames"],
              "status": "complete", "arms": {}}
    for name, flag in ARMS:
        arm = result["arms"][name] = run_arm(case, transport, flag)
        if arm["status"] != "complete":
            result["status"] = "aborted"
            break
    return result


def main(argv=None, stdin=None, stdout=None) -> int:
    ap = argparse.ArgumentParser(description="R11 level-rules driver: JSONL transport on stdin/stdout")
    ap.add_argument("--case", required=True, help="path to one ruby-r11-panel-case/v1 JSON file")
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
