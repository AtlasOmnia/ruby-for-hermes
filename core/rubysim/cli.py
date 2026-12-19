"""``python -m rubysim --sim-dir DIR [--json] VERB ...``, the practice controls. Simulation only.

Verbs: ``init`` (create or reconfigure a sim dir), ``preview`` (record a proposal and show exactly what would
change, where the request came from and every detail in full), ``grant`` (the one consent verb: shows the preview
again and mints a single-use approval only with the matching ``--confirm`` code), ``refuse`` (decline: latches the
proposal refused), ``run`` (admit, re-check every gate and simulate once), ``status`` (counts and codes only),
``hold`` / ``resume`` (pause), ``stop`` (permanent STOP epoch; never moves back), ``revoke`` (deny-only latch),
``requote`` (the simulated vendor quotes again; earlier consent stops counting), ``recover`` (seal torn records,
reconcile uncertain transactions and everyday attempts read-only, never re-submit) and ``demo`` (the deterministic
in-memory walkthrough).

Every verb opens the sim dir with :meth:`contract.SimDir.open` (``create`` only for ``init``) and holds its one
cross-process lock for the whole read-check-write. No Hermes home is ever a sim dir or holds one: the real one
(``~/.hermes`` of the account, from the password database, whatever ``HOME`` says), ``$HOME/.hermes`` or
``$HERMES_HOME``, decided by file identity so no spelling (firmlink, letter case, symlink) and no not-yet-created
leaf gets around it. The clock is ``SIM_NOW``
(``YYYY-MM-DDTHH:MM:SSZ``) when set. Nothing here reaches a live profile, a provider, the network or the Hands
executor.

Exit status: 0 ok/simulated, 1 refused or failed, 2 usage, 3 unknown (run ``recover``).
"""
from __future__ import annotations

import argparse
import json
import os
import pwd
import re
import sys
import unicodedata
from datetime import datetime, timezone
from pathlib import Path

from rubysim import config as CFG
from rubysim import contract as C
from rubysim import demo as DEMO

EXIT_OK, EXIT_REFUSED, EXIT_USAGE, EXIT_UNKNOWN = 0, 1, 2, 3
CONFIRM_LEN = 12
STORES = ("pending.jsonl", "ledger.jsonl", "journal.jsonl", "control/revocations.jsonl")
PLACING = ("reservation.book", "purchase.place")
PROPOSAL_TOKEN_RE = re.compile(r"p[0-9a-f]{7,32}", re.ASCII)
MAX_INPUT = C.MAX_STORE_BYTES
OPEN_TXN = ("intent", "submitted", "unknown")
ATTEMPT_STATUSES = ("simulated", "failed", "unknown", "refused")
_ATTEMPT_KEYS = frozenset({"kind", "proposal_id", "before", "at", "seq"})
_RESULT_KEYS = frozenset({"kind", "proposal_id", "status", "code", "at", "seq"})
NEW_DIR = "start a new practice dir"

HINTS = {
    "missing": "Nothing to act on yet: preview it and grant it first.",
    "held": "The simulation is on hold: 'resume' to continue.",
    "stopped": "A STOP covers this proposal or approval: preview it again.",
    "revoked": "A revocation latch covers it; latches are permanent: preview a new proposal if still wanted.",
    "withdrawn": "You refused this proposal.",
    "expired": "The proposal or approval expired: preview and grant again.",
    "stale": "The simulated world changed since the preview: preview again.",
    "changed": "Something changed since consent (record or config): preview and grant again.",
    "replayed": "An approval works once: preview and grant again.",
    "needs_fresh_approval": "Restricted actions need an approval at most 10 minutes old: grant again, then run.",
    "terms_changed": "The vendor terms differ from the ones you approved: preview again.",
    "stale_evidence": "The quote is older than 15 minutes: run 'requote' (the simulated vendor quotes again), then "
                      "preview and grant the new terms.",
    "uncertain": "An earlier attempt may have happened: run 'recover' first; never repeat it by hand.",
    "replacement_unconfirmed": "Cancel the original only after the replacement booking is confirmed.",
    "duplicate": "This exact transaction was already submitted; nothing was sent again. For another attempt: "
                 "'requote', then preview and grant the new terms.",
    "approval_scope": "That approval belongs to a different action.",
    "wrong_actor": "Consent must come from the configured owner through the CLI.",
    "wrong_route": "This CLI simulates the 'sim-memory' route only.",
    "level": "No routine rule covers this run.",
    "busy": "Another rubysim command holds the lock: try again.",
    "config_invalid": "config.json is invalid: fix it or 'init --config FILE'.",
    "unsafe_dir": "Use an absolute, owner-only, empty or rubysim directory outside every Hermes home.",
    "work_lane": "Work-lane proposals are never simulated.",
}
LOST = {
    "ledger": "ledger.jsonl was deleted, cut short or changed; every consent run stays refused: " + NEW_DIR,
    "journal": "journal.jsonl was deleted, cut short or changed; every booking, purchase and cancel stays "
               "refused: " + NEW_DIR,
}


class Result:
    def __init__(self, exit_code: int, lines, code: str = "ok", **data):
        self.exit_code = exit_code
        self.lines = list(lines)
        self.code = code
        self.data = data


def _refused(code: str, *extra) -> Result:
    lines = [f"refused: sim:{code}", *extra]
    if code in HINTS:
        lines.append(HINTS[code])
    return Result(EXIT_REFUSED, lines, code)


