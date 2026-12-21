"""Repair 8, initiative lane: test-only stage tracer for the real shadow judge tick.

Wraps (via pytest monkeypatch, never by editing product code) the runtime calls that can lose a routine
opportunity -- wake gate, band lane filter, pre-judge hold (cooldown/handling), preview personal timing,
prompt inclusion, model selection and post-validation filter -- and records ONLY bounded reason codes,
opaque fabricated refs and counts. No record text, prompt text or wording is stored.

``attribute(frame, ref)`` names the first stage that lost ``ref`` in one frame, from observed fields only.
A stage that was not observed yields ``unknown``; nothing is imputed.
"""
from __future__ import annotations

import re

from ruby import judge_tick, preview_judgment

REF_LINE = re.compile(r'^<record ref="([^"]+)"', re.M)
CODE = re.compile(r"^[A-Za-z_:+0-9.\-]{1,64}$")


def _code(value):
    """Bounded reason code or a fixed placeholder; never free text."""
    s = str(value) if value is not None else None
    return s if s is None or CODE.match(s) else "uncoded"


class Tracer:
    def __init__(self, monkeypatch, *, enabled=True):
        self.frames: list[dict] = []
        self.cur: dict | None = None
        if enabled:
            self._install(monkeypatch)

    # -- frame bookkeeping (the test opens one frame per tick.run) -------------------------------------------
    def begin(self, label):
        self.cur = {"frame": label}
        self.frames.append(self.cur)
        return self.cur

    def end(self, result):
        self.cur["result"] = (_code(result.get("decision")), _code(result.get("reason")))
        self.cur = None

    def _put(self, key, value, first=True):
        if self.cur is None:
            return
        if first and key in self.cur:
            return
        self.cur[key] = value

    # -- runtime hooks --------------------------------------------------------------------------------------
    def _install(self, mp):
        tr = self
        orig_cands = judge_tick.candidate_records

        def candidate_records(conn, now, intake_cfg=None, *, band=None):
            out = orig_cands(conn, now, intake_cfg, band=band)
            if band is not None and "band_removed" not in (tr.cur or {}):
                unbanded = {r["ref"] for r in orig_cands(conn, now, intake_cfg, band=None)[0]}
                kept = {r["ref"] for r in out[0]}
                tr._put("band", _code(band))
                tr._put("band_removed", sorted(unbanded - kept))
                tr._put("eligible", sorted(kept))
            return out

        mp.setattr(judge_tick, "candidate_records", candidate_records)

        # The initial wake decision can be overridden by a verified retry,
        # deadline or displaced item. Observe the gate the judge actually gets.
        orig_collect = judge_tick._Snap.collect

        def collect(*a, **kw):
            collected = orig_collect(*a, **kw)
            if collected is None:
                return None
            records, g = collected
            tr._put("woke", bool(g.wake))
            tr._put("gate", [_code(r) for r in g.reasons])
            return records, g

        mp.setattr(judge_tick._Snap, "collect", collect)

        orig_held = judge_tick._held_back

        def held_back(*a, **kw):
            hb = orig_held(*a, **kw)
            tr._put("held", {ref: _code(why) for ref, why in hb.items()})
            return hb

        mp.setattr(judge_tick, "_held_back", held_back)

        orig_order = preview_judgment._Round.order

        def order(self, view, records, changed, held, band, rebuild):
            out = orig_order(self, view, records, changed, held, band, rebuild)
            snap = self.snapshot or ({}, {}, {}, {})
            tr._put("timing", {ref: _code(a.get("timing")) for ref, a in snap[1].items()})
            tr._put("focus_holds", sorted(getattr(self, "focus_holds", {}) or {}))
            tr._put("retry_block", _code(getattr(self, "retry_block", None)))
            return out

        mp.setattr(preview_judgment._Round, "order", order)

        orig_judge = judge_tick.judge.judge

        def judge(router, p, *a, **kw):
            shown = REF_LINE.findall(p.messages[-1]["content"])
            j = orig_judge(router, p, *a, **kw)
            calls = tr.cur.setdefault("calls", []) if tr.cur is not None else []
            d = getattr(j, "decision", None)
            calls.append({"shown": shown, "outcome": _code(j.outcome), "decision": _code(d),
                          "pick": getattr(j, "item_ref", None) if d in ("offer", "question") else None})
            return j

        mp.setattr(judge_tick.judge, "judge", judge)

        orig_delivery = judge_tick._delivery_block

        def delivery_block(*a, **kw):
            why = orig_delivery(*a, **kw)
            if why:
                tr._put("post", "delivery:" + _code(why))
            return why

        mp.setattr(judge_tick, "_delivery_block", delivery_block)

        orig_block = preview_judgment._Round.block

        def block(self, judgment, wake_state):
            why = orig_block(self, judgment, wake_state)
            if why:
                tr._put("post", "preview:" + _code(why))
            return why

        mp.setattr(preview_judgment._Round, "block", block)


def attribute(frame: dict, ref: str) -> str:
    """First observed stage that lost ``ref`` in ``frame``; ``contacted`` when it reached a shadow offer."""
    if "band_removed" not in frame:
        return "unknown"
    if ref in frame["band_removed"]:
        return "band"
    if ref not in frame.get("eligible", []):
        return "unknown"            # not a candidate at all: not this tracer's question
    if "woke" not in frame:
        return "unknown"
    if not frame["woke"]:
        return "wake"
    if "held" not in frame:
        return "unknown"
    if ref in frame["held"]:
        return "hold:" + frame["held"][ref]
    if frame.get("retry_block"):
        return "order:" + frame["retry_block"]
    calls = frame.get("calls")
    if not calls:
        return "unknown"
    last = calls[-1]
    if ref not in last["shown"]:
        if ref in frame.get("focus_holds", []):
            return "focus_hold"
        return "prompt"
    if last["outcome"] != "ok":
        return "judge:" + last["outcome"]
    if last["pick"] is None:
        return "silent_alone" if last["shown"] == [ref] else "silent"
    if last["pick"] != ref:
        return "competed"
    if frame.get("post"):
        return "post:" + frame["post"]
    if frame.get("result", (None, None))[1] == "shadow_prepared":
        return "contacted"
    return "unknown"


def first_contact(frames, ref, step_min):
    """Minutes from the first frame to the first frame that contacted ``ref``, else None."""
    for i, f in enumerate(frames):
        if attribute(f, ref) == "contacted":
            return i * step_min
    return None
