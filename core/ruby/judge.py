"""Judgment call (spec §6, §8) and its config (``judge.json``, ``ruby-judge/v1``, optional).

``judge(router, prompt, deadline_s)`` sends the prompt through the local router client (JSON schema, pinned sampler,
wait-for-busy up to ``deadline_s``) and checks the answer in code:
- router unavailable -> ``outcome`` = the router outcome (offline, busy_timeout, timeout, http_error, model_missing,
  error); not a model failure, nothing judged;
- malformed / schema-invalid -> ``invalid`` + ``schema``;
- offer/question with no ``item_ref`` (``missing_item_ref``), a ref not rendered in this prompt
  (``unknown_item_ref``), empty text (``missing_text``), text over 320 chars (``overlength``) or control/format
  characters, line breaks, ``[TAG]`` markers or think tags (``control_chars``) -> ``invalid``.
An offer may carry an optional ``proposed_action`` (passed through as-is; ``acting.check_proposed`` validates it in
code — a bad action never invalidates the offer). S14.2: an offer's optional ``related_refs`` are kept only when they
are other refs rendered in this prompt (``related_refs``; malformed entries are dropped, never invalid). Lane and
time-criticality are taken from the record and the code annotations, never from the model; a model lane
that disagrees is only recorded (``lane_mismatch``). The output text is checked here for shape only; lane policy is
``validate.py``.
"""
from __future__ import annotations

import json
import re
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

from . import wake
from .prompt import MAX_RELATED, MAX_TEXT, SCHEMA, Prompt
from .router import RouterResult

SCHEMA_ID = "ruby-judge/v1"
FILE_NAME = "judge.json"
SCHEMA_NAME = "ruby_judgment"
# Per-band caller deadline (spec §8): ends before the next tick of that band (interval 30 / 60 / 90 min).
BAND_INTERVAL_S = {"weekday": 1800, "evening": 3600, "weekend": 5400}
DEFAULTS = {
    "enabled": True,
    "max_silence_h": 3,
    "rejudge_after_s": 300,
    "deadlines_s": {"weekday": 1500, "evening": 3000, "weekend": 4800},
    "snapshot_chars": 48_000,
    "profile_chars": 6_000,       # S14.1: learned-profile budget (generic fact selection, ``prompt.select_facts``)
    "home_address": [],
    "employee_names": [],
    "bench_path": None,
    "bench_runs": 5,
    "pattern_hints": 3,           # S13: top-K learned patterns shown as hints (0 = off)
    "pattern_hint_chars": 900,    # S13: hint section budget (~225 tokens)
    "cooldown_days": 3,           # S13.1 spec §7: per-topic cooldown after an offer (0 = off; ruby.cooldown)
    "mute_days": 14,              # S13.1 spec §7: 👎 / "too much" mutes the topic this long (0 = off)
    "ack_days": 7,                # S14.2 spec §7: 👍 acknowledges the topic this long (0 = off, at most 14)
    "ack_due_nudge": True,        # S14.2: one final offer when an acknowledged item becomes due today
    "deferrals": "observe",       # S14 spec §17: "observe" (count only) | "hint" (records carry ``deferrals: N``)
    "deferral_min": 3,            # S14: smallest count shown in hint mode (and the learned-pattern threshold)
    "deferral_recent_days": 21,   # S14: the last deferral must be at most this old to be shown
    "offline_grace_s": 90,        # S14.3 spec §8: how long a tick re-polls an offline router (0–300 s, inside the band
                                  # deadline; 0 = the old one-shot offline skip)
    "thread_days": 7,             # S14.4 spec §7: earlier messages shown per record (days; 0 = no thread block)
    "thread_chars": 1500,         # S14.4: thread-block budget, reserved from snapshot_chars (0 = no thread block)
    "max_followups_per_day": 2,   # S14.4: follow-ups per topic per local day (1–10)
}
_TAG = re.compile(r"\[[A-Za-z][A-Za-z0-9_-]*\]|</?think>", re.I)


class ConfigError(ValueError):
    pass


def parse_config(doc) -> dict:
    if not isinstance(doc, dict):
        raise ConfigError("judge config must be an object")
    if doc.get("schema", SCHEMA_ID) != SCHEMA_ID:
        raise ConfigError(f"schema must be {SCHEMA_ID}")
    unknown = set(doc) - set(DEFAULTS) - {"schema", "_comment"}
    if unknown:
        raise ConfigError(f"unknown judge config keys: {sorted(unknown)}")
    cfg = {**DEFAULTS, **{k: v for k, v in doc.items() if k not in ("schema", "_comment")}}
    if not isinstance(cfg["enabled"], bool):
        raise ConfigError("enabled must be a boolean")
    if not isinstance(cfg["ack_due_nudge"], bool):
        raise ConfigError("ack_due_nudge must be a boolean")
    for key, lo, hi in (("max_silence_h", 0.5, 24), ("rejudge_after_s", 30, 3600), ("snapshot_chars", 2000, 200_000),
                        ("bench_runs", 1, 50), ("offline_grace_s", 0, 300)):
        v = cfg[key]
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not lo <= v <= hi:
            raise ConfigError(f"{key} must be a number in [{lo}, {hi}]")
    for key, lo, hi in (("pattern_hints", 0, 8), ("pattern_hint_chars", 200, 4000), ("cooldown_days", 0, 30),
                        ("mute_days", 0, 90), ("deferral_min", 1, 20), ("deferral_recent_days", 1, 90),
                        ("profile_chars", 1000, 60_000), ("ack_days", 0, 14), ("thread_days", 0, 14),
                        ("thread_chars", 0, 6000), ("max_followups_per_day", 1, 10)):
        v = cfg[key]
        if isinstance(v, bool) or not isinstance(v, int) or not lo <= v <= hi:
            raise ConfigError(f"{key} must be an integer in [{lo}, {hi}]")
    if cfg["deferrals"] not in ("observe", "hint"):
        raise ConfigError("deferrals must be \"observe\" or \"hint\"")
    d = cfg["deadlines_s"]
    if not isinstance(d, dict) or not set(d) <= set(BAND_INTERVAL_S):
        raise ConfigError(f"deadlines_s keys must be among {sorted(BAND_INTERVAL_S)}")
    d = cfg["deadlines_s"] = {**DEFAULTS["deadlines_s"], **d}
    for band, v in d.items():
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not 0 <= v <= BAND_INTERVAL_S[band] - 60:
            raise ConfigError(f"deadlines_s.{band} must end at least 60 s before the next {band} tick")
    for key in ("home_address", "employee_names"):
        if not isinstance(cfg[key], list) or not all(isinstance(x, str) for x in cfg[key]):
            raise ConfigError(f"{key} must be a list of strings")
    if cfg["bench_path"] is not None and not isinstance(cfg["bench_path"], str):
        raise ConfigError("bench_path must be a string path")
    return cfg