# ---------------------------------------------------------------- parsing


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="python -m rubysim",
        description="Ruby Beta 9 practice simulation (simulation only: nothing real is sent, booked, bought or "
                    "changed). Clock: SIM_NOW=YYYY-MM-DDTHH:MM:SSZ when set.")
    p.add_argument("--sim-dir", required=True, help="absolute, owner-only practice directory (outside ~/.hermes)")
    p.add_argument("--json", action="store_true", help="print one JSON object instead of text")
    sub = p.add_subparsers(dest="verb", required=True, metavar="VERB")
    s = sub.add_parser("init", help="create the sim dir (or replace its config)")
    s.add_argument("--config", help="config.json to install (default: owner-only CLI consent, no routine rules)")
    s.add_argument("--seed", help="world snapshot to start from (default: the fictional practice world)")
    s = sub.add_parser("preview", help="record a proposal and show exactly what would change")
    s.add_argument("action", help="one of: " + ", ".join(C.ACTIONS))
    s.add_argument("--params", required=True, help="exact action parameters as one JSON object")
    s.add_argument("--lane", help="personal or business (default from config); work is always refused")
    s.add_argument("--evidence", help="comma-separated provenance tokens (default: user)")
    s = sub.add_parser("grant", help="consent to exactly one previewed proposal")
    s.add_argument("proposal", help="proposal id (or a unique prefix of at least 8 characters)")
    s.add_argument("--confirm", help="the confirm code shown by preview (binds consent to what you saw)")
    s = sub.add_parser("refuse", help="decline a proposal (latched: it can never run)")
    s.add_argument("proposal")
    s = sub.add_parser("run", help="admit, re-check every gate and simulate once")
    s.add_argument("proposal")
    sub.add_parser("status", help="counts and codes only")
    sub.add_parser("hold", help="pause: every run is refused until resume")
    sub.add_parser("resume", help="clear the hold (a STOP stays)")
    sub.add_parser("stop", help="permanent STOP epoch: everything proposed or approved so far stays refused")
    s = sub.add_parser("revoke", help="deny-only latch: all | action:A | rule:A | target:REF | proposal:ID | "
                                      "approval:ID")
    s.add_argument("key")
    sub.add_parser("requote", help="the simulated vendor quotes again (offers and cancellation terms); earlier "
                                   "previews and grants stop counting")
    sub.add_parser("recover", help="seal torn records and reconcile uncertain transactions and everyday attempts "
                                   "read-only")
    sub.add_parser("demo", help="deterministic in-memory practice walkthrough (writes nothing)")
    return p


def _clock(env):
    raw = env.get("SIM_NOW")
    if raw:
        fixed = C.parse_time(raw)
        return lambda: fixed
    return lambda: datetime.now(timezone.utc).replace(microsecond=0)


def _read_input(path: str, limit: int) -> bytes:
    p = Path(path)
    try:
        with p.open("rb") as fh:
            data = fh.read(limit + 1)
    except OSError:
        raise C.SimRefusal("missing") from None
    if len(data) > limit:
        raise C.SimRefusal("malformed")
    return data


# ---------------------------------------------------------------- where a sim dir may live


def _fold(name: str) -> str:
    return unicodedata.normalize("NFD", name).casefold()


def _anchor(real: str) -> tuple:
    """``(deepest existing ancestor-or-self of the canonical path, its os.stat, the missing names below it)``. A
    path that cannot be examined is ``unsafe_dir`` (fail closed)."""
    tail = []
    path = real
    try:
        while not os.path.lexists(path):
            parent, name = os.path.split(path)
            if parent == path:
                raise C.SimRefusal("unsafe_dir")
            tail.insert(0, name)
            path = parent
        return path, os.stat(path), tail
    except (OSError, ValueError):
        raise C.SimRefusal("unsafe_dir") from None


def _ancestry(path: str) -> list:
    """``os.stat`` of ``path`` (existing, canonical) and of every directory above it, nearest first."""
    out = []
    try:
        while True:
            out.append(os.stat(path))
            parent = os.path.dirname(path)
            if parent == path:
                return out
            path = parent
    except (OSError, ValueError):
        raise C.SimRefusal("unsafe_dir") from None


def _depth_in(target: tuple, root: str):
    """How many names the target lies below ``root`` (0: it IS the root), or ``None`` when it is outside. Decided
    by file identity (``samestat``), never by spelling: a firmlink (``/System/Volumes/Data/...``), another letter
    case or Unicode form on a case-insensitive volume, or a symlink all name the same directory. A root or target
    that does not exist yet is matched through its deepest existing ancestor plus the missing names (compared
    case- and normalisation-insensitively, which can only refuse more)."""
    chain, tail = target
    try:
        real = os.path.realpath(root)
    except (OSError, ValueError):
        raise C.SimRefusal("unsafe_dir") from None
    _path, root_stat, root_tail = _anchor(real)
    if not root_tail:
        for i, st in enumerate(chain):
            if os.path.samestat(st, root_stat):
                return i + len(tail)
        return None
    if (os.path.samestat(chain[0], root_stat) and len(tail) >= len(root_tail)
            and all(_fold(a) == _fold(b) for a, b in zip(tail, root_tail))):
        return len(tail) - len(root_tail)
    return None


def _env_hermes_homes(env) -> list:
    """``$HOME/.hermes`` and ``$HERMES_HOME`` of the process environment (what ``SimDir.open`` reads) and of the
    CLI's ``env``."""
    roots = []
    for source in (os.environ, env):
        home, hermes_home = source.get("HOME"), source.get("HERMES_HOME")
        if isinstance(home, str) and home:
            roots.append(os.path.join(os.path.abspath(home), ".hermes"))
        if isinstance(hermes_home, str) and hermes_home:
            roots.append(os.path.abspath(hermes_home))
    return roots


