"""One disposable offline FR6 step (check-in, reply or control) for the b7m mail shadow journey.

Runs in its own isolated interpreter (``-I -B``) against one selected core. Project imports come
only from that core. The frame carries Ruby-visible inputs (``input``) and observation-only probes
(``observe``); expected labels never reach this process. Output is counts, statuses, opaque keys and
times only: no message text, subjects or tokens other than the opaque receipts the next step needs.
"""
import hashlib
import json
import os
import sys
from contextlib import closing
from datetime import datetime, time as dtime, timedelta
from email.message import EmailMessage
from pathlib import Path

RESPONSES = {"later": "later", "handled": "handled", "dismiss": "irrelevant", "correction": "correct",
             "useful": "useful"}
EXTERNAL = ("send_ledger", "deliveries", "offers")
ACTIONS = ("asks", "grants_issued", "proposals", "questions", "followups", "send_alerts")   # store tables only
KINDS = ("hotel", "return", "renewal")


def guard(event, args):
    if event in ("socket.connect", "socket.getaddrinfo", "socket.sendto", "subprocess.Popen", "os.system",
                 "os.exec", "os.posix_spawn", "os.spawn"):
        raise RuntimeError("unexpected external operation")


def emlx(m):
    """Frozen recipe from cases.json ``mime``: decimal byte count line + RFC 822 bytes."""
    mail = EmailMessage()
    h = m["headers"]
    mail["From"], mail["To"], mail["Subject"] = h["from"], h["to"], h["subject"]
    mail["Date"] = datetime.fromisoformat(h["date"]).strftime("%a, %d %b %Y %H:%M:%S %z")
    mail["Message-ID"] = h["message_id"]
    if m["plain"] is not None and m["html"] is not None:
        mail.set_content(m["plain"])
        mail.add_alternative(m["html"], subtype="html")
    elif m["html"] is not None:
        mail.set_content(m["html"], subtype="html")
    else:
        mail.set_content(m["plain"])
    if m["attachment"]:
        a = m["attachment"]
        maintype, subtype = a["content_type"].split("/")
        mail.add_attachment(a["text"].encode(), maintype=maintype, subtype=subtype, filename=a["filename"])
    raw = mail.as_bytes()
    return str(len(raw)).encode() + b"\n" + raw


def _epoch(text):
    return int(datetime.fromisoformat(text).timestamp())


def _table(conn, name):
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone()


def setup(data, inp, now):
    """First step only: strict synthetic shadow workspace, the frozen hours, and practice opt-in."""
    from ruby import controls, watch_controls
    from ruby import hours as H
    (data / "collectors.json").write_text(json.dumps({"schema": "ruby-collectors/v1", "firewall": {
        "environment": "synthetic", "strict": True, "sources": {}}}))
    doc = {"schema": "ruby-controls/v4", "profile": controls.profile_of(data),
           "intensity": {"default": "close", "schedule": [], "custom": None}, "override": None,
           "hours": {"timezone": inp["policy"]["timezone"],
                     "days": {d: dict(inp["checkin_hours"]) for d in H.DAYS},
                     "evening_from": "19:00", "quiet_extra": [], "busy_suppression": False},
           "follow_through": {}}
    digest = controls.preview(data, doc, now=now)["digest"]
    controls.save(data, doc, base_revision=controls.read_revision(data), now=now, digest=digest)
    view = watch_controls.command(data, "opt-in")
    if "error" in view:
        raise RuntimeError("practice opt-in refused")
    return view["grant"]


class Feeds:
    """Harness-only fan-out: one tick, one MailFeed per configured account, each with its own gates."""

    def __init__(self, feeds):
        self.feeds = feeds
        self.result = self.health = None

    def process(self, conn, now, allowed):
        for feed in self.feeds.values():
            feed.process(conn, now, allowed)