def load_config(data_dir: Path) -> dict:
    path = Path(data_dir) / FILE_NAME
    if not path.exists():
        return parse_config({})
    try:
        doc = json.loads(path.read_text())
    except (OSError, json.JSONDecodeError) as exc:
        raise ConfigError(f"judge.json unreadable: {type(exc).__name__}") from exc
    return parse_config(doc)


@dataclass
class Judgment:
    outcome: str                  # ok | invalid | <router outcome>
    result: RouterResult
    decision: str | None = None   # silent | offer | question (only when outcome == ok)
    item_ref: str | None = None
    trigger: str | None = None
    lane: str | None = None       # from the record, never the model
    time_critical: bool = False   # from code annotations
    model_time_critical: bool = False
    lane_mismatch: bool = False
    text: str | None = None
    reason: str | None = None     # invalid reason
    category: str | None = None   # question only: learned-profile slot it would settle (spec §11)
    topic: str | None = None
    proposed_action: dict | None = None  # offer only; unvalidated here (``acting.check_proposed``)
    related_refs: list = field(default_factory=list)  # S14.2: other shown refs about the same matter (cooldown topic)
    ask_when: bool = False        # S14.4: offer only; code adds ``commitments.ASK_LINE`` (``judge_tick``)


def _control(text: str) -> bool:
    if _TAG.search(text):
        return True
    return any(unicodedata.category(ch) in ("Cc", "Cf", "Zl", "Zp") for ch in text)


def check(data: dict, prompt: Prompt) -> str | None:
    """Return an invalid reason, or None when the answer is usable."""
    if data["decision"] == "silent":
        return None
    ref = data.get("item_ref")
    if not ref:
        return "missing_item_ref"
    if ref not in prompt.refs:
        return "unknown_item_ref"
    text = data.get("text")
    if not isinstance(text, str) or not text.strip():
        return "missing_text"
    if len(text) > MAX_TEXT:
        return "overlength"
    if _control(text):
        return "control_chars"
    return None


def judge(router, prompt: Prompt, deadline_s: float, **router_kw) -> Judgment:
    """``router_kw`` (S14.3: ``offline_grace_s``, ``transport_retries``) is passed to ``router.complete`` only when
    given, so simple routers (bench stubs) keep the four-argument call."""
    res = router.complete(prompt.messages, SCHEMA, schema_name=SCHEMA_NAME, deadline_s=deadline_s, **router_kw)
    if res.outcome == "invalid_output":
        return Judgment("invalid", res, reason="schema")
    if res.outcome != "ok":
        return Judgment(res.outcome, res)
    data = res.data
    reason = check(data, prompt)
    if reason:
        return Judgment("invalid", res, reason=reason)
    if data["decision"] == "silent":
        return Judgment("ok", res, decision="silent")
    rec = prompt.refs[data["item_ref"]]
    return Judgment("ok", res, decision=data["decision"], item_ref=data["item_ref"],
                    trigger=(str(data.get("trigger"))[:60] if data.get("trigger") else None), lane=rec.get("lane"),
                    time_critical=wake.time_critical(prompt.annotations.get(data["item_ref"])),
                    model_time_critical=bool(data.get("time_critical")),
                    lane_mismatch=data.get("lane") not in (None, rec.get("lane")), text=data["text"].strip(),
                    category=(data.get("question_category") if data["decision"] == "question" else None),
                    topic=(" ".join(str(data.get("question_topic") or "").split())[:60] or None
                           if data["decision"] == "question" else None),
                    proposed_action=(data.get("proposed_action") if data["decision"] == "offer"
                                     and isinstance(data.get("proposed_action"), dict) else None),
                    related_refs=related_refs(data, prompt) if data["decision"] == "offer" else [],
                    ask_when=data["decision"] == "offer" and data.get("ask_when") is True)


def related_refs(data: dict, prompt: Prompt) -> list[str]:
    """S14.2: the model's ``related_refs`` kept only when they are other refs rendered in this prompt (deduped,
    bounded). Malformed or unknown entries are dropped; they never invalidate the answer."""
    raw = data.get("related_refs")
    if not isinstance(raw, list):
        return []
    out: list[str] = []
    for r in raw:
        if isinstance(r, str) and r in prompt.refs and r != data.get("item_ref") and r not in out:
            out.append(r)
    return out[:MAX_RELATED]