def _outside_real_hermes(raw, env=None) -> None:
    """Refuse (``unsafe_dir``) a sim dir inside a Hermes home, existing or not yet created: the REAL one of this
    account (``~/.hermes`` with the home from the password database, whatever ``HOME`` says), ``$HOME/.hermes`` and
    ``$HERMES_HOME``. ``SimDir.open`` guards the last two by realpath spelling only; here containment is file
    identity, so path aliases (firmlink, letter case, symlinks) are refused as well."""
    if not isinstance(raw, str) or not os.path.isabs(raw):
        return                                          # SimDir.open refuses a relative path itself
    try:
        home = pwd.getpwuid(os.getuid()).pw_dir
    except (KeyError, OSError):
        raise C.SimRefusal("unsafe_dir") from None      # the real home is unknown: fail closed
    if not isinstance(home, str) or not os.path.isabs(home):
        raise C.SimRefusal("unsafe_dir")
    try:
        real = os.path.realpath(raw)
    except (OSError, ValueError):
        raise C.SimRefusal("unsafe_dir") from None
    path, _stat, tail = _anchor(real)
    target = (_ancestry(path), tail)
    roots = _env_hermes_homes(os.environ if env is None else env)
    roots.append(os.path.join(home, ".hermes"))
    for root in roots:
        if _depth_in(target, root) is not None:
            raise C.SimRefusal("unsafe_dir")


# ---------------------------------------------------------------- session


class _Session:
    """One verb's view of the sim dir; all reads and writes happen inside ``sim.locked()``."""

    def __init__(self, sim: C.SimDir, clock):
        self.sim = sim
        self.clock = clock
        self.now = clock()
        self._config = None
        self.config_missing = False

    def config(self) -> CFG.SimConfig:
        if self._config is None:
            try:
                doc = self.sim.read_json("config.json")
            except C.SimRefusal as exc:
                if exc.code == "malformed":
                    raise C.SimRefusal("config_invalid") from None
                raise
            if doc is None:
                self.config_missing = True
                raise C.SimRefusal("missing")
            self._config = CFG.config_from_doc(doc, now=self.now)
        return self._config

    def config_digest(self):
        return self.sim.raw_digest("config.json")

    def world(self):
        return CFG.component("world").SimWorld.load(self.sim)

    def records(self) -> tuple:
        return self.sim.read_records("pending.jsonl")

    def append(self, record: dict) -> int:
        return self.sim.append_record("pending.jsonl", {**record, "at": C.stamp(self.now)})

    def gate(self) -> C.Gate:
        return C.read_gate(self.sim, now=self.clock())

    def gate_for(self, proposal: C.Proposal, world):
        """A gate reader for ``proposal``: a ``target:`` latch on ANY ref it touches (with the world's records, e.g.
        the itinerary or order a cancelled booking belongs to) revokes it."""
        autonomy = CFG.component("autonomy")

        def read() -> C.Gate:
            return autonomy.widen(self.gate(), proposal, world.snapshot())
        return read

    def journal(self):
        return CFG.component("transactions").GuardedJournal(self.sim)


def _actor(policy) -> C.Actor:
    owner = policy.owner
    return C.Actor(owner.profile, "cli", owner.user_id)


def _resolve(records, token: str) -> str:
    if not isinstance(token, str) or PROPOSAL_TOKEN_RE.fullmatch(token) is None:
        raise C.SimRefusal("malformed")
    ids = sorted({r["proposal"]["proposal_id"] for r in records
                  if r.get("kind") == "proposal" and isinstance(r.get("proposal"), dict)
                  and isinstance(r["proposal"].get("proposal_id"), str)})
    hits = [i for i in ids if i.startswith(token)]
    if not hits:
        raise C.SimRefusal("missing")
    if len(hits) > 1:
        raise C.SimRefusal("ambiguous")
    return hits[0]


def _proposal(records, pid: str):
    for record in records:
        if record.get("kind") == "proposal" and record["proposal"].get("proposal_id") == pid:
            if set(record) != {"kind", "proposal", "config_digest", "at", "seq"}:
                raise C.SimRefusal("malformed")
            return C.Proposal.from_doc(record["proposal"]), record
    raise C.SimRefusal("missing")


def _approval(records, pid: str):
    """The latest approval recorded for ``pid``: ``(Approval, Terms | None, config_digest)`` or ``None``."""
    found = None
    for record in records:
        if record.get("kind") == "approval" and record.get("proposal_id") == pid:
            if set(record) != {"kind", "proposal_id", "approval", "terms", "config_digest", "at", "seq"}:
                raise C.SimRefusal("malformed")
            terms = None if record["terms"] is None else C.Terms.from_doc(record["terms"])
            found = (C.Approval.from_doc(record["approval"]), terms, record["config_digest"])
    return found


def _user_refused(records, pid: str) -> bool:
    return any(r.get("kind") == "refusal" and r.get("proposal_id") == pid and r.get("by") == "user"
               for r in records)


def _attempts(records) -> dict:
    """Everyday attempts: ``proposal id -> {"before": {ref: fingerprint | None}, "status": latest | None}``.
    ``run`` appends ``attempt`` (with the records as they were) BEFORE the one simulated call and
    ``attempt_result`` after it; ``recover`` appends a result from a read-only lookup. Damaged -> ``malformed``."""
    out: dict = {}
    for r in records:
        kind = r.get("kind")
        if kind == "attempt":
            before = r.get("before")
            if set(r) != _ATTEMPT_KEYS or not isinstance(r["proposal_id"], str) or not isinstance(before, dict) or \
                    not before or not all(isinstance(k, str) and (v is None or (isinstance(v, str) and
                                                                               C.FP_RE.fullmatch(v)))
                                          for k, v in before.items()):
                raise C.SimRefusal("malformed")
            out[r["proposal_id"]] = {"before": before, "status": None}
        elif kind == "attempt_result":
            if set(r) != _RESULT_KEYS or r.get("proposal_id") not in out or r["status"] not in ATTEMPT_STATUSES or \
                    r["code"] not in C.CODES and r["code"] != "ok":
                raise C.SimRefusal("malformed")
            out[r["proposal_id"]]["status"] = r["status"]
    return out