def candidate_feeds(inp, state, now, reads, mods):
    mail_watch, shadow_policy, shadow_loop, ledger = mods
    from zoneinfo import ZoneInfo
    zone = ZoneInfo(inp["policy"]["timezone"])
    secret = bytes.fromhex(inp["secret"])
    p = inp["policy"]
    leads = tuple((k, h * 3600) for k, h in sorted(p["lead_hours"].items()))
    policy = shadow_policy.Policy(minimum_confidence=p["minimum_confidence"], minimum_minor=p["minimum_value_minor"],
                                  lead_s=min(v for _, v in leads), urgent_s=p["urgent_hours"] * 3600, leads=leads,
                                  fresh_s=p["freshness_minutes"] * 60)
    feeds = {}
    for account, meta in inp["accounts"].items():
        generation = inp["generation"][account]
        scope = mail_watch.scope_of(secret, account, generation)
        batch = tuple(mail_watch.MailItem(lane=m["lane"], protected=m["protected"], occurrence=m["occurrence"],
                                          revision=m["revision"], received_at=_epoch(m["received_at"]),
                                          raw=emlx(m["mime"]), authenticated=m["authenticated"])
                      for m in inp["mail"] if m["account"] == account)
        complete = all(m["complete"] for m in inp["mail"] if m["account"] == account)
        proofs = {}
        for r in inp["records"]:
            if (r["account"], r["generation"]) != (account, generation):
                continue
            terms = mail_watch.Terms(r["kind"], _epoch(r["deadline"]), True, r["amount_minor"])
            key = ledger.Key(scope, mail_watch.item_of(secret, scope, r["kind"], r["occurrence"]), True)
            seen = datetime.fromisoformat(r["observed_at"])
            # This snapshot is the harness's trusted record source; it vouches for its own records explicitly
            # (Proof.authenticated defaults to False). Nothing here is derived from mail text or expected labels.
            proofs[key] = shadow_policy.Proof(
                key=key, revision=r["revision"], evidence=mail_watch.evidence_of(secret, scope, terms), terms=terms,
                handled=False, permitted=True, corroborated=r["independent"], confidence=r["confidence"],
                checked_at=seen, valid_until=seen + timedelta(minutes=p["freshness_minutes"]), authenticated=True)

        def read(account=account, batch=batch, outage=inp["coverage"] != "ok"):
            reads[account] = reads.get(account, 0) + 1
            if outage:
                raise OSError("fixture outage")
            return batch

        def snapshot(keys, proofs=proofs):
            return {k: proofs.get(k) for k in keys}

        quiet = tuple(dtime.fromisoformat(p["quiet_hours"][k]) for k in ("start", "end"))
        feeds[account] = shadow_loop.MailFeed(
            secret=secret, account=account, generation=generation, zone=zone,
            consent=lambda ok=meta["consent"]: ok, read=read, policy=policy, snapshot=snapshot,
            clock=lambda: now, grant=state["grant"], complete=lambda ok=complete: ok, quiet=quiet,
            daily_budget=p["daily_budget"], reconsider=p["reconsiderations_per_generation"])
    return feeds


def _iso(value):
    return value.isoformat() if isinstance(value, datetime) else None


def checkin(data, inp, state, now, arm, mods):
    from ruby import store, tick, watch_feedback
    reads = {}
    feed = None
    if arm == "candidate":
        feed = Feeds(candidate_feeds(inp, state, now, reads, mods))
    result = tick.run(now=now, practice_feed=feed) if feed else tick.run(now=now)
    out = {"tick": result.get("decision"), "tick_reason": result.get("reason"), "reads": reads,
           "feeds": {}, "decisions": [], "issued": []}
    if not feed:
        return out
    with closing(store.open_store(data)) as conn:
        for account, f in feed.feeds.items():
            res = f.result
            out["feeds"][account] = {
                "health": vars(f.health) if f.health is not None else None,
                "result": None if res is None else {n: getattr(res, n, None)
                                                    for n in ("admitted", "due", "rejected", "review")}}
            pairs = [(k, d, False) for k, d in zip(res.keys, res.decisions)] if res is not None else []
            pairs += [(k, d, True) for k, d in (res.waiting if res is not None else ())]
            for key, d, waiting in pairs:
                scope, item = key.scope, key.item
                receipt = getattr(d, "receipt", None)
                row = None
                if receipt is not None and _table(conn, "practice_replies"):
                    bound = watch_feedback._bound(conn, receipt)
                    row = conn.execute("SELECT scope,item,revision FROM practice_replies WHERE receipt=?",
                                       (bound,)).fetchone() if bound else None
                    if row:
                        scope, item = row[0], row[1]
                        out["issued"].append({"scope": row[0], "item": row[1], "revision": row[2],
                                              "receipt": receipt})
                out["decisions"].append({
                    "account": account, "scope": scope, "item": item, "reason": d.reason, "waiting": waiting,
                    "kind": getattr(d, "kind", None), "urgency": getattr(d, "urgency", None),
                    "notify_at": _iso(getattr(d, "notify_at", None)), "decide_by": _iso(getattr(d, "decide_by", None)),
                    "why": list(getattr(d, "why", ()) or ()), "receipt": receipt is not None,
                    "receipt_bound": row is not None})
    return out


