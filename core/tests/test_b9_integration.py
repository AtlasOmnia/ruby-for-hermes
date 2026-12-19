"""Ruby Beta 9 integration: the simulation modules end to end, without test doubles.

Every test runs the REAL ``rubysim`` modules (autonomy, world, flows, transactions, recommendation, ports, config,
cli, demo) against a durable, owner-only ``SimDir`` under the runner's scratch TMPDIR, with a fixed clock and
fictional data. Covered here:

* all thirteen actions through the CLI -> admit -> execute / book / cancel -> SimPort ->
  SimWorld, with every write persisted and every consent single use;
* the deterministic demo, twice, byte-equal to the golden;
* the $186 hotel replacement as two separate transactions with separate fresh approvals (and its refusals);
* lost responses (read back; or unknown while the vendor is unreadable, then recovered read-only), crashes after
  the vendor call or before the world persisted, and a fresh process recovering after restart;
* two processes racing on one approval;
* the replay-ledger loss guard: a deleted, truncated or rewritten ``ledger.jsonl`` never lets a spent approval run
  again and never restarts a routine cap (fails closed ``uncertain``);
* the recommendation bridge over the real world.

These tests use the in-memory port. The private Hermes registry route (``sim-registry``) requires
a separate sandboxed host and is not covered here.
Simulation only: nothing here reaches a network, a provider, a live profile or the Hands executor.
"""
from __future__ import annotations

import importlib
import io
import json
import os
import re
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

pytest.importorskip("pwd", reason="The simulator CLI requires Unix account lookup")

from rubysim import autonomy, cli, config as CFG, contract as C, demo, flows, ports, recommendation, transactions as T
from rubysim import world as W

UTC = timezone.utc
CORE = Path(__file__).resolve().parents[1]
FIX = CORE / "tests" / "fixtures" / "b9"
GOLDEN = FIX / "demo.golden.txt"
T0 = datetime(2026, 12, 16, 15, 0, 0, tzinfo=UTC)
PID_RE = re.compile(r"Proposal (p[0-9a-f]{32}):")
CONFIRM_RE = re.compile(r"--confirm ([0-9a-f]{12})")
REAL = ("autonomy", "world", "flows", "transactions", "recommendation", "ports", "hermes_port", "legacy", "config",
        "cli", "demo", "contract")


def stamp(minutes: int = 0) -> str:
    return C.time_text(T0 + timedelta(minutes=minutes))


def run_cli(sim: Path, *args, at: int = 0):
    out = io.StringIO()
    code = cli.main(["--sim-dir", str(sim), *args], env={"SIM_NOW": stamp(at)}, out=out)
    return code, out.getvalue()


def preview(sim: Path, action: str, params: dict, at: int = 0):
    code, text = run_cli(sim, "preview", action, "--params", json.dumps(params), at=at)
    assert code == 0, text
    m = CONFIRM_RE.search(text)
    return PID_RE.search(text).group(1), (m.group(1) if m else None), text


def grant(sim: Path, pid: str, confirm: str, at: int = 0) -> str:
    code, text = run_cli(sim, "grant", pid, "--confirm", confirm, at=at)
    assert code == 0 and "Granted: approval" in text, text
    return text


def consent_run(sim: Path, action: str, params: dict, at: int = 0):
    pid, confirm, ptext = preview(sim, action, params, at=at)
    if confirm is not None:
        grant(sim, pid, confirm, at=at)
    code, text = run_cli(sim, "run", pid, at=at)
    return pid, code, text, ptext


def world_doc(sim: Path) -> dict:
    return json.loads((sim / "world.json").read_text(encoding="utf-8"))


def records(sim: Path, name: str) -> list:
    path = sim / name
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []


def latest_journal(sim: Path) -> dict:
    out = {}
    for row in records(sim, "journal.jsonl"):
        out[row["key"]] = row["kind"]
    return out


