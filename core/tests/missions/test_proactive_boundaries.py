"""Personal-only boundaries, owner-provided model and fail-closed settings. Synthetic data only."""
from __future__ import annotations

import ast
import io
import json
import subprocess
import sys
from datetime import timedelta
from pathlib import Path

import pytest

import proactive_world as PW
from ruby.missions import cli, proactive as P, proactive_local as PL, worker
import proactive_support as W
from test_proactive_prep import MEET, NOW, RELATED
from test_proactive_controls import _new_user, _state, _apply, _review, _tree
from test_runtime_cli import needs_pty, run_pty
from ruby.missions import configuration as C

REPO = Path(__file__).resolve().parents[2]
NEW = ("ruby/missions/proactive.py", "ruby/missions/proactive_local.py", "ruby/missions/proactive_controls.py")


def test_lanes_are_personal_only():
    assert P.LANES == ("personal",)
    for lanes in (("business",), ("work",), ("other",), (None,), ("personal", "work")):
        with pytest.raises(P.ProactiveError) as exc:
            P.payload(model=W.MODEL, lanes=lanes, kinds=("meeting_brief",))
        assert exc.value.code == "bad_payload"


def test_business_work_and_unknown_lanes_never_reach_the_model(tmp_path):
    rec = [dict(MEET, ref="cal:a", lane="business"), dict(MEET, ref="cal:u", lane="work", title="Project planning"),
           dict(MEET, ref="td:x", lane=None), dict(MEET, ref="cal:z", lane="other"), MEET,
           dict(RELATED[0], ref="td:ua", lane="work"), dict(RELATED[1], ref="m:aa", lane="business")]
    data = PW.make_world(tmp_path, now=NOW, records=rec)
    PW.consent(data, now=NOW, kinds=("meeting_brief",))
    model = PW.ScriptedModel({"choice": [{"action": 2, "terms": [], "records": [1]}],
                              "brief": [{"known": [], "questions": ["Which date suits?"], "missing": []}]})
    out = worker.run(data, now=NOW, prep_model=model)
    assert out["proactive"]["commitments"] == 1 and out["proactive"]["skipped"] == {"lane_not_consented": 5}, out
    sent = json.dumps([u for _k, u in model.requests])
    assert "Project" not in sent and "letter" not in sent and "rent increase" not in sent   # work event / related
    assert [k for k, _u in model.requests] == ["choice"]   # no related record: brief refused no_evidence, no guess
    assert model.requests[0][1]["records"] == {}
    assert out["proactive"]["refused"] == {"no_evidence": 1}


def test_consent_edited_within_valid_values_is_refused_by_its_digest(tmp_path):
    data = PW.make_world(tmp_path, now=NOW, records=[MEET] + RELATED)
    PW.consent(data, now=NOW, kinds=("meeting_brief",))
    f = data / "missions" / "runtime" / P.FILE
    doc = json.loads(f.read_text())
    doc["horizon_hours"] = 168
    f.write_text(json.dumps(doc))
    model = PW.ScriptedModel({})
    out = worker.run(data, now=NOW, prep_model=model)
    assert out["proactive"] == {"state": "refused", "code": "proactive_invalid"} and model.requests == []


@pytest.mark.parametrize("content", ['```json\n{"a": 1}\n```', '<think>x</think>{"a": 1}', '{"a": 1, "a": 2}',
                                     '{"a": NaN}', '{"a": 1}{"b": 2}', 'Sure: {"a": 1}', '[1]', None])
def test_strict_parser_refuses_anything_but_one_plain_object(content):
    with pytest.raises(ValueError):
        PL.parse_strict_content(content)


def test_strict_parser_accepts_one_object():
    assert PL.parse_strict_content('  {"action": 2, "terms": []}\n') == {"action": 2, "terms": []}


def _reply(name="example-local", content='{"action": 0}', finish="stop"):
    return json.dumps({"model": name, "choices": [{"finish_reason": finish,
                                                   "message": {"role": "assistant", "content": content}}]}).encode()


