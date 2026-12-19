"""Simulation regressions and documented same-owner trust limits.

Use disposable directories, fixed clocks and fictional data without network or host imports.
"""
from __future__ import annotations

import ast
import dataclasses
import io
import json
import os
import re
import subprocess
import sys
import threading
import types
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

pwd = pytest.importorskip("pwd", reason="The simulator CLI requires Unix account lookup")

from rubysim import autonomy, cli, config as CFG, contract as C, demo, flows, hermes_port, ports
from rubysim import transactions as T
from rubysim import world as W

UTC = timezone.utc
CORE = Path(__file__).resolve().parents[1]
FIX = CORE / "tests" / "fixtures" / "b9"
DOC = CORE / "docs" / "design" / "beta9-simulation.md"
T0 = datetime(2026, 12, 16, 15, 0, 0, tzinfo=UTC)
PID_RE = re.compile(r"Proposal (p[0-9a-f]{32}):")
CONFIRM_RE = re.compile(r"--confirm ([0-9a-f]{12})")
REF_RE = re.compile(r"\(ref ((?:bk|od)-[0-9a-f]{20})\)")
ITIN = "trip-lisbon-jan"
H2_BOOK = {"itinerary_ref": ITIN, "offer_ref": "offer-h2"}
ORDER = {"order_ref": "order-adapter", "offer_ref": "offer-adapter"}
HINTS_UNCERTAIN = cli.HINTS["uncertain"]


def task(ref: str = "task-fix") -> dict:
    return {"task_ref": ref, "title": "Repair probe", "due_date": None}


def stamp(minutes: int = 0) -> str:
    return C.time_text(T0 + timedelta(minutes=minutes))


def run_cli(sim: Path, *args, at: int = 0):
    out = io.StringIO()
    code = cli.main(["--sim-dir", str(sim), *args], env={"SIM_NOW": stamp(at)}, out=out)
    text = out.getvalue()
    clipped = [line for line in text.splitlines() if len(line) == C.MAX_LINE and line.endswith("...")]
    assert not clipped, clipped                                      # nothing the user reads is cut short
    return code, text


def preview(sim: Path, action: str, params: dict, at: int = 0, extra=()):
    code, text = run_cli(sim, "preview", action, "--params", json.dumps(params), *extra, at=at)
    assert code == 0, text
    m = CONFIRM_RE.search(text)
    return PID_RE.search(text).group(1), (m.group(1) if m else None), text


def grant(sim: Path, pid: str, confirm: str, at: int = 0) -> str:
    code, text = run_cli(sim, "grant", pid, "--confirm", confirm, at=at)
    assert code == 0 and "Granted: approval" in text, text
    return text


def consent_run(sim: Path, action: str, params: dict, at: int = 0):
    pid, confirm, _ = preview(sim, action, params, at=at)
    if confirm is not None:
        grant(sim, pid, confirm, at=at)
    code, text = run_cli(sim, "run", pid, at=at)
    return pid, code, text


def init(sim: Path, *extra, at: int = 0) -> str:
    code, text = run_cli(sim, "init", *extra, at=at)
    assert code == 0, text
    return text


def world_doc(sim: Path) -> dict:
    return json.loads((sim / "world.json").read_text(encoding="utf-8"))


def records(sim: Path, name: str) -> list:
    path = sim / name
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []


def write_json(tmp_path: Path, name: str, doc) -> str:
    path = tmp_path / name
    path.write_text(json.dumps(doc), encoding="utf-8")
    return str(path)


def seed_with(**faults) -> dict:
    seed = demo.seed_world(T0)
    seed["faults"].update(faults)
    return seed


def tree(root: Path) -> dict:
    out = {}
    for base, dirs, files in os.walk(root):
        for name in dirs + files:
            path = Path(base) / name
            rel = str(path.relative_to(root))
            out[rel] = "link" if path.is_symlink() else ("dir" if path.is_dir() else path.read_bytes())
    return out


def private_write(path: Path, data: bytes) -> None:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.write(fd, data)
    finally:
        os.close(fd)


@pytest.fixture
def sim(tmp_path):
    return Path(os.path.realpath(str(tmp_path))) / "practice"


def _child_env() -> dict:
    return {"HOME": os.environ["HOME"], "TMPDIR": os.environ.get("TMPDIR", "/nonexistent"), "PATH": "/usr/bin:/bin",
            "LANG": "C.UTF-8", "PYTHONDONTWRITEBYTECODE": "1", "PYTHONNOUSERSITE": "1",
            "HERMES_HOME": os.environ.get("HERMES_HOME", "/nonexistent")}


CHILD = r"""
import os, sys
sys.path.insert(0, sys.argv[1])
from rubysim import cli, transactions, world
module, point = {"transactions": transactions, "world": world}[sys.argv[2]], sys.argv[3]
def crash(name):
    if name == point:
        os._exit(9)
module._checkpoint = crash
sys.exit(cli.main(sys.argv[5:], env={"SIM_NOW": sys.argv[4]}))
"""


def crash_run(sim: Path, pid: str, module: str, point: str, at: int = 0):
    argv = [sys.executable, "-B", "-c", CHILD, str(CORE), module, point, stamp(at), "--sim-dir", str(sim), "run", pid]
    proc = subprocess.run(argv, env=_child_env(), cwd=str(CORE), capture_output=True, text=True, timeout=120)
    return proc.returncode, proc.stdout, proc.stderr


def line_of(text: str, prefix: str) -> str:
    hits = [line for line in text.splitlines() if line.startswith(prefix)]
    assert len(hits) == 1, (prefix, text)
    return hits[0]


# ==================================================================== the STOP epoch never moves back

def test_a_second_stop_under_an_earlier_clock_keeps_the_epoch(sim):
    """A second ``stop`` with an earlier clock rewrote control/STOP and re-opened what the first STOP
    refused. The epoch is now kept (and reported) whenever it is not earlier than the new clock."""
    init(sim)
    pid, confirm, _ = preview(sim, "task.create", task("task-stop"), at=5)
    grant(sim, pid, confirm, at=5)
    assert run_cli(sim, "stop", at=10)[0] == 0
    code, text = run_cli(sim, "run", pid, at=11)
    assert code == 1 and "sim:stopped" in text, text
    code, text = run_cli(sim, "stop", at=0)                          # a second stop, clock earlier
    assert code == 0 and "STOP kept at 2026-12-16T15:10:00Z" in text, text
    code, text = run_cli(sim, "status", at=12)
    assert "Stop: set at 2026-12-16T15:10:00Z" in text, text
    code, text = run_cli(sim, "run", pid, at=12)
    assert code == 1 and "sim:stopped" in text, text
    assert "task-stop" not in world_doc(sim)["tasks"]