def init(sim: Path, *extra, at: int = 0):
    code, text = run_cli(sim, "init", *extra, at=at)
    assert code == 0, text
    return text


@pytest.fixture
def sim(tmp_path):
    return tmp_path / "practice"


def _child_env() -> dict:
    return {"HOME": os.environ["HOME"], "TMPDIR": os.environ.get("TMPDIR", "/nonexistent"), "PATH": "/usr/bin:/bin",
            "LANG": "C.UTF-8", "PYTHONDONTWRITEBYTECODE": "1", "PYTHONNOUSERSITE": "1",
            "HERMES_HOME": os.environ.get("HERMES_HOME", "/nonexistent")}


CHILD = r"""
import os, sys
sys.path.insert(0, sys.argv[1])
from rubysim import cli, transactions, world
module, point = {"transactions": transactions, "world": world, "none": None}[sys.argv[2]], sys.argv[3]
if module is not None:
    def crash(name):
        if name == point:
            os._exit(9)
    module._checkpoint = crash
sys.exit(cli.main(sys.argv[5:], env={"SIM_NOW": sys.argv[4]}))
"""


def child(sim: Path, *args, crash=("none", ""), at: int = 0, wait=True):
    argv = [sys.executable, "-B", "-c", CHILD, str(CORE), crash[0], crash[1], stamp(at), "--sim-dir", str(sim), *args]
    proc = subprocess.Popen(argv, env=_child_env(), cwd=str(CORE), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            text=True)
    if not wait:
        return proc
    out, err = proc.communicate(timeout=120)
    return proc.returncode, out, err


# ==================================================================== no doubles

def test_every_component_is_the_real_module_from_this_checkout():
    for name in REAL:
        mod = importlib.import_module("rubysim." + name)
        assert Path(mod.__file__).resolve().parent == CORE / "rubysim", name
    for name in CFG.COMPONENTS:
        assert CFG.component(name) is importlib.import_module("rubysim." + name), name


# ==================================================================== all thirteen actions, durable, through the CLI