def test_local_model_checks_the_answering_model_and_strict_json():
    sent = []

    def transport(body):
        sent.append(json.loads(body))
        return 200, replies.pop(0)
    replies = [_reply(), _reply(name="other/model"), _reply(content='```json\n{"action": 0}\n```')]
    m = P.LocalModel(W.MODEL, transport=transport)
    assert m.ask([{"role": "user", "content": "x"}]) == {"action": 0}
    for code in ("model_mismatch", "invalid_output"):
        with pytest.raises(P.ProactiveError) as exc:
            m.ask([{"role": "user", "content": "x"}])
        assert exc.value.code == code
    assert {b["model"] for b in sent} == {W.MODEL["model"]}
    assert all(b["stream"] is False and b["response_format"] == {"type": "json_object"} and "tools" not in b for b in sent)


def test_default_transport_refuses_without_network(monkeypatch):
    monkeypatch.setenv("RUBY_NO_NETWORK", "1")
    with pytest.raises(P.ProactiveError) as exc:
        P.LocalModel(W.MODEL).ask([{"role": "user", "content": "x"}])
    assert exc.value.code == "network_disabled"


def test_startup_without_a_proactive_grant_is_unchanged(tmp_path):
    data = PW.make_world(tmp_path, now=NOW, records=[MEET] + RELATED)
    runtime = data / "missions" / "runtime"
    model = PW.ScriptedModel({})
    plain = worker.run(data, now=NOW)
    again = worker.run(data, now=NOW + timedelta(minutes=5), prep_model=model)
    assert "proactive" not in plain and "proactive" not in again and model.requests == []
    assert set(plain) == set(again) and plain["status"] == again["status"] == "ran"
    assert not ({P.FILE, P.LEDGER, P.PREVIEW_DIR} & {p.name for p in runtime.iterdir()})
    assert worker.report_lines(plain) == []
    assert P.status(data, now=NOW) == {"state": "off"}


def test_importing_worker_and_cli_loads_no_proactive_or_hermes_code(tmp_path):
    code = ("import sys; import ruby.missions.worker, ruby.missions.cli; "
            "bad = [m for m in sys.modules if m in ('ruby.missions.proactive', 'ruby.missions.proactive_local', "
            "'ruby.missions.proactive_controls') or m.split('.')[0] in ('tools', 'agent', 'hermes_cli', 'httpx')]; "
            "print(bad)")
    out = subprocess.run([sys.executable, "-B", "-c", code], cwd=str(REPO), capture_output=True, text=True,
                         timeout=60, env={"HOME": str(tmp_path), "PYTHONPATH": str(REPO), "RUBY_NO_NETWORK": "1", "PATH": "/usr/bin:/bin"})
    assert out.returncode == 0 and out.stdout.strip() == "[]", out.stderr[-400:]


def test_new_modules_ship_through_rubyctl_targets(tmp_path):
    sys.path.insert(0, str(REPO))
    try:
        import rubyctl
    finally:
        sys.path.remove(str(REPO))
    assert PL.FILE in rubyctl.state_names()
    src = rubyctl.sources()
    for rel in NEW:
        assert src.get(rel) == REPO / rel, rel
    P_ = {"scripts": tmp_path / "scripts", "plugins": tmp_path / "plugins"}
    tg = rubyctl.targets(P_)
    for rel in NEW:
        assert tg.get(str(P_["scripts"] / rel)) == REPO / rel


class _Tty(io.StringIO):
    def isatty(self):
        return True


def test_cli_enable_refuses_other_lanes_before_any_challenge(tmp_path):
    data = PW.make_world(tmp_path, now=NOW, records=[MEET] + RELATED)
    for lanes in ("business", "work", "personal,work"):
        out = _Tty()
        assert cli.main(["--data-dir", str(data), "proactive", "enable", "--lanes", lanes, "--kinds", "meeting_brief"],
                        stdin=_Tty("x\n"), stdout=out, now=NOW) == 1
        assert '"code": "bad_payload"' in out.getvalue() and "To apply exactly this" not in out.getvalue()
    assert P.status(data, now=NOW) == {"state": "off"}

@needs_pty
def test_cli_terminal_approval_binds_configured_route(tmp_path):
    data = PW.make_world(tmp_path, now=NOW, records=[MEET] + RELATED)
    rc, out = run_pty(["--data-dir", str(data), "proactive", "enable"], answer=None, tmp_path=tmp_path)
    assert rc == 0 and "http://127.0.0.1:19431/v1/chat/completions (example-local)" in out, out
    assert P.load(data)["model"] == W.MODEL


