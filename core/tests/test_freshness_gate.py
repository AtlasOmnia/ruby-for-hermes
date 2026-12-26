"""The observation-only freshness gate inside ``sender.deliver_offer``.

The assessor (``ruby.freshness.assess(conn, offer_id, now) -> "current" | "stale" | "unknown"``) is injected as a stub through ``sys.modules`` only. The gate runs once, after every refusal gate and
immediately before the claim, and only logs ``ruby freshness=<code>`` at INFO. It never changes the outcome, the
transport calls, the stored rows, the reporter calls or the alerts, whatever the assessor does. Invented data only.
"""
from __future__ import annotations

import ast
import logging
import sys
import types
from datetime import timedelta
from pathlib import Path

import pytest

from conftest import et
from send_helpers import FakeTelegram, write_env
from ruby import paths, sender, store
from ruby.validate import Verdict

T0 = et(2026, 11, 23, 9, 0)
OK = lambda text: Verdict(True)  # noqa: E731
TEXT = "Your library card renewal is due today."
RUBY = Path(sender.__file__).resolve().parent
LINE = "ruby freshness=%s"


@pytest.fixture
def pilot(data_dir):
    paths.set_mode(data_dir, "pilot", by="test", now=T0)
    write_env(data_dir.parent)
    return data_dir


def offer(conn, text=TEXT, expires=None):
    return store.create_offer(conn, tag=store.next_offer_tag(conn), lane="personal", item_ref="todoist:1", text=text,
                              now=T0, band="weekday", expires_at=expires or T0 + timedelta(hours=3))


class Stub:
    """Records each call and what the store looked like at that moment."""

    def __init__(self, result="current", exc=None, effect=None):
        self.result, self.exc, self.effect, self.calls = result, exc, effect, []

    def assess(self, conn, offer_id, now):
        self.calls.append({"offer_id": offer_id, "now": now,
                           "state": conn.execute("SELECT state FROM offers WHERE id = ?", (offer_id,)).fetchone()[0],
                           "deliveries": conn.execute("SELECT COUNT(*) FROM deliveries").fetchone()[0]})
        if self.effect:
            self.effect(conn, offer_id)
        if self.exc is not None:
            raise self.exc
        return self.result


def inject(monkeypatch, stub):
    mod = types.ModuleType("ruby.freshness")
    if stub is not None:
        mod.assess = stub.assess
    monkeypatch.setitem(sys.modules, "ruby.freshness", mod)


def state(conn):
    rows = lambda q: [tuple(r) for r in conn.execute(q).fetchall()]  # noqa: E731
    return {"offers": rows("SELECT id, tag, text, state, state_reason FROM offers ORDER BY id"),
            "deliveries": rows("SELECT offer_id, status, transport, chat_id, message_ref FROM deliveries ORDER BY id"),
            "alerts": rows("SELECT * FROM send_alerts")}


def run(data, caplog, *, text=TEXT, now=T0, revalidate=OK, prepare=None, expires=None):
    """One delivery on a fresh store; returns everything observable."""
    conn = store.open_store(data)
    try:
        if prepare:
            prepare(conn)
        oid = offer(conn, text=text, expires=expires)
        t, reported = FakeTelegram(), []
        caplog.clear()
        out = sender.deliver_offer(conn, oid, data=data, now=now, transport=t, revalidate=revalidate,
                                   work_taint=False, report=lambda tag, why: reported.append((tag, why)))
        logs = [r for r in caplog.records if r.name == "ruby.sender" and r.msg == LINE]
        return {"out": out, "calls": t.calls, "reported": reported, "db": state(conn), "oid": oid,
                "logs": [(r.levelno, r.getMessage(), r.args) for r in logs]}
    finally:
        conn.close()


def baseline(tmp_path_factory, monkeypatch, caplog, **kw):
    """The same delivery with no assessor module at all, in its own workspace."""
    monkeypatch.setitem(sys.modules, "ruby.freshness", None)
    d = tmp_path_factory.mktemp("base") / "workspace"
    d.mkdir()
    paths.set_mode(d, "pilot", by="test", now=T0)
    write_env(d.parent)
    got = run(d, caplog, **kw)
    monkeypatch.delitem(sys.modules, "ruby.freshness")
    return got


def same_effects(a, b):
    for k in ("out", "calls", "reported", "db"):
        assert a[k] == b[k], k


@pytest.fixture(autouse=True)
def info(caplog):
    caplog.set_level(logging.INFO, logger="ruby.sender")