def _open_attempts(records) -> list:
    """Proposal ids whose everyday attempt has no result yet, or only ``unknown`` (in doubt)."""
    return [pid for pid, a in _attempts(records).items() if a["status"] in (None, "unknown")]


def _ledger_code(s: _Session):
    """``None`` when the replay ledger and its ``spent`` mirrors agree, else the refusal code."""
    try:
        CFG.component("autonomy").ReplayLedger(s.sim).check()
    except CFG.ComponentMissing:
        return None
    except C.SimRefusal as exc:
        return exc.code
    return None


def _journal_latest(s: _Session):
    """``(latest rows, None)`` or ``(None, code)`` for the guarded transaction journal."""
    try:
        return s.journal().latest(), None
    except CFG.ComponentMissing:
        return {}, None
    except C.SimRefusal as exc:
        return None, exc.code


def _store_doubt(s: _Session, name: str):
    """``(code, explanation)`` when ``name`` itself cannot be read (a half-written tail: ``recover`` seals it;
    anything else: damaged), else ``None``."""
    try:
        s.sim.read_records(name)
    except C.SimRefusal as exc:
        return exc.code, (f"{name} has a half-written record: run 'recover' first." if exc.code == "uncertain"
                          else f"{name} is damaged: {NEW_DIR}.")
    return None


def _in_doubt(s: _Session, records, *, consent: bool = False, transactions: bool = False):
    """``None`` when nothing blocks, else ``(code, explanation)``: an everyday attempt in doubt (always), a torn,
    damaged or lost replay ledger (``consent``: an approval could never count) or transaction journal
    (``transactions``: a duplicate could slip through). Nothing new is consented or run then."""
    if consent:
        doubt = _store_doubt(s, "ledger.jsonl")
        if doubt is not None:
            return doubt
        if _ledger_code(s) is not None:
            return "uncertain", LOST["ledger"]
    if transactions:
        doubt = _store_doubt(s, "journal.jsonl")
        if doubt is not None:
            return doubt
        _latest, code = _journal_latest(s)
        if code is not None:
            return code, LOST["journal"]
    if _open_attempts(records):
        return "uncertain", "An everyday attempt is still in doubt: run 'recover' first."
    return None


# ---------------------------------------------------------------- verbs


def _prepare_init(args, now):
    """Validate ``--config`` and ``--seed`` before anything is created or written (``config_invalid`` /
    ``malformed`` / ``missing``): a refused init leaves no directory and no file behind."""
    cfg = CFG.load_config(_read_input(args.config, CFG.CONFIG_LIMIT), now=now) if args.config else None
    world = None
    if args.seed:
        seed = C.loads_strict(_read_input(args.seed, MAX_INPUT), limit=MAX_INPUT)
        world = CFG.component("world").SimWorld(seed)
    return cfg, world


def _init(s: _Session, args) -> Result:
    cfg_new, seed_world = getattr(args, "prepared", (None, None))
    world_mod = CFG.component("world")
    has_world = s.sim.read_json("world.json") is not None
    if seed_world is not None and has_world and world_mod.SimWorld.load(s.sim).digest() != seed_world.digest():
        return _refused("changed", "This practice dir already holds a different world; nothing was changed.",
                        f"For another seed, {NEW_DIR}.")
    existing = s.sim.raw_digest("config.json")
    lines = []
    if cfg_new is not None:
        cfg = cfg_new
        s.sim.replace_json("config.json", cfg.to_doc())
        lines.append("Config replaced: approvals granted under the old config now refuse (sim:changed)."
                     if existing is not None else "Config installed.")
    elif existing is None:
        cfg = CFG.config_from_doc(CFG.default_config_doc(), now=s.now)
        s.sim.replace_json("config.json", cfg.to_doc())
        lines.append("Config installed: consent only through 'grant' on this CLI; no routine rules.")
    else:
        cfg = s.config()
        lines.append("Config kept.")
    if not has_world:
        world = seed_world if seed_world is not None else world_mod.SimWorld(DEMO.seed_world(s.now))
        s.sim.replace_json("world.json", world.snapshot())
        lines.append("Practice world created" + (" from your seed." if seed_world is not None else
                                                  " (fictional data; quotes are fresh for 15 minutes, 'requote' "
                                                  "refreshes them)."))
    else:
        lines.append("Practice world kept.")
    lines.append(f"Sim dir ready: profile {cfg.policy.profile}, route {cfg.policy.route}. Next: preview.")
    lines.append(C.SIM_FOOTER)
    return Result(EXIT_OK, lines, config_digest=s.config_digest())


