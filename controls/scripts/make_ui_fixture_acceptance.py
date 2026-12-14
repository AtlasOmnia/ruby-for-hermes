#!/usr/bin/env python3
"""Phase A UI fixture: the REAL Ruby candidate entry's ``status {"contract": "ruby-controls/v4"}`` for a synthetic
store with five delivered offers in the last 7 days (2 useful, 1 acted on, 2 no response) and three Daily Rhythm
messages. Nothing real: invented refs and texts, a disposable root outside ~/.hermes.

    python3 scripts/make_ui_fixture_acceptance.py <ruby-candidate-checkout> <synthetic-root (must not exist)>
"""
import json
import os
import subprocess
import sys
from datetime import datetime, timedelta
from pathlib import Path

cand, root = Path(sys.argv[1]).resolve(), Path(sys.argv[2])
assert not root.exists() and not str(root).startswith(str(Path.home() / ".hermes"))
here = Path(__file__).resolve().parents[1]
home = root / "profiles" / "ruby"
(home / "workspace").mkdir(parents=True)
(home / "scripts").mkdir()
subprocess.run(f"git -C '{cand}' archive HEAD ruby ruby_tick.py ruby_controls.py | tar -xf - -C '{home / 'scripts'}'",
               shell=True, check=True)
sys.path.insert(0, str(home / "scripts"))
from ruby import store  # noqa: E402

NOW = datetime.fromisoformat("2026-12-07T07:30:00-05:00")
conn = store.open_store(home / "workspace")
for i, fate in enumerate(["useful", "useful", "acted", "ignored", "ignored"]):
    at = NOW - timedelta(days=3, hours=i)
    oid = store.create_offer(conn, tag=store.next_offer_tag(conn), lane="personal", item_ref=f"todoist:{9000 + i}",
                             text="Synthetic offer", now=at, band="weekday", expires_at=at + timedelta(hours=6))
    did = store.claim_send(conn, oid, at, transport="imessage", chat_id="any;-;synthetic.user@example.invalid")
    store.finish_send(conn, oid, did, at, confirmed=True, message_id=f"G-SYN-{i}")
    if fate == "useful":
        store.set_feedback(conn, oid, "useful", at + timedelta(minutes=5), reaction="👍")
    if fate == "acted":
        conn.execute("INSERT INTO proposals(kind, action_type, level, local_date, status, origin_lane, plan, offer_id, "
                     "created_at, updated_at, executed_at) VALUES ('judge','todoist.reschedule','ask',?,'executed',"
                     "'personal','[]',?,?,?,?)", (at.date().isoformat(), oid, store.iso(at), store.iso(at),
                                                  store.iso(at + timedelta(minutes=9))))
for j, slot in enumerate(["brief", "midday", "wrap"]):
    at = NOW - timedelta(days=2, hours=j)
    conn.execute("INSERT INTO rhythm_runs(run_id, local_date, slot, day_type, mode, outcome, state, chat_id, message_id, "
                 "label, created_at) VALUES (?,?,?,'weekday','live','sent','confirmed',?,?,?,?)",
                 (f"syn-{j}", at.date().isoformat(), slot, "any;-;synthetic.user@example.invalid", f"G-R-{j}",
                  "useful" if j == 0 else None, store.iso(at)))
conn.close()
env = {"PATH": "/usr/bin:/bin", "HERMES_HOME": str(home), "RUBY_NOW": NOW.isoformat()}
r = subprocess.run([sys.executable, "-I", "-B", str(home / "scripts" / "ruby_controls.py"), "status"],
                   input='{"contract":"ruby-controls/v4"}', capture_output=True, text=True, env=env, check=True)
doc = json.loads(r.stdout)
assert doc["ok"] and doc["acceptance"]["ok"], doc.get("acceptance")
out = here / "tests" / "ui" / "fixtures" / "v4" / "status-v4-acceptance.json"
out.write_text(json.dumps(doc, indent=1, sort_keys=True) + "\n")
head = subprocess.run(["git", "-C", str(cand), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
print(json.dumps({"fixture": str(out.relative_to(here)), "ruby": head, "acceptance": doc["acceptance"]["counts"]}))