def test_all_thirteen_actions_run_end_to_end_once_each_and_never_twice(sim):
    init(sim)
    w = world_doc(sim)
    fp = C.fingerprint
    steps = [
        ("task.create", {"task_ref": "task-int", "title": "Integration task", "due_date": "2027-01-05"}, 0),
        ("task.reschedule", lambda w: {"task_ref": "task-passport", "seen": fp(w["tasks"]["task-passport"]),
                                       "due_date": "2026-12-22"}, 0),
        ("email.draft", {"draft_ref": "draft-int", "to": ["front-desk@harbor-lane.example"],
                         "subject": "Integration", "body": "Hello,\nfictional practice draft."}, 0),
        ("document.organize", lambda w: {"batch_ref": "batch-int", "moves": [
            {"doc_ref": "doc-receipt-1", "seen": fp(w["documents"]["doc-receipt-1"]), "to_folder": "Receipts"}]}, 0),
        ("calendar.hold", {"hold_ref": "hold-int", "start": "2027-01-14T08:00:00Z", "end": "2027-01-14T10:00:00Z",
                           "title": "Integration hold"}, 0),
        ("calendar.release", lambda w: {"hold_ref": "hold-int", "seen": fp(w["calendar"]["hold-int"])}, 0),
        ("meeting.materials", {"meeting_ref": "meet-int", "sources": ["doc-itinerary"],
                               "title": "Integration materials"}, 0),
        ("delivery.track", {"shipment_ref": "ship-boots", "status": "out_for_delivery", "observed_at": stamp(-5)}, 0),
        ("return.track", {"return_ref": "ret-int", "status": "initiated", "observed_at": stamp(-5)}, 0),
        ("reservation.book", {"itinerary_ref": "trip-lisbon-jan", "offer_ref": "offer-h2"}, 1),
        ("reservation.cancel", lambda w: {"itinerary_ref": "trip-lisbon-jan", "booking_ref": "bk-h1-seed",
                                          "replacement_ref": [r for r in w["reservations"] if r != "bk-h1-seed"][0]},
         2),
        ("purchase.place", {"order_ref": "order-adapter", "offer_ref": "offer-adapter"}, 3),
        ("purchase.cancel", lambda w: {"order_ref": list(w["orders"])[0]}, 4),
    ]
    assert sorted(a for a, _, _ in steps) == sorted(C.ACTIONS)
    ran = []
    for action, params, at in steps:
        w = world_doc(sim)
        params = params(w) if callable(params) else params
        pid, code, text, ptext = consent_run(sim, action, params, at=at)
        assert code == 0 and f"Simulated {action}: done" in text, (action, ptext, text)
        assert C.SIM_FOOTER in text
        ran.append((pid, action, at))

    w = world_doc(sim)
    assert w["tasks"]["task-int"]["state"] == "open"
    assert w["tasks"]["task-passport"]["due_date"] == "2026-12-22"
    assert w["drafts"]["draft-int"]["state"] == "draft"
    assert w["documents"]["doc-receipt-1"] == {"folder": "Receipts", "state": "filed"}
    assert w["calendar"]["hold-int"]["state"] == "released"
    assert w["materials"]["meet-int"]["state"] == "prepared"
    assert w["shipments"]["ship-boots"]["status"] == "out_for_delivery"
    assert w["returns"]["ret-int"]["status"] == "initiated"
    replacement = [r for r in w["reservations"] if r != "bk-h1-seed"][0]
    assert w["reservations"]["bk-h1-seed"]["state"] == "cancelled"
    assert w["reservations"][replacement]["state"] == "confirmed"
    assert [o["state"] for o in w["orders"].values()] == ["cancelled"]

    consumed = [r for r in records(sim, "ledger.jsonl") if r["kind"] == "consumed"]
    assert len(consumed) == 10                                    # 6 ask + 4 restricted; observe/prepare spend none
    assert len({r["approval_id"] for r in consumed}) == 10
    mirrors = [r for r in records(sim, "pending.jsonl") if r["kind"] == "spent"]
    assert [m["ledger_seq"] for m in mirrors] == list(range(1, 11))
    assert sorted(latest_journal(sim).values()) == ["confirmed"] * 4

    before = (sim / "world.json").read_bytes()
    for pid, action, at in ran:
        code, text = run_cli(sim, "run", pid, at=at)
        assert code == 1 and "Refused: sim:" in text, (action, text)
    assert (sim / "world.json").read_bytes() == before            # nothing ran twice

    code, text = run_cli(sim, "status", at=5)
    assert code == 0 and "Replay ledger: consumed 10" in text and "Transactions (latest state): confirmed 4" in text
    for private in ("Integration task", "front-desk", "harbor-lane-test-hotel", "861", "1,047", "Lisbon"):
        assert private not in text


# ==================================================================== deterministic demo

def test_demo_twice_is_byte_identical_and_equals_the_golden(sim):
    init(sim)
    first, second = run_cli(sim, "demo"), run_cli(sim, "demo")              # same SIM_NOW, same bytes
    assert first[0] == second[0] == 0
    assert first[1] == second[1] == GOLDEN.read_text(encoding="utf-8")
    moved = run_cli(sim, "demo", at=37)                                    # another clock: deterministic too
    assert moved == run_cli(sim, "demo", at=37) and moved[1] != first[1]
    assert "unknown sim:uncertain (purchase.place)" in first[1]
    assert "recover: simulated ok (purchase.place" in first[1]
    assert "saving: USD 186.00" in first[1]


# ==================================================================== library harness (durable state)

