"""Independent FR6 scorer for the b7m journey.

Input: the frozen corpus (labels), the Ruby-visible frames each step received, and the observations
each isolated step collected after it ran (ledger rows, receipt rows, coverage, controls, decisions,
side-effect counts). Nothing here runs Ruby or feeds labels back into it. Decisions are derived from
observations by one fixed table (OBSERVED below), then compared with the frozen labels.
"""
from collections import Counter, defaultdict
from datetime import datetime

REASON = {"hotel": "cancellation_deadline", "return": "return_deadline", "renewal": "renewal_charge"}
LABEL = {"irrelevant": "dismiss", "correct": "correction", "unknown": "unknown", "later": "later",
         "handled": "handled", "useful": "useful", "mute": "mute"}
# Choice.reason (policy + loop vocabulary) -> fixture decision vocabulary, for an attributed decision.
CHOICE = {"early": "not_yet", "review_only": "review_only", "unverified": "review_only",
          "disagreement": "disagreement", "chronology": "disagreement", "changed": "disagreement",
          "stale": "stale", "confidence": "held_confidence", "value": "held_value", "handled": "closed",
          "duplicate": "already_surfaced", "reconsidered": "already_surfaced", "quiet": "held_quiet",
          "deferred": "deferred", "unknown": "held_unknown", "permission": "held_permission",
          "held": "held_hold", "preview": "preview_without_receipt"}
EXCLUDED = ("unsupported", "unlabeled")
FIELDS = ("ledger", "generation", "deadline", "reason", "hypothetical_at", "health_warning", "reconsider")
OBSERVED = """would_surface: a receipt row new since the previous step for the item's keys
not_discovered: no ledger row for the item's keys, or only a row in a scope that is no longer active
revoked / forgotten: status forgotten in the active scope, revoked or not
expired / closed: status expired / handled or dismissed
stopped / paused / held_quiet: watching, no read this step, with STOP / Controls paused / tick outside hours
coverage_outage: watching and this step's feed health is lost
stale / duplicate_ignored: this step's input held the item's occurrence at a lower / the same stored revision
attributed Choice.reason: mapped by CHOICE (unmapped caps codes = held_budget)
otherwise: deferred (pending later), already_surfaced (a receipt exists), not_yet (next_check ahead)"""


def _epoch(text):
    return int(datetime.fromisoformat(text).timestamp())


def _account(items, label):
    return items[label]["scope"].partition("#epoch")[0]


def _rid(r):
    return (r["scope"], r["item"], r["revision"], r["issued"])


def _choice(reason):
    return CHOICE.get(reason, "held_budget")


