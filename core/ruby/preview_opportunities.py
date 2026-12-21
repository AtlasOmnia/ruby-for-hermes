"""Private offline opportunity review. No sender, web access, or calendar writes.

Trusted host owns a dedicated idle SQLite connection, serializes consent and
snapshot changes, increments epoch on every scope transition, and supplies
fictional JSON snapshots. Never accept the permit from content. Display the
return value in this tick only. Store suppression state, never draft messages.
"""
from dataclasses import dataclass
import hashlib
import json
import re


class Refused(ValueError):
    """No review may be shown."""


@dataclass(frozen=True)
class Permit:
    profile: str
    epoch: int
    synthetic: bool
    shadow: bool
    consent: bool


def _require(test):
    if not test:
        raise Refused("review unavailable")


def _unique(pairs):
    result = dict(pairs)
    _require(len(result) == len(pairs))
    return result


def _invalid(_):
    raise Refused("invalid number")


def decode(raw):
    _require(type(raw) is bytes and len(raw) <= 1048576)
    obj = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique,
                     parse_constant=_invalid, parse_float=_invalid)
    _require(type(obj) is dict)
    return obj


def _pack(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), allow_nan=False,
                      ensure_ascii=False).encode("utf-8")


@dataclass(frozen=True)
class Practice:
    db: object
    grant: object
    snapshot: object
    clock: object

    def _permit(self):
        g = self.grant()
        _require(type(g) is Permit and g.consent is True and g.synthetic is True and g.shadow is True
                 and type(g.epoch) is int and 0 < g.epoch < 2**63 and type(g.profile) is str
                 and re.fullmatch(r"[A-Za-z0-9_-]{1,64}", g.profile))
        return g

    def review(self):
        """One authorized pass. All fields except returned text are local host metadata."""
        return self._apply(_review, shared=True)

    def _apply(self, transition, *, shared=False):
        db = self.db
        _require(not db.in_transaction)
        try:
            db.execute("BEGIN IMMEDIATE")
            watermark = db.total_changes
            grant = self._permit()
            now = self.clock()
            _require(type(now) is int and 0 < now < 2**63)
            scope = hashlib.sha256(grant.profile.encode()).hexdigest()
            db.execute("CREATE TABLE IF NOT EXISTS opportunity_state ("
                       "scope TEXT PRIMARY KEY, epoch INTEGER, checked INTEGER, body TEXT NOT NULL)")
            row = db.execute("SELECT epoch,checked,body FROM opportunity_state WHERE scope=?", (scope,)).fetchone()
            state = {}
            if row:
                _require(row[0] <= grant.epoch and row[1] <= now)
                if shared or row[0] == grant.epoch:
                    state = decode(row[2].encode())
                    if shared:
                        _require(state.get("generation") == row[0] and state.get("last") == row[1])
            raw = _pack(self.snapshot())
            args = (state, decode(raw), now)
            if shared:
                next_state, result = transition(*args, grant.epoch)
            else:
                next_state, result = transition(*args)
            body = _pack(next_state)
            decode(body)
            _require(self._permit() == grant and raw == _pack(self.snapshot()))
            _require(self.clock() == now and self._permit() == grant)
            _require(db.in_transaction and db.total_changes == watermark)
            db.execute("INSERT OR REPLACE INTO opportunity_state VALUES (?,?,?,?)",
                       (scope, grant.epoch, now, body.decode()))
            _require(db.total_changes == watermark + 1)
            db.commit()
            return result
        except Exception:
            db.rollback()
            raise Refused("review unavailable") from None

# Low/high minute estimates are explicit heuristics for known fictional task
# types, not facts about a person. Host-supplied ranges override them.
_DEFAULTS = {
    "sort_batteries": ([5, 15], "light", "home", "ready"),
    "fold_towels": ([5, 15], "light", "home", "ready"),
    "dryer_vent": ([15, 30], "light", "home", "ready"),
    "repot_basil": ([15, 30], "light", "home", "unknown"),
}


def _prepare(planning):
    for task in planning.get("tasks", []):
        if task.get("label") in _DEFAULTS:
            minutes, effort, place, supplies = _DEFAULTS[task["label"]]
            task.setdefault("minutes", minutes.copy())
            task.setdefault("effort", effort)
            task.setdefault("hours", "personal")
            task.setdefault("place", place)
            task.setdefault("supplies", supplies)
            task.setdefault("available_at", None)
    return planning


def _review(state, snap, now, generation):
    from . import preview_discovery, preview_fit, preview_review_queue as queue
    _require(snap.keys() == set("observed busy zone discovery planning review feedback".split()))
    _require(type(snap["observed"]) is int and 0 <= now - snap["observed"] < 900)
    zone, busy = snap["zone"], snap["busy"]
    _require(type(busy) is list)
    policy = dict(**snap["review"], generation=generation, consent=True, zone=zone)
    items = []
    return_limits = {}
    last_chance = set()
    prior = queue._load(state, now)
    skip = {k for k, v in prior["rows"].items() if v["status"] == "closed"}
    # Do not reserve an interval for a dismissal received in this same pass.
    # advance still authenticates every event against the original history;
    # an invalid batch rolls the entire transaction back before publication.
    for event in snap["feedback"]:
        if event.get("action") == "dismiss" and event.get("id") in prior["rows"]:
            skip.add(event["id"])
    for key, producer in (("discovery", preview_discovery), ("planning", preview_fit)):
        data = snap[key]
        if data is not None:
            _require(type(data) is dict and "busy" not in data)
            if key == "planning":
                items.extend(preview_fit._propose(dict(_prepare(data), busy=busy), now, zone,
                                                  skip, return_limits, last_chance))
            else:
                items.extend(producer.propose(dict(data, busy=busy), now=now, zone=zone))
    feedback = snap["feedback"]
    _require(type(feedback) is list)
    reply = None
    # A supply answer is a direct reply, not a second unsolicited nudge.
    if len(feedback) == 1 and feedback[0].get("action") == "missing":
        event = feedback[0]
        _require(event.keys() == {"id", "action"})
        item = next(i for i in items if i["id"] == event["id"])
        row = state["rows"][item["id"]]
        _require(item["evidence"] == ["check_supplies"] and row["status"] == "open"
                 and row["context"] == queue._context(item) and now < row["end"]
                 and generation == state["generation"] and not state["revoked"])
        _require(not queue._policy(policy, now) and policy["private_review"]
                 and 0 <= now - policy["review_at"] < 900)
        feedback = [dict(id=item["id"], action="dismiss")]
        policy["private_review"] = False
        reply = "Would you like help comparing the missing supplies at Amazon or Walmart?"
    # Private arbitration can accept 512 two-source shows and 64 tasks.
    # Preserve display validity on output; a return always requires fresh input.
    by_id = {item["id"]: item for item in items}
    ranking = [dict(i, until=return_limits.get(i["id"], i["until"])) for i in items]
    out = queue._advance(state, ranking, now, policy, feedback, 576, last_chance)
    out["items"] = [by_id[i["id"]] for i in out["items"]]
    return out.pop("state"), dict(out, reply=reply)