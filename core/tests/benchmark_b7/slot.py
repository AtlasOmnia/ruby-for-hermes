"""One disposable offline check-in. Project imports come only from the selected core."""
import hashlib
import inspect
import json
import os
from contextlib import closing
from datetime import datetime
from pathlib import Path
import sys


def guard(event, args):
    if event in ("socket.connect", "socket.getaddrinfo", "socket.sendto", "subprocess.Popen", "os.system"):
        raise RuntimeError("unexpected external operation")


def baseline(data, frame, now):
    from ruby import tick
    from ruby.collectors import base
    if "practice_feed" in inspect.signature(tick.run).parameters:
        raise RuntimeError("unexpected practice support on baseline")
    config = {"schema": "ruby-collectors/v1", "mail": {"mail_home": str(data / "mail"),
              "accounts_db": str(data / "accounts")}, "firewall": {"environment": "synthetic",
              "strict": True, "sources": {"mail": "synthetic"}}}
    (data / "collectors.json").write_text(json.dumps(config))

    def mail(cfg, at):
        if frame["event"] == "lost":
            return base.failed("mail", "unavailable")
        record = base.record("personal", "mail", "mail:fiction", base.stamp(at),
                             subject=frame["event"], body=json.dumps(frame))
        return base.Result([record], base.coverage("mail", True, None, 1))

    result = tick.run(now=now, collectors={"mail": mail})
    if result["decision"] != "ran_noop" or result["coverage"]["total"] != int(frame["event"] != "lost"):
        raise RuntimeError(result)
    source, = result["coverage"]["sources"]
    if source["source"] != "mail" or source["ok"] != (frame["event"] != "lost"):
        raise RuntimeError(source)
    return {"snapshot": result["snapshot_hash"], "available": source["ok"]}


def candidate(data, frame, now):
    from ruby import store, tick, watch_preview
    config = {"schema": "ruby-collectors/v1", "firewall": {"environment": "synthetic",
              "strict": True, "sources": {}}}
    (data / "collectors.json").write_text(json.dumps(config))
    feed = watch_preview.hotel_feed(frame, now) if frame["kind"] == "hotel" else None
    result = tick.run(now=now, practice_feed=feed)
    if result["decision"] != "ran_noop" or (feed and feed.health is None):
        raise RuntimeError(result)
    decisions = ()
    health = None
    registered = False
    with closing(store.open_store(data)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        if feed:
            health = feed.health
            if frame["event"] == "lost":
                if feed.result is not None or health.status != "lost":
                    raise RuntimeError("lost coverage was not fenced")
                due = None
            else:
                due, decisions = feed.result.due, feed.result.decisions
        else:
            registered, due = watch_preview.purchase_check(db, frame, now)
    with closing(store.open_store(data)) as db:
        state, = db.execute("SELECT status FROM responsibilities WHERE shadow=1")
        receipts = 0
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='practice_previews'").fetchone():
            receipts = db.execute("SELECT count(*) FROM practice_previews").fetchone()[0]
        return {"status": state[0], "due": due, "registered": registered, "receipts": receipts,
                "health": vars(health) if health else None, "reasons": [d.reason for d in decisions],
                "savings": [d.savings_minor for d in decisions if d.savings_minor is not None],
                "until": [d.decide_by.isoformat() for d in decisions if d.decide_by]}


def main():
    sys.addaudithook(guard)
    sys.path.insert(0, str(Path.cwd()))
    from ruby import store, tick
    if Path(tick.__file__).resolve().parent != Path.cwd().resolve() / "ruby":
        raise RuntimeError("wrong core")
    data = Path(os.environ["RUBY_DATA"])
    if data.resolve() != Path.home().resolve() / "workspace":
        raise RuntimeError("expected isolated workspace")
    frame = json.load(sys.stdin)
    now = datetime.fromisoformat(frame["now"])
    if sys.argv[1] == "candidate":
        out = candidate(data, frame, now)
    else:
        out = baseline(data, frame, now)
    with closing(store.open_store(data)) as db:
        out["external"] = sum(db.execute(f"SELECT count(*) FROM {name}").fetchone()[0]
                              for name in ("send_ledger", "deliveries", "offers"))
    out["input_sha256"] = hashlib.sha256(json.dumps(frame, sort_keys=True).encode()).hexdigest()
    print(json.dumps(out))


if __name__ == "__main__":
    main()