def test_a_later_stop_moves_the_epoch_forward_and_refuses_more(sim):
    init(sim)
    assert run_cli(sim, "stop", at=1)[0] == 0
    pid, _, _ = preview(sim, "delivery.track", {"shipment_ref": "ship-boots", "status": "out_for_delivery",
                                                "observed_at": stamp(-5)}, at=2)
    code, text = run_cli(sim, "stop", at=3)
    assert code == 0 and "STOP set at 2026-12-16T15:03:00Z" in text, text
    code, text = run_cli(sim, "run", pid, at=4)
    assert code == 1 and "sim:stopped" in text, text


def test_a_damaged_stop_is_never_replaced_and_status_says_what_to_do(sim):
    """A damaged control/STOP already holds every run (``stop_invalid``); replacing it with a fresh epoch would
    re-open everything proposed after that new instant, so ``stop`` keeps it."""
    init(sim)
    stop = sim / "control" / "STOP"
    private_write(stop, b"not json")
    code, text = run_cli(sim, "stop", at=1)
    assert code == 0 and "STOP kept" in text and "damaged" in text, text
    assert stop.read_bytes() == b"not json"
    code, text = run_cli(sim, "status", at=1)
    assert "Gate: held (stop_invalid)" in text and "start a new practice dir" in text, text


# ==================================================================== a real re-quote by the simulated vendor

def test_requote_gives_fresh_terms_that_need_new_consent(sim):
    """Quotes go stale after 15 minutes and nothing re-quoted them, so a booking or the cancel of a new booking
    was refused ``stale_evidence`` forever. ``requote`` has the simulated vendor quote again; the world moves, so
    every earlier preview and grant stops counting and the user consents to the new terms."""
    init(sim)
    pid, confirm, _ = preview(sim, "reservation.book", H2_BOOK, at=20)
    code, text = run_cli(sim, "grant", pid, "--confirm", confirm, at=20)
    assert code == 1 and "sim:stale_evidence" in text and "requote" in text, text
    before = world_doc(sim)
    code, text = run_cli(sim, "requote", at=20)
    assert code == 0 and "Requoted" in text, text
    after = world_doc(sim)
    assert after["offers"]["offer-h2"]["quoted_at"] == stamp(20)
    assert {k: v for k, v in after["offers"]["offer-h2"].items() if k != "quoted_at"} == \
        {k: v for k, v in before["offers"]["offer-h2"].items() if k != "quoted_at"}     # never extends the offer
    h1 = after["reservations"]["bk-h1-seed"]["cancel_terms"]
    assert h1["quoted_at"] == stamp(20) and h1["penalty_cents"] == 0        # free cancellation still open
    code, text = run_cli(sim, "grant", pid, "--confirm", confirm, at=20)
    assert code == 1 and "sim:stale" in text, text                         # the old preview never counts again
    pid2, confirm2, _ = preview(sim, "reservation.book", H2_BOOK, at=20)
    grant(sim, pid2, confirm2, at=20)
    code, text = run_cli(sim, "run", pid2, at=21)
    assert code == 0 and "Simulated reservation.book: done" in text, text
    h2 = REF_RE.search(text).group(1)

    cancel = {"itinerary_ref": ITIN, "booking_ref": h2, "replacement_ref": None}
    cpid, cconfirm, _ = preview(sim, "reservation.cancel", cancel, at=1440)  # a day later: quoted at booking time
    code, text = run_cli(sim, "grant", cpid, "--confirm", cconfirm, at=1440)
    assert code == 1 and "sim:stale_evidence" in text, text
    assert run_cli(sim, "requote", at=1440)[0] == 0
    cpid2, cconfirm2, _ = preview(sim, "reservation.cancel", cancel, at=1440)
    grant(sim, cpid2, cconfirm2, at=1440)
    code, text = run_cli(sim, "run", cpid2, at=1441)
    assert code == 0 and f"Simulated reservation.cancel: done (ref {h2})" in text, text
    assert world_doc(sim)["reservations"][h2]["state"] == "cancelled"


def test_requote_never_moves_a_quote_back_and_skips_what_the_vendor_cannot_answer(sim, tmp_path):
    init(sim, "--seed", write_json(tmp_path, "seed.json", seed_with(lookup_unavailable=["offer-adapter"])))
    before = world_doc(sim)
    code, text = run_cli(sim, "requote", at=-10)                     # earlier than every quote: nothing moves
    assert code == 0 and world_doc(sim) == before, text
    assert run_cli(sim, "requote", at=3)[0] == 0
    after = world_doc(sim)
    assert after["offers"]["offer-adapter"] == before["offers"]["offer-adapter"]     # unreadable: kept as is
    assert after["offers"]["offer-h2"]["quoted_at"] == stamp(3)
    assert after["orders"] == before["orders"] and after["tasks"] == before["tasks"]


def test_docs_state_the_real_quote_windows_and_the_requote_path():
    text = DOC.read_text(encoding="utf-8")
    assert "fresh for 15 minutes after the `init` time" not in text
    assert "requote" in text and "preview again for a fresh quote" not in cli.HINTS["stale_evidence"]


def test_a_booking_recovery_proved_failed_takes_a_requote_and_new_consent(sim):
    """One transaction key is one attempt, forever (no blind retry). After recovery proves the attempt never
    happened, the way forward is a fresh quote (new terms, new key) and a new consented attempt."""
    init(sim)
    pid, confirm, _ = preview(sim, "purchase.place", ORDER)
    grant(sim, pid, confirm)
    code, out, err = crash_run(sim, pid, "transactions", "intent")
    assert code == 9, (out, err)
    code, text = run_cli(sim, "recover", at=1)
    assert code == 0 and "failed missing" in text, text
    pid2, confirm2, _ = preview(sim, "purchase.place", ORDER, at=1)
    grant(sim, pid2, confirm2, at=1)
    code, text = run_cli(sim, "run", pid2, at=1)
    assert code == 1 and "sim:duplicate" in text, text               # the same key is never tried again
    assert world_doc(sim)["orders"] == {}
    assert run_cli(sim, "requote", at=2)[0] == 0
    pid3, confirm3, _ = preview(sim, "purchase.place", ORDER, at=2)
    grant(sim, pid3, confirm3, at=2)
    code, text = run_cli(sim, "run", pid3, at=2)
    assert code == 0 and "Simulated purchase.place: done" in text, text
    assert len(world_doc(sim)["orders"]) == 1