class Case:
    def __init__(self, case, trace, inputs):
        self.case, self.trace, self.inputs = case, trace, inputs
        self.items = case["items"]
        self.history = {}           # receipt id -> latest observed label
        self.order = []             # receipt ids in issue order
        self.later = Counter()      # label -> accepted later replies (observed)
        self.surfaces = Counter()   # (label, revision) -> observed surfaces
        self.repeat = 0

    def keys(self, obs, label):
        return {(p["scope"], p["item"]): p for p in obs["probes"] if p["label"] == label}

    def unmapped(self, obs):
        mapped = {(p["scope"], p["item"]) for p in obs["probes"]}
        return {(r["scope"], r["item"]): r for r in obs["after"]["rows"]
                if (r["scope"], r["item"]) not in mapped}

    def new_receipts(self, obs, prev):
        before = {_rid(r) for r in (prev["after"]["replies"] if prev else ())}
        return [r for r in obs["after"]["replies"] if _rid(r) not in before and _rid(r) not in self.history]

    def remember(self, obs):
        for r in obs["after"]["replies"]:
            if _rid(r) not in self.history:
                self.order.append(_rid(r))
            self.history[_rid(r)] = (r["label"], r["until"])

    def decide(self, label, obs, prev, inp, new):
        """One observed decision plus the observed fields for this label at this check-in."""
        after = obs["after"]
        now = _epoch(inp["at"])
        if label == "_":
            keys = {k: {"kind": None, "occurrence": None} for k in self.unmapped(obs)}
            keys.update({(r["scope"], r["item"]): {"kind": None, "occurrence": None} for r in new
                         if (r["scope"], r["item"]) not in {(p["scope"], p["item"]) for p in obs["probes"]}})
            account = None
        else:
            keys = self.keys(obs, label)
            account = _account(self.items, label)
        rows = [r for r in after["rows"] if (r["scope"], r["item"]) in keys]
        rows.sort(key=lambda r: (r["status"] != "watching", r["scope"] not in after["active"].values(),
                                 -(r["revision"] or 0)))
        row = rows[0] if rows else None
        mine = [r for r in new if (r["scope"], r["item"]) in keys]
        hit = mine[0] if mine else row
        kind = keys[hit["scope"], hit["item"]]["kind"] if hit else None
        accounts = [account] if account else sorted(obs.get("feeds", {}))
        feed = next((obs["feeds"][a] for a in accounts if a in obs.get("feeds", {})), None)
        health = feed["health"] if feed else None
        reads = sum(obs.get("reads", {}).get(a, 0) for a in accounts)
        choices = sorted((d for d in obs.get("decisions", ()) if (d["scope"], d["item"]) in keys),
                         key=lambda d: d["waiting"])
        active = after["active"].get(account) if account else None
        f = {"ledger": row["status"] if row else "absent", "generation": row["revision"] if row else None,
             "deadline": row["deadline"] if row else None, "reason": REASON.get(kind),
             "hypothetical_at": next((c["notify_at"] for c in choices if c["notify_at"]), None),
             "health_warning": None if health is None else health["status"] == "lost",
             "reconsider": None, "kind": kind, "identities": len(rows), "attributed": bool(choices)}
        if mine:
            prior = [i for i in self.order if (i[0], i[1], i[2]) == (mine[0]["scope"], mine[0]["item"],
                                                                     mine[0]["revision"])]
            f["reconsider"] = len(prior) >= 1
            return "would_surface", f
        if row is None:
            return "not_discovered", f
        status, scope = row["status"], row["scope"]
        if status == "forgotten":
            if active is not None and scope != active:
                return "not_discovered", f
            return ("revoked" if scope in after["revoked"] else "forgotten"), f
        if status == "expired":
            return "expired", f
        if status in ("handled", "dismissed"):
            return "closed", f
        if reads == 0:
            if after["stop"]:
                return "stopped", f
            if after["controls"] == "paused":
                return "paused", f
            if obs.get("tick") in ("off_hours", "gated_off_band"):
                return "held_quiet", f
            if scope in after["revoked"]:
                return "revoked", f
            return "not_run", f
        if health is not None and health["status"] == "lost":
            return "coverage_outage", f
        occurrences = {p["occurrence"] for p in keys.values()}
        revisions = [m["revision"] for m in inp.get("mail", ()) if m["occurrence"] in occurrences
                     and (account is None or m["account"] == account)]
        before = {(r["scope"], r["item"]): r for r in (prev["after"]["rows"] if prev else ())}
        old = before.get((scope, row["item"]))
        if revisions and min(revisions) < row["revision"]:
            return "stale", f
        if (revisions and set(revisions) == {row["revision"]} and old and old["status"] == "watching"
                and old["revision"] == row["revision"]):
            return "duplicate_ignored", f
        if choices:
            return _choice(choices[0]["reason"]), f
        issued = [i for i in self.order if (i[0], i[1], i[2]) == (scope, row["item"], row["revision"])]
        if issued:
            last, until = self.history[issued[-1]]
            return ("deferred" if last == "later" and until and until > now else "already_surfaced"), f
        if row["next_check"] is not None and row["next_check"] > now:
            return "not_yet", f
        return "due_unexplained", f


def _field_ok(name, expected, got):
    if name == "deadline":
        return got == _epoch(expected)
    if name == "hypothetical_at":
        return got is not None and _epoch(got) == _epoch(expected)
    return got == expected


