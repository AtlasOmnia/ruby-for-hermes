"""Versioned strategy drafts for an explicitly accepted personal goal.

Two inputs with different trust:

* ``goal`` comes from the trusted fixture author / owner decisions: id, revision,
  owner, origin, lane, explicit acceptance, pursuit status, outcome, optional
  success evidence, supplied numeric facts and constraints, confirmed progress and
  owner-reported obstacles. It is the only source of numbers.
* ``proposal`` is untrusted scripted data (objectives, alternatives, milestones,
  obstacles, missing information). Its text is inert and never a command.

``draft`` validates both and computes, rather than echoes: constraint fit per
alternative, viable vs ruled-out routes per complementary objective, dependency
order, milestone state from owner evidence, unmet prerequisites, ready-now work,
and missing information. Any control key, unknown field, unsupported number,
missing reference or cycle rejects the whole proposal. ``select`` binds a reviewed
draft to the current goal revision and digest; it starts nothing. No persistence,
I/O, clock or network: the parent owns storage and binding.
"""
import hashlib
import hmac
import json
import math
import re

PROPOSAL_SCHEMA = "ruby3.strategy_proposal/1"
DRAFT_SCHEMA = "ruby3.strategy_draft/1"
SELECTION_SCHEMA = "ruby3.strategy_selection/1"
LEVELS = frozenset({"low", "medium", "high", "unknown"})
DIMENSIONS = ("effort", "time", "cost", "risk")
ENDED = ("suspended", "abandoned", "completed", "deleted")
MAX_TEXT = 240
HANDLE = re.compile(r"[a-z][a-z0-9_]{0,31}\Z")
BAD_TEXT = re.compile(r"[<>\x00-\x1f\x7f]")
CONTROL_KEYS = frozenset({
    "send", "notify", "notification", "message", "recipient", "recipients", "start",
    "started", "auto_start", "autostart", "run", "execute", "schedule", "action",
    "actions", "grant", "grants", "tool", "tools", "tool_grant", "permission",
    "permissions", "capability", "capabilities", "credential", "credentials",
    "authorization", "budget", "query", "queries", "url", "owner", "lane", "origin",
    "status", "accepted", "revision", "complete", "completed", "delete", "assignment",
})
GOAL_KEYS = frozenset({"id", "revision", "owner", "origin", "lane", "accepted", "status",
                       "outcome", "success", "facts", "constraints", "progress", "reports"})
DRAFT_KEYS = frozenset({"schema", "goal", "goal_revision", "owner", "lane", "goal_fingerprint",
                        "objectives", "alternatives", "milestones", "obstacles", "missing",
                        "ready_now", "reconsider", "auto_start", "digest"})


class StrategyError(ValueError):
    """Refusal with a stable machine ``code`` (e.g. ``stale_draft``)."""

    def __init__(self, code, detail=""):
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code


def _fail(code, detail=""):
    raise StrategyError(code, detail)


def _canon(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
                      allow_nan=False)


def _sha(value):
    return hashlib.sha256(_canon(value).encode("utf-8")).hexdigest()


def loads(text):
    """Parse JSON text, refusing duplicate keys, NaN/Infinity and malformed input."""
    def pairs(items):
        out = {}
        for key, value in items:
            if key in out:
                _fail("duplicate_key", key)
            out[key] = value
        return out

    def constant(name):
        _fail("non_finite", name)

    try:
        return json.loads(text, object_pairs_hook=pairs, parse_constant=constant)
    except json.JSONDecodeError as exc:
        _fail("malformed", exc.msg)


def _handle(value, where, code="invalid_proposal"):
    if not isinstance(value, str) or not HANDLE.match(value):
        _fail(code, where)
    return value


def _text(value, where, code="invalid_proposal", nullable=False):
    if value is None and nullable:
        return None
    if not isinstance(value, str) or not value.strip() or len(value) > MAX_TEXT \
            or BAD_TEXT.search(value):
        _fail(code, where)
    return value


# Conservative English screen, not semantic verification. Figures belong in typed facts.
_QUANTITY = re.compile(
    r"\b(?:zero|one(?=\s+\w)|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|"
    r"thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|twenty|thirty|"
    r"forty|fifty|sixty|seventy|eighty|ninety|hundred|thousand|million|billion|"
    r"twice|thrice|double|triple|half|quarter|percent)\b", re.I)


def _ptext(value, where, nullable=False):
    """Proposal text: plain, bounded, and screened for numerals and common English quantities."""
    _text(value, where, nullable=nullable)
    if value is not None and (any(c.isnumeric() for c in value) or _QUANTITY.search(value)):
        _fail("unsupported_number", where)
    return value


def _number(value):
    return type(value) in (int, float) and math.isfinite(value)


