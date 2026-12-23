"""Issue #33: a scan answer with more than ``extract.MAX_ITEMS`` items must not block later scans.

The router double checks every answer against the schema it was handed, exactly as ``router.Router`` does on all
three paths (``validate(data, schema)`` -> ``invalid_output``), so an over-limit answer is refused here the way a
real model answer would be.
"""
from __future__ import annotations

import json
import sqlite3

from ruby import extract, router, scan_tick, store
from test_extract import H, NOW, cfg, env, seed, wm  # noqa: F401  (env is a fixture)

PER = 6   # items per message: 4 messages -> 24 (> 20), 2 messages -> 12, 1 message -> 6


class ValidatingRouter:
    """``fn(payload)`` -> list of items, or a RouterResult; the answer is validated like the real router."""

    def __init__(self, fn, clock=None, cost=0.0):
        self.fn, self.clock, self.cost = fn, clock, cost
        self.payloads = []

    def complete(self, messages, schema, schema_name="", deadline_s=0.0):
        payload = json.loads(messages[-1]["content"])
        self.payloads.append(payload)
        if self.clock is not None:
            self.clock["t"] += self.cost
        out = self.fn(payload)
        if isinstance(out, router.RouterResult):
            return out
        data = {"items": out}
        errs = router.validate(data, schema)
        if errs:
            return router.RouterResult(outcome="invalid_output", error=f"schema:{len(errs)}")
        return router.RouterResult(outcome="ok", data=data, model="daily/test-model", tokens_in=10, tokens_out=5)


def items_for(payload, per=PER):
    return [{"kind": "want", "text": f"item {k} from {m['ref']}", "due": None, "message_ref": m["ref"],
             "confidence": 0.6} for m in payload["messages"] for k in range(per)]


def refs(payload):
    return [m["ref"] for m in payload["messages"]]


def count(conn):
    return conn.execute("SELECT count(*) FROM candidates").fetchone()[0]


def test_prompt_states_the_item_limit():
    msgs = extract.build_messages({"messages": []}, NOW)
    assert f"at most {extract.MAX_ITEMS} items" in msgs[0]["content"]


def test_over_limit_batch_is_split_and_every_item_saved(env):
    root, conn = env
    ids = seed(root, "default", n=4)
    fr = ValidatingRouter(items_for)
    summary = scan_tick.run_scan(conn, cfg(root), fr, NOW)
    st = summary["stores"]["default"]
    assert summary["outcome"] == "ok" and summary["invalid_outputs"] == 0 and summary["failures"] == 0
    assert count(conn) == 4 * PER                            # nothing thrown away
    assert wm(conn, "default") == ids[-1]                    # later scans start after these messages
    assert len(fr.payloads[0]["messages"]) == 4 and [len(p["messages"]) for p in fr.payloads[1:]] == [2, 2]
    assert st["batches_split"] == 1 and st["over_limit_dropped"] == 0
    row = conn.execute("SELECT outcome, invalid_outputs FROM scans").fetchone()
    assert tuple(row) == ("ok", 0)


def test_single_message_over_limit_keeps_first_twenty_and_moves_on(env):
    root, conn = env
    ids = seed(root, "default", n=1)
    fr = ValidatingRouter(lambda p: items_for(p, per=25))
    summary = scan_tick.run_scan(conn, cfg(root), fr, NOW)
    st = summary["stores"]["default"]
    assert summary["outcome"] == "ok" and len(fr.payloads) == 1
    texts = [r[0] for r in conn.execute("SELECT text FROM candidates ORDER BY id")]
    assert texts == [f"item {k} from default:{ids[0]}" for k in range(extract.MAX_ITEMS)]   # the first 20, in order
    assert st["over_limit_dropped"] == 5 and st["batches_split"] == 0
    assert wm(conn, "default") == ids[0]
    # A newer message is read by the next scan; the over-limit message is not asked about again.
    db = sqlite3.connect(str(root / "state.db"), isolation_level=None)
    new = db.execute("INSERT INTO messages(session_id, role, content, timestamp) VALUES ('s001','user',?,?)",
                     ("please find a newer thing", (NOW - 2 * H).timestamp())).lastrowid
    db.close()
    fr2 = ValidatingRouter(lambda p: items_for(p, per=1))
    scan_tick.run_scan(conn, cfg(root), fr2, NOW)
    assert [refs(p) for p in fr2.payloads] == [[f"default:{new}"]]
    assert wm(conn, "default") == new


