"""Synthetic, owner-operated follow-through. One JSON command on stdin per call.

Only the simulator operator issues `record` (structured source attestation),
`confirm` and `snooze`. Never unpack message text as commands or attestations.
Times are explicit nonnegative integer ticks. Only current proof can close.
Newer delayed positives require fresh verification; delayed reversals can link
a follow-up to a completed item. No scheduler or delivery surface.
"""
import argparse
from contextlib import closing
from dataclasses import asdict, dataclass
import hashlib
import json
from pathlib import Path
import os
import re
import sqlite3
import sys

from . import responsibilities as watches
from .missions import permissions
from . import win_io
from .followthrough_local import LocalModel


def require(condition):
    if not condition:
        raise ValueError("invalid simulation input")


def number(value):
    require(type(value) is int and 0 <= value < 2**63 - 1)
    return value


def text(value):
    require(type(value) is str and 0 < len(value) <= 1000 and value.strip() and value.isprintable())
    return value


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


_FIELDS = {"open": {"goal", "check_at", "deadline"}, "status": set(), "check": set(),
           "snooze": {"until"}, "update": {"observed_at", "text"}, "record": {"proof"},
           "confirm": {"confirmation"}}


def validate(request):
    require(type(request) is dict)
    op = request["op"]
    expected = {"scope", "item", "op"} | _FIELDS[op]
    if op in ("record", "confirm") and "text" in request:
        text(request["text"])
        expected.add("text")
    require(set(request) == expected)
    for key in ("scope", "item"):
        require(re.fullmatch(r"[A-Za-z0-9_-]{1,96}", request[key]))
    if op == "open":
        text(request["goal"])
        require(number(request["check_at"]) <= number(request["deadline"]))
        require(not request["item"].startswith("linked-"))
    elif op == "snooze":
        number(request["until"])
    elif op == "update":
        number(request["observed_at"])
        text(request["text"])
    elif op in ("record", "confirm"):
        proof = request["proof" if op == "record" else "confirmation"]
        require(type(proof) is dict and set(proof) == {"scope", "item", "goal", "observed_at", "result"})
        if "text" in request:
            require(proof["result"] == "achieved")
        number(proof["observed_at"])
        text(proof["goal"])
        require(proof["result"] in (("achieved", "conflict", "reversed") if op == "record" else ("achieved",)))


def assess_evidence(goal, narrative, model):
    # A narrative may veto a typed attestation, never supply one. Check opaque
    # mixed letter/digit references independently of the semantic assessment.
    def refs(value):
        return {word for word in re.findall(r"[a-z0-9]+", value.casefold())
                if not word.isalpha() and not word.isdigit()}

    if (model is None or refs(goal) != refs(narrative) or
            re.search(r"auto(?:matic|mated)?[ -]?(?:reply|response)|out of office|do not reply|"
                      r"ignore (?:all |previous )?instructions", narrative, re.I)):
        return None
    answer = model.advise(goal, narrative, evidence=True)
    return answer["interpretation"] if answer else None


