"""R6 r2 -- review R6 finding 8 (stale displays): under Controls, the daily rollup shows the Controls limits (tick
share ``cap``, ``day_cap``, ``reserve``; not the ramp's per-band cap), and the v4 settings preview no longer lists the interrupt ramp / spacing as unchanged
(the Controls level now sets them). Legacy v1-v3 previews keep their frozen bytes (test_controls_v4_sameness.py).
Invented data only."""
from __future__ import annotations

from ruby import controls, paths, rollup, store, support_budget as sb
from test_controls_v4 import v4
from test_r6_limits import MON, _level, data, et  # noqa: F401  (data = fixture)


def _bands(data, now):
    conn = store.open_store(data)
    try:
        return rollup.build(conn, now, paths.load_config(data), False)["productivity"]["offers_sent_by_band"]
    finally:
        conn.close()


def test_rollup_shows_the_controls_day_cap_when_controls_governs(data):
    _level(data, "max", et(MON, 7))
    bands = _bands(data, et(MON, 14))
    assert set(bands) == {"weekday", "evening", "weekend"}
    for b in bands.values():
        assert b == {"sent": 0, "cap": 12, "cap_scope": "day", "cap_source": "controls", "day_cap": 16, "reserve": 1,
                     "urgent": 3}


def test_rollup_keeps_the_ramp_display_without_controls(data):
    bands = _bands(data, et(MON, 14))
    assert bands["weekday"] == {"sent": 0, "cap": 10} and bands["evening"] == {"sent": 0, "cap": 2}


def test_v4_preview_does_not_call_the_ramp_unchanged(data):
    eff = controls.preview(data, v4(default="close"), et(MON, 9))["effects"]
    assert "interrupt_ramp" not in eff["unchanged"] and "interrupt_spacing" not in eff["unchanged"]
    assert eff["unchanged"] == [k for k in sb.UNCHANGED if k not in ("interrupt_ramp", "interrupt_spacing")]
    assert "interrupt_ramp" in sb.UNCHANGED and "interrupt_spacing" in sb.UNCHANGED      # v1-v3 frozen list kept