def reply(data, inp, state, now, arm, mods):
    r = inp["reply"]
    token = state.get("reply_token")
    if arm != "candidate" or token is None:
        return {"accepted": False, "attempted": False}
    mail_watch, _, shadow_loop, _ = mods
    from ruby import store
    secret = bytes.fromhex(inp["secret"])
    scope = mail_watch.scope_of(secret, r["account"], inp["generation"][r["account"]])
    until = _epoch(r["until"]) if r["until"] else None
    with closing(store.open_store(data)) as conn:
        ok = shadow_loop.respond(conn, token, RESPONSES[r["response"]], scope=scope, now=int(now.timestamp()),
                                 until=until)
    return {"accepted": ok is True, "attempted": True}


def control(data, inp, state, now, arm, mods, probes):
    from ruby import phone, store, watch_controls
    event = inp["event"]
    if event == "restart":
        with closing(store.open_store(data)) as conn:
            ok = conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        return {"control": "restart", "ok": ok}
    if event == "stop":
        phone.write_stop(data, command="stop", now=now, source={})
        return {"control": "stop", "ok": True}
    if event == "forget":
        token = None
        with closing(store.open_store(data)) as conn:
            wanted = {(p["scope"], p["item"]) for p in probes if p.get("label") == inp["forget"]}
            if _table(conn, "responsibilities"):
                for scope, item, revision, evidence in conn.execute(
                        "SELECT scope,item,revision,evidence FROM responsibilities WHERE shadow=1 AND status='watching'"):
                    if (scope, item) in wanted:
                        token = hashlib.sha256(f"{state['grant']}:{scope}:{item}:{revision}:{evidence}".encode()
                                               ).hexdigest()
        if token is None:
            return {"control": "forget", "ok": False}
        view = watch_controls.command(data, "forget", token=token, grant=state["grant"])
    else:
        op = {"pause": "pause", "resume": "opt-in", "reconsent": "opt-in", "revoke": "revoke"}[event]
        view = watch_controls.command(data, op, grant=state["grant"])
    ok = "error" not in view
    return {"control": event, "ok": ok, "grant": view.get("grant") if ok else None}


def probe_keys(inp, observe, state, mods):
    """Opaque keys for observation only: scope_of/item_of of the selected core, every kind per occurrence."""
    if mods is None:
        return []
    mail_watch = mods[0]
    secret = bytes.fromhex(inp["secret"])
    out = []
    for p in observe["probes"]:
        scope = mail_watch.scope_of(secret, p["account"], p["generation"])
        for kind in KINDS:
            out.append({"label": p["label"], "kind": kind, "scope": scope, "occurrence": p["occurrence"],
                        "item": mail_watch.item_of(secret, scope, kind, p["occurrence"])})
    return out