def _preview(s: _Session, args) -> Result:
    cfg = s.config()
    policy = cfg.policy
    spec = C.spec_of(args.action)
    params = C.loads_strict(args.params)
    lane = args.lane or cfg.ui.default_lane
    evidence = tuple(sorted(set(args.evidence.split(",")))) if args.evidence else ("user",)
    world = s.world()
    autonomy, flows = CFG.component("autonomy"), CFG.component("flows")
    base = dict(action=args.action, profile=policy.profile, route=policy.route, lane=lane, evidence=evidence,
                created_at=s.now, expires_at=s.now + cfg.ui.proposal_ttl, world_digest=world.digest())
    if args.action in C.SENSITIVE and "terms_digest" not in params:
        draft = {**params, "terms_digest": "0" * 64}
        provisional = C.Proposal(proposal_id="p" + "0" * 32, params=draft, target=draft.get(spec.target_param),
                                 **base)
        terms = CFG.component("transactions").quote(world, provisional, now=s.now)
        params = {**params, "terms_digest": terms.digest()}
    proposal = C.Proposal(proposal_id=C.new_id("p"), params=params, target=params.get(spec.target_param), **base)
    decision = autonomy.decide(policy, proposal, now=s.now)
    preview = flows.preview(world, proposal, now=s.now)
    s.append({"kind": "proposal", "proposal": proposal.to_doc(), "config_digest": s.config_digest()})
    pid, confirm = proposal.proposal_id, proposal.digest()[:CONFIRM_LEN]
    lines = [f"Proposal {pid}: {args.action}, level {decision.level}, expires "
             f"{C.time_text(proposal.expires_at)}", *preview.lines(), *flows.consent_lines(proposal, preview)]
    if decision.ok and decision.via == "none":
        lines.append(f"No approval needed. Next: run {pid}")
    elif decision.ok and decision.via == "routine":
        lines.append(f"Covered by a routine rule. Next: run {pid}")
    else:
        lines.append(f"To consent to exactly this: grant {pid} --confirm {confirm}")
        lines.append(f"To decline: refuse {pid}")
    return Result(EXIT_OK, lines, proposal_id=pid, action=args.action, level=decision.level,
                  needs=preview.needs, confirm=confirm, taint=proposal.taint)


def _grant(s: _Session, args) -> Result:
    cfg = s.config()
    records = s.records()
    pid = _resolve(records, args.proposal)
    proposal, _record = _proposal(records, pid)
    if _user_refused(records, pid):
        return _refused("withdrawn")
    world = s.world()
    flows = CFG.component("flows")
    preview = flows.preview(world, proposal, now=s.now)
    lines = [*preview.lines(), *flows.consent_lines(proposal, preview)]
    confirm = proposal.digest()[:CONFIRM_LEN]
    decision = CFG.component("autonomy").decide(cfg.policy, proposal, now=s.now)
    if decision.ok and decision.via == "none":
        lines.append(f"No approval needed at level {decision.level}; nothing granted. Next: run {pid}")
        return Result(EXIT_OK, lines, proposal_id=pid, granted=False)
    if args.confirm != confirm:
        lines.append(f"Not granted. To consent to exactly this: grant {pid} --confirm {confirm}")
        return Result(EXIT_REFUSED, lines, "missing", proposal_id=pid, granted=False)
    if cfg.policy.owner.channel != "cli":                # run would refuse it: never mint consent that cannot count
        return _refused("wrong_actor", f"Not granted: {pid} (the configured owner consents through "
                                       f"'{cfg.policy.owner.channel}', not this CLI).")
    doubt = _in_doubt(s, records, consent=True, transactions=proposal.action in C.SENSITIVE)
    if doubt is not None:
        return _refused(doubt[0], f"Not granted: {pid}", doubt[1])
    code = C.gate_code(s.gate_for(proposal, world)(), proposal=proposal, now=s.now)
    if code is None and world.digest() != proposal.world_digest:
        code = "stale"
    if code is not None:
        return _refused(code, f"Not granted: {pid}")
    terms = None
    if proposal.action in C.SENSITIVE:
        terms = CFG.component("transactions").quote(world, proposal, now=s.now)
        if terms.digest() != proposal.params["terms_digest"]:
            return _refused("terms_changed", f"Not granted: {pid}")
        if not terms.fresh(s.now):
            return _refused("stale_evidence", f"Not granted: {pid}")
    approval = C.Approval.issue(proposal, actor=_actor(cfg.policy), now=s.now, terms=terms,
                                ttl=min(cfg.ui.approval_ttl, C.APPROVAL_TTL))
    s.append({"kind": "approval", "proposal_id": pid, "approval": approval.to_doc(),
              "terms": None if terms is None else terms.to_doc(), "config_digest": s.config_digest()})
    lines.append(f"Granted: approval {approval.approval_id} for {pid}; single use; expires "
                 f"{C.time_text(approval.expires_at)}")
    if proposal.action in C.SENSITIVE:
        lines.append("Restricted: run within 10 minutes, or grant again.")
    lines.append(f"Next: run {pid}")
    return Result(EXIT_OK, lines, proposal_id=pid, approval_id=approval.approval_id, granted=True)


def _refuse(s: _Session, args) -> Result:
    records = s.records()
    pid = _resolve(records, args.proposal)
    _proposal(records, pid)
    s.append({"kind": "refusal", "proposal_id": pid, "code": "withdrawn", "by": "user"})
    C.latch_revocation(s.sim, "proposal:" + pid, now=s.now)
    return Result(EXIT_OK, [f"Refused by you: {pid}. It can never run; any grant for it no longer counts.",
                            C.SIM_FOOTER], proposal_id=pid)


def _outcome_result(outcome: C.Outcome) -> Result:
    lines = []
    if outcome.status == "simulated":
        lines.append(f"Simulated {outcome.action}: done (ref {outcome.ref}).")
        exit_code = EXIT_OK
    elif outcome.status == "unknown":
        lines.append(f"Unknown: sim:uncertain ({outcome.action}). It may have happened in the simulated vendor.")
        lines.append(HINTS["uncertain"])
        exit_code = EXIT_UNKNOWN
    elif outcome.status == "failed":
        lines.append(f"Failed: sim:{outcome.code} ({outcome.action}). The simulated provider changed nothing.")
        exit_code = EXIT_REFUSED
    else:
        lines.append(f"Refused: sim:{outcome.code} ({outcome.action}). Nothing was called.")
        if outcome.code in HINTS:
            lines.append(HINTS[outcome.code])
        exit_code = EXIT_REFUSED
    if outcome.journal_seq:
        lines.append(f"Journal record: {outcome.journal_seq}")
    lines.append(C.SIM_FOOTER)
    return Result(exit_code, lines, "ok" if outcome.status == "simulated" else outcome.code,
                  outcome=outcome.to_doc())


