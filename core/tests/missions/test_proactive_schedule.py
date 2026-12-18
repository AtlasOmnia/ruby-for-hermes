"""Synthetic local brief via the stock no-agent scheduler. No network or installed profile."""
import json
from datetime import timedelta

from test_runtime_scheduler import Sched, control, daytime_slot, make_home, needs_hermes
from ruby.missions import configuration as C


@needs_hermes
def test_stock_scheduler_runs_only_with_consent(tmp_path):
    home = make_home(tmp_path)
    data = home / "workspace"
    C.write_private_json(data, "proactive-model.json", {"model": "example-local", "port": 19431, "local_only": True})
    rc, review = control(data, "proactive_review", {"action": "enable"})
    assert rc == 0 and review["ok"], review
    from proactive_world import put_snapshot
    from ruby.missions import proactive as P
    s = Sched(home, tmp_path)
    assert s("status")["state"] == "absent"
    rc, result = control(data, "proactive_apply", {"action": "enable", "stamp": review["stamp"],
                                                    "ack_missions": True, "ack_stop": False})
    assert rc == 0 and result["state"] == "on", result
    assert s("status")["state"] == "absent"
    slot = daytime_slot()
    put_snapshot(data, now=slot - timedelta(minutes=3), records=[
        {"source": "calendar", "lane": "personal", "ref": "cal:a", "title": "Garden meeting",
         "start": (slot + timedelta(hours=2)).isoformat()},
        {"source": "todoist", "lane": "personal", "ref": "td:a", "title": "Garden notes"}])
    # Replace only transport in the disposable copy. The stock job, entry, worker and parser run unchanged.
    with (home / "scripts/ruby/local_transport.py").open("a", encoding="utf-8") as f:
        f.write('''
def request(method, port, path, body, *args, **kwargs):
    import json
    req = json.loads(body)
    assert (method, port, path, req["model"]) == ("POST", 19431, "/v1/chat/completions", "example-local")
    user = json.loads(req["messages"][1]["content"])
    answer = {"action": 2} if "actions" in user else {"known": [1], "questions": [], "missing": []}
    return 200, json.dumps({"model": req["model"], "choices": [{"finish_reason": "stop",
        "message": {"role": "assistant", "content": json.dumps(answer)}}]}).encode()
''')
    jid = s("enable")["job_id"]
    s("set_next", id=jid, at=slot.isoformat())
    out = s.fire(jid)
    assert out["ok"] and "1 proactive preparation preview" in json.dumps(out), out
    assert "Garden" not in json.dumps(out)
    assert P.previews(data, now=slot)[0]["known"] == [{"source": "task", "text": "Garden notes"}]
    rc, review = control(data, "proactive_review", {"action": "disable"})
    assert rc == 0 and review["ok"]
    rc, result = control(data, "proactive_apply", {"action": "disable", "stamp": review["stamp"],
                                                    "ack_missions": False, "ack_stop": False})
    assert rc == 0 and result["state"] == "off"
    out = s.fire(jid)
    assert out["ok"] and "proactive" not in json.dumps(out) and "Garden" not in json.dumps(out)
    assert not P.previews(data, now=slot) and not (data / "missions/runtime" / P.LEDGER).exists()