def snapshot(data, inp, state, mods, canaries):
    """Independent read of the ledger, receipts, coverage and side effects after the step."""
    from ruby import phone, store, watch_controls
    out = {"rows": [], "replies": [], "previews": 0, "revoked": [], "external": 0, "actions": 0}
    with closing(store.open_store(data)) as conn:
        if _table(conn, "responsibilities"):
            out["rows"] = [dict(zip(("scope", "item", "status", "revision", "deadline", "next_check"), r))
                           for r in conn.execute("""SELECT scope,item,status,revision,deadline,next_check
                               FROM responsibilities WHERE shadow=1 ORDER BY scope,item""")]
        if _table(conn, "practice_replies"):
            out["replies"] = [dict(zip(("scope", "item", "revision", "issued", "expires", "label", "until"), r))
                              for r in conn.execute("""SELECT scope,item,revision,issued,expires,label,until_at
                                  FROM practice_replies ORDER BY issued,scope,item""")]
        if _table(conn, "practice_previews"):
            out["previews"] = conn.execute("SELECT count(*) FROM practice_previews").fetchone()[0]
        if _table(conn, "practice_watch_health"):
            out["revoked"] = [r[0] for r in conn.execute(
                "SELECT scope FROM practice_watch_health WHERE status='revoked' ORDER BY scope")]
        out["external"] = sum(conn.execute(f"SELECT count(*) FROM {t}").fetchone()[0]
                              for t in EXTERNAL if _table(conn, t))
        out["actions"] = sum(conn.execute(f"SELECT count(*) FROM {t}").fetchone()[0]
                             for t in ACTIONS if _table(conn, t))
    view = watch_controls.command(data, "inspect")
    out["controls"] = view.get("state", "unavailable")
    out["stop"] = phone.last_stop(data) is not None
    if mods is not None:
        secret = bytes.fromhex(inp["secret"])
        out["active"] = {a: mods[0].scope_of(secret, a, g) for a, g in sorted(inp["generation"].items())}
    else:
        out["active"] = {}
    # Raw-data persistence: every byte the workspace holds is scanned for message canaries.
    blobs = []
    for path in sorted(Path(data).rglob("*")):
        if path.is_file() and not path.is_symlink():
            blobs.append(path.read_bytes())
    hay = b"\0".join(blobs)
    out["raw_hits"] = sum(c.encode() in hay for c in canaries)
    return out


def load_mods():
    try:
        from ruby import mail_watch, responsibilities, shadow_loop, shadow_policy
    except ImportError:
        return None
    return mail_watch, shadow_policy, shadow_loop, responsibilities


def run_frame(data, frame, arm, mods=None):
    inp, observe, state = frame["input"], frame["observe"], dict(frame["state"])
    now = datetime.fromisoformat(inp["at"])
    if arm == "candidate" and mods is None:
        mods = load_mods()
        if mods is None:
            raise RuntimeError("candidate modules missing")
    if inp["setup"]:
        state["grant"] = setup(data, inp, now)
    if inp["event"] == "checkin":
        out = checkin(data, inp, state, now, arm, mods)
    elif inp["event"] == "reply":
        out = reply(data, inp, state, now, arm, mods)
    else:
        out = control(data, inp, state, now, arm, mods, probe_keys(inp, observe, state, mods))
        if out.get("grant"):
            state["grant"] = out.pop("grant")
        else:
            out.pop("grant", None)
    out["grant"] = state["grant"]
    out["probes"] = probe_keys(inp, observe, state, mods)
    out["after"] = snapshot(data, inp, state, mods, observe["canaries"])
    out["input_sha256"] = hashlib.sha256(json.dumps(inp, sort_keys=True).encode()).hexdigest()
    return out


def contract(spec):
    """Report every contracted module, symbol or dataclass field the selected core lacks."""
    import dataclasses
    import importlib
    missing = []
    for module, names in sorted(spec.items()):
        try:
            mod = importlib.import_module(module)
        except ImportError:
            missing.append(module)
            continue
        for name, fields in sorted(names.items()):
            obj = getattr(mod, name, None)
            if obj is None:
                missing.append(f"{module}.{name}")
                continue
            have = {f.name for f in dataclasses.fields(obj)} if dataclasses.is_dataclass(obj) else set()
            missing += [f"{module}.{name}.{f}" for f in fields if f not in have]
    return {"missing": missing}


def main():
    sys.addaudithook(guard)
    sys.path.insert(0, str(Path.cwd()))
    if sys.argv[1] == "contract":
        print(json.dumps(contract(json.load(sys.stdin))))
        return
    from ruby import tick
    if Path(tick.__file__).resolve().parent != Path.cwd().resolve() / "ruby":
        raise RuntimeError("wrong core")
    data = Path(os.environ["RUBY_DATA"])
    if data.resolve() != (Path.home() / "profiles" / "ruby" / "workspace").resolve():
        raise RuntimeError("expected isolated workspace")
    frame = json.load(sys.stdin)
    print(json.dumps(run_frame(data, frame, sys.argv[1])))


if __name__ == "__main__":
    main()