# ==================================================================== lost responses on everyday actions

def test_a_lost_everyday_response_is_read_back(sim, tmp_path):
    """A lost response on an everyday action was ``unknown`` although a read-only lookup shows the change."""
    init(sim, "--seed", write_json(tmp_path, "seed.json", seed_with(response_lost=["sim_task_create"])))
    _, code, text = consent_run(sim, "task.create", task("task-lost"))
    assert code == 0 and "Simulated task.create: done (ref task-lost)" in text, text
    code, text = run_cli(sim, "status")
    assert "Everyday attempts in doubt: 0" in text and "Next: run 'recover'" not in text, text


def test_an_unreadable_everyday_result_stays_in_doubt_until_recover_reads_it(sim, tmp_path):
    seed = seed_with(response_lost=["sim_task_create"], lookup_unavailable=["task-lost"])
    init(sim, "--seed", write_json(tmp_path, "seed.json", seed))
    _, code, text = consent_run(sim, "task.create", task("task-lost"))
    assert code == 3 and "Unknown: sim:uncertain" in text, text
    code, text = run_cli(sim, "status")
    assert "Everyday attempts in doubt: 1" in text and "Next: run 'recover'" in text, text
    other, _, _ = preview(sim, "delivery.track", {"shipment_ref": "ship-boots", "status": "out_for_delivery",
                                                  "observed_at": stamp(-5)})
    code, text = run_cli(sim, "run", other)
    assert code == 1 and "sim:uncertain" in text, text               # nothing else runs while one is in doubt
    code, text = run_cli(sim, "recover")
    assert code == 3 and "Everyday task.create ref task-lost: unknown" in text, text
    s = C.SimDir.open(str(sim))                                      # the simulated vendor answers again
    with s.locked():
        doc = s.read_json("world.json")
        doc["faults"]["lookup_unavailable"] = []
        s.replace_json("world.json", doc)
    code, text = run_cli(sim, "recover", at=1)
    assert code == 0 and "Everyday task.create ref task-lost: simulated ok" in text, text
    code, text = run_cli(sim, "status", at=1)
    assert "Everyday attempts in doubt: 0" in text and "Next: run 'recover'" not in text, text
    assert list(world_doc(sim)["tasks"]).count("task-lost") == 1
    _, code, text = consent_run(sim, "delivery.track", {"shipment_ref": "ship-boots", "status": "out_for_delivery",
                                                        "observed_at": stamp(-5)}, at=1)
    assert code == 0, text


@pytest.mark.parametrize("point, final, present", [("before_persist", "failed missing", False),
                                                   ("persisted", "simulated ok", True)])
def test_a_crash_during_an_everyday_action_is_visible_and_recovered_read_only(sim, point, final, present):
    """A crash on an everyday action after the world persisted left status and recover silent."""
    init(sim)
    pid, confirm, _ = preview(sim, "task.create", task("task-crash"))
    grant(sim, pid, confirm)
    code, out, err = crash_run(sim, pid, "world", point)
    assert code == 9, (out, err)
    assert ("task-crash" in world_doc(sim)["tasks"]) is present
    code, text = run_cli(sim, "status", at=1)
    assert "Everyday attempts in doubt: 1" in text and "Next: run 'recover'" in text, text
    code, text = run_cli(sim, "recover", at=1)
    assert code == 0 and f"Everyday task.create ref task-crash: {final}" in text, text
    code, text = run_cli(sim, "status", at=1)
    assert "Everyday attempts in doubt: 0" in text and "Next: run 'recover'" not in text, text
    code, text = run_cli(sim, "run", pid, at=1)
    assert code == 1, text                                           # never a second attempt
    assert ("task-crash" in world_doc(sim)["tasks"]) is present


# ==================================================================== accurate status and recovery pointers

def test_a_torn_pending_tail_is_not_reported_as_ledger_loss(sim):
    init(sim)
    _, code, _ = consent_run(sim, "task.create", task())
    assert code == 0
    with open(sim / "pending.jsonl", "ab") as fh:
        fh.write(b'{"kind":"spent"')
    code, text = run_cli(sim, "status")
    assert code == 0 and "start a new practice dir" not in text and "Next: run 'recover'" in text, text
    assert "run 'recover'" in line_of(text, "Replay ledger")
    assert run_cli(sim, "recover")[0] == 0
    code, text = run_cli(sim, "status")
    assert "Replay ledger: consumed 1" in text and "Next: run 'recover'" not in text, text


def test_status_points_to_recover_for_an_open_transaction(sim):
    init(sim)
    pid, confirm, _ = preview(sim, "purchase.place", ORDER)
    grant(sim, pid, confirm)
    code, out, err = crash_run(sim, pid, "transactions", "submitted")
    assert code == 9, (out, err)
    code, text = run_cli(sim, "status", at=1)
    assert "Transactions (latest state): submitted 1" in text and "Next: run 'recover'" in text, text
    assert run_cli(sim, "recover", at=1)[0] == 0
    code, text = run_cli(sim, "status", at=1)
    assert "Next: run 'recover'" not in text, text


def test_a_torn_revocation_latch_points_to_recover_and_recover_reports_dropping_it(sim):
    init(sim)
    assert run_cli(sim, "revoke", "action:task.create")[0] == 0
    with open(sim / "control" / "revocations.jsonl", "ab") as fh:
        fh.write(b'{"kind":"revoke","key":"all"')
    code, text = run_cli(sim, "status")
    assert "Gate: held (store_unavailable)" in text and "Next: run 'recover'" in text, text
    code, text = run_cli(sim, "recover")
    assert code == 0 and "Dropped a torn revocation latch" in text, text
    code, text = run_cli(sim, "status")
    assert "Gate: open" in text and "Revocation latches: 1" in text, text


def test_a_damaged_world_is_reported_by_status(sim):
    init(sim)
    s = C.SimDir.open(str(sim))
    with s.locked():
        s.replace_json("world.json", {"schema": C.SCHEMA, "tasks": {}})     # valid JSON, wrong shape
    code, text = run_cli(sim, "status")
    assert code == 0 and "World: sim:malformed" in text and "start a new practice dir" in text, text


# ==================================================================== revocation covers every touched ref