@pytest.mark.parametrize("code", ["current", "stale", "unknown"])
def test_each_code_is_logged_once_and_changes_nothing(pilot, caplog, monkeypatch, tmp_path_factory, code):
    base = baseline(tmp_path_factory, monkeypatch, caplog)
    stub = Stub(code)
    inject(monkeypatch, stub)
    got = run(pilot, caplog)
    assert got["out"] == "confirmed" and len(got["calls"]) == 1          # stale is observed, never withheld
    same_effects(got, base)
    assert got["logs"] == [(logging.INFO, f"ruby freshness={code}", (code,))]
    assert len(stub.calls) == 1
    call = stub.calls[0]
    assert call["offer_id"] == got["oid"] and call["now"] is T0
    assert call["state"] == "prepared" and call["deliveries"] == 0       # immediately before the claim


def test_no_module_logs_unknown_and_sends_unchanged(pilot, caplog, monkeypatch, tmp_path_factory):
    base = baseline(tmp_path_factory, monkeypatch, caplog)
    assert base["logs"] == [(logging.INFO, "ruby freshness=unknown", ("unknown",))]
    monkeypatch.delitem(sys.modules, "ruby.freshness", raising=False)
    got = run(pilot, caplog)
    if (RUBY / "freshness.py").exists():                               # integrated tree: the real assessor answers
        assert len(got["logs"]) == 1 and got["logs"][0][2][0] in ("current", "stale", "unknown")
    else:
        assert got["logs"] == base["logs"]
    same_effects(got, base)


def test_module_without_assess_logs_unknown(pilot, caplog, monkeypatch, tmp_path_factory):
    base = baseline(tmp_path_factory, monkeypatch, caplog)
    inject(monkeypatch, None)
    got = run(pilot, caplog)
    same_effects(got, base)
    assert got["logs"] == [(logging.INFO, "ruby freshness=unknown", ("unknown",))]


class Sneaky(str):
    def __eq__(self, other):
        return True

    __hash__ = str.__hash__


class Loud:
    def __str__(self):
        raise RuntimeError("never formatted")

    def __eq__(self, other):
        return True

    __hash__ = object.__hash__


@pytest.mark.parametrize("weird", [None, 0, 1, True, b"stale", "STALE", " stale", "stale\n", "stale H1",
                                   f"stale {TEXT}", "done", "", ["stale"], ("current",), {"code": "stale"},
                                   Sneaky("H1 " + TEXT), Loud()],
                         ids=lambda v: type(v).__name__ + ":" + (repr(v)[:12] if not isinstance(v, Loud) else "loud"))
def test_weird_returns_log_unknown_only(pilot, caplog, monkeypatch, tmp_path_factory, weird):
    base = baseline(tmp_path_factory, monkeypatch, caplog)
    inject(monkeypatch, Stub(weird))
    got = run(pilot, caplog)
    same_effects(got, base)
    assert got["logs"] == [(logging.INFO, "ruby freshness=unknown", ("unknown",))]
    assert type(got["logs"][0][2][0]) is str


@pytest.mark.parametrize("exc", [RuntimeError("H1 " + TEXT), ValueError(), KeyError("offer"), RecursionError(),
                                 ImportError("x")], ids=lambda e: type(e).__name__)
def test_assessor_failure_logs_unknown_and_changes_nothing(pilot, caplog, monkeypatch, tmp_path_factory, exc):
    base = baseline(tmp_path_factory, monkeypatch, caplog)
    inject(monkeypatch, Stub(exc=exc))
    got = run(pilot, caplog)
    same_effects(got, base)
    assert got["logs"] == [(logging.INFO, "ruby freshness=unknown", ("unknown",))]
    assert TEXT not in caplog.text and "H1" not in caplog.text


def test_import_failure_logs_unknown(pilot, caplog, monkeypatch, tmp_path_factory):
    base = baseline(tmp_path_factory, monkeypatch, caplog)

    class Finder:                                       # the module exists but blows up while importing
        def find_spec(self, name, path=None, target=None):
            if name == "ruby.freshness":
                raise RuntimeError("import boom")
            return None

    monkeypatch.delitem(sys.modules, "ruby.freshness", raising=False)
    monkeypatch.setattr(sys, "meta_path", [Finder(), *sys.meta_path])
    got = run(pilot, caplog)
    same_effects(got, base)
    assert got["logs"] == [(logging.INFO, "ruby freshness=unknown", ("unknown",))]


def test_open_transaction_left_by_assessor_is_rolled_back(pilot, caplog, monkeypatch, tmp_path_factory):
    base = baseline(tmp_path_factory, monkeypatch, caplog)

    def write(conn, oid):
        conn.execute("BEGIN")
        conn.execute("UPDATE offers SET text = 'changed' WHERE id = ?", (oid,))

    inject(monkeypatch, Stub("stale", exc=RuntimeError("after write"), effect=write))
    got = run(pilot, caplog)
    same_effects(got, base)
    assert got["logs"] == [(logging.INFO, "ruby freshness=unknown", ("unknown",))]


