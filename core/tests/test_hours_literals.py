"""Controls v4 P0.1: Ruby's day shape lives in ``ruby/hours.py`` only. No ``HH:MM`` string literal and no
``time(h, m)`` literal (other than midnight) may remain in the modules that used to hard-code it."""
import ast
import re
from pathlib import Path

import pytest

PKG = Path(__file__).resolve().parents[1] / "ruby"
MODULES = ("schedule.py", "support_budget.py", "followups.py", "dayplan/cadence.py", "dayplan/placer.py", "backlog.py",
           "rhythm.py", "digest.py", "dream.py", "phone.py", "dayplan/driver.py", "scanner.py", "controls.py", "caps.py",
           "tick.py", "intensity.py")


def _literals(path: Path):
    out = []
    for n in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(n, ast.Constant) and isinstance(n.value, str) and re.fullmatch(r"\d\d:\d\d", n.value):
            out.append((n.lineno, n.value))
        if isinstance(n, ast.Call) and getattr(n.func, "id", None) in ("time", "dtime") and n.args \
                and all(isinstance(a, ast.Constant) for a in n.args) and [a.value for a in n.args] not in ([0], [0, 0]):
            out.append((n.lineno, [a.value for a in n.args]))
    return out


@pytest.mark.parametrize("rel", MODULES)
def test_no_day_shape_literal_outside_hours(rel):
    path = PKG / rel
    if not path.exists():
        pytest.skip("module not present")
    assert _literals(path) == []


def test_hours_module_keeps_legacy_values():
    from datetime import time
    from ruby import hours as h
    assert (h.WEEKDAY_BAND, h.EVENING_BAND, h.WEEKEND_BAND) == ((time(8), time(19)), (time(19), time(23)),
                                                                (time(9), time(19)))
    assert h.CRON_TICK_LEGACY == "*/30 8-22 * * *" and h.SUPPORT_QUIET == ("22:30", "08:00")
    assert h.MAX_ALLOWED == ("08:00", "22:00") and h.MAX_QUIET_START == "22:00"
    assert h.DREAM_WINDOW == {"start": "23:30", "end": "07:00"} and h.STOP_TODAY_END == time(4)
    assert h.DIGEST_TIME == "21:00" and h.RESET_WINDOW == (time(8), time(17)) and h.PLACER_WEEKEND == (time(9), time(14))