class Lib:
    """The orchestrator role (CLI ``run``) written out: one lock around admit -> commit, durable ledger and journal."""

    def __init__(self, path: Path, seed: dict, now: datetime):
        self.sim = C.SimDir.open(str(path), create=True)
        self.now = now
        doc = CFG.default_config_doc()
        with self.sim.locked():
            self.sim.replace_json("config.json", doc)
            W.SimWorld(seed, sim=self.sim)
        self.cfg = CFG.config_from_doc(doc, now=now)
        owner = self.cfg.policy.owner
        self.actor = C.Actor(owner.profile, "cli", owner.user_id)
        self.calls = []
        self.consented = {}                                          # approval id -> the terms shown at grant

    def world(self):
        return W.SimWorld.load(self.sim)

    def propose(self, action: str, params: dict, *, world=None) -> C.Proposal:
        world = world or self.world()
        spec = C.spec_of(action)
        return C.Proposal(proposal_id=C.new_id("p"), action=action, params=params,
                          target=params[spec.target_param], profile=self.cfg.policy.profile,
                          route=self.cfg.policy.route, lane="personal", evidence=("user",), created_at=self.now,
                          expires_at=self.now + timedelta(hours=1), world_digest=world.digest())

    def grant(self, proposal: C.Proposal):
        terms = T.quote(self.world(), proposal, now=self.now) if proposal.action in C.SENSITIVE else None
        approval = C.Approval.issue(proposal, actor=self.actor, now=self.now, terms=terms, ttl=timedelta(minutes=30))
        self.consented[approval.approval_id] = terms
        return approval

    def run(self, proposal: C.Proposal, approval, terms=None) -> C.Outcome:
        """``terms``: the consented terms recorded at grant (as the CLI does), unless given explicitly."""
        with self.sim.locked():
            world = self.world()
            inner = ports.SimPort(world, clock=lambda: self.now)
            calls = self.calls

            class Port:
                route = inner.route

                def call(self, tool, args):
                    calls.append(tool)
                    return inner.call(tool, args)

            ledger = autonomy.ReplayLedger(self.sim)

            def gate():
                return C.read_gate(self.sim, now=self.now)

            def admit(p, a):
                return autonomy.admit(self.cfg.policy, p, a, actor=self.actor, gate=gate, ledger=ledger,
                                      world_digest=world.digest(), now=self.now)

            entry = gate()
            if proposal.action in C.SENSITIVE:
                fn = T.book if proposal.action in ("reservation.book", "purchase.place") else T.cancel
                terms = terms or self.consented.get(approval.approval_id)
                return fn(world, proposal, terms, approval, admit=admit, port=Port(), gate=gate, entry=entry,
                          journal=T.TxnJournal(self.sim), now=self.now)
            decision = admit(proposal, approval)
            if not decision.ok:
                return C.Outcome("refused", decision.code, proposal.action, proposal.digest(), world.digest(), 0, None)
            return flows.execute(world, proposal, decision, port=Port(), gate=gate, entry=entry, approval=approval,
                                 now=self.now)