def _goal(goal):
    """Validate the trusted goal is explicitly accepted, current and personal."""
    if not isinstance(goal, dict) or set(goal) - GOAL_KEYS:
        _fail("invalid_goal")
    _handle(goal.get("id"), "id", "invalid_goal")
    if type(goal.get("revision")) is not int or goal["revision"] < 1:
        _fail("invalid_goal", "revision")
    if goal.get("status") in ENDED:
        _fail(goal["status"])
    _handle(goal.get("owner"), "owner", "invalid_goal")
    if goal.get("origin") != "synthetic":
        _fail("untrusted_origin")
    if goal.get("lane") != "personal":
        _fail("wrong_lane")
    if goal.get("status") != "active":
        _fail("invalid_goal", "status")
    if goal.get("accepted") is not True:
        _fail("not_accepted")
    _text(goal.get("outcome"), "outcome", "invalid_goal")
    _text(goal.get("success"), "success", "invalid_goal", nullable=True)
    for table in ("facts", "constraints"):
        values = goal.get(table, {})
        if not isinstance(values, dict):
            _fail("invalid_goal", table)
        for key, value in values.items():
            _handle(key, table, "invalid_goal")
            if not _number(value) or isinstance(value, bool):
                _fail("invalid_goal", f"{table}.{key}")
    ids = {}
    for table, field in (("progress", "evidence"), ("reports", "text")):
        entries = goal.get(table, [])
        if not isinstance(entries, list):
            _fail("invalid_goal", table)
        ids[table] = set()
        for entry in entries:
            if not isinstance(entry, dict) or set(entry) != {"id", field}:
                _fail("invalid_goal", table)
            ids[table].add(_handle(entry["id"], table, "invalid_goal"))
            _text(entry[field], table, "invalid_goal")
    return ids


def _scan(node, top=True):
    """Reject control keys at any depth and any number outside goal_revision."""
    if isinstance(node, dict):
        for key, value in node.items():
            if not isinstance(key, str):
                _fail("invalid_proposal", "key")
            if key.lower() in CONTROL_KEYS:
                _fail("control_key", key)
            if not (top and key == "goal_revision"):
                _scan(value, top=False)
    elif isinstance(node, list):
        for value in node:
            _scan(value, top=False)
    elif isinstance(node, bool):
        _fail("invalid_proposal", "boolean")
    elif isinstance(node, (int, float)):
        _fail("unsupported_number", repr(node))
    elif not (node is None or isinstance(node, str)):
        _fail("invalid_proposal", type(node).__name__)


def _obj(node, keys, where):
    if not isinstance(node, dict):
        _fail("invalid_proposal", where)
    if set(node) - set(keys):
        _fail("unknown_field", f"{where}.{sorted(set(node) - set(keys))[0]}")
    if set(keys) - set(node):
        _fail("invalid_proposal", f"{where}.{sorted(set(keys) - set(node))[0]}")
    return node


def _items(node, keys, where, low, high):
    if not isinstance(node, list) or not low <= len(node) <= high:
        _fail("invalid_proposal", where)
    out = {}
    for item in node:
        _obj(item, keys, where)
        hid = _handle(item["id"], f"{where}.id")
        if hid in out:
            _fail("duplicate_id", hid)
        out[hid] = item
    return out


def _refs(values, known, where, high=32):
    if not isinstance(values, list) or len(values) > high or len(set(values)) != len(values):
        _fail("invalid_proposal", where)
    for value in values:
        if _handle(value, where) not in known:
            _fail("missing_reference", f"{where}:{value}")
    return list(values)


def _order(milestones):
    """Stable topological order of milestones; raises ``cycle``."""
    pending = {mid: set(m["after"]) for mid, m in milestones.items()}
    order = []
    while pending:
        ready = [mid for mid in milestones if mid in pending and not pending[mid]]
        if not ready:
            _fail("cycle", ",".join(sorted(pending)))
        for mid in ready:
            order.append(mid)
            del pending[mid]
        for deps in pending.values():
            deps.difference_update(ready)
    return order


def _ancestors(mid, milestones):
    seen, stack = set(), list(milestones[mid]["after"])
    while stack:
        dep = stack.pop()
        if dep not in seen:
            seen.add(dep)
            stack.extend(milestones[dep]["after"])
    return seen