def test_revoking_an_itinerary_refuses_cancelling_a_booking_on_it(sim):
    init(sim)
    assert run_cli(sim, "revoke", "target:" + ITIN)[0] == 0
    params = {"itinerary_ref": ITIN, "booking_ref": "bk-h1-seed", "replacement_ref": None}
    pid, confirm, _ = preview(sim, "reservation.cancel", params, at=1)
    code, text = run_cli(sim, "grant", pid, "--confirm", confirm, at=1)
    if code == 0:
        code, text = run_cli(sim, "run", pid, at=1)
    assert world_doc(sim)["reservations"]["bk-h1-seed"]["state"] == "confirmed", text
    assert code == 1 and "sim:revoked" in text, text


def test_revoking_a_document_refuses_a_batch_that_files_it(sim):
    init(sim)
    assert run_cli(sim, "revoke", "target:doc-receipt-1")[0] == 0
    w = world_doc(sim)
    moves = [{"doc_ref": "doc-receipt-1", "seen": C.fingerprint(w["documents"]["doc-receipt-1"]),
              "to_folder": "Receipts"}]
    pid, confirm, _ = preview(sim, "document.organize", {"batch_ref": "batch-any", "moves": moves}, at=1)
    code, text = run_cli(sim, "grant", pid, "--confirm", confirm, at=1)
    assert code == 1 and "sim:revoked" in text, text
    assert world_doc(sim)["documents"]["doc-receipt-1"]["state"] == "inbox"


def test_revoking_a_source_or_an_order_owner_refuses_the_actions_that_touch_it(sim):
    init(sim)
    assert run_cli(sim, "revoke", "target:doc-itinerary")[0] == 0
    pid, confirm, _ = preview(sim, "meeting.materials", {"meeting_ref": "meet-x", "sources": ["doc-itinerary"],
                                                          "title": "Trip notes"})
    assert confirm is None
    code, text = run_cli(sim, "run", pid)
    assert code == 1 and "sim:revoked" in text, text
    assert world_doc(sim)["materials"] == {}
    _, code, text = consent_run(sim, "purchase.place", ORDER, at=1)
    assert code == 0, text
    vref = REF_RE.search(text).group(1)
    assert run_cli(sim, "revoke", "target:order-adapter", at=2)[0] == 0
    pid, confirm, _ = preview(sim, "purchase.cancel", {"order_ref": vref}, at=2)
    code, text = run_cli(sim, "grant", pid, "--confirm", confirm, at=2)
    assert code == 1 and "sim:revoked" in text, text
    assert world_doc(sim)["orders"][vref]["state"] == "placed"


# ==================================================================== grant, run precedence, init

def test_grant_refuses_consent_that_can_never_count_for_a_non_cli_owner(sim, tmp_path):
    doc = CFG.default_config_doc()
    doc["policy"]["owner"]["channel"] = "ui"
    init(sim, "--config", write_json(tmp_path, "ui.json", doc))
    pid, confirm, _ = preview(sim, "task.create", task())
    code, text = run_cli(sim, "grant", pid, "--confirm", confirm)
    assert code == 1 and "sim:wrong_actor" in text, text
    assert not [r for r in records(sim, "pending.jsonl") if r["kind"] == "approval"]
    code, text = run_cli(sim, "run", pid)                            # the run names the reason too, not "missing"
    assert code == 1 and "sim:wrong_actor" in text, text


def test_grant_refuses_while_the_replay_ledger_is_lost(sim):
    init(sim)
    _, code, _ = consent_run(sim, "task.create", task("task-one"))
    assert code == 0
    (sim / "ledger.jsonl").unlink()
    pid, confirm, _ = preview(sim, "task.create", task("task-two"))
    code, text = run_cli(sim, "grant", pid, "--confirm", confirm)
    assert code == 1 and "sim:uncertain" in text and "ledger.jsonl was deleted" in text, text
    assert not [r for r in records(sim, "pending.jsonl") if r["kind"] == "approval" and r["proposal_id"] == pid]
    code, text = run_cli(sim, "run", pid)
    assert code == 1 and "sim:uncertain" in text and "ledger.jsonl was deleted" in text, text
    assert HINTS_UNCERTAIN not in text                               # not "an earlier attempt may have happened"
    other, _, _ = preview(sim, "delivery.track", {"shipment_ref": "ship-boots", "status": "out_for_delivery",
                                                  "observed_at": stamp(-5)})
    assert run_cli(sim, "run", other)[0] == 0                        # observe needs no ledger: it still runs


def test_a_torn_ledger_tail_points_to_recover_not_to_a_new_dir(sim):
    init(sim)
    _, code, _ = consent_run(sim, "task.create", task("task-one"))
    assert code == 0
    with open(sim / "ledger.jsonl", "ab") as fh:
        fh.write(b'{"kind":"consumed"')
    pid, confirm, _ = preview(sim, "task.create", task("task-two"))
    code, text = run_cli(sim, "grant", pid, "--confirm", confirm)
    assert code == 1 and "sim:uncertain" in text and "run 'recover'" in text and "new practice dir" not in text, text
    assert run_cli(sim, "recover")[0] == 0
    grant(sim, pid, confirm)
    assert run_cli(sim, "run", pid)[0] == 0


def test_a_hold_wins_over_a_config_swap_at_run(sim, tmp_path):
    init(sim)
    pid, confirm, _ = preview(sim, "task.create", task())
    grant(sim, pid, confirm)
    assert run_cli(sim, "hold")[0] == 0
    doc = CFG.default_config_doc()
    doc["policy"]["revision"] = 2
    assert run_cli(sim, "init", "--config", write_json(tmp_path, "new.json", doc))[0] == 0
    code, text = run_cli(sim, "run", pid)
    assert code == 1 and "sim:held" in text, text


def test_a_missing_config_names_init(sim):
    init(sim)
    pid, _, _ = preview(sim, "task.create", task())
    (sim / "config.json").unlink()
    code, text = run_cli(sim, "run", pid)
    assert code == 1 and "sim:missing" in text and "run 'init'" in text, text


def test_init_refuses_a_seed_for_a_different_existing_world_and_writes_nothing(sim, tmp_path):
    init(sim)
    before = tree(sim)
    other = demo.seed_world(T0 + timedelta(hours=1))
    code, text = run_cli(sim, "init", "--seed", write_json(tmp_path, "other.json", other))
    assert code == 1 and "sim:changed" in text, text
    assert tree(sim) == before
    code, text = run_cli(sim, "init", "--seed", write_json(tmp_path, "same.json", demo.seed_world(T0)))
    assert code == 0 and "Practice world kept" in text, text
    assert tree(sim) == before


