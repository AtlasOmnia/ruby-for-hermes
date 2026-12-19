"""Ruby Beta 9 simulation autonomy: five levels, routine rules, consent admission and the replay ledger.

Simulation only. Autonomy is separate from proactivity: nothing here reads intensity, steering, offers or model
text; the only inputs are the loaded policy, the proposal, the presented approval (or none), the presenting actor,
a fresh gate read, the replay ledger, the world digest and an injected clock.

Levels (``contract.LEVELS``, ordered): ``observe`` monitors and ``prepare`` researches/recommends without consent;
``ask`` needs one exact, single-use approval; ``routine`` runs only inside one live, narrowly scoped
:class:`RoutineRule` within its daily cap (or with an exact approval); ``restricted`` always needs a fresh (10 min)
approval bound to the exact terms. A policy may only RAISE an action above ``ActionSpec.min_level``.

Policy document (``config.json["policy"]``; exact keys, strict, anything else ``sim:config_invalid``)::

    {"profile": "sim-owner", "route": "sim-memory",
     "owner": {"profile": "sim-owner", "channel": "cli", "user_id": "owner-1"},
     "levels": {"<action>": "<level>", ...},          # optional per action; only raises
     "routine": [{"action": "<action>", "targets": ["<ref>", ...], "max_per_day": 1..20,
                  "expires_at": "YYYY-MM-DDTHH:MM:SSZ", "revision": 0..2**53}, ...],
     "revision": 0..2**53}

Ledger records (``ledger.jsonl``; ``seq`` added by ``SimDir``)::

    {"kind": "consumed", "approval_id", "nonce", "proposal_digest", "action", "target", "at"}
    {"kind": "routine_use", "action", "target", "proposal_digest", "day": "YYYY-MM-DD", "at"}

Durable ledger writes happen only inside the orchestrator's ``SimDir.locked()`` (a write outside it is a
``RuntimeError``); reads are never cached, so another process's consumption is always seen.

Loss guard: a durable ledger also appends one mirror per row to ``pending.jsonl``::

    {"kind": "spent", "ledger_seq", "row_digest", "at"}

Every durable read checks each mirror against the ledger row it names. A deleted, truncated or rewritten
``ledger.jsonl`` therefore no longer reads as "nothing spent": every read is ``uncertain`` (admit refuses), so a
spent approval cannot be replayed and a routine cap cannot restart. A crash between the row and its mirror leaves
a row without a mirror, which is harmless.
"""
from __future__ import annotations

import dataclasses
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from types import MappingProxyType
from typing import Mapping, Optional

from rubysim import contract as c
from rubysim.seal import issue as _issue_seal

UTC = timezone.utc
MAX_RULE_SPAN = timedelta(days=30)        # a routine rule never covers anything more than 30 days ahead
MAX_RULES = 32
MAX_TARGETS = 20
MAX_PER_DAY = 20
MAX_POLICY_BYTES = 64 * 1024              # the whole config.json bound (config.load_config)
CONSENT_LEVELS = ("ask", "routine", "restricted")
POLICY_KEYS = frozenset({"profile", "route", "owner", "levels", "routine", "revision"})
RULE_KEYS = frozenset({"action", "targets", "max_per_day", "expires_at", "revision"})
LEDGER = "ledger.jsonl"
MIRROR = "pending.jsonl"
MIRROR_KIND = "spent"
_MIRROR_KEYS = frozenset({"kind", "ledger_seq", "row_digest", "at", "seq"})
_ROW_KEYS = MappingProxyType({
    "consumed": frozenset({"kind", "approval_id", "nonce", "proposal_digest", "action", "target", "at", "seq"}),
    "routine_use": frozenset({"kind", "action", "target", "proposal_digest", "day", "at", "seq"}),
})


def _invalid():
    raise c.SimRefusal("config_invalid")


def _count(value, lo: int, hi: int) -> int:
    if type(value) is not int or not lo <= value <= hi:
        _invalid()
    return value


def _is_ref(value) -> bool:
    return isinstance(value, str) and c.REF_RE.fullmatch(value) is not None and ".." not in value


def _aware(value) -> bool:
    return isinstance(value, datetime) and value.tzinfo is not None and value.utcoffset() is not None


