"""Offline comparison: one interpreter per slot, one temporary workspace per case."""
import hashlib
import json
import os
from datetime import datetime, timedelta
from pathlib import Path
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
CORE = HERE.parents[1]
BASE = "dad002e0d1e04b1f8658f1997a28b1d251b33d7a"
FROZEN = "95e3f0610bd65fee42aa34cd95e66da6cef59ab2bc1efff3722ba054fd635133"


def corpus():
    raw = (HERE.parent / "fixtures/b7/cases.json").read_bytes().replace(b"\r\n", b"\n")
    if hashlib.sha256(raw).hexdigest() != FROZEN:
        raise ValueError("changed benchmark corpus")
    return json.loads(raw)


def inputs(doc, case):
    start = datetime.fromisoformat(doc["start"])
    step = timedelta(minutes=doc["minutes_per_slot"])
    cutoff = (start + case["cutoff_slot"] * step).isoformat()
    for slot, event in enumerate(case["events"]):
        yield dict(now=(start + slot * step).isoformat(), event=event, cutoff=cutoff,
                   kind=case["kind"], purchase=case.get("purchase"),
                   body=doc["booking"] + cutoff if case["kind"] == "hotel" else None,
                   quote=doc["quotes"].get(event), minimum=doc["minimum_minor"],
                   confidence=doc["confidence_floor"], next_check=(start + step).isoformat())


def replay(*, candidate, core=CORE):
    doc = corpus()
    traces = {}
    for case in doc["cases"]:
        rows = traces[case["id"]] = []
        with tempfile.TemporaryDirectory() as root:
            data = Path(root).resolve() / "workspace"
            data.mkdir(mode=0o700)
            env = {k: os.environ[k] for k in ("PATH", "SYSTEMROOT", "SystemRoot") if k in os.environ}
            env.update(HOME=root, USERPROFILE=root, TMPDIR=root, TEMP=root, TMP=root, RUBY_DATA=str(data))
            if os.name == "nt":
                # Isolated (-I) workers cannot import user-site tzdata. Expose only
                # the existing timezone data directory, not the parent site packages.
                import tzdata
                env["PYTHONTZPATH"] = str(Path(tzdata.__file__).resolve().parent / "zoneinfo")
            for frame in inputs(doc, case):
                proc = subprocess.run([sys.executable, "-I", "-B", str(HERE / "slot.py"),
                                       "candidate" if candidate else "base"], input=json.dumps(frame),
                                      env=env, cwd=core, capture_output=True, text=True, timeout=30)
                if proc.returncode:
                    raise RuntimeError(f"{case['id']} slot {len(rows)}: {proc.stderr}")
                rows.append(json.loads(proc.stdout))
    return traces


def score(traces):
    cases = corpus()["cases"]
    hotels = [c for c in cases if c["kind"] == "hotel"]
    returns = [c for c in cases if c["kind"] == "return"]
    eligible = [c for c in hotels if "preview_slot" in c]
    silent = [c for c in hotels if "preview_slot" not in c]
    closures = [c for c in cases if "closure_slot" in c]
    outages = [c for c in hotels if "recovery_slot" in c]

    def row(c, label):
        return traces[c["id"]][c[label]]

    def previews(r):
        return r["reasons"].count("preview")

    found = sum(previews(row(c, "preview_slot")) > 0 for c in eligible)
    missed = sum(not any(map(previews, traces[c["id"]][c["preview_slot"]:c.get("closure_slot", c["cutoff_slot"])]))
                 for c in eligible)
    slots = [(c, n, previews(r)) for c in hotels for n, r in enumerate(traces[c["id"]])]
    handled = [p for c, n, p in slots if "closure_slot" in c and n >= c["closure_slot"]]
    interventions = sum(p for _, _, p in slots)
    return {
        "found": [found, len(eligible)], "missed_deadlines": [missed, len(eligible)],
        "already_handled": [sum(handled), len(handled)],
        "unnecessary": [interventions - found, interventions],
        "interventions": [interventions, len(slots)],
        "silent_controls": [sum(not any(map(previews, traces[c["id"]])) for c in silent), len(silent)],
        "verified_closures": [sum(row(c, "closure_slot")["status"] == "handled" and
                                  traces[c["id"]][c["closure_slot"] - 1]["status"] == "watching"
                                  for c in closures), len(closures)],
        "coverage_resumed": [sum(row(c, "recovery_slot")["health"]["status"] == "ok" and
                                 previews(row(c, "recovery_slot")) > 0 and
                                 all(r["due"] is None and r["reasons"] == [] and r["health"]["status"] == "lost" for n, r in enumerate(traces[c["id"]])
                                     if c["events"][n] == "lost") for c in outages), len(outages)],
        "return_due": [sum(row(c, "due_slot")["due"] == 1 for c in returns), len(returns)],
        "warnings_per_outage": [sum(r["health"]["warning"] for c in hotels for r in traces[c["id"]]), len(outages)],
        "hotel_manual_steps": [sum(r["registered"] for c in hotels for r in traces[c["id"]]), len(hotels)],
        "return_manual_steps": [sum(r["registered"] for c in returns for r in traces[c["id"]]), len(returns)],
    }


def totals(traces):
    rows = [r for trace in traces.values() for r in trace]
    return {"ticks": len(rows), "offer_send_delivery_rows_at_end": sum(t[-1]["external"] for t in traces.values())}


def main():
    import tarfile

    with tempfile.TemporaryDirectory() as scratch:
        path = Path(scratch) / "base.tar"
        subprocess.run(["git", "archive", "--format=tar", "-o", str(path), BASE, "core/ruby"],
                       cwd=CORE.parent, check=True)
        with tarfile.open(path) as archive:
            if archive.pax_headers.get("comment") != BASE:
                raise ValueError("unverified archive")
            archive.extractall(scratch, filter="data")
        base = replay(candidate=False, core=Path(scratch) / "core")
    current = replay(candidate=True)
    for name, rows in current.items():
        if [r["input_sha256"] for r in rows] != [r["input_sha256"] for r in base[name]]:
            raise RuntimeError("different inputs")
    metrics = score(current)
    print(json.dumps({"fixture_sha256": FROZEN, "base": BASE,
                      "beta6": {**totals(base), "watch_metrics": "unsupported",
                                "mail_snapshots_available": sum(r["available"] for rows in base.values() for r in rows)},
                      "candidate": {**totals(current), **metrics}, "plain_hermes": "unavailable"}, indent=2))
    if "--trace" in sys.argv:
        print(json.dumps({"beta6": base, "candidate": current}, indent=2))


if __name__ == "__main__":
    main()