def test_bad_input_on_a_fresh_dir_writes_nothing(sim, tmp_path):
    bad_seed = demo.seed_world(T0)
    bad_seed["folders"] = ["inbox"]
    code, text = run_cli(sim, "init", "--seed", write_json(tmp_path, "bad-seed.json", bad_seed))
    assert code == 1 and "sim:malformed" in text and not sim.exists(), text
    bad_cfg = CFG.default_config_doc()
    bad_cfg["ui"]["json_output"] = "false"
    code, text = run_cli(sim, "init", "--config", write_json(tmp_path, "bad-cfg.json", bad_cfg))
    assert code == 1 and "sim:config_invalid" in text and not sim.exists(), text


# ==================================================================== documented same-owner trust limits

def test_pin_trust_limit_a_process_running_as_the_owner_can_append_consent(sim):
    """Every process running as the owner is trusted: one that appends a well-formed
    approval record to pending.jsonl bypasses ``grant`` and its confirm code. Nothing local can tell it apart."""
    init(sim)
    pid, confirm, _ = preview(sim, "task.create", task("task-forged"))
    assert confirm is not None
    lines = (sim / "pending.jsonl").read_bytes().splitlines()
    proposal = C.Proposal.from_doc(json.loads(lines[-1])["proposal"])
    owner = C.Actor.from_doc(json.loads((sim / "config.json").read_bytes())["policy"]["owner"])
    approval = C.Approval.issue(proposal, actor=owner, now=T0)
    forged = {"kind": "approval", "proposal_id": pid, "approval": approval.to_doc(), "terms": None,
              "config_digest": C.SimDir.open(str(sim)).raw_digest("config.json"), "at": stamp(0),
              "seq": len(lines) + 1}
    with open(sim / "pending.jsonl", "ab") as fh:
        fh.write(C.dumps(forged) + b"\n")
    code, text = run_cli(sim, "run", pid)
    assert code == 0 and "Simulated task.create: done" in text, text


def test_pin_trust_limit_a_coordinated_edit_of_both_stores_restarts_a_routine_cap(sim, tmp_path):
    """Losing ledger.jsonl alone fails closed. Deleting it AND cutting pending.jsonl
    back to a record boundary before its ``spent`` mirror (deliberate edits of two files by the owner) restarts the
    cap; the owner could equally raise the cap in config."""
    cfg = tmp_path / "routine.json"
    cfg.write_text((FIX / "e_config_routine.json").read_text(encoding="utf-8"), encoding="utf-8")
    init(sim, "--config", str(cfg))
    hold = {"start": "2026-12-17T07:00:00Z", "end": "2026-12-17T08:00:00Z", "title": "Gym"}
    pid, _, _ = preview(sim, "calendar.hold", {"hold_ref": "hold-gym", **hold})
    assert run_cli(sim, "run", pid)[0] == 0
    keep = (sim / "pending.jsonl").read_bytes().splitlines(keepends=True)[:1]      # just the first proposal
    (sim / "pending.jsonl").write_bytes(b"".join(keep))
    (sim / "ledger.jsonl").unlink()
    pid2, _, _ = preview(sim, "calendar.hold", {"hold_ref": "hold-gym-2", **hold}, at=1)
    code, text = run_cli(sim, "run", pid2, at=1)
    assert code == 0, text                                           # the documented limit, observed


def test_docs_state_the_trust_limits_and_the_no_live_gate():
    text = DOC.read_text(encoding="utf-8")
    assert "## Trust limits" in text and "Beta 10" not in text
    limits = text.split("## Trust limits", 1)[1]
    for want in ("confirm code", "running as you", "ledger.jsonl", "pending.jsonl", "journal.jsonl",
                 "no live route", "one `SimDir` instance per thread", "never be visible to a model"):
        assert want in limits, want


# ==================================================================== only admit's sealed decisions authorise

def _mem_proposal(world, action: str, params: dict, *, at: int = 0) -> C.Proposal:
    spec = C.spec_of(action)
    now = T0 + timedelta(minutes=at)
    return C.Proposal(proposal_id=C.new_id("p"), action=action, params=params, target=params[spec.target_param],
                      profile="sim-owner", route="sim-memory", lane="personal", evidence=("user",), created_at=now,
                      expires_at=now + timedelta(hours=1), world_digest=world.digest())


def _gate(held: bool = False) -> C.Gate:
    return C.Gate(held=held, hold_reason="held" if held else "", stop_id=None, stop_at=None, revoked=frozenset(),
                  config_digest="0" * 64, read_at=T0)


def _policy(name: str = "e_config.json"):
    return autonomy.load_policy(json.loads((FIX / name).read_text("utf-8"))["policy"], now=T0)


def test_execute_refuses_a_hand_built_allow_decision():
    world = W.SimWorld(demo.seed_world(T0))
    proposal = _mem_proposal(world, "task.create", task("task-forged-decision"))
    forged = C.Decision.allow(proposal, level="routine", via="routine", approval_id=None, now=T0)
    gate = _gate()
    out = flows.execute(world, proposal, forged, port=ports.SimPort(world, clock=lambda: T0), gate=lambda: gate,
                        entry=gate, approval=None, now=T0)
    assert (out.status, out.code) == ("refused", "malformed"), out
    assert "task-forged-decision" not in world.snapshot()["tasks"]


def test_execute_refuses_the_advisory_decide_past_the_routine_cap():
    world = W.SimWorld(demo.seed_world(T0))
    policy = _policy("e_config_routine.json")
    ledger = autonomy.ReplayLedger()
    gate = _gate()
    port = ports.SimPort(world, clock=lambda: T0)

    def hold(ref):
        return _mem_proposal(world, "calendar.hold", {"hold_ref": ref, "start": "2026-12-17T07:00:00Z",
                                                      "end": "2026-12-17T08:00:00Z", "title": "Gym"})

    def admit(p):
        return autonomy.admit(policy, p, None, actor=policy.owner, gate=lambda: gate, ledger=ledger,
                              world_digest=world.digest(), now=T0)

    first = hold("hold-gym")
    out = flows.execute(world, first, admit(first), port=port, gate=lambda: gate, entry=gate, approval=None, now=T0)
    assert out.status == "simulated", out
    second = hold("hold-gym-2")
    assert admit(second).code == "level"
    advisory = autonomy.decide(policy, second, now=T0)
    assert advisory.ok and advisory.via == "routine"
    out = flows.execute(world, second, advisory, port=port, gate=lambda: gate, entry=gate, approval=None, now=T0)
    assert (out.status, out.code) == ("refused", "malformed"), out
    assert "hold-gym-2" not in world.snapshot()["calendar"]