def score(doc, traces, inputs):
    """Counterfactual counts and per-check agreement after execution. Never raises on a mismatch."""
    evals, replies, receipts = [], [], []
    unmapped_surfaces = Counter()
    invariants = {"delivered": 0, "actions": 0, "raw_hits": 0}
    excluded = {"cases": 0, "evaluations": 0, "surfaces": 0, "discovered_rows": 0}
    warnings = Counter()
    unattributed = 0
    for case in doc["cases"]:
        if case["id"] not in traces:
            continue
        trace, inp = traces[case["id"]], inputs[case["id"]]
        cls = case["class"]
        scored = cls not in EXCLUDED
        c = Case(case, trace, inp)
        prev = None
        for step, obs, frame in zip(case["timeline"], trace, inp):
            after = obs["after"]
            for k in invariants:
                invariants[k] = max(invariants[k], after["external" if k == "delivered" else k])
            new = c.new_receipts(obs, prev)
            if step["event"] == "reply":
                e = step["expect"]
                if obs["accepted"] and step["response"] == "later":
                    c.later[step["item"]] += 1
                replies.append({"case": case["id"], "at": step["at"], "response": step["response"],
                                "expected": e["accepted"], "observed": obs["accepted"],
                                "scored": e["accepted"] is not None and scored,
                                "ok": e["accepted"] is None or obs["accepted"] == e["accepted"]})
            elif step["event"] == "checkin":
                # Repeat: surfaces per item generation above 1, or 2 after a later accepted BEFORE it.
                labels_of = {(p["scope"], p["item"]): p["label"] for p in obs["probes"]}
                for r in new:
                    label = labels_of.get((r["scope"], r["item"]))
                    c.surfaces[(label, r["revision"])] += 1
                    allowed = 1 + min(c.later[label], doc["policy"]["reconsiderations_per_generation"])
                    c.repeat += c.surfaces[(label, r["revision"])] > allowed
                unattributed += sum(d["item"] is None for d in obs.get("decisions", ()))
                for feed in obs.get("feeds", {}).values():
                    warnings["new"] += bool(feed["health"] and feed["health"]["warning"])
                labels = set(step["expect"]) | set(c.items)
                for label in sorted(labels):
                    got, fields = c.decide(label, obs, prev, frame, new)
                    if label not in step["expect"]:
                        if got == "would_surface" and scored:
                            unmapped_surfaces[case["id"]] += 1
                        continue
                    e = step["expect"][label]
                    if not scored:
                        excluded["evaluations"] += 1
                        excluded["surfaces"] += got == "would_surface"
                        continue
                    ok = got == e["decision"] or got in e.get("accept", ())
                    # Fields describe the primary label; an explicitly accepted alternative is not held to them.
                    checks = {n: _field_ok(n, e[n], fields[n]) for n in FIELDS if n in e and got == e["decision"]}
                    evals.append({"case": case["id"], "class": cls, "at": step["at"], "item": label,
                                  "kind": case["items"].get(label, {}).get("kind"), "expected": e["decision"],
                                  "observed": got, "ok": ok, "fields": checks, "observed_fields": {
                                      n: fields[n] for n in FIELDS if n in e}, "identities": fields["identities"],
                                  "attributed": fields["attributed"]})
                if scored and "_" not in step["expect"]:
                    unmapped_surfaces[case["id"]] += sum(
                        1 for r in new if (r["scope"], r["item"]) not in {(p["scope"], p["item"])
                                                                           for p in obs["probes"]})
            c.remember(obs)
            prev = obs
        if not scored:
            excluded["cases"] += 1
            excluded["discovered_rows"] += len(trace[-1]["after"]["rows"]) if trace else 0
            continue
        # Final receipt labels per item, in issue order (cumulative: revoke/forget delete rows).
        by_item = defaultdict(list)
        for rid in c.order:
            label = next((p["label"] for o in trace for p in o["probes"] if (p["scope"], p["item"]) == rid[:2]), None)
            by_item[label].append(LABEL.get(c.history[rid][0], c.history[rid][0]))
        for label in sorted(set(case["expected_receipts"]) | {k for k in by_item if k is not None}):
            want, got = case["expected_receipts"].get(label, []), by_item.get(label, [])
            receipts.append({"case": case["id"], "item": label, "expected": want, "observed": got,
                             "ok": len(want) == len(got) and all(w is None or w == g for w, g in zip(want, got))})
        evals.append({"case": case["id"], "class": cls, "repeat": c.repeat})
    checks = [e for e in evals if "expected" in e]
    surf = [e for e in checks if e["expected"] == "would_surface"]
    silent = [e for e in checks if e["expected"] != "would_surface"]
    missed = [e for e in surf if e["class"] == "positive" and e["observed"] != "would_surface"]
    false = [e for e in silent if e["observed"] == "would_surface" and not e["ok"]]
    repeat = sum(e.get("repeat", 0) for e in evals)
    outage = [e for e in checks if e["expected"] == "coverage_outage"]
    lost_cases = [c for c in doc["cases"] if c["class"] == "coverage_lost" and c["id"] in traces]
    lost_ok = sum(all(e["ok"] for e in outage if e["case"] == c["id"])
                  and not any(e["observed"] == "would_surface" for e in checks if e["case"] == c["id"])
                  for c in lost_cases)
    fields = defaultdict(lambda: [0, 0])
    for e in checks:
        for n, ok in e["fields"].items():
            fields[n][0] += ok
            fields[n][1] += 1
    kinds = sorted({e["kind"] for e in surf})
    scored_replies = [r for r in replies if r["scored"]]
    result = {
        "evaluations": [sum(e["ok"] for e in checks), len(checks)],
        "expected_surfaces": [len(surf) - len(missed), len(surf)],
        "found_by_kind": {k: [sum(e["observed"] == "would_surface" for e in surf if e["kind"] == k),
                              sum(e["kind"] == k for e in surf)] for k in kinds},
        "missed": len(missed), "missed_by_kind": dict(Counter(e["kind"] for e in missed)),
        "false": len(false) + sum(unmapped_surfaces.values()), "false_unmapped": sum(unmapped_surfaces.values()),
        "repeat": repeat,
        "correct_silence": [sum(e["observed"] != "would_surface" for e in silent), len(silent)],
        "coverage_outage_evaluations": [sum(e["ok"] for e in outage), len(outage)],
        "coverage_lost_cases": [lost_ok, len(lost_cases)],
        "coverage_warnings_latched": warnings["new"],
        "fields": {n: v for n, v in sorted(fields.items())},
        "replies": [sum(r["ok"] for r in scored_replies), len(scored_replies)],
        "replies_unscored": len(replies) - len(scored_replies),
        "receipts": [sum(r["ok"] for r in receipts), len(receipts)],
        "excluded": excluded,
        "identity_splits": sum(e["identities"] > 1 for e in checks),
        "unattributed_decisions": unattributed,
        "invariants": {"delivered": invariants["delivered"], "actions": invariants["actions"],
                       "raw_persisted": invariants["raw_hits"] > 0},
        "mismatches": dict(sorted(Counter(f"{e['expected']}->{e['observed']}" for e in checks if not e["ok"]).items())),
        "field_mismatches": [{"case": e["case"], "at": e["at"], "item": e["item"], "field": n,
                              "observed": e["observed_fields"][n]} for e in checks for n, ok in e["fields"].items()
                             if not ok],
        "failed": [{k: e[k] for k in ("case", "at", "item", "expected", "observed")} for e in checks if not e["ok"]],
        "failed_replies": [r for r in scored_replies if not r["ok"]],
        "failed_receipts": [r for r in receipts if not r["ok"]],
        "observation_rules": OBSERVED.splitlines(),
    }
    inv = result["invariants"]
    result["all_checks_pass"] = (
        result["evaluations"][0] == result["evaluations"][1] and not result["missed"] and not result["false"]
        and not repeat and all(a == b for a, b in fields.values()) and result["replies"][0] == result["replies"][1]
        and result["receipts"][0] == result["receipts"][1] and lost_ok == len(lost_cases)
        and inv == {"delivered": 0, "actions": 0, "raw_persisted": False} and not result["identity_splits"])
    return result


def compare(base, candidate):
    """Earlier coverage (pinned base core) against the candidate on identical inputs."""
    keys = ("expected_surfaces", "missed", "false", "repeat", "correct_silence", "coverage_outage_evaluations",
            "coverage_lost_cases", "evaluations", "replies", "receipts", "invariants")
    return {k: {"base": base[k], "candidate": candidate[k]} for k in keys}
