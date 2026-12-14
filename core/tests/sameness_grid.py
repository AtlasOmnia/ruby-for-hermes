"""Controls v4 sameness grid (review P0.2 / P0.3 / P1.3). Importable by the test AND runnable against the v3 code
(``e4c247b``) to produce ``tests/fixtures/controls_v4_sameness.json``:

    cd <e4c247b checkout> && python -B -c "import sys; sys.path.insert(1, '<this tests dir>'); import sameness_grid as g; g.main('<out.json>')"

It builds the same v1 / v2 / v3 scenarios (STOP before and inside the Max window, a HOLD that expires mid-window, an
override over the schedule, a boost with a STOP after it, DND, custom levels, an invalid file) in a temp profile and
records, for a week-long 30-minute grid plus both 2026 DST days, everything the runtime reads from
``controls.effective`` and the SHA-256 of the ``status`` / ``preview`` / ``describe`` JSON bytes. The module uses only
functions that exist unchanged in both versions."""
from __future__ import annotations

import hashlib
import json
import shutil
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")
UTC = timezone.utc
SRC = {"chat_id": "ui", "message_id": "0", "user_id": "ui"}


def et(y, m, d, hh=0, mm=0):
    return datetime(y, m, d, hh, mm, tzinfo=ET)


def _iso(d):
    return d.isoformat(timespec="seconds")


def _v1(level="close", **kw):
    doc = {"schema": "ruby-controls/v1", "profile": "ruby",
           "support": {"preset": level, "checks": level, "nudges": level}}
    doc.update(kw)
    return doc


def _boost(s, e):
    return {"level": "max", "set_at": _iso(s), "expires_at": _iso(e)}


def scenarios():
    sched = {"level": "max", "start": "08:00", "end": "22:00"}
    dnd = {"enabled": True, "timezone": "America/New_York", "weekday": {"start": "12:00", "end": "13:00"},
           "weekend": {"start": "23:00", "end": "08:00"}}
    v3 = lambda **kw: {**_v1("close"), "schema": "ruby-controls/v3", "support_boost": None,  # noqa: E731
                       "support_schedule": sched, **kw}
    return {
        "absent": (None, None),
        "v1_close": (_v1("close"), None),
        "v1_current": (_v1("current"), None),
        "v1_custom_dnd_override": ({**_v1("custom"), "support": {"preset": "custom", "checks": "quiet",
                                                                 "nudges": "active"},
                                    "dnd": dnd, "busy_suppression": True,
                                    "follow_through": {"one_thing": True, "tone": "brief"},
                                    "override": {"level": "balanced", "set_at": _iso(et(2026, 12, 8, 10)),
                                                 "expires_at": _iso(et(2026, 12, 8, 14))}}, None),
        "v2_boost": ({**_v1("close"), "schema": "ruby-controls/v2",
                      "support_boost": _boost(et(2026, 12, 9, 8), et(2026, 12, 9, 16))}, None),
        "v2_boost_stop_after": ({**_v1("quiet"), "schema": "ruby-controls/v2",
                                 "support_boost": _boost(et(2026, 12, 9, 8), et(2026, 12, 9, 16))},
                                {"stop": et(2026, 12, 9, 10)}),
        "v2_boost_stop_before": ({**_v1("balanced"), "schema": "ruby-controls/v2",
                                  "support_boost": _boost(et(2026, 12, 9, 8), et(2026, 12, 9, 16))},
                                 {"stop": et(2026, 12, 9, 7)}),
        "v3_owner": (v3(), None),
        "v3_stop_before_window": (v3(), {"stop": et(2026, 12, 10, 7)}),
        "v3_stop_inside_window": (v3(), {"stop": et(2026, 12, 11, 15)}),
        "v3_hold_mid_window": (v3(), {"hold": (et(2026, 12, 12, 9), et(2026, 12, 12, 11))}),
        "v3_operator_hold": (v3(), {"operator_hold": True}),
        "v3_override_over_schedule": (v3(override={"level": "quiet", "set_at": _iso(et(2026, 12, 8, 12)),
                                                   "expires_at": _iso(et(2026, 12, 8, 15))}), None),
        "v3_boost_and_schedule": ({**v3(), "support_schedule": {"level": "max", "start": "09:00", "end": "21:30"},
                                   "support_boost": _boost(et(2026, 12, 9, 8), et(2026, 12, 9, 16)),
                                   "support": {"preset": "active", "checks": "active", "nudges": "active"}}, None),
        "invalid_file": ("GARBAGE", None),
    }