def _rank(level: str) -> int:
    return c.LEVEL_RANK[level]


# ---------------------------------------------------------------- refs a proposal touches

_PLACING_ACTIONS = ("reservation.book", "purchase.place")
_OWNER_FIELDS = ("itinerary_ref", "order_ref", "offer_ref")       # fields of a stored booking / order record


def touched_refs(proposal: c.Proposal, snapshot: Optional[Mapping] = None) -> frozenset:
    """Every simulated ref ``proposal`` reads or changes: its target, every ref-valued parameter (itinerary,
    booking, replacement, offer, every ``moves[].doc_ref`` and every meeting ``sources`` entry), the vendor ref a
    booking or order would get, and (with a world ``snapshot``) the itinerary / order / offer a cancelled record
    belongs to. Revocation (``target:<ref>``) and routine coverage are judged against all of them, never only the
    target parameter."""
    refs = {proposal.target}
    for param in proposal.spec.params:
        value = proposal.params[param.name]
        if value is None:
            continue
        if param.kind == "ref":
            refs.add(value)
        elif param.kind == "refs":
            refs.update(value)
        elif param.kind == "moves":
            refs.update(move["doc_ref"] for move in value)
    if proposal.action in _PLACING_ACTIONS:
        refs.add(c.vendor_ref(proposal.action, c.proposal_txn_key(proposal)))
    if snapshot is not None and proposal.spec.kind == "transaction":
        record = (snapshot.get(proposal.spec.state) or {}).get(proposal.target)
        if isinstance(record, Mapping):
            refs.update(record[k] for k in _OWNER_FIELDS if isinstance(record.get(k), str))
    return frozenset(refs)


def widen(gate: c.Gate, proposal: c.Proposal, snapshot: Optional[Mapping] = None) -> c.Gate:
    """``gate`` as seen by ``proposal``: a ``target:<ref>`` latch on ANY ref the proposal touches revokes it.
    The frozen ``gate_code`` matches ``target:`` only against the target parameter, so the latch is carried over
    as ``target:<proposal.target>``. Anything else about the gate is unchanged."""
    if type(gate) is not c.Gate or type(proposal) is not c.Proposal:
        return gate
    latched = {key[len("target:"):] for key in gate.revoked if key.startswith("target:")}
    if latched & touched_refs(proposal, snapshot):
        return dataclasses.replace(gate, revoked=gate.revoked | {"target:" + proposal.target})
    return gate


# ---------------------------------------------------------------- policy

@dataclass(frozen=True)
class RoutineRule:
    """Narrow pre-authorisation: ``action`` on exactly the listed ``targets``, at most ``max_per_day`` uses per UTC
    day (counted per action), until ``expires_at`` (exclusive). Never for a restricted action."""
    action: str
    targets: frozenset
    max_per_day: int
    expires_at: datetime
    revision: int

    def __post_init__(self):
        if not isinstance(self.action, str) or self.action not in c.ACTIONS or self.action in c.SENSITIVE:
            _invalid()
        if type(self.targets) is not frozenset or not 1 <= len(self.targets) <= MAX_TARGETS or \
                not all(_is_ref(t) for t in self.targets):
            _invalid()
        _count(self.max_per_day, 1, MAX_PER_DAY)
        if not _aware(self.expires_at) or self.expires_at.microsecond:
            _invalid()
        object.__setattr__(self, "expires_at", self.expires_at.astimezone(UTC))
        _count(self.revision, 0, c.MAX_INT)

    def covers(self, proposal: c.Proposal, now: datetime) -> bool:
        """Live (``now < expires_at <= now + 30 days``), this action, and EVERY ref the proposal touches listed in
        ``targets`` (:func:`touched_refs`): a free batch label never pre-authorises the documents it files."""
        return self.action == proposal.action and touched_refs(proposal) <= self.targets and \
            now < self.expires_at <= now + MAX_RULE_SPAN


