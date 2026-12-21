"""FR6 qualification replay: every frozen b7m step through the real tick, one interpreter per step.

Usage (from the work-order root): ``sh run tests/benchmark_b7m/run.py [--trace]``.
Arms: ``base`` = the pinned pre-loop Beta 7 core (git archive of BASE), ``candidate`` = this core. Both arms
receive byte-identical Ruby-visible inputs per step (asserted by sha). Frames are built from case
inputs only; ``expect``/``truth``/``class``/``note`` never reach a slot. Scoring (score.py) runs after
execution on the collected observations. Exit: 0 every frozen check passes, 1 scored with failures,
2 candidate modules pending (base arm still scored), 3 harness error.
"""
from collections import defaultdict
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
CORE = HERE.parents[1]
sys.path.insert(0, str(HERE))
import score  # noqa: E402

BASE = "f6df3f32c5ddde4cd796c19c8fbe434f6e00c069"
FROZEN = "62df610eb57dd155af7d5a6c430d8664f795a6f1ebec9c206455981d7b735ce8"
URGENT_HOURS = 24   # harness choice: the frozen policy does not define urgency, and it is not scored
# Harness choice: the user's check-in window must contain every frozen check-in (the earliest is 07:00
# local). Quiet hours and the daily budget are surfacing rules from the frozen policy, passed to the feed.
CHECKIN_HOURS = {"start": "06:00", "end": "23:00"}
CONTRACT = {
    "ruby.mail_watch": {"MailItem": ("lane", "protected", "occurrence", "revision", "received_at", "raw",
                                     "authenticated"),
                        "Terms": ("kind", "deadline", "exact", "value_minor"),
                        "scope_of": (), "item_of": (), "evidence_of": (), "discover": (), "corroborate": ()},
    "ruby.shadow_policy": {"Policy": ("minimum_confidence", "minimum_minor", "lead_s", "urgent_s", "leads", "fresh_s"),
                           "Proof": ("key", "revision", "evidence", "terms", "handled", "permitted", "corroborated",
                                     "confidence", "checked_at", "valid_until"),
                           "Choice": ("reason", "kind", "notify_at", "decide_by", "receipt"), "assess": ()},
    "ruby.shadow_loop": {"MailFeed": ("secret", "account", "generation", "zone", "consent", "read", "policy",
                                      "snapshot", "clock", "verified_at", "grant", "revoke", "complete", "quiet",
                                      "daily_budget", "reconsider"),
                         "Counts": ("admitted", "due", "rejected", "review", "decisions", "keys", "waiting"),
                         "respond": ()},
}


def corpus():
    raw = (HERE / "cases.json").read_bytes()
    if hashlib.sha256(raw).hexdigest() != FROZEN:
        raise ValueError("changed b7m corpus")
    return json.loads(raw)


def account_of(scope):
    account, _, epoch = scope.partition("#epoch")
    return account, int(epoch or 1)


def secret_of(case):
    return hashlib.sha256(b"b7m-fictional-secret:" + case["id"].encode()).hexdigest()


def _canaries(case):
    out = set()
    for m in case["messages"]:
        if len(m["headers"]["subject"]) >= 8:
            out.add(m["headers"]["subject"])
        for text in (m["plain"], m["html"]):
            flat = " ".join(re.sub(r"<[^>]+>", " ", text or "").split())
            if len(flat) >= 24:
                out.add(flat[:40])
    return sorted(out)


def frames(case, policy):
    """Ruby-visible inputs per step plus observation-only probes. Labels are never read here."""
    items = case["items"]
    msgs = {m["id"]: m for m in case["messages"]}
    recs = {r["id"]: r for r in case["records"]}
    accounts = sorted({m["account"] for m in case["messages"]} | {account_of(v["scope"])[0] for v in items.values()})
    consent = {a: all(m["meta"]["consent"] is True for m in case["messages"] if m["account"] == a) for a in accounts}
    generation = {a: 1 for a in accounts}
    policy = {**policy, "urgent_hours": URGENT_HOURS}

    def where(r):
        return account_of(items[r["item"]]["scope"])

    def mail(m):
        meta, account = m["meta"], m["account"]
        match = sorted((r for r in case["records"] if m["id"] in r["matches"]
                        and where(r) == (account, generation[account])), key=lambda r: r["id"])
        return {"account": account, "occurrence": match[0]["item"] if match else m["headers"]["message_id"],
                "revision": match[0]["revision"] if match else 1, "received_at": meta["received_at"],
                "lane": meta["lane"], "protected": meta["protected"], "authenticated": meta["authenticated"],
                "complete": meta["complete"], "mime": {k: m[k] for k in ("headers", "html", "plain", "attachment")}}

    def record(ref):
        r = recs[ref["id"]]
        account, gen = where(r)
        return {"account": account, "generation": gen, "occurrence": r["item"], "kind": r["kind"],
                "revision": r["revision"], "deadline": r["deadline"], "confidence": r["confidence"],
                "amount_minor": r["amount_minor"], "independent": r["independent"], "observed_at": ref["observed_at"]}

    probes = []
    for label, item in sorted(items.items()):
        account, gen = account_of(item["scope"])
        occurrences = {label} | {m["headers"]["message_id"] for m in case["messages"]
                                 if m["truth"].get("item") == label}
        probes += [{"label": label, "account": account, "generation": gen, "occurrence": o} for o in sorted(occurrences)]
    observe = {"probes": probes, "canaries": _canaries(case)}
    for n, step in enumerate(case["timeline"]):
        event = step["event"]
        if event == "reconsent":
            generation[step["scope"]] += 1
        inp = {"case": case["id"], "step": n, "at": step["at"], "event": event, "setup": n == 0,
               "checkin_hours": CHECKIN_HOURS,
               "secret": secret_of(case), "policy": policy, "generation": dict(generation),
               "accounts": {a: {"consent": consent[a]} for a in accounts}}
        if event == "checkin":
            inp.update(coverage=step["coverage"], mail=[mail(msgs[i]) for i in step["mail"]],
                       records=[record(r) for r in step["records"]])
        elif event == "reply":
            inp["reply"] = {"account": step["scope"], "item": step["item"], "receipt": step["receipt"],
                            "response": step["response"], "until": step["until"]}
        elif event in ("revoke", "reconsent"):
            inp["account"] = step["scope"]
        elif event == "forget":
            inp["forget"] = step["item"]
        yield {"input": inp, "observe": observe}