def test_an_admitted_decision_authorises_one_commit_attempt_only():
    world = W.SimWorld(demo.seed_world(T0))
    policy = _policy()
    proposal = _mem_proposal(world, "delivery.track", {"shipment_ref": "ship-boots", "status": "out_for_delivery",
                                                       "observed_at": stamp(-5)})
    open_gate, held = _gate(), _gate(held=True)
    decision = autonomy.admit(policy, proposal, None, actor=policy.owner, gate=lambda: open_gate,
                              ledger=autonomy.ReplayLedger(), world_digest=world.digest(), now=T0)
    assert decision.ok and decision.via == "none"
    port = ports.SimPort(world, clock=lambda: T0)
    out = flows.execute(world, proposal, decision, port=port, gate=lambda: held, entry=open_gate, approval=None,
                        now=T0)
    assert (out.status, out.code) == ("refused", "held"), out
    out = flows.execute(world, proposal, decision, port=port, gate=lambda: open_gate, entry=open_gate, approval=None,
                        now=T0)
    assert (out.status, out.code) == ("refused", "malformed"), out    # spent with the first attempt
    assert world.snapshot()["shipments"]["ship-boots"]["status"] == "shipped"


def test_a_transaction_refuses_a_fabricated_admit():
    world = W.SimWorld(demo.seed_world(T0))
    terms = C.Terms.from_doc(world.snapshot()["offers"]["offer-h2"])
    proposal = _mem_proposal(world, "reservation.book", {**H2_BOOK, "terms_digest": terms.digest()})
    actor = C.Actor("sim-owner", "cli", "owner-1")
    approval = C.Approval.issue(proposal, actor=actor, now=T0, terms=terms)
    calls = []

    class Port:
        route = "sim-memory"

        def call(self, tool, args):
            calls.append(tool)
            return ports.SimPort(world, clock=lambda: T0).call(tool, args)

    gate = _gate()

    def fabricated(p, a):
        return C.Decision.allow(p, level="restricted", via="approval", approval_id=a.approval_id, now=T0)

    out = T.book(world, proposal, terms, approval, admit=fabricated, port=Port(), gate=lambda: gate, entry=gate,
                 journal=T.TxnJournal(), now=T0)
    assert (out.status, out.code, calls) == ("refused", "malformed", []), out
    assert len(world.snapshot()["reservations"]) == 1


def _imports_from_rubysim(path: Path) -> set:
    out = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.ImportFrom) and node.module and node.module.split(".")[0] == "rubysim":
            if node.module == "rubysim":
                out |= {"rubysim." + a.name for a in node.names}
            else:
                out.add(node.module)
        elif isinstance(node, ast.ImportFrom) and node.level:            # from . import x
            out |= {"rubysim." + a.name for a in node.names} if not node.module else {"rubysim." + node.module}
        elif isinstance(node, ast.Import):
            out |= {a.name for a in node.names if a.name.split(".")[0] == "rubysim"}
    return out


def test_only_autonomy_mints_decisions_and_seals_and_the_seal_is_stdlib_only():
    rubysim = CORE / "rubysim"
    seal_src = (rubysim / "seal.py").read_text(encoding="utf-8")
    for node in ast.walk(ast.parse(seal_src)):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            mods = [a.name for a in node.names] if isinstance(node, ast.Import) else [node.module]
            assert set(mods) <= {"__future__", "threading"}, mods
    assert _imports_from_rubysim(rubysim / "autonomy.py") == {"rubysim.contract", "rubysim.seal"}
    assert _imports_from_rubysim(rubysim / "flows.py") == {"rubysim.contract", "rubysim.world", "rubysim.seal"}
    assert _imports_from_rubysim(rubysim / "transactions.py") == {"rubysim.contract", "rubysim.seal"}
    for path in sorted(rubysim.glob("*.py")):
        if path.name in ("contract.py", "autonomy.py"):
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Attribute) and node.attr in ("allow", "refuse"):
                base = node.value
                name = base.attr if isinstance(base, ast.Attribute) else getattr(base, "id", "")
                assert name != "Decision", (path.name, node.lineno)
            if isinstance(node, ast.Attribute) and node.attr == "issue":
                assert getattr(node.value, "id", "") not in ("seal", "_seal"), (path.name, node.lineno)
            if isinstance(node, ast.ImportFrom) and (node.module or "").endswith("seal"):
                assert "issue" not in [a.name for a in node.names], path.name


# ==================================================================== the private registry is not the commit

class _PrivateRegistry:
    """The four ``ToolRegistry`` methods RegistryPort uses."""

    def __init__(self):
        self._entries = {}

    def register(self, *, name, toolset, schema, handler):
        self._entries[name] = types.SimpleNamespace(name=name, toolset=toolset, schema=schema, handler=handler)

    def get_entry(self, name):
        return self._entries.get(name)

    def is_builtin(self, _entry):
        return False

    def dispatch(self, name, args):
        entry = self._entries.get(name)
        return json.dumps({"error": f"Unknown tool: {name}"}) if entry is None else entry.handler(args)


def test_a_direct_registry_dispatch_never_commits():
    """A direct ``dispatch`` (what a host agent loop does for a model tool call) booked with no admission."""
    world = W.SimWorld(demo.seed_world(T0))
    registry = _PrivateRegistry()
    port = hermes_port.RegistryPort(registry, world=world, clock=lambda: T0 + timedelta(minutes=1))
    terms = C.Terms.from_doc(world.snapshot()["offers"]["offer-h2"])
    doc = json.loads(registry.dispatch("sim_reservation_book", {**H2_BOOK, "terms_digest": terms.digest()}))
    assert doc["ok"] is False and doc["code"] == "wrong_route", doc
    assert len(world.snapshot()["reservations"]) == 1
    args = task("task-via-port")
    assert port.call("sim_task_create", args)["ok"] is True
    doc = json.loads(registry.dispatch("sim_task_create", args))     # the binding is gone after the call
    assert doc["ok"] is False and doc["code"] == "wrong_route", doc