@dataclass(frozen=True)
class AutonomyPolicy:
    """The owner's autonomy settings. ``levels`` is completed to the effective level of EVERY action (min level
    unless raised); ``owner`` is the only actor whose consent counts."""
    profile: str
    route: str
    owner: c.Actor
    levels: Mapping
    routine: tuple
    revision: int

    def __post_init__(self):
        if not isinstance(self.profile, str) or c.PROFILE_RE.fullmatch(self.profile) is None:
            _invalid()
        if not isinstance(self.route, str) or self.route not in c.ROUTES:
            _invalid()
        if type(self.owner) is not c.Actor or self.owner.profile != self.profile:
            _invalid()
        if not isinstance(self.levels, Mapping):
            _invalid()
        levels = {name: spec.min_level for name, spec in c.ACTIONS.items()}
        for action, level in self.levels.items():
            if not isinstance(action, str) or action not in c.ACTIONS or not isinstance(level, str) or \
                    level not in c.LEVEL_RANK or _rank(level) < _rank(c.ACTIONS[action].min_level):
                _invalid()
            levels[action] = level
        object.__setattr__(self, "levels", MappingProxyType(levels))
        if type(self.routine) is not tuple or len(self.routine) > MAX_RULES:
            _invalid()
        keys = set()
        for rule in self.routine:
            if type(rule) is not RoutineRule or levels[rule.action] != "routine":
                _invalid()
            if (rule.action, rule.targets) in keys:
                _invalid()
            keys.add((rule.action, rule.targets))
        _count(self.revision, 0, c.MAX_INT)

    def level_of(self, action: str) -> str:
        spec = c.spec_of(action)
        return max(self.levels.get(action, spec.min_level), spec.min_level, key=_rank)


def load_policy(raw: Mapping, *, now: Optional[datetime] = None) -> AutonomyPolicy:
    """``config["policy"]`` -> :class:`AutonomyPolicy`. Any problem is ``sim:config_invalid``. With ``now`` a rule
    expiring more than 30 days ahead is refused here; without it such a rule simply never covers anything."""
    try:
        return _load(raw, now)
    except (ValueError, TypeError, KeyError, AttributeError, OverflowError, RecursionError):
        raise c.SimRefusal("config_invalid") from None


def _load(raw, now) -> AutonomyPolicy:
    if not isinstance(raw, Mapping) or set(raw) != POLICY_KEYS:
        _invalid()
    c.dumps(raw, limit=MAX_POLICY_BYTES)               # bounded JSON-native: no floats, sizes, depth
    if now is not None and not _aware(now):
        _invalid()
    if not isinstance(raw["levels"], Mapping) or not isinstance(raw["routine"], (list, tuple)):
        _invalid()
    rules = []
    for item in raw["routine"]:
        if not isinstance(item, Mapping) or set(item) != RULE_KEYS:
            _invalid()
        targets = item["targets"]
        if not isinstance(targets, (list, tuple)) or not all(_is_ref(t) for t in targets) or \
                len(set(targets)) != len(targets):
            _invalid()
        rule = RoutineRule(action=item["action"], targets=frozenset(targets), max_per_day=item["max_per_day"],
                           expires_at=c.parse_time(item["expires_at"]), revision=item["revision"])
        if now is not None and rule.expires_at > now + MAX_RULE_SPAN:
            _invalid()
        rules.append(rule)
    return AutonomyPolicy(profile=raw["profile"], route=raw["route"], owner=c.Actor.from_doc(raw["owner"]),
                          levels=dict(raw["levels"]), routine=tuple(rules), revision=raw["revision"])


# ---------------------------------------------------------------- decide (which level applies)

def _usable(proposal, now) -> bool:
    """A refusal can be recorded as a :class:`Decision` only for a real proposal and an aware clock."""
    return type(proposal) is c.Proposal and _aware(now)


def _shape_code(proposal: c.Proposal) -> Optional[str]:
    if proposal.lane == "work":
        return "work_lane"
    if proposal.lane not in c.LANES:
        return "malformed"
    return None