def _run(s: _Session, args) -> Result:
    """Refusal precedence: withdrawn, then the gate (hold, STOP, revocation on any touched ref, expiry), then a
    config swap since consent (``changed``), then anything in doubt (``uncertain``, with the reason: an everyday
    attempt, or a lost ledger / journal this run would depend on), then an owner who cannot consent here
    (``wrong_actor``), then admission."""
    cfg = s.config()
    records = s.records()
    pid = _resolve(records, args.proposal)
    proposal, _record = _proposal(records, pid)
    world = s.world()

    def refused(code):
        return C.Outcome("refused", code, proposal.action, proposal.digest(), world.digest(), 0, None)

    found = _approval(records, pid)
    approval, terms, bound = found if found is not None else (None, None, None)
    gate = s.gate_for(proposal, world)
    entry, code, note = None, None, None
    if _user_refused(records, pid):
        code = "withdrawn"
    else:
        try:
            entry = gate()
        except C.SimRefusal as exc:
            code = exc.code
        else:
            code = C.gate_code(entry, proposal=proposal, approval=approval, now=s.clock())
    if code is None and approval is not None and bound != s.config_digest():
        code = "changed"
    if code is None:
        try:
            via = CFG.component("autonomy").decide(cfg.policy, proposal, now=s.clock())
            via = via.via if via.ok else "consent"
        except C.SimRefusal:
            via = "consent"
        doubt = _in_doubt(s, records, consent=via != "none", transactions=proposal.action in C.SENSITIVE)
        if doubt is not None:
            code, note = doubt
        elif via == "consent" and cfg.policy.owner.channel != "cli":
            code = "wrong_actor"
    if code is not None:
        outcome = refused(code)
    else:
        autonomy, ports = CFG.component("autonomy"), CFG.component("ports")
        actor = _actor(cfg.policy)
        ledger = autonomy.ReplayLedger(s.sim)

        def admit(p, a):
            return autonomy.admit(cfg.policy, p, a, actor=actor, gate=gate, ledger=ledger,
                                  world_digest=world.digest(), now=s.clock())

        port = ports.SimPort(world, clock=s.clock)          # the simulated provider sees SIM_NOW too
        if proposal.action in C.SENSITIVE:
            if approval is None:
                outcome = refused("missing")
            else:
                transactions = CFG.component("transactions")
                fn = transactions.book if proposal.action in PLACING else transactions.cancel
                outcome = fn(world, proposal, terms, approval, admit=admit, port=port, gate=gate, entry=entry,
                             journal=s.journal(), now=s.clock())
        else:
            decision = admit(proposal, approval)
            if not decision.ok:
                outcome = refused(decision.code)
            else:
                flows = CFG.component("flows")
                s.append({"kind": "attempt", "proposal_id": pid, "before": flows.before_state(world, proposal)})
                outcome = flows.execute(world, proposal, decision, port=port, gate=gate, entry=entry,
                                        approval=approval, now=s.clock())
                s.append({"kind": "attempt_result", "proposal_id": pid, "status": outcome.status,
                          "code": outcome.code})
    if outcome.status != "simulated":
        s.append({"kind": "refusal", "proposal_id": pid, "code": outcome.code, "by": "run"})
    result = _outcome_result(outcome)
    if note is not None:                                # the specific reason replaces the generic hint
        result.lines = [result.lines[0], note] + [line for line in result.lines[1:] if line != HINTS["uncertain"]]
    return result


def _count(items) -> str:
    counts: dict = {}
    for item in items:
        counts[item] = counts.get(item, 0) + 1
    return ", ".join(f"{k} {v}" for k, v in sorted(counts.items())) or "none"


def _store_line(s: _Session, label: str, name: str, field: str, latest_by: str = "") -> tuple:
    try:
        records = s.sim.read_records(name)
    except C.SimRefusal as exc:
        return f"{label}: sim:{exc.code} (run 'recover')", exc.code
    if latest_by:
        latest = {}
        for r in records:
            latest[str(r.get(latest_by))] = r
        records = tuple(latest.values())
    values = [r.get(field) if isinstance(r.get(field), str) and len(r.get(field)) <= 32 else "?" for r in records]
    return f"{label}: {_count(values)}", None


def _stop_damaged(s: _Session, gate: C.Gate) -> bool:
    return gate.stop_at is None and os.path.lexists(s.sim.path / "control" / "STOP")