def test_hotel_cancellation_is_a_separate_transaction_with_its_own_fresh_approval(tmp_path):
    h = Lib(tmp_path / "hotel", demo.seed_world(T0), T0)
    snap = h.world().snapshot()
    h2_terms = C.Terms.from_doc(snap["offers"]["offer-h2"])
    book = h.propose("reservation.book", {"itinerary_ref": "trip-lisbon-jan", "offer_ref": "offer-h2",
                                          "terms_digest": h2_terms.digest()})
    replacement = C.vendor_ref("reservation.book", C.proposal_txn_key(book))
    h1_cancel = C.Terms.from_doc(snap["reservations"]["bk-h1-seed"]["cancel_terms"])
    cancel_params = {"itinerary_ref": "trip-lisbon-jan", "booking_ref": "bk-h1-seed", "replacement_ref": replacement,
                     "terms_digest": h1_cancel.digest()}

    early = h.propose("reservation.cancel", cancel_params)
    out = h.run(early, h.grant(early))
    assert (out.status, out.code, h.calls) == ("refused", "replacement_unconfirmed", [])

    a_book = h.grant(book)
    out = h.run(book, a_book)
    assert (out.status, out.code, out.ref) == ("simulated", "ok", replacement) and len(h.calls) == 1

    h.now = T0 + timedelta(minutes=3)
    cancel = h.propose("reservation.cancel", cancel_params)
    out = h.run(cancel, a_book, terms=T.quote(h.world(), cancel, now=h.now))   # the booking's approval never counts
    assert (out.status, out.code) == ("refused", "approval_scope") and len(h.calls) == 1
    old = h.grant(cancel)
    h.now = T0 + timedelta(minutes=14)
    out = h.run(cancel, old)                                         # 11 minutes old
    assert (out.status, out.code) == ("refused", "needs_fresh_approval") and len(h.calls) == 1
    fresh = h.grant(cancel)
    out = h.run(cancel, fresh)
    assert (out.status, out.code, out.ref) == ("simulated", "ok", "bk-h1-seed") and len(h.calls) == 2
    out = h.run(cancel, fresh)
    assert out.status == "refused" and len(h.calls) == 2

    snap = h.world().snapshot()
    assert snap["reservations"]["bk-h1-seed"]["state"] == "cancelled"
    assert snap["reservations"][replacement]["state"] == "confirmed"
    paid = C.Terms.from_doc(snap["reservations"][replacement]["cancel_terms"]).amount_cents
    assert h1_cancel.amount_cents - paid == 18600                    # the $186 saving
    keys = {r["key"]: r["kind"] for r in T.TxnJournal(h.sim).records()}
    assert sorted(keys.values()) == ["confirmed", "confirmed"]


def test_recommendation_bridge_drives_book_then_separate_cancel_over_the_real_world(tmp_path):
    now = datetime(2027, 3, 9, 15, 0, tzinfo=UTC)
    h = Lib(tmp_path / "rec", json.loads((FIX / "d_world.json").read_text(encoding="utf-8")), now)
    rec = recommendation.parse_recommendation((FIX / "d_recommendation.json").read_bytes(), now=now)

    def assess():
        return recommendation.assess(rec, world=h.world(), now=h.now, journal=T.TxnJournal(h.sim),
                                     profile=h.cfg.policy.profile, route=h.cfg.policy.route)

    verdict, code, props = assess()
    assert (verdict, code, [p.action for p in props]) == ("ask_fresh_approval", None, ["reservation.book"])
    assert all(not isinstance(x, C.Approval) for x in props)       # an assessment is never consent
    out = h.run(props[0], h.grant(props[0]))
    assert (out.status, out.code) == ("simulated", "ok")
    verdict, code, props = assess()
    assert (verdict, [p.action for p in props]) == ("ask_fresh_approval", ["reservation.cancel"])
    assert props[0].params["replacement_ref"] == out.ref
    out = h.run(props[0], h.grant(props[0]))
    assert (out.status, out.code) == ("simulated", "ok") and len(h.calls) == 2
    assert assess()[:2] == ("refused", "handled")


# ==================================================================== lost responses, crashes and restart

def _vref_adapter() -> str:
    return demo.adapter_order_ref(T0)