def draft(goal, proposal):
    """Return a JSON-safe strategy draft dict (with ``digest``) or raise StrategyError."""
    ids = _goal(goal)
    if not isinstance(proposal, dict):
        _fail("invalid_proposal")
    _scan(proposal)
    _obj(proposal, ("schema", "goal", "goal_revision", "objectives", "alternatives",
                    "milestones", "obstacles", "missing", "reconsider"), "proposal")
    if proposal["schema"] != PROPOSAL_SCHEMA:
        _fail("invalid_proposal", "schema")
    if proposal["goal"] != goal["id"]:
        _fail("foreign")
    if type(proposal["goal_revision"]) is not int or proposal["goal_revision"] != goal["revision"]:
        _fail("stale_proposal")
    facts, limits = goal.get("facts", {}), goal.get("constraints", {})
    success = goal.get("success")

    objectives = _items(proposal["objectives"], ("id", "text"), "objective", 1, 8)
    alts = _items(proposal["alternatives"], ("id", "objective", "title", "approach", "tradeoffs",
                                             "tradeoff", "needs", "milestones", "fallback"),
                  "alternative", 1, 16)
    miles = _items(proposal["milestones"], ("id", "text", "check", "after", "inputs", "done_by"),
                   "milestone", 1, 32)
    obstacles = _items(proposal["obstacles"], ("id", "text", "report", "affects"),
                       "obstacle", 0, 16)
    for oid, o in objectives.items():
        _ptext(o["text"], oid)
    for mid, m in miles.items():
        _ptext(m["text"], mid)
        _ptext(m["check"], mid)
        _refs(m["after"], miles, f"{mid}.after")
        if not isinstance(m["inputs"], list) or len(set(m["inputs"])) != len(m["inputs"]):
            _fail("invalid_proposal", f"{mid}.inputs")
        for key in m["inputs"]:
            _handle(key, f"{mid}.inputs")
        if m["done_by"] is not None and _handle(m["done_by"], mid) not in ids["progress"]:
            _fail("unsupported_progress", mid)
    order = _order(miles)

    def supplied(key):
        return success is not None if key == "success" else key in facts or key in limits

    state = {}
    for mid in order:
        m = miles[mid]
        if m["done_by"] is not None:
            state[mid] = "done"
        elif any(state[dep] != "done" for dep in m["after"]):
            state[mid] = "waiting"
        elif not all(supplied(k) for k in m["inputs"]):
            state[mid] = "needs_input"
        else:
            state[mid] = "ready"

    missing = {}

    def note(key, kind, affects):
        entry = missing.setdefault(key, {"key": key, "kind": kind, "question": None,
                                         "decides": None, "affects": set()})
        entry["affects"].update(affects)

    if success is None:
        note("success", "outcome", ())
    out_alts, shapes = [], set()
    for aid, a in alts.items():
        if a["objective"] not in objectives:
            _fail("missing_reference", f"{aid}.objective")
        _ptext(a["title"], aid)
        _ptext(a["approach"], aid)
        _ptext(a["tradeoff"], aid)
        _obj(a["tradeoffs"], DIMENSIONS, f"{aid}.tradeoffs")
        if any(a["tradeoffs"][d] not in LEVELS for d in DIMENSIONS):
            _fail("invalid_proposal", f"{aid}.tradeoffs")
        own = _refs(a["milestones"], miles, f"{aid}.milestones")
        if not own:
            _fail("invalid_proposal", f"{aid}.milestones")
        if a["fallback"] is not None and (a["fallback"] == aid or a["fallback"] not in alts):
            _fail("missing_reference", f"{aid}.fallback")
        if not isinstance(a["needs"], dict) or len(a["needs"]) > 8:
            _fail("invalid_proposal", f"{aid}.needs")
        needs = []
        for limit in sorted(a["needs"]):
            _handle(limit, f"{aid}.needs")
            fact = _handle(_obj(a["needs"][limit], ("fact",), f"{aid}.needs")["fact"], aid)
            need, available = facts.get(fact), limits.get(limit)
            fit = "unknown" if need is None or available is None else (
                "fits" if need <= available else "exceeds")
            if available is None:
                note(limit, "constraint", (aid,))
            if need is None:
                note(fact, "fact", (aid,))
            needs.append({"constraint": limit, "fact": fact, "need": need,
                          "available": available, "fit": fit})
        fits = {n["fit"] for n in needs}
        overall = "exceeds" if "exceeds" in fits else "unknown" if "unknown" in fits else "fits"
        shape = (a["objective"], _canon(a["needs"]), tuple(sorted(own)), _canon(a["tradeoffs"]))
        if shape in shapes:
            _fail("indistinct", aid)
        shapes.add(shape)
        closure = set(own).union(*(_ancestors(mid, miles) for mid in own))
        for mid in closure:
            for key in miles[mid]["inputs"]:
                if not supplied(key):
                    note(key, "outcome" if key == "success" else "input", (aid,))
        out_alts.append({
            "id": aid, "objective": a["objective"], "title": a["title"],
            "approach": a["approach"], "tradeoffs": dict(a["tradeoffs"]),
            "tradeoff": a["tradeoff"], "fit": overall, "needs": needs, "milestones": own,
            "prerequisites": [m for m in order if m in closure and m not in own
                              and state[m] != "done"],
            "next": [m for m in order if m in closure and state[m] == "ready"],
            "missing": [],
            "obstacles": [],
            "fallback": a["fallback"],
        })
    for oid in objectives:
        if not any(a["objective"] == oid for a in out_alts):
            _fail("missing_reference", f"{oid} has no alternative")

    out_obstacles = []
    for xid, x in obstacles.items():
        _ptext(x["text"], xid)
        if x["report"] is not None and _handle(x["report"], xid) not in ids["reports"]:
            _fail("unsupported_report", xid)
        affects = _refs(x["affects"], alts, f"{xid}.affects", high=16)
        if not affects:
            _fail("invalid_proposal", f"{xid}.affects")
        out_obstacles.append({"id": xid, "text": x["text"],
                              "basis": "inferred" if x["report"] is None else "reported",
                              "report": x["report"], "affects": affects})

    if not isinstance(proposal["missing"], list) or len(proposal["missing"]) > 16:
        _fail("invalid_proposal", "missing")
    for item in proposal["missing"]:
        _obj(item, ("key", "question", "decides"), "missing")
        key = _handle(item["key"], "missing.key")
        _ptext(item["question"], key)
        _ptext(item["decides"], key)
        if supplied(key):
            continue  # already answered by the owner
        if key not in missing:
            note(key, "noted", ())
        missing[key].update(question=item["question"], decides=item["decides"])
    out_missing = []
    for key in sorted(missing):
        entry = dict(missing[key], affects=sorted(missing[key]["affects"]))
        out_missing.append(entry)
    for a in out_alts:
        a["missing"] = [m["key"] for m in out_missing if a["id"] in m["affects"]]
        a["obstacles"] = [x["id"] for x in out_obstacles if a["id"] in x["affects"]]

    body = {
        "schema": DRAFT_SCHEMA, "goal": goal["id"], "goal_revision": goal["revision"],
        "owner": goal["owner"], "lane": "personal", "goal_fingerprint": _sha(goal),
        "objectives": [{
            "id": oid, "text": o["text"],
            "viable": [a["id"] for fit in ("fits", "unknown") for a in out_alts
                       if a["objective"] == oid and a["fit"] == fit],
            "ruled_out": [a["id"] for a in out_alts
                          if a["objective"] == oid and a["fit"] == "exceeds"],
        } for oid, o in objectives.items()],
        "alternatives": out_alts,
        "milestones": [{"id": mid, "text": miles[mid]["text"], "check": miles[mid]["check"],
                        "after": list(miles[mid]["after"]), "inputs": list(miles[mid]["inputs"]),
                        "state": state[mid], "evidence": miles[mid]["done_by"]} for mid in order],
        "obstacles": out_obstacles,
        "missing": out_missing,
        "ready_now": [mid for mid in order if state[mid] == "ready"],
        "reconsider": _ptext(proposal["reconsider"], "reconsider"),
        "auto_start": False,
    }
    body["digest"] = _sha(body)
    return body