def decide(policy: AutonomyPolicy, proposal: c.Proposal, *, now: datetime) -> c.Decision:
    """Which level applies, consulting no approval, ledger or gate. observe/prepare -> allowed via ``none``;
    routine with exactly one live covering rule -> allowed via ``routine`` (the daily cap is admit's job);
    everything else -> ``missing`` (consent needed). Wrong profile/route refuse here too. Advisory only: the result
    is never sealed, so neither commit path (``flows.execute``, ``transactions``) acts on it."""
    if not _usable(proposal, now):
        raise c.SimRefusal("malformed")
    base = proposal.spec.min_level
    if type(policy) is not AutonomyPolicy:
        return c.Decision.refuse(proposal, "malformed", level=base, now=now)
    level = policy.level_of(proposal.action)
    code = _shape_code(proposal) or ("wrong_profile" if proposal.profile != policy.profile else None) or \
        ("wrong_route" if proposal.route != policy.route else None)
    if code:
        return c.Decision.refuse(proposal, code, level=level, now=now)
    if level in ("observe", "prepare"):
        return c.Decision.allow(proposal, level=level, via="none", approval_id=None, now=now)
    if level == "routine" and len([r for r in policy.routine if r.covers(proposal, now)]) == 1:
        return c.Decision.allow(proposal, level=level, via="routine", approval_id=None, now=now)
    return c.Decision.refuse(proposal, "missing", level=level, now=now)


# ---------------------------------------------------------------- admit (fail closed, ADMIT_ORDER)

def _read_gate(gate) -> Optional[c.Gate]:
    """One gate read; an unreadable or invalid gate is ``None`` (treated as held)."""
    try:
        read = gate()
    except Exception:                                  # any failure to read control state holds
        return None
    return read if type(read) is c.Gate else None


def _gate_code(read: c.Gate, proposal, approval, now, routine_path: bool, entry: Optional[c.Gate]):
    code = c.gate_code(read, proposal=proposal, approval=approval, now=now, entry=entry)
    if code in ("held", "stopped", "revoked"):
        return code
    if routine_path and "rule:" + proposal.action in read.revoked:
        return "revoked"
    return code                                        # expired / changed / None


def _times_code(proposal: c.Proposal, approval: Optional[c.Approval], now: datetime) -> Optional[str]:
    """Documents stamped in the future, or consent older than the proposal it names, are malformed (they could
    otherwise slip past a STOP epoch)."""
    if proposal.created_at > now + c.CLOCK_SKEW:
        return "malformed"
    if approval is not None and (approval.issued_at > now + c.CLOCK_SKEW or
                                 approval.issued_at < proposal.created_at - c.CLOCK_SKEW):
        return "malformed"
    return None