def _status(s: _Session, _args) -> Result:
    gate = s.gate()
    lines = ["Simulation status (counts and codes only)"]
    lines.append("Gate: open" if not gate.held else f"Gate: held ({gate.hold_reason})")
    if _stop_damaged(s, gate):
        lines.append(f"Stop: control/STOP is damaged: every run stays refused; a STOP is never replaced: {NEW_DIR}")
    else:
        lines.append("Stop: none" if gate.stop_at is None else
                     f"Stop: set at {C.time_text(gate.stop_at)} (everything proposed or approved before it stays "
                     f"refused)")
    lines.append(f"Revocation latches: {len(gate.revoked)}")
    lines.append("Config: missing" if gate.config_digest is None else
                 f"Config: present ({gate.config_digest[:CONFIRM_LEN]})")
    recover = gate.hold_reason == "store_unavailable"
    line, problem = _store_line(s, "Pending", "pending.jsonl", "kind")
    lines.append(line)
    pending_ok = problem is None
    recover = recover or not pending_ok
    try:
        records = s.records()
        refusals = [r.get("code") for r in records if r.get("kind") == "refusal"]
        lines.append(f"Refusal codes: {_count(c if c in C.CODES else '?' for c in refusals)}")
        doubt = len(_open_attempts(records))
        lines.append(f"Everyday attempts in doubt: {doubt}")
        recover = recover or doubt > 0
    except C.SimRefusal as exc:
        if pending_ok:
            lines.append(f"Everyday attempts in doubt: sim:{exc.code} ({NEW_DIR})")
        else:
            lines.append("Everyday attempts in doubt: unknown until you run 'recover'")
    line, problem = _store_line(s, "Replay ledger", "ledger.jsonl", "kind")
    recover = recover or problem is not None
    ledger_code = _ledger_code(s) if problem is None and pending_ok else None
    if problem is None and not pending_ok:
        line += " (cannot check it until you run 'recover': pending.jsonl has a torn record)"
    elif ledger_code is not None:
        line = f"Replay ledger: sim:{ledger_code} ({LOST['ledger']})"
    lines.append(line)
    line, problem = _store_line(s, "Transactions (latest state)", "journal.jsonl", "kind", "key")
    recover = recover or problem is not None
    if problem is None and pending_ok:
        latest, code = _journal_latest(s)
        if code is not None:
            line = f"Transactions: sim:{code} ({LOST['journal']})"
        elif any(r["kind"] in OPEN_TXN for r in latest.values()):
            recover = True
    lines.append(line)
    try:
        snapshot = s.sim.read_json("world.json")
        if snapshot is None:
            lines.append("World: missing (run 'init')")
        else:
            try:
                CFG.component("world").SimWorld.load(s.sim)
            except CFG.ComponentMissing:
                pass
        lines += ["World " + line for line in DEMO.world_counts(snapshot or {})]
    except C.SimRefusal as exc:
        lines.append(f"World: sim:{exc.code} (world.json is damaged; the simulated vendor cannot be read: "
                     f"{NEW_DIR})")
    if recover:
        lines.append("Next: run 'recover' (it seals torn records and looks transactions and everyday attempts up "
                     "read-only).")
    lines.append(C.SIM_FOOTER)
    return Result(EXIT_OK, lines, held=gate.held, stopped=gate.stop_at is not None, revocations=len(gate.revoked))


def _hold(s: _Session, _args) -> Result:
    C.set_hold(s.sim, now=s.now)
    return Result(EXIT_OK, ["Hold: on. Every run is refused (sim:held) until 'resume'."])


def _resume(s: _Session, _args) -> Result:
    removed = C.clear_hold(s.sim)
    lines = ["Hold: cleared." if removed else "Hold: was not set."]
    gate = s.gate()
    if gate.stop_at is not None:
        lines.append(f"STOP stays: everything proposed or approved at or before {C.time_text(gate.stop_at)} "
                     f"stays refused.")
    if gate.held:
        lines.append(f"Gate still held ({gate.hold_reason}).")
    return Result(EXIT_OK, lines, held=gate.held)


def _stop(s: _Session, _args) -> Result:
    """A STOP epoch only ever moves forward: an existing STOP at or after ``now`` is kept (a second ``stop`` with an
    earlier clock must never re-open what the first refused), and a damaged STOP, which already holds every run,
    is never replaced."""
    gate = s.gate()
    if _stop_damaged(s, gate):
        return Result(EXIT_OK, ["STOP kept: control/STOP is damaged, so every run is already refused "
                                "(sim:stop_invalid). A STOP is never replaced or cleared: " + NEW_DIR + "."],
                      kept=True)
    if gate.stop_at is not None and gate.stop_at >= s.now:
        return Result(EXIT_OK, [f"STOP kept at {C.time_text(gate.stop_at)}: a STOP never moves back; everything "
                                f"proposed or approved at or before it stays refused (sim:stopped)."], kept=True)
    C.set_stop(s.sim, now=s.now)
    return Result(EXIT_OK, [f"STOP set at {C.time_text(s.now)}: every proposal and approval made so far is "
                            f"refused (sim:stopped), permanently. New previews after this moment can still run.",
                            "To remove the simulation completely, delete the sim dir."], kept=False)


def _revoke(s: _Session, args) -> Result:
    if not isinstance(args.key, str) or C.REVOKE_RE.fullmatch(args.key) is None:
        return _refused("malformed", "Keys: all | action:A | rule:A | target:REF | proposal:ID | approval:ID")
    seq = C.latch_revocation(s.sim, args.key, now=s.now)
    return Result(EXIT_OK, [f"Revoked: {args.key} (deny-only latch {seq}; permanent).",
                            "It also covers every proposal that touches this ref (itinerary, booking, order, "
                            "offer, document or source)." if args.key.startswith("target:") else
                            "It covers every matching proposal and approval."], key=args.key)


def _wrapped(head: str, items) -> list:
    lines, cur = [], head
    for item in items:
        if len(cur) + len(item) + 2 > C.MAX_LINE:
            lines.append(cur.rstrip(","))
            cur = "  " + item
        else:
            cur = f"{cur} {item}" if cur.endswith(":") else f"{cur}, {item}"
    lines.append(cur)
    return lines