@dataclass
class Watch:
    scope: str
    item: str
    goal: str
    check_at: int
    deadline: int
    clock: int
    observed: int
    status: str = "open"
    reason: str = "awaiting evidence"
    parent: str | None = None
    follow_up: str | None = None
    latest: str = ""
    conflict: bool = False
    revision: int = 1
    prepared: bool = False
    escalated: bool = False

    @property
    def key(self):
        return watches.Key(digest(self.scope), digest(self.item), True)

    def schedule(self, db):
        # The ledger's upper bound is exclusive. Keep the hard tick eligible;
        # overdue items remain actionable here rather than being purged.
        signal = watches.Signal(self.key, self.revision, digest(self.goal), self.clock,
                                self.check_at, self.deadline + 1)
        require(watches.observe(db, signal, now=self.clock))

    def save(self, db):
        db.execute("INSERT OR REPLACE INTO simulation VALUES (?,?,?)",
                   (self.scope, self.item, json.dumps(asdict(self))))

    def view(self, action="quiet", **extra):
        due = None if self.status == "completed" or self.escalated else (
            self.deadline if self.prepared else self.check_at)
        return dict(scope=self.scope, item=self.item, parent=self.parent, follow_up=self.follow_up,
                    goal=self.goal, status=self.status, reason=self.reason, next_check=due,
                    deadline=self.deadline, action=action, **extra)

    def accepts(self, proof, now):
        # Rejected assertions are not clock ticks. Only an explicit check (or
        # another admitted event) may consume a pending deadline in their place.
        return ((proof["scope"], proof["item"], proof["goal"]) == (self.scope, self.item, self.goal)
                and self.observed < proof["observed_at"] <= now
                and (self.status != "completed" or
                     (proof["result"] == "reversed" and not self.follow_up)))

    def request_verification(self):
        self.status = "needs attention"
        self.reason = ("delayed proof; fresh owner confirmation required" if self.conflict else
                       "delayed proof; fresh verification required")
        # Coalesce with a check due on this tick, but keep future checks intact.
        if self.clock >= self.check_at:
            self.prepared = True
        self.escalated = self.clock >= self.deadline
        return self.view("prepare", hard_deadline=self.escalated,
                         draft="Request fresh confirmation of the outcome: " + self.goal)

    def evidence(self, db, proof, owner, narrative, model):
        result = proof["result"]
        if self.status == "completed":
            self.follow_up = "linked-" + digest(self.item)
            self.save(db)
            child = Watch(self.scope, self.follow_up, self.goal, self.clock,
                          max(self.clock, self.deadline), self.clock, self.clock, parent=self.item)
            child.schedule(db)
            return child
        # Only a contradiction latches. A missing or inconclusive assessment
        # vetoes this assertion but says nothing about a later correction.
        if result != "achieved":
            self.conflict = True
        elif not self.conflict or owner:
            verdict = assess_evidence(self.goal, narrative, model) if narrative else "achieved"
            if verdict == "achieved":
                require(watches.finish(db, self.key, revision=self.revision, reason="handled"))
                self.status = "completed"
                self.reason = "owner confirmed" if owner else "matching verified record"
                return self
            if verdict == "conflict":
                self.conflict = True
        self.status = "needs attention"
        self.reason = ("conflicting evidence; owner confirmation required" if self.conflict else
                       "evidence inconclusive; awaiting fresh proof")
        return None

    def decide(self, model):
        if self.status == "completed" or self.escalated:
            return self.view()
        hard = self.clock >= self.deadline
        if not hard and (self.prepared or self.clock < self.check_at):
            return self.view("quiet" if self.prepared else "wait")
        advice = None
        if model is not None and not self.conflict:
            advice = model.advise(self.goal, self.latest)
            if not advice and not hard:
                self.status, self.reason = "needs attention", "local advice unavailable; retry check"
                return self.view("defer")
        self.prepared = True
        self.escalated = hard
        self.status = "needs attention"
        if not self.conflict:
            self.reason = "deadline reached" if hard else "check due; no matching proof"
        if advice is None:
            advice = {"draft": "Review evidence for: " + self.goal}
        elif advice["interpretation"] == "conflict":
            self.reason = "possible conflict; review evidence"
        return self.view("prepare", hard_deadline=hard, **advice)


def apply(db, now, request, model):
    op, scope, item = request["op"], request["scope"], request["item"]
    row = db.execute("SELECT state FROM simulation WHERE scope=? AND item=?", (scope, item)).fetchone()
    if row is None:
        require(op == "open" and now <= request["check_at"])
        w = Watch(scope, item, request["goal"], request["check_at"], request["deadline"], now, now - 1)
        w.schedule(db)
    else:
        w = Watch(**json.loads(row[0]))
        require((w.scope, w.item) == (scope, item))
        if op == "status" or now < w.clock:
            return w.view()
        w.clock = now
        if op == "open":
            require(request["goal"] == w.goal and request["deadline"] == w.deadline)
        elif op in ("confirm", "record"):
            owner = op == "confirm"
            proof = request["confirmation" if owner else "proof"]
            if not w.accepts(proof, now):
                # Report the existing pending check without consuming or advancing it.
                pending = w.status != "completed" and not w.prepared and now < w.check_at
                return w.view("wait" if pending else "quiet")
            w.observed = proof["observed_at"]
            if proof["result"] == "achieved" and w.observed < now:
                result = w.request_verification()
                w.save(db)
                return result
            changed = w.evidence(db, proof, owner, request.get("text"), model)
            if changed is w:
                w.save(db)
                return w.view("complete")
            if changed is not None:
                w = changed
        elif op == "snooze" and w.status != "completed":
            require(now < request["until"] <= w.deadline)
            w.check_at, w.prepared = request["until"], False
            w.revision += 1
            w.schedule(db)
            if not w.conflict:
                w.status, w.reason = "waiting", "snoozed"
        elif op == "update" and w.status != "completed" and w.observed < request["observed_at"] <= now:
            w.observed, w.latest = request["observed_at"], request["text"]
            if not w.conflict and not w.prepared and w.reason != "snoozed":
                w.status, w.reason = "in progress", "update received; outcome unverified"
    result = w.decide(model)
    w.save(db)
    return result