def admit(policy: AutonomyPolicy, proposal: c.Proposal, approval, *, actor: c.Actor, gate, ledger: "ReplayLedger",
          world_digest: str, now: datetime) -> c.Decision:
    """Fail-closed admission in ``contract.ADMIT_ORDER`` (first failing check wins), a second gate read
    immediately before the ledger write, then consume-before-act. Returns a :class:`Decision`; raises
    ``SimRefusal`` only when no Decision can be built (not a Proposal, or a naive/absent clock). Both gate reads
    see a ``target:`` latch on any ref the proposal touches (:func:`widen`). Every allowing Decision is sealed
    (:mod:`rubysim.seal`): it authorises exactly one commit attempt, and nothing else can mint one.

    A ``RuntimeError`` from a durable ledger means the caller does not hold ``SimDir.locked()``."""
    usable = _usable(proposal, now)
    base = proposal.spec.min_level if type(proposal) is c.Proposal else "observe"
    level = base

    def refuse(code: str) -> c.Decision:
        if not usable:
            raise c.SimRefusal(code)
        return c.Decision.refuse(proposal, code, level=level, now=now)

    if not (approval is None or type(approval) is c.Approval):
        return refuse("not_approval")
    if not usable or type(policy) is not AutonomyPolicy or type(actor) is not c.Actor or not callable(gate) or \
            type(ledger) is not ReplayLedger or not isinstance(world_digest, str) or \
            c.SHA_RE.fullmatch(world_digest) is None:
        return refuse("malformed")
    level = policy.level_of(proposal.action)
    shape = _shape_code(proposal)
    if shape == "malformed" or _times_code(proposal, approval, now):
        return refuse("malformed")
    consent = level in CONSENT_LEVELS
    routine_path = approval is None and level == "routine"
    if consent and approval is None and not routine_path:
        return refuse("missing")
    if shape:
        return refuse(shape)
    if proposal.profile != policy.profile:
        return refuse("wrong_profile")
    if proposal.route != policy.route:
        return refuse("wrong_route")
    entry = _read_gate(gate)
    if entry is None:
        return refuse("held")
    entry = widen(entry, proposal)
    code = _gate_code(entry, proposal, approval, now, routine_path, None)
    if code:
        return refuse(code)
    if proposal.world_digest != world_digest:
        return refuse("stale")
    if approval is not None:
        if approval.action != proposal.action:
            return refuse("approval_scope")
        if approval.target != proposal.target:
            return refuse("wrong_target")
        if approval.proposal_digest != proposal.digest():
            return refuse("changed")
        if proposal.action in c.SENSITIVE and approval.terms_digest != proposal.params["terms_digest"]:
            return refuse("terms_changed")
        if approval.actor != policy.owner or approval.actor != actor:
            return refuse("wrong_actor")
    if consent and actor != policy.owner:
        return refuse("wrong_actor")
    try:
        covering = ()
        if routine_path:
            covering = tuple(r for r in policy.routine if r.covers(proposal, now))
            if not covering:
                return refuse("level")
            used = ledger.routine_uses(proposal.action, now.astimezone(UTC).date())
            if any(used >= r.max_per_day for r in covering):
                return refuse("level")
        if level == "restricted" and now - approval.issued_at > c.FRESH_WINDOW:
            return refuse("needs_fresh_approval")
        if approval is not None and ledger.seen(approval.approval_id, approval.nonce):
            return refuse("replayed")
        if len(covering) > 1:
            return refuse("ambiguous")
        second = _read_gate(gate)
        if second is None:
            return refuse("held")
        code = _gate_code(widen(second, proposal), proposal, approval, now, routine_path, entry)
        if code:
            return refuse(code)
        if approval is not None and consent:
            if not ledger.consume(approval, proposal_digest=proposal.digest(), now=now):
                return refuse("replayed")
            return _issue_seal(c.Decision.allow(proposal, level=level, via="approval",
                                                approval_id=approval.approval_id, now=now))
        if routine_path:
            ledger.record_routine(proposal, now=now)
            return _issue_seal(c.Decision.allow(proposal, level=level, via="routine", approval_id=None, now=now))
    except c.SimRefusal as exc:                        # torn, tampered, full, busy or unsafe ledger: fail closed
        return refuse(exc.code)
    except OSError:
        return refuse("uncertain")
    return _issue_seal(c.Decision.allow(proposal, level=level, via="none", approval_id=None, now=now))


# ---------------------------------------------------------------- replay ledger

def _row_ok(row, seq: int) -> bool:
    if not isinstance(row, Mapping):
        return False
    keys = _ROW_KEYS.get(row.get("kind"))
    if keys is None or set(row) != keys or row["seq"] != seq:
        return False
    if row["action"] not in c.ACTIONS or not _is_ref(row["target"]) or \
            not isinstance(row["proposal_digest"], str) or c.SHA_RE.fullmatch(row["proposal_digest"]) is None:
        return False
    try:
        c.parse_time(row["at"])
        if row["kind"] == "routine_use":
            if row["action"] in c.SENSITIVE or not isinstance(row["day"], str) or \
                    date.fromisoformat(row["day"]).isoformat() != row["day"]:
                return False
        elif not isinstance(row["approval_id"], str) or c.APPROVAL_ID_RE.fullmatch(row["approval_id"]) is None or \
                not isinstance(row["nonce"], str) or c.NONCE_RE.fullmatch(row["nonce"]) is None:
            return False
    except (ValueError, TypeError):
        return False
    return True