def test_the_dispatch_binding_is_single_use_and_bound_to_the_calling_thread():
    world = W.SimWorld(demo.seed_world(T0))

    class Racing(_PrivateRegistry):
        seen = ()

        def dispatch(self, name, args):
            entry = self._entries[name]
            box = {}
            other = threading.Thread(target=lambda: box.setdefault("other", entry.handler(dict(args))))
            other.start()
            other.join(10)
            first = entry.handler(args)
            again = entry.handler(args)
            self.seen = (json.loads(box["other"]), json.loads(again))
            return first

    registry = Racing()
    port = hermes_port.RegistryPort(registry, world=world, clock=lambda: T0)
    result = port.call("sim_task_create", task("task-once"))
    assert result["ok"] is True, result
    assert [d["code"] for d in registry.seen] == ["wrong_route", "wrong_route"], registry.seen
    assert list(world.snapshot()["tasks"]).count("task-once") == 1


# ==================================================================== what consent shows

def _details(text: str) -> dict:
    """label -> unescaped value, from the 'Exact details' block (chunks of one label are concatenated)."""
    chunks: dict = {}
    for line in text.splitlines():
        m = re.fullmatch(r'  ([a-z_][a-z_0-9 ]*?)( \(cont\.\))?: "(.*)"', line)
        if m:
            chunks.setdefault(m.group(1), []).append(m.group(3))
    out = {}
    for label, parts in chunks.items():
        raw = "".join(parts)
        out[label] = re.sub(r'\\(\\|"|n|t|r|u[0-9a-f]{4}|U[0-9a-f]{8})',
                            lambda m: {"\\": "\\", '"': '"', "n": "\n", "t": "\t", "r": "\r"}.get(
                                m.group(1)) or chr(int(m.group(1)[1:], 16)), raw)
    return out


def test_the_consent_preview_shows_every_recipient(sim):
    init(sim)
    to = [f"guest{i:02d}@harbor-lane.example" for i in range(1, 11)]
    pid, confirm, ptext = preview(sim, "email.draft", {"draft_ref": "draft-many", "to": to, "subject": "Plans",
                                                       "body": "Hello"})
    gtext = grant(sim, pid, confirm)
    hidden = [a for a in to if a not in ptext or a not in gtext]
    assert not hidden, (hidden, ptext)


def test_exact_details_are_escaped_wrapped_and_never_clipped(sim):
    init(sim)
    subject = 'Pay  "Q4"\u00a0invoice \\ now'                         # double space, quotes, no-break space
    body = "Line one\n\n  indented  line\n" + ("long " * 70).strip() + "\nend"
    params = {"draft_ref": "draft-exact", "to": ["front-desk@harbor-lane.example"], "subject": subject,
              "body": body}
    pid, confirm, ptext = preview(sim, "email.draft", params)
    gtext = grant(sim, pid, confirm)
    for text in (ptext, gtext):
        assert all(len(line) <= C.MAX_LINE for line in text.splitlines())
        assert "Exact details" in text
        got = _details(text)
        assert got["subject"] == subject, got
        assert got["to 1"] == "front-desk@harbor-lane.example"
        lines = [got[f"body line {i}"] for i in range(1, body.count("\n") + 2)]
        assert "\n".join(lines) == body
        assert '\\"Q4\\"' in text and "\\u00a0" in text and "\\u0020" in text


def test_a_transaction_preview_shows_the_stay_room_and_occupancy(sim):
    init(sim)
    _, _, text = preview(sim, "reservation.book", H2_BOOK, at=1)
    for want in ("harbor-lane-test-hotel", "2027-01-14", "2027-01-17", "one_king", "2 adults"):
        assert want in text, want
    _, _, text = preview(sim, "purchase.place", ORDER, at=1)
    for want in ("travel-adapter", "quantity"):
        assert want in text, want


def test_consent_shows_where_the_request_came_from(sim):
    init(sim)
    pid, confirm, text = preview(sim, "task.create", task("task-ext"), extra=("--evidence", "web"))
    gtext = grant(sim, pid, confirm)
    for shown in (text, gtext):
        assert "Requested by: web (taint: external)" in shown and "Warning:" in shown, shown
    _, _, text = preview(sim, "task.create", task("task-own"))
    assert "Requested by: user (taint: none)" in text and "Warning:" not in text, text


# ==================================================================== routine rules cover named refs only

def _routine_config(tmp_path: Path, targets: list) -> str:
    doc = CFG.default_config_doc()
    doc["policy"]["levels"] = {"document.organize": "routine"}
    doc["policy"]["routine"] = [{"action": "document.organize", "targets": targets, "max_per_day": 1,
                                 "expires_at": "2026-12-31T00:00:00Z", "revision": 1}]
    return write_json(tmp_path, "routine.json", doc)


def _filing(sim: Path) -> dict:
    w = world_doc(sim)
    return {"batch_ref": "batch-daily", "moves": [
        {"doc_ref": ref, "seen": C.fingerprint(w["documents"][ref]), "to_folder": "Travel"}
        for ref in ("doc-itinerary", "doc-receipt-1")]}


def test_a_routine_rule_naming_a_batch_label_does_not_cover_arbitrary_documents(sim, tmp_path):
    init(sim, "--config", _routine_config(tmp_path, ["batch-daily"]))
    pid, confirm, text = preview(sim, "document.organize", _filing(sim))
    assert confirm is not None and "Covered by a routine rule" not in text, text
    code, text = run_cli(sim, "run", pid)
    assert code == 1 and "sim:" in text, text
    assert world_doc(sim)["documents"]["doc-receipt-1"]["state"] == "inbox"


def test_a_rule_naming_the_batch_and_every_document_still_runs_without_grant(sim, tmp_path):
    init(sim, "--config", _routine_config(tmp_path, ["batch-daily", "doc-itinerary", "doc-receipt-1"]))
    pid, confirm, text = preview(sim, "document.organize", _filing(sim))
    assert confirm is None and "Covered by a routine rule" in text, text
    code, text = run_cli(sim, "run", pid)
    assert code == 0, text


# ==================================================================== concurrent access

def test_separate_simdir_instances_serialize_across_threads(tmp_path):
    path = os.path.realpath(str(tmp_path)) + "/sim"
    first, second = C.SimDir.open(path, create=True), C.SimDir.open(path)
    holding, release = threading.Event(), threading.Event()

    def hold():
        with first.locked():
            holding.set()
            release.wait(10)

    thread = threading.Thread(target=hold)
    thread.start()
    try:
        assert holding.wait(10)
        with pytest.raises(C.SimRefusal) as exc:
            with second.locked(timeout=0.3):
                pass
        assert exc.value.code == "busy"
    finally:
        release.set()
        thread.join(10)