def test_lost_response_with_an_unreadable_vendor_is_unknown_until_recovery_finds_it(sim, tmp_path):
    seed = demo.seed_world(T0)
    seed["faults"]["lookup_unavailable"] = [_vref_adapter()]
    seed_file = tmp_path / "seed.json"
    seed_file.write_text(json.dumps(seed), encoding="utf-8")
    init(sim, "--seed", str(seed_file))
    pid, code, text, _ = consent_run(sim, "purchase.place", {"order_ref": "order-adapter",
                                                             "offer_ref": "offer-adapter"})
    assert code == 3 and "Unknown: sim:uncertain" in text
    orders = world_doc(sim)["orders"]
    assert list(orders) == [_vref_adapter()]                         # it did happen at the simulated vendor
    code, text = run_cli(sim, "status")
    assert "Transactions (latest state): unknown 1" in text and "Next: run 'recover'" in text

    code, text = run_cli(sim, "preview", "purchase.cancel", "--params", json.dumps({"order_ref": _vref_adapter()}),
                         at=1)
    assert code == 1 and "sim:uncertain" in text                     # nothing more on that order until recovered
    code, text = run_cli(sim, "run", pid, at=1)
    assert code == 1 and "Refused: sim:" in text                     # and the order itself never runs again
    code, text = run_cli(sim, "recover", at=2)
    assert code == 3 and "Still unknown: 1" in text                  # lookup still down: stays unknown

    sim_dir = C.SimDir.open(str(sim))                                # the simulated vendor answers again
    with sim_dir.locked():
        doc = sim_dir.read_json("world.json")
        doc["faults"]["lookup_unavailable"] = []
        sim_dir.replace_json("world.json", doc)
    code, text = run_cli(sim, "recover", at=3)
    assert code == 0 and "simulated ok" in text and "nothing was re-submitted" in text
    assert world_doc(sim)["orders"] == orders                         # one order, never re-submitted
    assert list(latest_journal(sim).values()) == ["confirmed"]


@pytest.mark.parametrize("crash, final, orders", [
    (("transactions", "called"), "confirmed", 1),          # the vendor took it, the answer was lost with the process
    (("transactions", "submitted"), "failed", 0),          # journalled submitted, never called
    (("world", "before_persist"), "failed", 0),            # the vendor crashed before keeping it
    (("world", "persisted"), "confirmed", 1),              # kept, then the process died
])
def test_a_crash_mid_transaction_is_recovered_read_only_by_a_fresh_process(sim, crash, final, orders):
    init(sim)
    pid, confirm, _ = preview(sim, "purchase.place", {"order_ref": "order-adapter", "offer_ref": "offer-adapter"})
    grant(sim, pid, confirm)
    code, out, err = child(sim, "run", pid, crash=crash)
    assert code == 9, (out, err)
    assert len(world_doc(sim)["orders"]) == orders
    code, text = run_cli(sim, "run", pid)                            # the same proposal after restart
    assert code == 1 and "Refused: sim:" in text
    code, out, err = child(sim, "recover", at=1)                     # a new process reconciles
    assert code == 0, (out, err)
    assert "nothing was re-submitted" in out
    assert list(latest_journal(sim).values()) == [final]
    assert len(world_doc(sim)["orders"]) == orders                   # recovery never placed anything
    code, out, err = child(sim, "recover", at=2)
    assert code == 0 and list(latest_journal(sim).values()) == [final]   # idempotent


def test_two_processes_racing_on_one_approval_simulate_it_exactly_once(sim):
    init(sim)
    pid, confirm, _ = preview(sim, "task.create", {"task_ref": "task-race", "title": "Race", "due_date": None})
    grant(sim, pid, confirm)
    procs = [child(sim, "run", pid, wait=False) for _ in range(3)]
    results = [(p.wait(timeout=120), p.stdout.read(), p.stderr.read()) for p in procs]
    for p in procs:
        p.stdout.close()
        p.stderr.close()
    codes = sorted(r[0] for r in results)
    assert codes == [0, 1, 1], results
    assert list(world_doc(sim)["tasks"]).count("task-race") == 1
    assert sum(1 for r in records(sim, "ledger.jsonl") if r["kind"] == "consumed") == 1


# ==================================================================== replay-ledger loss guard