def _env(root, data):
    env = {k: os.environ[k] for k in ("PATH", "SYSTEMROOT", "SystemRoot") if k in os.environ}
    env.update(HOME=root, USERPROFILE=root, TMPDIR=root, TEMP=root, TMP=root, RUBY_DATA=str(data),
               RUBY_NO_NETWORK="1")
    return env


def _slot(args, frame, env, core):
    proc = subprocess.run([sys.executable, "-I", "-B", str(HERE / "slot.py"), *args], input=json.dumps(frame),
                          env=env, cwd=core, capture_output=True, text=True, timeout=60)
    if proc.returncode:
        raise RuntimeError(f"slot {args} failed: {proc.stderr[-2000:]}")
    return json.loads(proc.stdout)


def contract_gaps(core=CORE):
    """Missing candidate modules, symbols or dataclass fields, read in an isolated interpreter."""
    with tempfile.TemporaryDirectory() as root:
        data = Path(root).resolve() / "profiles" / "ruby" / "workspace"
        data.mkdir(parents=True, mode=0o700)
        return _slot(["contract"], CONTRACT, _env(str(Path(root).resolve()), data), core)["missing"]


def replay(arm, core=CORE, cases=None):
    doc = corpus()
    traces = {}
    for case in doc["cases"]:
        if cases is not None and case["id"] not in cases:
            continue
        rows = traces[case["id"]] = []
        grant = None
        tokens = defaultdict(list)          # label -> receipts in issue order (memory only, never persisted)
        with tempfile.TemporaryDirectory() as root:
            root = Path(root).resolve()
            data = root / "profiles" / "ruby" / "workspace"
            data.mkdir(parents=True, mode=0o700)
            for parent in (data.parent, data.parent.parent):
                parent.chmod(0o700)
            env = _env(str(root), data)
            for frame in frames(case, doc["policy"]):
                token = None
                if frame["input"]["event"] == "reply":
                    r = frame["input"]["reply"]
                    issued = tokens.get(r["item"], [])
                    token = issued[r["receipt"] - 1] if len(issued) >= r["receipt"] else None
                frame["state"] = {"grant": grant, "reply_token": token}
                out = _slot([arm], frame, env, core)
                grant = out.pop("grant")
                labels = {(p["scope"], p["item"]): p["label"] for p in out["probes"]}
                for issued in out.get("issued", []):
                    tokens[labels.get((issued["scope"], issued["item"]))].append(issued.pop("receipt"))
                rows.append(out)
    return traces


def base_core(scratch):
    import tarfile
    path = Path(scratch) / "base.tar"
    subprocess.run(["git", "archive", "--format=tar", "-o", str(path), BASE, "core/ruby"], cwd=CORE.parent,
                   check=True)
    with tarfile.open(path) as archive:
        if archive.pax_headers.get("comment") != BASE:
            raise ValueError("unverified archive")
        archive.extractall(scratch, filter="data")
    core = Path(scratch) / "core"
    for name in ("mail_watch.py", "shadow_policy.py", "shadow_loop.py"):
        if (core / "ruby" / name).exists():
            raise ValueError("base arm carries candidate modules")
    return core


def main(argv=()):
    doc = corpus()
    with tempfile.TemporaryDirectory() as scratch:
        base = replay("base", core=base_core(scratch))
    gaps = contract_gaps()
    out = {"fixture_sha256": FROZEN, "base": BASE, "denominators": doc["denominators"],
           "base_arm": score.score(doc, base, frames_of(doc))}
    status = 2
    if gaps:
        out["candidate"] = {"status": "pending", "missing": gaps}
    else:
        current = replay("candidate")
        for name, rows in current.items():
            if [r["input_sha256"] for r in rows] != [r["input_sha256"] for r in base[name]]:
                raise RuntimeError(f"different inputs for {name}")
        out["identical_inputs"] = True
        out["candidate"] = score.score(doc, current, frames_of(doc))
        out["comparison"] = score.compare(out["base_arm"], out["candidate"])
        status = 0 if out["candidate"]["all_checks_pass"] else 1
        if "--trace" in argv:
            out["trace"] = current
    print(json.dumps(out, indent=1, sort_keys=True))
    return status


def frames_of(doc):
    return {c["id"]: [f["input"] for f in frames(c, doc["policy"])] for c in doc["cases"]}


if __name__ == "__main__":
    try:
        code = main(sys.argv[1:])
    except Exception as exc:  # noqa: BLE001 — a harness failure is never reported as a score
        print(json.dumps({"status": "harness_error", "error": f"{type(exc).__name__}: {exc}"[:4000]}))
        code = 3
    sys.exit(code)