def test_pin_trust_limit_one_simdir_instance_is_not_a_thread_lock(tmp_path):
    """the lock is re-entrant per INSTANCE, so threads must not share one."""
    sim = C.SimDir.open(os.path.realpath(str(tmp_path)) + "/sim", create=True)
    holding, release, entered = threading.Event(), threading.Event(), threading.Event()

    def first():
        with sim.locked():
            holding.set()
            release.wait(10)

    def second():
        try:
            with sim.locked(timeout=0.5):
                entered.set()
        except C.SimRefusal:
            pass

    a = threading.Thread(target=first)
    a.start()
    assert holding.wait(10)
    b = threading.Thread(target=second)
    b.start()
    b.join(5)
    release.set()
    a.join(5)
    assert entered.is_set()


# ==================================================================== the real Hermes home is never a sim dir

def test_cli_refuses_account_profile_scratch_under_a_different_home(tmp_path, monkeypatch):
    base = tmp_path.resolve()
    account = base / "account"
    hermes = account / ".hermes"
    monkeypatch.setattr(pwd, "getpwuid", lambda _uid: types.SimpleNamespace(pw_dir=str(account)))
    monkeypatch.setenv("HOME", str(base / "alternate"))
    monkeypatch.delenv("HERMES_HOME", raising=False)
    profile = hermes / "profiles" / "example"
    scratch = profile / "cache" / "scratch" / "practice"
    other = hermes / "profiles" / "other" / "cache" / "scratch" / "practice"
    (scratch / "test").mkdir(parents=True)
    (scratch.parent / "other").mkdir()
    other.mkdir(parents=True, mode=0o700)
    os.symlink(other, base / "escape")
    os.symlink(other, scratch / "test" / "inner-escape")
    before = tree(base)
    for path in (hermes / "sim", profile / "sim", scratch / "test" / "sim", scratch.parent / "other" / "sim",
                 other, other / "sim", base / "escape" / "sim", scratch / "test" / "inner-escape" / "sim"):
        for verb in ("init", "status"):
            code, text = run_cli(path, verb)
            assert code == 1 and "refused: sim:unsafe_dir" in text, (path, verb, text)
    assert tree(base) == before


# ==================================================================== a caller bug is raised, never "uncertain"

def _unlocked_world(tmp_path: Path):
    path = os.path.realpath(str(tmp_path)) + "/sim"
    sim = C.SimDir.open(path, create=True)
    with sim.locked():
        world = W.SimWorld(demo.seed_world(T0), sim=sim)
    return Path(path), world


def test_a_world_write_outside_the_lock_raises_instead_of_reading_uncertain(tmp_path):
    path, world = _unlocked_world(tmp_path)
    before = (path / "world.json").read_bytes()
    with pytest.raises(RuntimeError):
        ports.SimPort(world, clock=lambda: T0).call("sim_task_create", task("task-x"))
    assert (path / "world.json").read_bytes() == before


def test_the_registry_port_reraises_a_write_outside_the_lock(tmp_path):
    path, world = _unlocked_world(tmp_path)
    before = (path / "world.json").read_bytes()
    port = hermes_port.RegistryPort(_PrivateRegistry(), world=world, clock=lambda: T0)
    with pytest.raises(RuntimeError):
        port.call("sim_task_create", task("task-x"))
    assert (path / "world.json").read_bytes() == before


def test_a_transaction_write_outside_the_lock_raises_and_is_journalled_failed(tmp_path):
    path, world = _unlocked_world(tmp_path)
    before = (path / "world.json").read_bytes()
    now = T0 + timedelta(minutes=1)
    terms = C.Terms.from_doc(world.snapshot()["offers"]["offer-adapter"])
    proposal = _mem_proposal(world, "purchase.place", {**ORDER, "terms_digest": terms.digest()}, at=1)
    policy = _policy()
    actor = C.Actor(policy.owner.profile, "cli", policy.owner.user_id)
    approval = C.Approval.issue(proposal, actor=actor, now=now, terms=terms)
    gate, ledger, journal = _gate(), autonomy.ReplayLedger(), T.TxnJournal()

    def admit(p, a):
        return autonomy.admit(policy, p, a, actor=actor, gate=lambda: gate, ledger=ledger,
                              world_digest=world.digest(), now=now)

    with pytest.raises(RuntimeError):
        T.book(world, proposal, terms, approval, admit=admit, port=ports.SimPort(world, clock=lambda: now),
               gate=lambda: gate, entry=gate, journal=journal, now=now)
    assert [r["kind"] for r in journal.records()] == ["intent", "submitted", "failed"]
    assert (path / "world.json").read_bytes() == before


# ==================================================================== lost state: the journal is guarded like the ledger

def test_lost_journal_never_lets_a_second_booking_land_on_the_same_itinerary(sim, tmp_path):
    """Deleting journal.jsonl erased the duplicate and in-doubt protection: a second booking on the same itinerary
    then ran. Every journal row is now mirrored in pending.jsonl, so a lost journal fails closed ``uncertain``: a
    run refuses, grant mints no consent that could never count, and status says what to do."""
    seed = demo.seed_world(T0)
    h3 = dataclasses.replace(demo.h2_terms(T0), terms_id="h3-offer", amount_cents=90000, penalty_cents=30000)
    seed["offers"]["offer-h3"] = h3.to_doc()
    init(sim, "--seed", write_json(tmp_path, "seed.json", seed))
    _, code, text = consent_run(sim, "reservation.book", H2_BOOK, at=1)
    assert code == 0, text
    pid, confirm, _ = preview(sim, "reservation.book", {"itinerary_ref": ITIN, "offer_ref": "offer-h3"}, at=2)
    grant(sim, pid, confirm, at=2)
    (sim / "journal.jsonl").unlink()
    code, text = run_cli(sim, "run", pid, at=2)
    assert len(world_doc(sim)["reservations"]) == 2, text            # no second booking on the itinerary
    assert code == 1 and "sim:uncertain" in text, text
    pid2, confirm2, _ = preview(sim, "reservation.book", {"itinerary_ref": ITIN, "offer_ref": "offer-h3"}, at=3)
    code, text = run_cli(sim, "grant", pid2, "--confirm", confirm2, at=3)
    assert code == 1 and "sim:uncertain" in text and "journal.jsonl was deleted" in text, text
    code, text = run_cli(sim, "status", at=3)
    assert "journal.jsonl was deleted" in text and "start a new practice dir" in text, text