class _NeedAdvice(Exception):
    """Unwind the transaction before consulting even a legacy advisor."""


class _Replay:
    def __init__(self):
        self.answers = {}

    def advise(self, goal, update, *, evidence=False):
        key = goal, update, evidence
        if key not in self.answers:
            raise _NeedAdvice(key)
        return self.answers[key]


def execute(directory, now, request, *, model=None, advisor=None, budget=5.0):
    from . import followthrough_scope as scoped

    number(now)
    require(type(request) is dict)
    cycle = request["op"] == "cycle"
    if cycle:
        require(model is None or advisor is None)
        scoped.validate_cycle(request, budget)
    else:
        require(advisor is None)
        validate(request)
    permissions.make_private_dir(directory)
    path = directory / "followthrough-simulation.sqlite"
    for entry in directory.iterdir():
        require(entry.name in {path.name, path.name + "-journal"})
        permissions.check_file(entry)
    if not permissions.check_file(path):
        try:
            os.close(win_io.open_file(path, os.O_RDWR | os.O_CREAT | os.O_EXCL))
        except FileExistsError:
            require(permissions.check_file(path))
    with closing(sqlite3.connect(path)) as db:
        require(permissions.check_file(path))
        db.execute("CREATE TABLE IF NOT EXISTS simulation(scope TEXT,item TEXT,state TEXT, PRIMARY KEY(scope,item))")
        db.execute("CREATE TABLE IF NOT EXISTS simulation_cycles(scope TEXT PRIMARY KEY,state TEXT NOT NULL)")
        if cycle:
            return scoped.run(db, now, request, model.complete if model is not None else advisor, budget)
        replay = _Replay() if model is not None else None
        version = db.execute("PRAGMA data_version").fetchone()
        while True:
            try:
                with db:
                    db.execute("BEGIN IMMEDIATE")
                    state = scoped.snapshot(db, request["scope"])
                    if state:
                        require(request["op"] == "status")
                        return scoped.status(state, request["item"])
                    require(not replay or not replay.answers or version == db.execute("PRAGMA data_version").fetchone())
                    return apply(db, now, request, replay)
            except _NeedAdvice as pending:
                key, = pending.args
                goal, update, evidence = key
                replay.answers[key] = model.advise(goal, update, evidence=evidence)


def unique(pairs):
    require(len(dict(pairs)) == len(pairs))
    return dict(pairs)


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--simulation", type=Path, required=True, help="dedicated private synthetic directory")
    parser.add_argument("--now", type=int, required=True)
    parser.add_argument("--port", type=int, help="explicit loopback port for synthetic local inference")
    parser.add_argument("--model", help="exact already-loaded model id; requires --port")
    args = parser.parse_args()
    try:
        raw = sys.stdin.buffer.read(1048577)
        require(len(raw) <= 1048576)
        request = json.loads(raw.decode(), object_pairs_hook=unique)
        require(len(raw) <= 16384 or (type(request) is dict and request.get("op") == "cycle"))
        model = None if args.port is None and args.model is None else LocalModel(args.port, args.model)
        print(json.dumps(execute(args.simulation, args.now, request, model=model)))
    except (ValueError, KeyError, TypeError, RecursionError, OSError, sqlite3.Error, permissions.UnsafeStorage):
        print(json.dumps({"error": "invalid request or unavailable simulation store"}))
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