def _crashed_admit(sim: Path, pid: str) -> None:
    """A run that consumed its approval and then died before the commit (consume-before-act)."""
    s = C.SimDir.open(str(sim))
    with s.locked():
        cfg = CFG.config_from_doc(s.read_json("config.json"), now=T0)
        pending = s.read_records("pending.jsonl")
        doc = [r for r in pending if r["kind"] == "proposal" and r["proposal"]["proposal_id"] == pid][0]["proposal"]
        adoc = [r for r in pending if r["kind"] == "approval" and r["proposal_id"] == pid][-1]["approval"]
        proposal, approval = C.Proposal.from_doc(doc), C.Approval.from_doc(adoc)
        owner = cfg.policy.owner
        decision = autonomy.admit(cfg.policy, proposal, approval, actor=C.Actor(owner.profile, "cli", owner.user_id),
                                  gate=lambda: C.read_gate(s, now=T0), ledger=autonomy.ReplayLedger(s),
                                  world_digest=W.SimWorld.load(s).digest(), now=T0)
    assert decision.ok and decision.via == "approval"


def _granted_task(sim: Path, ref: str) -> str:
    pid, confirm, _ = preview(sim, "task.create", {"task_ref": ref, "title": "Ledger guard", "due_date": None})
    grant(sim, pid, confirm)
    return pid


def test_a_spent_approval_is_refused_replayed_while_the_ledger_is_intact(sim):
    init(sim)
    pid = _granted_task(sim, "task-guard")
    _crashed_admit(sim, pid)
    code, text = run_cli(sim, "run", pid)
    assert code == 1 and "sim:replayed" in text
    assert "task-guard" not in world_doc(sim)["tasks"]


def test_deleting_the_ledger_never_lets_a_spent_approval_run_again(sim):
    init(sim)
    pid = _granted_task(sim, "task-guard")
    _crashed_admit(sim, pid)
    (sim / "ledger.jsonl").unlink()
    code, text = run_cli(sim, "run", pid)
    assert code == 1 and "sim:uncertain" in text, text
    assert "task-guard" not in world_doc(sim)["tasks"]
    code, text = run_cli(sim, "status")
    assert "Replay ledger: sim:uncertain" in text and "start a new practice dir" in text


@pytest.mark.parametrize("damage", ["truncate", "rewrite"])
def test_cutting_short_or_rewriting_the_ledger_never_lets_a_spent_approval_run_again(sim, damage):
    init(sim)
    first, second = _granted_task(sim, "task-one"), _granted_task(sim, "task-two")
    _crashed_admit(sim, first)
    _crashed_admit(sim, second)
    lines = (sim / "ledger.jsonl").read_bytes().splitlines(keepends=True)
    assert len(lines) == 2
    if damage == "truncate":
        data = lines[0]
    else:                                                            # a well-formed row for some other approval
        row = json.loads(lines[1])
        row["approval_id"], row["nonce"] = "a" + "0" * 32, "0" * 32
        data = lines[0] + C.dumps(row) + b"\n"
    (sim / "ledger.jsonl").write_bytes(data)
    code, text = run_cli(sim, "run", second)
    assert code == 1 and "sim:uncertain" in text, text
    assert "task-two" not in world_doc(sim)["tasks"]


def test_deleting_the_ledger_never_restarts_a_routine_daily_cap(sim, tmp_path):
    cfg = tmp_path / "routine.json"
    cfg.write_text((FIX / "e_config_routine.json").read_text(encoding="utf-8"), encoding="utf-8")
    init(sim, "--config", str(cfg))
    hold = {"start": "2026-12-17T07:00:00Z", "end": "2026-12-17T08:00:00Z", "title": "Gym"}
    pid, confirm, text = preview(sim, "calendar.hold", {"hold_ref": "hold-gym", **hold})
    assert confirm is None and "Covered by a routine rule" in text
    assert run_cli(sim, "run", pid)[0] == 0
    pid2, _, _ = preview(sim, "calendar.hold", {"hold_ref": "hold-gym-2", **hold}, at=1)
    code, text = run_cli(sim, "run", pid2, at=1)
    assert code == 1 and "sim:level" in text                         # one routine use per UTC day
    (sim / "ledger.jsonl").unlink()
    code, text = run_cli(sim, "run", pid2, at=1)
    assert code == 1 and "sim:uncertain" in text, text               # the cap does not restart
    assert list(world_doc(sim)["calendar"]) == ["hold-gym"]