def grid():
    out = []
    t = et(2026, 12, 7).astimezone(UTC)
    while t < et(2026, 12, 14).astimezone(UTC):
        out.append(t)
        t += timedelta(minutes=30)
    for day in ((2026, 3, 8), (2026, 11, 1)):
        t = et(*day).astimezone(UTC)
        end = et(*day).astimezone(UTC) + timedelta(hours=25)
        while t < end:
            out.append(t)
            t += timedelta(minutes=30)
    return out


def sparse(times):
    return [t for t in times if t.astimezone(ET).minute == 0 and t.astimezone(ET).hour % 3 == 0]


def _setup(root: Path, doc, extra):
    from ruby import controls, phone
    data = root / "ruby" / "workspace"
    data.mkdir(parents=True)
    if doc == "GARBAGE":
        (data / "controls").mkdir(mode=0o700)
        (data / "controls" / "settings.json").write_text("{not json")
    elif doc is not None:
        at = datetime.fromisoformat(doc["support_boost"]["set_at"]) if doc.get("support_boost") else et(2026, 12, 7, 6)
        controls.save(data, doc, base_revision=0, now=at, digest=controls.preview(data, doc, now=at)["digest"])
    extra = extra or {}
    if "stop" in extra:
        phone.write_stop(data, command="stop_today", now=extra["stop"], source=SRC, by="ui")
    if "hold" in extra:
        s, e = extra["hold"]
        controls.write_ui_hold(data, command="pause_1h", now=s, expires_at=e)
    if extra.get("operator_hold"):
        (data / "HOLD").write_text("x\n")
    return data


def row_detail(data, t):
    from ruby import controls
    return eff_row(controls, data, t)


def _sha(obj) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True).encode()).hexdigest()


def eff_row(controls, data, t):
    e = controls.effective(data, t)
    mu = e.max_until
    return {"checks_level": e.checks_level, "nudges_level": e.nudges_level, "checks": e.checks, "nudges": e.nudges,
            "boost_active": e.boost_active, "max_until": _iso(mu) if mu else None, "dnd_active": e.dnd_active,
            "override_active": e.override_active, "override_expired": e.override_expired,
            "boost_state": e.boost_state, "schedule_state": e.schedule_state, "busy": e.busy_suppression,
            "ft": e.follow_through, "src": e.source_state, "code": e.code, "rev": e.revision, "digest": e.digest,
            "intervals": {b: e.interval(b) for b in ("weekday", "evening", "weekend")},
            "mute": e.mute_days(3.0), "prefs": e.preferences_prompt(), "applied": _sha(e.applied())}


def compute() -> dict:
    from ruby import controls
    times = grid()
    out = {"times": [_iso(t) for t in times], "describe": {}, "scenarios": {}}
    for c in (None, "ruby-controls/v1", "ruby-controls/v2", "ruby-controls/v3"):
        out["describe"][str(c)] = _sha(controls.describe(c))
    for name, (doc, extra) in scenarios().items():
        root = Path(tempfile.mkdtemp(prefix="same-"))
        try:
            data = _setup(root, doc, extra)
            rows = [_sha(eff_row(controls, data, t))[:16] for t in times]
            st = {_iso(t): _sha(controls.status(data, t)) for t in sparse(times)}
            pv = {}
            if isinstance(doc, dict):
                for t in sparse(times)[::4]:
                    pv[_iso(t)] = _sha(controls.preview(data, doc, now=t))
            out["scenarios"][name] = {"rows": rows, "status": st, "preview": pv}
        finally:
            shutil.rmtree(root, ignore_errors=True)
    return out


def main(path: str) -> None:
    Path(path).write_text(json.dumps(compute(), sort_keys=True, separators=(",", ":")))