def test_stale_with_open_transaction_still_sends_unchanged(pilot, caplog, monkeypatch, tmp_path_factory):
    base = baseline(tmp_path_factory, monkeypatch, caplog)
    inject(monkeypatch, Stub("stale", effect=lambda conn, oid: conn.execute("BEGIN")))
    got = run(pilot, caplog)
    same_effects(got, base)
    assert got["logs"] == [(logging.INFO, "ruby freshness=stale", ("stale",))]


@pytest.mark.parametrize("case", ["hold", "expired", "validator", "duplicate", "not_pilot"])
def test_not_assessed_when_an_earlier_gate_refuses(pilot, caplog, monkeypatch, tmp_path_factory, case):
    kw = {}
    if case == "hold":
        kw["prepare"] = lambda conn: (pilot / "HOLD").write_text("x")
    elif case == "expired":
        kw.update(expires=T0 + timedelta(minutes=10), now=T0 + timedelta(minutes=11))
    elif case == "validator":
        kw["revalidate"] = lambda text: Verdict(False, "street_address")
    elif case == "duplicate":
        def sent_before(conn):
            first = offer(conn)
            assert sender.deliver_offer(conn, first, data=pilot, now=T0, transport=FakeTelegram(), revalidate=OK,
                                        work_taint=False) == "confirmed"
        kw["prepare"] = sent_before
    else:
        kw["prepare"] = lambda conn: paths.set_mode(pilot, "shadow", by="test", now=T0)
    stub = Stub("stale")
    inject(monkeypatch, stub)
    got = run(pilot, caplog, **kw)
    assert got["out"].startswith("refused:") and got["calls"] == []
    assert got["logs"] == [] and all(c["offer_id"] != got["oid"] for c in stub.calls)


@pytest.mark.parametrize("stub", [Stub("stale"), Stub(exc=RuntimeError("H1 " + TEXT)), Stub("stale H1")],
                         ids=["stale", "raises", "weird"])
def test_logs_carry_no_ids_or_text_and_default_reporter_untouched(pilot, caplog, monkeypatch, stub):
    inject(monkeypatch, stub)
    caplog.set_level(logging.DEBUG)
    conn = store.open_store(pilot)
    oid = offer(conn)
    t = FakeTelegram()
    assert sender.deliver_offer(conn, oid, data=pilot, now=T0, transport=t, revalidate=OK,
                                work_taint=False) == "confirmed"                  # default reporter
    assert len(t.calls) == 1
    fresh = [r for r in caplog.records if "freshness" in r.getMessage()]
    code = "stale" if stub.result == "stale" else "unknown"
    assert [(r.levelno, r.getMessage(), r.args) for r in fresh] == [(logging.INFO, f"ruby freshness={code}", (code,))]
    assert "H1" not in caplog.text and TEXT not in caplog.text and f"={oid}" not in caplog.text
    assert conn.execute("SELECT COUNT(*) FROM send_alerts").fetchone()[0] == 0  # nothing written for the gate
    conn.close()


def _calls_deliver_offer(tree) -> int:
    return sum(1 for n in ast.walk(tree) if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
               and n.func.attr == "deliver_offer" and isinstance(n.func.value, ast.Name) and n.func.value.id == "sender")


def test_every_offer_send_goes_through_the_one_gated_function():
    callers, claims = {}, []
    for f in sorted(RUBY.rglob("*.py")):
        tree = ast.parse(f.read_text(encoding="utf-8"))
        rel = f.relative_to(RUBY).as_posix()
        if (n := _calls_deliver_offer(tree)):
            callers[rel] = n
        if any(isinstance(n, ast.Attribute) and n.attr == "claim_send" for n in ast.walk(tree)) and rel != "store.py":
            claims.append(rel)
    assert callers == {"acting.py": 1, "judge_tick.py": 1, "mission_bridge.py": 1, "prep_offers.py": 1, "rhythm.py": 2}
    assert claims == ["sender.py"]                         # nothing else claims an offer send
    src = (RUBY / "sender.py").read_text(encoding="utf-8")
    fn = next(n for n in ast.parse(src).body if isinstance(n, ast.FunctionDef) and n.name == "deliver_offer")
    body = ast.get_source_segment(src, fn)
    assert body.count("_observe_freshness(") == 1
    assert body.index("_observe_freshness(") < body.index("store.claim_send(")
    assert body.index("caps.global_claim(") < body.index("_observe_freshness(")