@pytest.mark.parametrize("invalid", [None, {"local_only": False}, {"local_only": 2}, {"model": ""},
    {"model": "a\nb"}, {"port": True}, {"port": 0}, {"port": 65536}, {"host": "example.invalid"},
    {"proxy": True}, {"fallback": []}, {"token": "unused"}])
def test_no_implicit_model_or_forwarding(tmp_path, invalid):
    data = _new_user(tmp_path)
    if invalid is None:
        (data / PL.FILE).unlink()
    else:
        C.write_private_json(data, PL.FILE, dict(W.MODEL, **invalid))
    before = _tree(data)
    assert not _state(data)["can_enable"]
    assert _review(data) == {"ok": False, "code": "local_model_required"}
    assert before == _tree(data)


def test_changed_route_invalidates_review_and_inflight_work_not_off(tmp_path):
    data = _new_user(tmp_path)
    rv = _review(data)
    C.write_private_json(data, PL.FILE, dict(W.MODEL, port=19432))
    assert _apply(data, rv) == {"ok": False, "code": "review_stale"}
    assert not (data / "missions").exists()
    assert _apply(data, _review(data))["ok"]

    def swap(*args):
        C.write_private_json(data, PL.FILE, W.MODEL)
        return {"action": 2}
    model = PW.ScriptedModel(swap)
    result = worker.run(data, now=NOW, prep_model=model)
    assert len(model.requests) == 1 and result["proactive"]["state"] == "gated"
    assert not P.previews(data, now=NOW)
    assert _state(data)["reason"] == "local_model_required"
    review = _review(data, "disable")
    (data / PL.FILE).unlink()
    assert _apply(data, review, action="disable")["state"] == "off"


def test_duplicate_keys_and_symlinks_do_not_select_a_model(tmp_path):
    data = _new_user(tmp_path)
    path = data / PL.FILE
    path.write_text('{"port":19432,"port":19431,"model":"sample","local_only":true}')
    assert PL.configured(data) is None
    if sys.platform != "win32":
        path.unlink()
        C.write_private_json(data, "other.json", W.MODEL)
        path.symlink_to(data / "other.json")
        assert PL.configured(data) is None


def test_model_cannot_choose_another_kind_or_a_record_outside_the_input(tmp_path):
    data = PW.make_world(tmp_path, now=NOW, records=[MEET] + RELATED)
    for action, code in ((1, "action_not_allowed"), (3, "action_not_allowed"), (2, "records_invalid")):
        PW.consent(data, now=NOW)
        model = PW.ScriptedModel({"choice": [{"action": action}], "brief": [{"known": [999]}]})
        out = worker.run(data, now=NOW, prep_model=model)["proactive"]
        assert out["refused"] == {code: 1} and out["tool_calls"] == 0 and not P.previews(data, now=NOW)


def test_local_only_and_unknown_records_never_go_to_model(tmp_path):
    hidden = [dict(r, local_only=True, ref="hidden:" + r["ref"]) for r in [MEET] + RELATED]
    data = PW.make_world(tmp_path, now=NOW, records=[MEET] + hidden)
    PW.consent(data, now=NOW)
    model = PW.ScriptedModel({"choice": [{"action": 2}]})
    out = worker.run(data, now=NOW, prep_model=model)["proactive"]
    assert out["skipped"] == {"local_only": 2} and out["refused"] == {"no_evidence": 1}
    assert len(model.requests) == 1 and model.requests[0][1]["records"] == {}


def test_imports_have_no_dispatch_or_delivery_capability():
    for rel in NEW:
        tree = ast.parse((REPO / rel).read_text())
        for node in ast.walk(tree):
            if isinstance(node, (ast.ImportFrom, ast.Import)):
                modules = [alias.name for alias in node.names] + [getattr(node, "module", "") or ""]
                banned = {"tools", "sender", "imsgcore", "socket", "subprocess", "research", "requests", "httpx"}
                assert not any(banned.intersection(name.split(".")) for name in modules)