def test_invalid_items_do_not_count_towards_the_limit(env):
    root, conn = env
    ids = seed(root, "default", n=1)

    def fn(p):  # 23 items, 4 of them cite a message that is not in the batch
        good = items_for(p, per=19)
        bad = [{**good[0], "text": f"made up {k}", "message_ref": "default:999999"} for k in range(4)]
        return good + bad

    fr = ValidatingRouter(fn)
    summary = scan_tick.run_scan(conn, cfg(root), fr, NOW)
    st = summary["stores"]["default"]
    assert count(conn) == 19 and st["rejected_items"] == 4 and st["over_limit_dropped"] == 0
    assert wm(conn, "default") == ids[0] and len(fr.payloads) == 1


def test_split_keeps_splitting_down_to_one_message(env):
    root, conn = env
    ids = seed(root, "default", n=4)

    def fn(p):  # any group over the limit; the last message alone also over it
        per = 11 if len(p["messages"]) > 1 else (25 if refs(p) == [f"default:{ids[-1]}"] else 3)
        return items_for(p, per=per)

    fr = ValidatingRouter(fn)
    summary = scan_tick.run_scan(conn, cfg(root), fr, NOW)
    st = summary["stores"]["default"]
    assert [len(p["messages"]) for p in fr.payloads] == [4, 2, 1, 1, 2, 1, 1]
    assert st["batches_split"] == 3 and st["over_limit_dropped"] == 5
    assert count(conn) == 3 * 3 + extract.MAX_ITEMS and wm(conn, "default") == ids[-1]
    assert summary["outcome"] == "ok"


def test_failed_smaller_group_keeps_watermark_before_unsaved_messages(env):
    root, conn = env
    ids = seed(root, "default", n=4)

    def fn(p):
        if len(p["messages"]) == 4:
            return items_for(p)
        if refs(p)[0] == f"default:{ids[0]}":
            return items_for(p)
        return router.RouterResult(outcome="offline")

    fr = ValidatingRouter(fn)
    summary = scan_tick.run_scan(conn, cfg(root), fr, NOW)
    assert wm(conn, "default") == ids[1]                     # only the saved first half is behind the watermark
    assert {r[0] for r in conn.execute("SELECT message_ref FROM candidates")} == {f"default:{i}" for i in ids[:2]}
    assert summary["outcome"] == "offline" and len(fr.payloads) == 3
    # The next scan starts with the unsaved messages.
    fr2 = ValidatingRouter(lambda p: items_for(p, per=1))
    scan_tick.run_scan(conn, cfg(root), fr2, NOW)
    assert refs(fr2.payloads[0]) == [f"default:{i}" for i in ids[2:]] and wm(conn, "default") == ids[-1]


def test_split_groups_wait_when_the_scan_budget_is_spent(env):
    root, conn = env
    ids = seed(root, "default", n=4)
    clock = {"t": 0.0}
    fr = ValidatingRouter(items_for, clock=clock, cost=100)   # each call takes 100 s of a 250 s budget
    c = cfg(root, wait_deadline_s=250)
    summary = scan_tick.run_scan(conn, c, fr, NOW, clock=lambda: clock["t"])
    st = summary["stores"]["default"]
    assert len(fr.payloads) == 3 and st["deferred_budget"] == 0 and wm(conn, "default") == ids[-1]
    clock["t"] = 0.0
    store.set_watermark(conn, "default", ids[0] - 1, NOW)
    fr = ValidatingRouter(items_for, clock=clock, cost=100)
    summary = scan_tick.run_scan(conn, cfg(root, wait_deadline_s=150), fr, NOW, clock=lambda: clock["t"])
    st = summary["stores"]["default"]
    assert len(fr.payloads) == 2 and st["deferred_budget"] == 1   # the second half waits for the next slot
    assert wm(conn, "default") == ids[1] and summary["outcome"] == "ok"