class ReplayLedger:
    """Single-use approval ids and nonces, and routine uses per UTC day. ``sim=None`` keeps it in memory (tests,
    demo); with a :class:`~rubysim.contract.SimDir` it is ``ledger.jsonl``, which survives reopen and is shared by
    every process. Any damaged record makes every read refuse (``malformed``; a torn tail is ``uncertain``)."""

    def __init__(self, sim: Optional[c.SimDir] = None):
        if sim is not None and type(sim) is not c.SimDir:
            raise c.SimRefusal("malformed")
        self._sim = sim
        self._memory: list = []

    def _records(self) -> tuple:
        rows = self._sim.read_records(LEDGER) if self._sim is not None else tuple(self._memory)
        for seq, row in enumerate(rows, 1):
            if not _row_ok(row, seq):
                raise c.SimRefusal("malformed")
        if self._sim is not None:
            self._check_mirrors(rows)
        return rows

    def _check_mirrors(self, rows: tuple) -> None:
        """Every ``spent`` mirror in ``pending.jsonl`` must name a ledger row with exactly its digest; a missing or
        different row means the ledger was deleted, cut short or rewritten: ``uncertain`` (fail closed)."""
        last = 0
        for mirror in self._sim.read_records(MIRROR):
            if mirror.get("kind") != MIRROR_KIND:
                continue
            seq = mirror.get("ledger_seq")
            if set(mirror) != _MIRROR_KEYS or type(seq) is not int or seq <= last or \
                    not isinstance(mirror["row_digest"], str) or c.SHA_RE.fullmatch(mirror["row_digest"]) is None:
                raise c.SimRefusal("malformed")
            last = seq
            if seq > len(rows) or c.digest(dict(rows[seq - 1])) != mirror["row_digest"]:
                raise c.SimRefusal("uncertain")

    def check(self) -> int:
        """Validate the ledger (and, when durable, its mirrors); returns the row count. Raises like every read."""
        return len(self._records())

    def _append(self, row: dict) -> None:
        if self._sim is not None:
            seq = self._sim.append_record(LEDGER, row)
            self._sim.append_record(MIRROR, {"kind": MIRROR_KIND, "ledger_seq": seq,
                                             "row_digest": c.digest({**row, "seq": seq}), "at": row["at"]})
            return
        rows = self._records()
        full = {**row, "seq": len(rows) + 1}
        size = sum(len(c.dumps(r, limit=c.MAX_RECORD_BYTES)) + 1 for r in rows)
        if size + len(c.dumps(full, limit=c.MAX_RECORD_BYTES - 1)) + 1 > c.MAX_STORE_BYTES:
            raise c.SimRefusal("store_full")
        self._memory.append(MappingProxyType(full))

    def seen(self, approval_id: str, nonce: str) -> bool:
        """Whether this approval id OR this nonce was ever consumed (either one reused is a replay)."""
        if not isinstance(approval_id, str) or c.APPROVAL_ID_RE.fullmatch(approval_id) is None or \
                not isinstance(nonce, str) or c.NONCE_RE.fullmatch(nonce) is None:
            raise c.SimRefusal("malformed")
        return any(r["kind"] == "consumed" and (r["approval_id"] == approval_id or r["nonce"] == nonce)
                   for r in self._records())

    def consume(self, approval: c.Approval, *, proposal_digest: str, now: datetime) -> bool:
        """Spend ``approval`` for the proposal it names; ``False`` if it (or its nonce) was already spent. The
        record is durable before this returns (consume-before-act): a later refused commit does not refund it."""
        if type(approval) is not c.Approval:
            raise c.SimRefusal("not_approval")
        if not _aware(now):
            raise c.SimRefusal("malformed")
        if proposal_digest != approval.proposal_digest:
            raise c.SimRefusal("changed")
        if self.seen(approval.approval_id, approval.nonce):
            return False
        self._append({"kind": "consumed", "approval_id": approval.approval_id, "nonce": approval.nonce,
                      "proposal_digest": proposal_digest, "action": approval.action, "target": approval.target,
                      "at": c.stamp(now)})
        return True

    def routine_uses(self, action: str, day: date) -> int:
        """Routine uses of ``action`` on the UTC ``day`` (a ``date``, never a ``datetime``)."""
        if not isinstance(action, str) or action not in c.ACTIONS or type(day) is not date:
            raise c.SimRefusal("malformed")
        text = day.isoformat()
        return sum(1 for r in self._records()
                   if r["kind"] == "routine_use" and r["action"] == action and r["day"] == text)

    def record_routine(self, proposal: c.Proposal, *, now: datetime) -> None:
        """Count one routine use of ``proposal`` on the UTC day of ``now``."""
        if type(proposal) is not c.Proposal or not _aware(now):
            raise c.SimRefusal("malformed")
        self._append({"kind": "routine_use", "action": proposal.action, "target": proposal.target,
                      "proposal_digest": proposal.digest(), "day": now.astimezone(UTC).date().isoformat(),
                      "at": c.stamp(now)})