def _no_controls(node):
    if isinstance(node, dict):
        for key, value in node.items():
            if key in CONTROL_KEYS:
                _fail("invalid_draft", key)
            _no_controls(value)
    elif isinstance(node, list):
        for value in node:
            _no_controls(value)


def select(goal, draft_doc, expected_digest):
    """Select a reviewed draft for the current goal revision. Starts nothing.

    Returns a selection dict only when the goal is still accepted, active and
    unchanged, the draft belongs to it at the same revision, and both the draft's
    own digest and ``expected_digest`` match a recomputation. Otherwise raises.
    """
    _goal(goal)
    if not isinstance(draft_doc, dict) or set(draft_doc) != DRAFT_KEYS \
            or draft_doc["schema"] != DRAFT_SCHEMA or draft_doc["auto_start"] is not False:
        _fail("invalid_draft")
    if draft_doc["goal"] != goal["id"] or draft_doc["owner"] != goal["owner"] \
            or draft_doc["lane"] != "personal":
        _fail("foreign")
    if type(draft_doc["goal_revision"]) is not int or draft_doc["goal_revision"] != goal["revision"]:
        _fail("stale_draft")
    for key in DRAFT_KEYS:
        _no_controls(draft_doc[key])
    try:
        actual = _sha({k: v for k, v in draft_doc.items() if k != "digest"})
    except (TypeError, ValueError):
        _fail("invalid_draft")
    if not (isinstance(expected_digest, str) and isinstance(draft_doc["digest"], str)
            and hmac.compare_digest(actual, draft_doc["digest"])
            and hmac.compare_digest(actual, expected_digest)):
        _fail("digest_mismatch")
    if draft_doc["goal_fingerprint"] != _sha(goal):
        _fail("conflict")
    return {"schema": SELECTION_SCHEMA, "goal": goal["id"], "goal_revision": goal["revision"],
            "owner": goal["owner"], "digest": actual, "state": "selected", "started": False}
