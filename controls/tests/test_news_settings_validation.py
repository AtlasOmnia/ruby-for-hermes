import ast
import re
from pathlib import Path


def test_dashboard_news_validation():
    path = Path(__file__).resolve().parents[1] / "dashboard/plugin_api.py"
    check = next(node for node in ast.parse(path.read_text()).body if getattr(node, "name", None) == "_spaces_check")
    ns = {"re": re}
    exec(compile(ast.Module(body=[check], type_ignores=[]), str(path), "exec"), ns)
    check = ns["_spaces_check"]
    preview = dict(op="news", id="spc_123456789abc", action="settings_preview", focus="top", daily=False,
                   brief=True, zone="UTC", version=1)
    assert check(dict(preview, action="settings")) == "invalid:payload"
    assert check(preview) is None and check(dict(preview, interests=["Ruby"])) is None
    confirm = dict(op="news", id=preview["id"], action="settings_confirm", token="A" * 43)
    assert check(confirm) is None
    for key in ("caller", "session", "now", "event", "token"):
        assert check(dict(preview, **{key: "bad"})) == "invalid:payload"
        assert check(dict(confirm, **{key: "bad"})) == "invalid:payload"
    for key in ("version", "focus", "daily", "brief", "zone"):
        assert check(dict(confirm, **{key: preview[key]})) == "invalid:payload"
        assert check({k: v for k, v in preview.items() if k != key}) == "invalid:payload"