def _requote(s: _Session, _args) -> Result:
    records = s.records()
    doubt = _in_doubt(s, records, transactions=True)
    latest, _code = _journal_latest(s)
    if doubt is None and any(r["kind"] in OPEN_TXN for r in latest.values()):
        doubt = "uncertain", "A transaction is still in doubt: run 'recover' first."
    if doubt is not None:
        return _refused(doubt[0], "Nothing requoted.", doubt[1])
    refreshed = s.world().requote(s.now)
    if not refreshed:
        return Result(EXIT_OK, ["Requoted: nothing to refresh (every quote is current, or the simulated vendor "
                                "cannot answer for it).", C.SIM_FOOTER], refreshed=[])
    lines = [f"Requoted at {C.time_text(s.now)} by the simulated vendor: {len(refreshed)} quote(s) refreshed "
             f"(prices and rules are the vendor's own).", *_wrapped("Refreshed:", refreshed),
             "The world changed: earlier previews and grants no longer count (sim:stale). Preview and grant the "
             "new terms.", C.SIM_FOOTER]
    return Result(EXIT_OK, lines, refreshed=refreshed)


def _recover(s: _Session, _args) -> Result:
    sealed = [name for name in STORES if s.sim.seal_torn(name)]
    lines = [f"Sealed torn records: {', '.join(sealed) or 'none'} (a torn record never took effect)."]
    if "control/revocations.jsonl" in sealed:
        lines.append("Dropped a torn revocation latch: it never took effect. 'revoke' again if you still want it.")
    world = s.world()
    transactions = CFG.component("transactions")
    stuck = 0
    try:
        outcomes = transactions.recover(world, s.journal(), now=s.now)
    except C.SimRefusal as exc:
        outcomes = []
        stuck += 1
        lines.append(f"Transactions: sim:{exc.code} ({LOST['journal']})" if exc.code == "uncertain" else
                     f"Transactions: sim:{exc.code} (journal.jsonl is damaged: {NEW_DIR})")
    for outcome in outcomes:
        lines.append(f"Transaction {outcome.action} ref {outcome.ref}: {outcome.status} {outcome.code}")
    lines.append(f"Reconciled {len(outcomes)} transaction(s) by read-only lookup; nothing was re-submitted.")
    records = s.records()
    flows = CFG.component("flows")
    everyday = []
    attempts = _attempts(records)
    for pid in _open_attempts(records):
        proposal, _record = _proposal(records, pid)
        status, code = flows.reconcile(world, proposal, attempts[pid]["before"])
        s.append({"kind": "attempt_result", "proposal_id": pid, "status": status, "code": code})
        everyday.append(status)
        lines.append(f"Everyday {proposal.action} ref {proposal.target}: {status} {code}")
    lines.append(f"Reconciled {len(everyday)} everyday attempt(s) by read-only lookup; nothing was called again.")
    unknown = sum(1 for o in outcomes if o.status == "unknown") + everyday.count("unknown")
    if unknown:
        lines.append(f"Still unknown: {unknown}. The vendor lookup was unavailable; run 'recover' again later.")
    lines.append(C.SIM_FOOTER)
    exit_code = EXIT_UNKNOWN if unknown else (EXIT_REFUSED if stuck else EXIT_OK)
    return Result(exit_code, lines, sealed=sealed, unknown=unknown, outcomes=[o.to_doc() for o in outcomes],
                  everyday=everyday)


def _demo(_s: _Session, _args, env) -> Result:
    raw = env.get("SIM_NOW")
    now = C.parse_time(raw) if raw else None
    return Result(EXIT_OK, DEMO.run_demo(now))


VERBS = {"init": _init, "preview": _preview, "grant": _grant, "refuse": _refuse, "run": _run, "status": _status,
         "hold": _hold, "resume": _resume, "stop": _stop, "revoke": _revoke, "requote": _requote,
         "recover": _recover}


def _dispatch(args, env, clock) -> tuple:
    _outside_real_hermes(args.sim_dir, env)
    if args.verb == "init":
        args.prepared = _prepare_init(args, clock())
    sim = C.SimDir.open(args.sim_dir, create=(args.verb == "init"))
    with sim.locked():
        session = _Session(sim, clock)
        try:
            result = _demo(session, args, env) if args.verb == "demo" else VERBS[args.verb](session, args)
        except C.SimRefusal as exc:
            if exc.code != "missing" or not session.config_missing:
                raise
            result = Result(EXIT_REFUSED, ["refused: sim:missing", "config.json is missing: run 'init' (add "
                                           "--config FILE to install your own)."], "missing")
        json_default = False
        if args.verb != "demo":
            try:
                json_default = session.config().ui.json_output
            except C.SimRefusal:
                json_default = False          # no or invalid config: the verb already reported what it could
    return result, json_default


def _emit(out, verb: str, result: Result, as_json: bool) -> None:
    lines = [DEMO.bounded(line) for line in result.lines]
    if as_json:
        doc = {"schema": C.SCHEMA, "verb": verb, "exit": result.exit_code, "code": result.code,
               "lines": lines, **result.data}
        out.write(json.dumps(doc, sort_keys=True, separators=(",", ":"), ensure_ascii=False) + "\n")
    else:
        out.write("".join(line + "\n" for line in lines))
    out.flush()


def main(argv=None, *, env=None, out=None) -> int:
    """Run one verb; returns the exit status (see module doc)."""
    env = os.environ if env is None else env
    out = sys.stdout if out is None else out
    try:
        args = _parser().parse_args(argv)
    except SystemExit as exc:
        return EXIT_OK if exc.code in (0, None) else EXIT_USAGE
    as_json = args.json
    try:
        clock = _clock(env)
        result, json_default = _dispatch(args, env, clock)
        as_json = as_json or json_default
    except CFG.ComponentMissing as exc:
        result = Result(EXIT_REFUSED, [f"refused: sim:missing (component rubysim.{exc.component} is not "
                                       f"installed in this checkout)"], "missing", component=exc.component)
    except C.SimRefusal as exc:
        result = _refused(exc.code)
    _emit(out, args.verb, result, as_json)
    return result.exit_code
