"""Ruby Spaces storage and service: authorization, revisions, confirmation, privacy, crash and race behaviour.

The pure siblings (schema, builder, templates, refresh) are small stand-ins written from the contract, so these tests
prove the service against the interface, not against the real validators."""
from __future__ import annotations

import copy
import hashlib
import json
import os
import signal
import shutil
import sqlite3
import subprocess
import sys
import textwrap
import types
from pathlib import Path

import pytest

from ruby import hold_lock
from ruby.missions import permissions
from ruby.spaces import policy, service, storage
from ruby.spaces.contract import Context

NOW = 1_800_000_000
IDENTITY = ["basic", "https://login.example.org", "org-1", "user-1"]
WEB = hashlib.sha256(json.dumps(["session", *IDENTITY]).encode()).hexdigest()
FIELDS = [{"key": "name", "label": "Name", "type": "text"},
          {"key": "stage", "label": "Stage", "type": "enum", "options": ["New", "Won"]},
          {"key": "cost", "label": "Cost", "type": "money"}, {"key": "done", "label": "Done", "type": "bool"}]
DEFINITION = {"schema": "ruby-spaces/v1", "title": "Client pipeline", "fields": FIELDS,
              "widgets": [{"type": "board", "title": "Pipeline", "field": "stage"}, {"type": "form", "title": "Add"}]}

# ---------- contract-shaped stand-ins (also written to disk for the child processes) ----------

FAKES = textwrap.dedent("""
    import copy
    def validate(doc):
        if not isinstance(doc, dict) or set(doc) != {"schema", "title", "fields", "widgets"}:
            raise ValueError("bad_definition")
        if doc["schema"] != "ruby-spaces/v1" or not isinstance(doc["title"], str) or not doc["title"]:
            raise ValueError("bad_definition")
        keys = [f["key"] for f in doc["fields"]]
        if not keys or len(set(keys)) != len(keys):
            raise ValueError("duplicate_field")
        return copy.deepcopy(doc)
    KINDS = {"text": str, "note": str, "date": str, "number": (int, float), "money": int, "bool": bool, "enum": str}
    def values(definition, raw, partial=False):
        fields, out = {f["key"]: f for f in definition["fields"]}, {}
        for key, value in raw.items():
            if key not in fields:
                raise ValueError("unknown_field")
            kind = fields[key]["type"]
            if value is not None and value != "":
                if not isinstance(value, KINDS[kind]) or (kind != "bool" and isinstance(value, bool)):
                    raise ValueError("bad_value")
                if kind == "enum" and value not in fields[key]["options"]:
                    raise ValueError("bad_option")
            out[key] = value
        return out
    def build(text, current=None):
        if "unsupported" in text:
            raise ValueError("unsupported_request")
        doc = copy.deepcopy(current) if current else {"schema": "ruby-spaces/v1", "title": text[:100],
            "fields": [{"key": "name", "label": "Name", "type": "text"}], "widgets": [{"type": "table", "title": "All"}]}
        if current:
            doc["fields"].append({"key": "extra", "label": "Extra", "type": "text"})
        return doc
    def export(definition):
        return {**copy.deepcopy(definition), "title": "Template"}
""")


def modules():
    ns: dict = {}
    exec(FAKES, ns)
    out = {}
    for name, names in (("schema", ("validate", "values")), ("builder", ("build",)), ("templates", ("export",))):
        out[name] = types.ModuleType("ruby.spaces." + name)
        for fn in names:
            setattr(out[name], fn, ns[fn])
    out["refresh"] = types.ModuleType("ruby.spaces.refresh")
    out["refresh"].project = lambda data, source, now: None
    return out


@pytest.fixture
def fakes(monkeypatch):
    mods = modules()
    for name, mod in mods.items():
        monkeypatch.setitem(sys.modules, "ruby.spaces." + name, mod)
    return types.SimpleNamespace(**mods)


class World:
    """One workspace, a movable clock and a fresh event id per call."""

    def __init__(self, data: Path):
        self.data, self.now, self.n = data, NOW, 0

    def ctx(self, actor="desktop", caller="owner", session="s1", event=None):
        self.n += 1
        return Context(self.data, actor, caller, session, event or f"event-{self.n}", lambda: self.now)

    def call(self, op, actor="desktop", caller="owner", session="s1", event=None, **fields):
        return service.handle(self.ctx(actor, caller, session, event), {"op": op, **fields})

    def ok(self, op, **kw):
        out = self.call(op, **kw)
        assert out["ok"] is True, out
        return out

    def preview(self, change, **kw):
        return self.ok("preview", change=change, **kw)

    def do(self, kind, sid=None, **fields):
        """Preview and confirm one change; ``sid`` picks up the current revision."""
        change = {"kind": kind, **fields}
        if sid is not None:
            change = {"kind": kind, "id": sid, "rev": self.show(sid)["rev"], **fields}
        return self.ok("confirm", token=self.preview(change)["token"])

    def show(self, sid, **kw):
        return self.ok("show", id=sid, **kw)["space"]

    def create(self, definition=None):
        return self.do("create", definition=definition or copy.deepcopy(DEFINITION))["id"]

    def grant(self, sid, source="goals"):
        return self.ok("grant", actor="operator", id=sid, rev=self.show(sid)["rev"], source=source)

    @property
    def db(self):
        return self.data / "spaces" / "state.sqlite3"

    def raw(self, sql, *args):
        conn = sqlite3.connect(self.db)
        try:
            with conn:
                return conn.execute(sql, args).fetchall()
        finally:
            conn.close()


@pytest.fixture
def off(tmp_path, fakes):
    data = Path(os.path.realpath(tmp_path)) / "workspace"
    data.mkdir(mode=0o700)
    w = World(data)
    w.fakes = fakes
    return w


@pytest.fixture
def w(off):
    off.ok("enable", actor="operator")
    return off


def refused(out, code):
    assert out == {"ok": False, "code": code}


# ---------- off by default, enable, disable ----------

def test_off_reads_create_nothing(off):
    assert off.ok("status") == {"ok": True, "enabled": False, "contract": "ruby-spaces/v1"}
    for op, extra in (("list", {}), ("show", {"id": "spc_0123456789ab"}), ("export", {"id": "spc_0123456789ab"}),
                      ("preview", {"change": {"kind": "create", "definition": DEFINITION}}),
                      ("confirm", {"token": "x" * 43})):
        refused(off.call(op, **extra), "disabled")
    refused(off.call("tick", actor="tick"), "disabled")
    assert off.ok("disable", actor="operator")["enabled"] is False
    assert off.ok("owner", actor="operator", identity=None)["enrolled"] is False
    assert list(off.data.iterdir()) == []


def test_enable_is_private_and_repeatable(w):
    sid = w.create()
    assert w.ok("enable", actor="operator")["enabled"] is True
    assert w.show(sid)["title"] == "Client pipeline"
    if os.name == "nt":
        permissions.check_dir(w.db.parent)
        assert permissions.check_file(w.db)
    else:
        assert w.db.stat().st_mode & 0o777 == 0o600 and w.db.parent.stat().st_mode & 0o777 == 0o700
    assert w.raw("PRAGMA journal_mode") == [("delete",)]


def test_disable_voids_reviews_and_grants_but_keeps_manual_data(w):
    sid = w.create()
    w.do("add", sid, values={"name": "Example"})
    w.fakes.refresh.project = projection()
    w.grant(sid)
    token = w.preview({"kind": "archive", "id": sid, "rev": w.show(sid)["rev"]})["token"]
    assert w.ok("disable", actor="operator")["enabled"] is False
    refused(w.call("list"), "disabled")
    w.ok("enable", actor="operator")
    refused(w.call("confirm", token=token), "unknown_token")
    space = w.show(sid)
    assert space["projection"] is None and space["total"] == 1


# ---------- who may do what ----------

@pytest.mark.parametrize("actor", ["desktop", "web", "session", "tick"])
@pytest.mark.parametrize("op,extra", [("enable", {}), ("disable", {}), ("owner", {"identity": IDENTITY}),
                                      ("grant", {"id": "spc_0123456789ab", "rev": 1, "source": "goals"}),
                                      ("revoke", {"id": "spc_0123456789ab", "rev": 1, "source": "goals"})])
def test_operator_operations_are_operator_only(w, actor, op, extra):
    w.ok("owner", actor="operator", identity=IDENTITY)
    out = w.call(op, actor=actor, caller=WEB, **extra)
    refused(out, "session_unverified" if actor == "session" else "forbidden")


def test_session_is_refused_everything_and_tick_only_ticks(w):
    for op, extra in (("status", {}), ("list", {}), ("tick", {})):
        refused(w.call(op, actor="session", **extra), "session_unverified")
    refused(w.call("list", actor="tick"), "forbidden")
    for actor in ("operator", "desktop"):
        refused(w.call("tick", actor=actor), "forbidden")
    assert w.ok("tick", actor="tick") == {"ok": True, "refreshed": 0}


def test_web_needs_the_enrolled_login_for_every_operation(w):
    sid = w.create()
    calls = (("status", {}), ("list", {}), ("show", {"id": sid}), ("export", {"id": sid}),
             ("preview", {"change": {"kind": "archive", "id": sid, "rev": 1}}), ("confirm", {"token": "x" * 43}),
             ("cancel", {"token": "x" * 43}))
    for op, extra in calls:
        refused(w.call(op, actor="web", caller=WEB, **extra), "not_enrolled")
    assert w.ok("owner", actor="operator", identity=IDENTITY) == {"ok": True, "enrolled": True}
    assert [s["id"] for s in w.ok("list", actor="web", caller=WEB)["spaces"]] == [sid]
    for caller in ("owner", WEB.upper(), WEB[:-1], "é"):
        for op, extra in calls:
            refused(w.call(op, actor="web", caller=caller, **extra), "not_enrolled")
    # only the digest is stored
    assert not any(part.encode() in w.db.read_bytes() for part in IDENTITY)
    assert w.ok("owner", actor="operator", identity=None) == {"ok": True, "enrolled": False}
    refused(w.call("list", actor="web", caller=WEB), "not_enrolled")


def test_changing_the_owner_voids_reviews_in_progress(w):
    w.ok("owner", actor="operator", identity=IDENTITY)
    kw = {"actor": "web", "caller": WEB}
    kept = w.preview({"kind": "create", "definition": DEFINITION}, **kw)["token"]
    w.ok("owner", actor="operator", identity=list(IDENTITY))          # same person: nothing changes
    w.ok("confirm", token=kept, **kw)
    token = w.preview({"kind": "create", "definition": DEFINITION}, **kw)["token"]
    w.ok("owner", actor="operator", identity=[*IDENTITY[:3], "user-2"])
    refused(w.call("confirm", token=token, **kw), "not_enrolled")
    w.ok("owner", actor="operator", identity=IDENTITY)
    refused(w.call("confirm", token=token, **kw), "unknown_token")


@pytest.mark.parametrize("identity", [[], IDENTITY[:3], [*IDENTITY, "x"], ["", *IDENTITY[1:]], [*IDENTITY[:3], " "],
                                      [*IDENTITY[:3], 7], "basic", {}, [None] * 4])
def test_owner_identity_is_strict(w, identity):
    refused(w.call("owner", actor="operator", identity=identity), "invalid_identity")


def test_owner_allows_empty_issuer_and_organisation(w):
    w.ok("owner", actor="operator", identity=["basic", "", "", "user-1"])
    caller = hashlib.sha256(json.dumps(["session", "basic", "", "", "user-1"]).encode()).hexdigest()
    w.ok("list", actor="web", caller=caller)


@pytest.mark.parametrize("field,value", [("caller", ""), ("session", " "), ("event", None), ("actor", "admin"),
                                         ("data", "workspace"), ("data", Path("workspace")), ("clock", 5),
                                         ("clock", lambda: True), ("clock", lambda: 1.5)])
def test_untrusted_context_is_refused(w, field, value):
    good = {"data": w.data, "actor": "desktop", "caller": "c", "session": "s", "event": "e", "clock": lambda: NOW}
    refused(service.handle(Context(**{**good, field: value}), {"op": "list"}), "invalid_context")
    refused(service.handle(good, {"op": "list"}), "invalid_context")


# ---------- strict requests ----------

@pytest.mark.parametrize("request_", [None, [], {}, {"op": 1}, {"op": "list", "extra": 1}, {"op": "list", "archived": 1},
                                      {"op": "show"}, {"op": "show", "id": "../x"}, {"op": "confirm", "token": 5},
                                      {"op": "show", "id": "spc_0123456789ab", "offset": True},
                                      {"op": "show", "id": "spc_0123456789ab", "offset": -1},
                                      {"op": "preview", "change": []}, {"op": "preview", "change": {"kind": "sql"}},
                                      {"op": "preview", "change": {"kind": "create"}},
                                      {"op": "preview", "change": {"kind": "archive", "id": "spc_0123456789ab", "rev": True}},
                                      {"op": "preview", "change": {"kind": "archive", "id": "spc_0123456789ab", "rev": 0}},
                                      {"op": "preview", "change": {"kind": "describe", "text": " "}},
                                      {"op": "list", "archived": float("nan")}, {"op": "show", "id": "\ud800"},
                                      {"op": "show", "id": Path("x")}])
def test_malformed_requests(w, request_):
    refused(service.handle(w.ctx(), request_), "invalid_request")


def test_unknown_operation_and_size_and_depth(w):
    refused(w.call("apply"), "unknown_op")
    refused(w.call("preview", change={"kind": "describe", "text": "x" * 49_200}), "too_large")
    deep = current = {}
    for _ in range(5000):
        current["a"] = current = {}
    refused(w.call("preview", change=deep), "invalid_request")


def test_validator_messages_never_reach_the_caller(w):
    def leak(doc):
        raise ValueError("Private client name: Example")
    w.fakes.schema.validate = leak
    refused(w.call("preview", change={"kind": "create", "definition": DEFINITION}), "invalid_change")

    def boom(doc):
        raise RuntimeError("Private client name: Example")
    w.fakes.schema.validate = boom
    refused(w.call("preview", change={"kind": "create", "definition": DEFINITION}), "internal")


# ---------- create, read, change ----------

def test_show_matches_the_shared_shape(w):
    sid = w.create()
    assert w.show(sid) == {"id": sid, "title": "Client pipeline", "rev": 1, "archived": False, "pinned": False,
                           "visibility": "always", "definition": DEFINITION, "rows": [], "total": 0, "offset": 0,
                           "updated": NOW, "projection": None}
    assert w.ok("list")["spaces"] == [{"id": sid, "title": "Client pipeline", "rev": 1, "archived": False,
                                       "pinned": False, "visibility": "always"}]


def test_rows_keep_types_and_partial_updates_keep_the_rest(w):
    sid = w.create()
    w.do("add", sid, values={"name": "Example", "cost": 1999, "done": False, "stage": "New"})
    row = w.show(sid)["rows"][0]
    out = w.do("update", sid, row=row["id"], values={"stage": "Won"})
    assert out == {"ok": True, "id": sid, "rev": 3}
    values = w.show(sid)["rows"][0]["values"]
    assert values == {"name": "Example", "cost": 1999, "done": False, "stage": "Won"}
    assert type(values["cost"]) is int and values["done"] is False
    w.do("update", sid, row=row["id"], values={"cost": None})
    assert "cost" not in w.show(sid)["rows"][0]["values"]
    w.do("remove", sid, row=row["id"])
    assert w.show(sid)["total"] == 0


def test_a_validator_that_fills_in_blanks_cannot_erase_other_fields(w):
    sid = w.create()
    w.do("add", sid, values={"name": "Example", "cost": 5})
    real = w.fakes.schema.values
    w.fakes.schema.values = lambda d, raw, partial=False: {**{f["key"]: None for f in d["fields"]}, **real(d, raw)}
    w.do("update", sid, row=w.show(sid)["rows"][0]["id"], values={"stage": "New"})
    assert w.show(sid)["rows"][0]["values"] == {"name": "Example", "cost": 5, "stage": "New"}


def test_describe_and_redesign_are_built_once_and_shown_before_confirming(w):
    calls = []
    real = w.fakes.builder.build
    w.fakes.builder.build = lambda text, current=None: calls.append(text) or real(text, current)
    shown = w.preview({"kind": "describe", "text": "Pack list"})
    assert shown["change"]["kind"] == "create" and shown["change"]["definition"]["title"] == "Pack list"
    sid = w.ok("confirm", token=shown["token"])["id"]
    shown = w.preview({"kind": "redesign", "id": sid, "rev": 1, "text": "add extra"})
    assert set(shown["change"]) == {"kind", "id", "rev", "definition"} and shown["change"]["kind"] == "revise"
    w.ok("confirm", token=shown["token"])
    assert w.show(sid)["definition"] == shown["change"]["definition"]
    assert calls == ["Pack list", "add extra"]
    refused(w.call("preview", change={"kind": "describe", "text": "unsupported"}), "unsupported_request")


def test_preview_changes_nothing_and_states_the_change(w):
    sid = w.create()
    before = w.show(sid)
    out = w.preview({"kind": "add", "id": sid, "rev": 1, "values": {"name": "Example", "cost": 1999}})
    assert set(out) == {"ok", "token", "summary", "change", "expires"} and out["expires"] == NOW + 120
    assert out["change"] == {"kind": "add", "id": sid, "rev": 1, "values": {"name": "Example", "cost": 1999}}
    assert "Example" in out["summary"] and "19.99" in out["summary"] and "Client pipeline" in out["summary"]
    assert len(out["token"]) >= 43 and out["token"].encode() not in w.db.read_bytes()
    assert w.show(sid) == before


def test_revise_never_loses_filled_in_data(w):
    sid = w.create()
    w.do("add", sid, values={"name": "Example", "cost": 500, "stage": "Won"})

    def attempt(edit):
        doc = copy.deepcopy(DEFINITION)
        edit(doc["fields"])
        return w.call("preview", change={"kind": "revise", "id": sid, "rev": 2, "definition": doc})
    refused(attempt(lambda f: f.pop(0)), "data_loss")                                      # filled field dropped
    refused(attempt(lambda f: f[1].update(options=["New"])), "data_loss")                  # used option dropped
    refused(attempt(lambda f: f[2].update(type="number")), "data_loss")                    # cents would become units
    refused(attempt(lambda f: f[0].update(type="number")), "data_loss")
    assert attempt(lambda f: f.pop(3))["ok"]                                               # empty field may go
    assert attempt(lambda f: f[0].update(type="note", label="Client"))["ok"]


def test_revise_refuses_a_layout_that_would_alter_stored_values(w):
    sid = w.create()
    w.do("add", sid, values={"name": "Example"})
    w.fakes.schema.values = lambda d, raw, partial=False: {k: str(v).upper() for k, v in raw.items()}
    refused(w.call("preview", change={"kind": "revise", "id": sid, "rev": 2, "definition": DEFINITION}), "data_loss")


def test_archive_restore_preferences_duplicate(w):
    sid = w.create()
    w.do("add", sid, values={"name": "Example"})
    w.do("preferences", sid, pinned=True, visibility="weekdays")
    w.fakes.refresh.project = projection()
    w.grant(sid)
    copied = w.do("duplicate", sid)
    assert copied["id"] != sid and copied["rev"] == 1
    old, new = w.show(sid), w.show(copied["id"])
    assert new["rows"][0]["values"] == old["rows"][0]["values"] and new["rows"][0]["id"] != old["rows"][0]["id"]
    assert new["projection"] is None and new["pinned"] is False and new["visibility"] == "always"
    assert new["title"] == new["definition"]["title"] == "Client pipeline (copy)"
    assert [s["id"] for s in w.ok("list")["spaces"]] == [sid, copied["id"]]
    w.do("archive", sid)
    assert w.show(sid)["archived"] is True and w.show(sid)["projection"] is None
    assert [s["id"] for s in w.ok("list", archived=True)["spaces"]] == [sid]
    refused(w.call("preview", change={"kind": "add", "id": sid, "rev": w.show(sid)["rev"], "values": {}}), "archived")
    w.do("restore", sid)
    assert w.show(sid)["archived"] is False
    refused(w.call("preview", change={"kind": "preferences", "id": sid, "rev": 1, "pinned": 1,
                                      "visibility": "always"}), "invalid_request")


def test_undo_reverses_only_the_latest_change_with_a_new_revision(w):
    sid = w.create()
    refused(w.call("preview", change={"kind": "undo", "id": sid, "rev": 1}), "nothing_to_undo")
    w.do("add", sid, values={"name": "One"})
    w.do("add", sid, values={"name": "Two"})
    first, second = w.show(sid)["rows"]

    def undone(kind, **fields):
        before = w.show(sid)
        w.do(kind, sid, **fields)
        w.do("undo", sid)
        after = w.show(sid)
        assert after["rev"] == before["rev"] + 2
        assert {**after, "rev": 0} == {**before, "rev": 0}
    undone("add", values={"name": "Three"})
    undone("update", row=first["id"], values={"name": "Changed", "cost": 5})
    undone("remove", row=first["id"])
    undone("archive")
    undone("preferences", pinned=True, visibility="hidden")
    changed = copy.deepcopy(DEFINITION)
    changed["title"] = "Renamed"
    changed["fields"].pop()
    undone("revise", definition=changed)
    refused(w.call("preview", change={"kind": "undo", "id": sid, "rev": w.show(sid)["rev"]}), "nothing_to_undo")
    assert [r["id"] for r in w.show(sid)["rows"]] == [first["id"], second["id"]]


def undo_review(w, sid, **kw):
    """Preview an undo: ``(reply, the exact record at the end of its summary)``. The selector stays as it was sent."""
    change = {"kind": "undo", "id": sid, "rev": w.show(sid)["rev"]}
    out = w.preview(change, **kw)
    assert set(out) == {"ok", "token", "summary", "change", "expires"} and out["change"] == change
    exact = json.loads(out["summary"][out["summary"].index("\n{") + 1:])
    assert (exact.pop("space"), exact.pop("rev")) == (sid, change["rev"])
    return out, exact


def test_undo_review_tells_apart_entries_with_the_same_beginning(w):
    sid = w.create()
    same = "Обсудить договор " * 12
    for end in ("first\n  line", "second"):
        w.do("add", sid, values={"name": same + end, "cost": 1999, "done": False})
    one, two = w.show(sid)["rows"]

    def check(kind, row, **exact):
        before = w.show(sid)
        out, got = undo_review(w, sid)
        assert got == {"undo": kind, "row": row["id"], **exact}
        assert row["id"] in out["summary"] and "…" not in out["summary"] and same in out["summary"]
        assert "Cost: 19.99" in out["summary"] and "cents" in out["summary"]
        assert w.show(sid) == before                                # a review alone undoes nothing
        w.ok("confirm", token=out["token"])
        return {r["id"]: r["values"] for r in w.show(sid)["rows"]}
    assert check("add", two, values=two["values"]) == {one["id"]: one["values"]}
    w.do("add", sid, values=two["values"])
    two = w.show(sid)["rows"][1]
    for row in (one, two):
        w.do("update", sid, row=row["id"], values={"name": same + "changed", "stage": "Won"})
        assert "Stage: empty" in undo_review(w, sid)[0]["summary"]    # filled in since, so undo clears it
        assert check("update", row, values=row["values"])[row["id"]] == row["values"]
        position = w.raw("SELECT position FROM records WHERE id = ?", row["id"])[0][0]
        w.do("remove", sid, row=row["id"])
        assert check("remove", row, position=position, values=row["values"])[row["id"]] == row["values"]


def test_undo_review_shows_a_layout_and_settings_changed_on_another_device(w):
    w.ok("owner", actor="operator", identity=IDENTITY)
    web = {"actor": "web", "caller": WEB}
    sid = w.create()

    def elsewhere(kind, **fields):
        change = {"kind": kind, "id": sid, "rev": w.show(sid)["rev"], **fields}
        w.ok("confirm", token=w.preview(change, **web)["token"], **web)

    def undo(expected):
        out, got = undo_review(w, sid)
        assert got == expected
        w.ok("confirm", token=out["token"])
        return w.show(sid)
    changed = copy.deepcopy(DEFINITION)
    changed.update(title="Renamed", widgets=changed["widgets"][:1])
    changed["fields"].pop()
    elsewhere("revise", definition=changed)
    after = undo({"undo": "revise", "definition": DEFINITION})
    assert after["definition"] == DEFINITION and after["title"] == DEFINITION["title"]
    w.do("preferences", sid, pinned=True, visibility="weekdays")
    elsewhere("preferences", pinned=False, visibility="hidden")
    after = undo({"undo": "preferences", "pinned": True, "visibility": "weekdays"})
    assert (after["pinned"], after["visibility"]) == (True, "weekdays")
    elsewhere("archive")
    assert undo({"undo": "archive", "archived": False})["archived"] is False
    w.do("archive", sid)
    elsewhere("restore")
    assert undo({"undo": "restore", "archived": True})["archived"] is True


def test_an_undo_review_is_only_good_for_the_revision_it_showed(w):
    sid = w.create()
    w.do("add", sid, values={"name": "One"})
    out, exact = undo_review(w, sid)
    assert exact["values"] == {"name": "One"}
    w.do("add", sid, values={"name": "Two"})                         # now the latest change is another one
    before = w.show(sid)
    refused(w.call("confirm", token=out["token"]), "stale")
    refused(w.call("preview", change=out["change"]), "stale")
    assert w.show(sid) == before
    assert undo_review(w, sid)[1]["values"] == {"name": "Two"}


def test_undo_review_holds_no_source_or_login_data(w):
    sid = w.create()
    w.ok("owner", actor="operator", identity=IDENTITY)
    w.fakes.refresh.project = projection()
    w.do("add", sid, values={"name": "Example"})
    w.grant(sid)
    summary = undo_review(w, sid)[0]["summary"]
    private = ["Example goal", "on track", "goals", WEB, *IDENTITY[1:], w.raw("SELECT epoch FROM grants")[0][0],
               w.raw("SELECT store_id FROM store")[0][0], str(w.data)]
    assert not [text for text in private if text in summary]


def test_undo_review_limit_is_in_bytes_and_refuses_instead_of_shortening(w):
    sid = w.create()
    w.do("add", sid, values={"name": "Example"})
    row = w.show(sid)["rows"][0]["id"]
    w.do("update", sid, row=row, values={"name": "Changed"})

    def stored(length):
        w.raw("UPDATE undo SET inverse = ?", json.dumps({"row": row, "vals": {"name": "é" * length}}))
    stored(1)
    spare = 128 * 1024 - len(undo_review(w, sid)[0]["summary"].encode())
    most = 1 + spare // 4                                           # two bytes each, in words and in the record
    stored(most)
    out, exact = undo_review(w, sid)
    assert exact["values"] == {"name": "é" * most} and len(out["summary"].encode()) > 128 * 1024 - 4
    stored(most + 1)
    before, waiting = w.show(sid), w.raw("SELECT count(*) FROM pending")
    refused(w.call("preview", change=out["change"]), "too_large")
    refused(w.call("confirm", token=out["token"]), "too_large")     # nor may a stored review get past it
    assert w.show(sid) == before and w.raw("SELECT count(*) FROM undo") == [(1,)]
    assert w.raw("SELECT count(*) FROM pending") == [(waiting[0][0] - 1,)]


def test_the_largest_allowed_layout_can_still_be_reviewed_and_undone(w):
    fields = [{"key": f"field_{n}", "label": f"Field {n}", "type": "enum",
               "options": [f"{n} {m} ".ljust(21, "x") for m in range(50)]} for n in range(24)]
    big = {**DEFINITION, "fields": fields, "widgets": [{"type": "table", "title": f"T{n}"} for n in range(12)]}
    size = len(json.dumps(big, ensure_ascii=False, separators=(",", ":")).encode())
    assert 30 * 1024 < size <= service.MAX_DEFINITION
    sid = w.create(big)
    w.do("revise", sid, definition=DEFINITION)
    out, exact = undo_review(w, sid)
    assert exact == {"undo": "revise", "definition": big}
    w.ok("confirm", token=out["token"])
    assert w.show(sid)["definition"] == big


def test_export_is_the_template_only(w):
    sid = w.create()
    w.do("add", sid, values={"name": "Private canary"})
    out = w.ok("export", id=sid)
    assert set(out) == {"ok", "definition"} and out["definition"]["title"] == "Template"
    assert "canary" not in json.dumps(out)


def test_paging_and_limits(w, monkeypatch):
    sid = w.create()
    monkeypatch.setattr(service, "MAX_ROWS", 60)
    conn = sqlite3.connect(w.db)
    with conn:
        conn.executemany("INSERT INTO records(id, space, position, vals) VALUES (?,?,?,?)",
                         [(f"rec_{n:012x}", sid, n, json.dumps({"name": f"Row {n}"})) for n in range(1, 61)])
    conn.close()
    page = w.show(sid)
    assert (len(page["rows"]), page["total"], page["offset"]) == (50, 60, 0)
    page = w.show(sid, offset=50)
    assert [r["values"]["name"] for r in page["rows"]] == [f"Row {n}" for n in range(51, 61)]
    refused(w.call("preview", change={"kind": "add", "id": sid, "rev": 1, "values": {}}), "row_limit")
    monkeypatch.setattr(service, "MAX_SPACES", 1)
    refused(w.call("preview", change={"kind": "create", "definition": DEFINITION}), "space_limit")
    refused(w.call("preview", change={"kind": "duplicate", "id": sid, "rev": 1}), "space_limit")


def test_a_page_of_large_escaped_rows_stays_under_the_response_limit(w):
    sid = w.create()
    conn = sqlite3.connect(w.db)
    with conn:
        conn.executemany("INSERT INTO records(id, space, position, vals) VALUES (?,?,?,?)",
                         [(f"rec_{n:012x}", sid, n, json.dumps({"name": "é" * 6000})) for n in range(1, 51)])
    conn.close()
    seen, offset = 0, 0
    while offset < 50:
        out = w.ok("show", id=sid, offset=offset)
        assert len(json.dumps(out)) <= 1024 * 1024 and out["space"]["rows"]
        offset += len(out["space"]["rows"])
        seen += 1
    assert seen > 1


def test_oversized_values_and_definitions(w):
    sid = w.create()
    refused(w.call("preview", change={"kind": "add", "id": sid, "rev": 1, "values": {"name": "x" * 12_300}}),
            "too_large")
    big = {**DEFINITION, "widgets": [{"type": "form", "title": "x" * 33_000}]}
    refused(w.call("preview", change={"kind": "create", "definition": big}), "too_large")


# ---------- confirmation ----------

def test_confirm_once_then_report_it_was_applied(w):
    token = w.preview({"kind": "create", "definition": DEFINITION})["token"]
    w.ok("confirm", token=token)
    refused(w.call("confirm", token=token), "already_applied")
    refused(w.call("cancel", token=token), "already_applied")
    refused(w.call("confirm", token=token, session="s2"), "unknown_token")
    assert len(w.ok("list")["spaces"]) == 1


def test_cancel_is_final(w):
    token = w.preview({"kind": "create", "definition": DEFINITION})["token"]
    assert w.ok("cancel", token=token) == {"ok": True}
    refused(w.call("confirm", token=token), "cancelled")
    assert w.ok("list")["spaces"] == []


@pytest.mark.parametrize("other", [{"caller": "someone"}, {"session": "s2"}, {"actor": "operator"}])
def test_confirm_is_bound_to_who_reviewed_it(w, other):
    token = w.preview({"kind": "create", "definition": DEFINITION})["token"]
    refused(w.call("confirm", token=token, **other), "unknown_token")
    refused(w.call("confirm", token=token), "unknown_token")       # seen by someone else: burned
    assert w.ok("list")["spaces"] == []


def test_the_event_that_proposed_a_change_cannot_confirm_or_cancel_it(w):
    token = w.preview({"kind": "create", "definition": DEFINITION}, event="turn-1")["token"]
    refused(w.call("confirm", token=token, event="turn-1"), "new_event_required")
    refused(w.call("cancel", token=token, event="turn-1"), "new_event_required")
    w.ok("confirm", token=token, event="turn-2")


def test_expiry_uses_the_clock_after_the_lock(w):
    token = w.preview({"kind": "create", "definition": DEFINITION})["token"]
    w.now += 120
    refused(w.call("confirm", token=token), "expired")
    token = w.preview({"kind": "create", "definition": DEFINITION})["token"]
    w.now -= 1
    refused(w.call("confirm", token=token), "expired")             # clock moved back
    token = w.preview({"kind": "create", "definition": DEFINITION})["token"]

    def clock():                                                   # time passes while the write waits
        conn = sqlite3.connect(w.db, timeout=0)
        try:
            conn.execute("BEGIN IMMEDIATE")
        except sqlite3.OperationalError:
            return w.now + 500
        finally:
            conn.close()
        return w.now
    ctx = Context(w.data, "desktop", "owner", "s1", "late", clock)
    refused(service.handle(ctx, {"op": "confirm", "token": token}), "expired")


def test_stale_revision_is_refused_at_preview_and_confirm(w):
    sid = w.create()
    a = w.preview({"kind": "add", "id": sid, "rev": 1, "values": {"name": "A"}})["token"]
    b = w.preview({"kind": "add", "id": sid, "rev": 1, "values": {"name": "B"}})["token"]
    w.ok("confirm", token=a)
    refused(w.call("confirm", token=b), "stale")
    refused(w.call("confirm", token=b), "unknown_token")
    refused(w.call("preview", change={"kind": "archive", "id": sid, "rev": 1}), "stale")
    refused(w.call("preview", change={"kind": "archive", "id": "spc_0123456789ab", "rev": 1}), "not_found")
    assert [r["values"]["name"] for r in w.show(sid)["rows"]] == ["A"]


def test_a_review_from_an_earlier_generation_is_void(w):
    token = w.preview({"kind": "create", "definition": DEFINITION})["token"]
    w.raw("UPDATE store SET generation = generation + 1")
    refused(w.call("confirm", token=token), "unknown_token")


def test_waiting_reviews_are_bounded(w):
    tokens = [w.preview({"kind": "create", "definition": DEFINITION})["token"] for _ in range(service.MAX_PENDING + 3)]
    assert w.raw("SELECT count(*) FROM pending") == [(service.MAX_PENDING,)]
    refused(w.call("confirm", token=tokens[0]), "unknown_token")
    w.ok("confirm", token=tokens[-1])


# ---------- HOLD and STOP ----------

def test_hold_stops_everything_but_status_and_withdrawal(w):
    sid = w.create()
    w.fakes.refresh.project = projection()
    w.grant(sid)
    w.ok("owner", actor="operator", identity=IDENTITY)
    rev = w.show(sid)["rev"]
    token = w.preview({"kind": "archive", "id": sid, "rev": rev})["token"]
    (w.data / "HOLD").write_text("{}")
    for op, extra in (("list", {}), ("show", {"id": sid}), ("export", {"id": sid}), ("confirm", {"token": token}),
                      ("preview", {"change": {"kind": "archive", "id": sid, "rev": rev}})):
        refused(w.call(op, **extra), "held")
    refused(w.call("tick", actor="tick"), "held")
    for op, extra in (("enable", {}), ("grant", {"id": sid, "rev": rev, "source": "goals"}),
                      ("owner", {"identity": IDENTITY})):
        refused(w.call(op, actor="operator", **extra), "held")
    assert w.ok("status")["enabled"] is True
    w.ok("revoke", actor="operator", id=sid, rev=rev, source="goals")
    w.ok("owner", actor="operator", identity=None)
    w.ok("disable", actor="operator")


def test_expired_phone_pause_is_not_a_hold_and_unreadable_stop_is(w):
    (w.data / "HOLD").write_text(json.dumps({"v": 1, "by": "phone", "expires_at": "2020-01-01T00:00:00+00:00"}))
    w.ok("list")
    (w.data / "STOP").write_text("not json")
    refused(w.call("list"), "held")


def test_a_stop_between_review_and_confirm_voids_the_review(w):
    token = w.preview({"kind": "create", "definition": DEFINITION})["token"]
    (w.data / "STOP").write_text(json.dumps({"v": 1, "stop_id": "s" + "0" * 16, "at": "2027-01-15T08:00:00+00:00"}))
    refused(w.call("confirm", token=token), "unknown_token")
    w.do("create", definition=DEFINITION)


def test_the_final_hold_check_happens_inside_the_hold_lock(w, monkeypatch):
    sid = w.create()
    token = w.preview({"kind": "archive", "id": sid, "rev": 1})["token"]
    real = hold_lock.locked

    def late(data):
        (w.data / "HOLD").write_text("{}")                          # HOLD lands while confirm waits for the lock
        return real(data)
    monkeypatch.setattr(hold_lock, "locked", late)
    refused(w.call("confirm", token=token), "held")
    (w.data / "HOLD").unlink()
    assert w.show(sid)["archived"] is False


def test_a_hold_that_lands_during_a_read_withholds_the_answer(w, monkeypatch):
    w.create()
    real = policy.authorize

    def late(*args, **kw):
        (w.data / "HOLD").write_text("{}")
        return real(*args, **kw)
    monkeypatch.setattr(policy, "authorize", late)
    refused(w.call("list"), "held")


# ---------- derived information ----------

def projection(items=(("Example goal", "on track"),), as_of=NOW):
    return lambda data, source, now: {"source": source, "as_of": as_of,
                                      "items": [{"title": t, "status": s} for t, s in items]}


def test_grant_revoke_and_reads_reproject_every_time(w):
    sid = w.create()
    refused(w.call("grant", actor="operator", id=sid, rev=1, source="goals"), "source_unavailable")
    w.fakes.refresh.project = projection()
    refused(w.call("grant", actor="operator", id=sid, rev=1, source="mail"), "invalid_request")
    refused(w.call("grant", actor="operator", id=sid, rev=9, source="goals"), "stale")
    assert w.show(sid)["projection"] is None
    assert w.ok("grant", actor="operator", id=sid, rev=1, source="goals") == {"ok": True, "id": sid, "rev": 2}
    assert w.show(sid)["projection"] == {"source": "goals", "as_of": NOW,
                                         "items": [{"title": "Example goal", "status": "on track"}]}
    assert b"Example goal" not in w.db.read_bytes()                 # never copied into the store
    w.fakes.refresh.project = lambda data, source, now: None        # withdrawn at the source
    assert w.show(sid)["projection"] is None
    w.fakes.refresh.project = projection()
    refused(w.call("revoke", actor="operator", id=sid, rev=2, source="research"), "not_granted")
    assert w.ok("revoke", actor="operator", id=sid, rev=2, source="goals")["rev"] == 3
    assert w.show(sid)["projection"] is None


def test_revoking_while_the_source_is_being_read_shows_nothing(w):
    sid = w.create()
    w.fakes.refresh.project = projection()
    w.grant(sid)

    def slow(data, source, now):
        w.fakes.refresh.project = projection()
        w.ok("revoke", actor="operator", id=sid, rev=2, source="goals")
        w.ok("grant", actor="operator", id=sid, rev=3, source="goals")     # a new grant is not the old one
        w.fakes.refresh.project = slow
        return projection()(data, source, now)
    w.fakes.refresh.project = slow
    out = w.ok("show", id=sid)["space"]
    assert out["projection"] is None and out["rev"] == 4


def test_access_withdrawn_while_the_source_is_being_read(w):
    sid = w.create()
    w.fakes.refresh.project = projection()
    w.grant(sid)
    w.ok("owner", actor="operator", identity=IDENTITY)

    def race(action):
        def project(data, source, now):
            action()
            return projection()(data, source, now)
        return project
    w.fakes.refresh.project = race(lambda: w.ok("owner", actor="operator", identity=None))
    refused(w.call("show", actor="web", caller=WEB, id=sid), "not_enrolled")
    w.fakes.refresh.project = race(lambda: (w.data / "HOLD").write_text("{}"))
    refused(w.call("show", id=sid), "held")


@pytest.mark.parametrize("bad", [[], {"source": "goals"}, {"source": "research", "as_of": NOW, "items": []},
                                 {"source": "goals", "as_of": NOW + 1, "items": []},
                                 {"source": "goals", "as_of": True, "items": []},
                                 {"source": "goals", "as_of": NOW, "items": [{"title": "x"}]},
                                 {"source": "goals", "as_of": NOW, "items": [{"title": "x", "status": 1}]},
                                 {"source": "goals", "as_of": NOW, "items": [], "path": "/x"}])
def test_a_malformed_or_failing_projection_is_unavailable(w, bad):
    sid = w.create()
    w.fakes.refresh.project = projection()
    w.grant(sid)
    w.fakes.refresh.project = lambda data, source, now: bad
    assert w.show(sid)["projection"] is None

    def boom(data, source, now):
        raise OSError("private path")
    w.fakes.refresh.project = boom
    assert w.show(sid)["projection"] is None


def test_an_item_holding_a_secret_is_left_out(w):
    sid = w.create()
    w.fakes.refresh.project = projection((("Fine", "ok"), ("password: hunter2hunter2", "ok")))
    w.grant(sid)
    assert [i["title"] for i in w.show(sid)["projection"]["items"]] == ["Fine"]


def test_tick_counts_changed_sources_and_never_touches_manual_state(w):
    sid = w.create()
    other = w.create()
    w.fakes.refresh.project = projection()
    w.grant(sid)
    before = w.show(sid)
    assert w.ok("tick", actor="tick")["refreshed"] == 1
    assert w.ok("tick", actor="tick")["refreshed"] == 0             # same content
    w.fakes.refresh.project = projection((("Example goal", "done"),))
    assert w.ok("tick", actor="tick")["refreshed"] == 1
    assert w.show(sid)["rev"] == before["rev"] and w.show(other)["projection"] is None
    w.do("archive", sid)
    w.fakes.refresh.project = lambda *a: pytest.fail("an archived Space was refreshed")
    assert w.ok("tick", actor="tick")["refreshed"] == 0


def test_tick_does_not_publish_over_a_revoked_or_renewed_grant(w):
    sid = w.create()
    w.fakes.refresh.project = projection()
    w.grant(sid)

    def slow(data, source, now):
        w.fakes.refresh.project = projection()
        w.ok("revoke", actor="operator", id=sid, rev=2, source="goals")
        w.ok("grant", actor="operator", id=sid, rev=3, source="goals")
        return projection()(data, source, now)
    w.fakes.refresh.project = slow
    assert w.ok("tick", actor="tick")["refreshed"] == 0
    assert w.raw("SELECT marker FROM grants") == [(None,)]


def test_undo_cannot_bring_back_a_revoked_grant(w):
    sid = w.create()
    w.fakes.refresh.project = projection()
    w.do("add", sid, values={"name": "Example"})
    w.grant(sid)
    w.ok("revoke", actor="operator", id=sid, rev=3, source="goals")
    w.do("undo", sid)
    assert w.show(sid)["total"] == 0 and w.show(sid)["projection"] is None


# ---------- unsafe or foreign storage ----------

def test_unsafe_paths_are_refused_and_left_alone(w, tmp_path):
    real = w.data
    link = real.parent / "link"
    link.symlink_to(real)
    refused(service.handle(Context(link, "desktop", "c", "s", "e", lambda: NOW), {"op": "list"}), "unsafe_storage")
    if os.name == "nt":
        tool = Path(os.environ["SYSTEMROOT"]) / "System32" / "icacls.exe"
        for path, access in ((w.db, "R"), (w.db.parent, "R"), (real, "M")):
            try:
                subprocess.run([tool, path, "/grant", "*S-1-1-0:" + access], check=True)
                refused(w.call("list"), "unsafe_storage")
                with pytest.raises(permissions.UnsafeStorage):
                    if path.is_dir():
                        permissions.check_dir(path, private=path != real)
                    else:
                        permissions.check_file(path)
            finally:
                subprocess.run([tool, path, "/remove:g", "*S-1-1-0"], check=True)
    else:
        os.chmod(w.db, 0o644)
        refused(w.call("list"), "unsafe_storage")
        assert w.db.stat().st_mode & 0o777 == 0o644
        os.chmod(w.db, 0o600)
    os.link(w.db, real / "second-name")
    refused(w.call("list"), "unsafe_storage")
    os.unlink(real / "second-name")
    if os.name != "nt":
        os.chmod(w.db.parent, 0o755)
        refused(w.call("list"), "unsafe_storage")
        os.chmod(w.db.parent, 0o700)
        os.chmod(real, 0o777)
        refused(w.call("list"), "unsafe_storage")
        os.chmod(real, 0o700)
    for suffix in ("-wal", "-shm"):
        side = w.db.with_name(w.db.name + suffix)
        side.write_bytes(b"")
        refused(w.call("list"), "unsafe_storage")
        side.unlink()
    moved = w.db.with_name("elsewhere")
    w.db.rename(moved)
    w.db.symlink_to(moved)
    refused(w.call("list"), "unsafe_storage")
    refused(w.call("enable", actor="operator"), "unsafe_storage")


def test_missing_workspace_is_not_created(tmp_path, fakes):
    data = Path(os.path.realpath(tmp_path)) / "missing"
    for op in ("status", "enable"):
        refused(service.handle(Context(data, "operator", "c", "s", "e", lambda: NOW), {"op": op}), "unsafe_storage")
    assert not data.exists()


def test_a_copied_store_does_not_open_in_another_workspace(w):
    sid = w.create()
    w.fakes.refresh.project = projection()
    w.grant(sid)
    w.ok("owner", actor="operator", identity=IDENTITY)
    other = World(w.data.parent / "other")
    other.data.mkdir(mode=0o700)
    if os.name == "nt":
        target = other.data / "spaces"
        permissions.make_private_dir(target)
        shutil.copytree(w.data / "spaces", target, dirs_exist_ok=True, copy_function=shutil.copyfile)
    else:
        subprocess.run(["cp", "-Rp", w.data / "spaces", other.data], check=True)
    refused(other.call("list"), "wrong_profile")
    other.ok("enable", actor="operator")                             # an explicit local choice adopts the copy
    assert other.show(sid)["projection"] is None
    refused(other.call("list", actor="web", caller=WEB), "not_enrolled")


@pytest.mark.parametrize("damage,code", [(b"not a database" * 20, "store_corrupt"), ("version", "unsupported_store"),
                                         ("trigger", "unsupported_store"), ("wal", "unsupported_store")])
def test_damaged_newer_or_altered_store_is_never_repaired(w, damage, code):
    if isinstance(damage, bytes):
        w.db.write_bytes(damage)
    else:
        w.raw({"version": "PRAGMA user_version = 9", "wal": "PRAGMA journal_mode = WAL",
               "trigger": "CREATE TRIGGER t AFTER INSERT ON records BEGIN DELETE FROM records; END"}[damage])
    before = w.db.read_bytes()
    refused(w.call("list"), code)
    refused(w.call("enable", actor="operator"), code)
    assert w.db.read_bytes() == before


def test_enable_never_adopts_unmarked_empty_database(off):
    (off.data / "spaces").mkdir(mode=0o700)
    os.close(os.open(off.db, os.O_CREAT | os.O_WRONLY, 0o600))
    assert off.ok("status")["enabled"] is False
    refused(off.call("list"), "disabled")
    assert off.db.stat().st_size == 0
    before = off.db.stat()
    refused(off.call("enable", actor="operator"), "unsafe_storage")
    assert off.db.read_bytes() == b""
    assert off.db.stat().st_ino == before.st_ino
    assert off.db.stat().st_mode == before.st_mode
    assert list(off.db.parent.iterdir()) == [off.db]
    # Only after the operator moves the ambiguous directory aside can setup retry.
    off.db.parent.rename(off.data / "unclaimed")
    off.ok("enable", actor="operator")
    off.create()
    assert (off.data / "unclaimed" / off.db.name).read_bytes() == b""


def test_busy_store(w, monkeypatch):
    monkeypatch.setattr(storage, "BUSY_MS", 50)
    conn = sqlite3.connect(w.db, isolation_level=None)
    conn.execute("BEGIN EXCLUSIVE")
    refused(w.call("list"), "busy")
    refused(w.call("preview", change={"kind": "create", "definition": DEFINITION}), "busy")
    conn.execute("ROLLBACK")
    conn.close()
    w.ok("list")


def test_a_full_disk_changes_nothing(w, monkeypatch):
    sid = w.create()
    for _ in range(3):
        w.do("add", sid, values={"name": "x" * 9000})
    token = w.preview({"kind": "duplicate", "id": sid, "rev": 4})["token"]
    before, pages = w.show(sid), w.raw("PRAGMA page_count")[0][0]
    real = storage._connect

    def small(path, mode):
        conn = real(path, mode)
        conn.execute(f"PRAGMA max_page_count = {pages}")
        return conn
    monkeypatch.setattr(storage, "_connect", small)
    refused(w.call("confirm", token=token), "storage_full")
    monkeypatch.setattr(storage, "_connect", real)
    assert w.show(sid) == before and len(w.ok("list")["spaces"]) == 1
    w.ok("confirm", token=token)                                    # nothing was used up


@pytest.mark.parametrize("late", [False, True])
def test_a_store_swapped_during_a_write_is_not_reported_as_saved(w, monkeypatch, late):
    sid = w.create()
    token = w.preview({"kind": "archive", "id": sid, "rev": 1})["token"]

    blocked = []

    def swap():
        try:
            os.rename(w.db, w.db.with_name("moved"))
        except PermissionError as exc:
            if os.name == "nt" and exc.winerror in (5, 32):
                blocked.append(exc.winerror)  # open SQLite handle denies replacement
            raise
        # Replace the inode, not the access policy. copyfile alone creates a
        # world-readable fixture under umask 022, so even a safe reopen fails.
        with w.db.with_name("moved").open("rb") as source, os.fdopen(
                os.open(w.db, os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_BINARY", 0), 0o600), "wb") as target:
            shutil.copyfileobj(source, target)
        assert permissions.check_file(w.db)
    step = "_receipt" if late else "_take"                          # after or before the first page is written
    real = getattr(service, step)
    monkeypatch.setattr(service, step, lambda *args: (swap(), real(*args))[1])
    result = w.call("confirm", token=token)
    refused(result, "unsafe_storage" if late and not blocked else "storage_error")
    monkeypatch.setattr(service, step, real)
    assert w.show(sid)["archived"] is False


# ---------- independent processes ----------

CHILD = """
import json, os, signal, sys, types
sys.path.insert(0, sys.argv[1])
from pathlib import Path
ns = {}
exec(Path(sys.argv[2]).read_text(), ns)
for name, names in (("schema", ("validate", "values")), ("builder", ("build",)), ("templates", ("export",))):
    mod = types.ModuleType("ruby.spaces." + name)
    for fn in names:
        setattr(mod, fn, ns[fn])
    sys.modules["ruby.spaces." + name] = mod
from ruby.spaces import service, storage
from ruby.spaces.contract import Context
job = json.loads(sys.argv[3])
if job.get("die"):
    real = storage._commit
    def commit(conn):
        if job["die"] == "after":
            real(conn)
        else:
            conn.execute("PRAGMA cache_spill = 1")
        if os.name == "nt":
            os._exit(91)
        os.kill(os.getpid(), signal.SIGKILL)
    storage._commit = commit
print("ready", flush=True)
sys.stdin.readline()
ctx = Context(Path(job["data"]), "desktop", "owner", "s1", job["event"], lambda: job["now"])
print(json.dumps(service.handle(ctx, job["request"])), flush=True)
"""


def race(w, jobs):
    """Run one request per child process, released together; returns their answers (None when killed)."""
    fakes = w.data.parent / "fakes.py"
    fakes.write_text(FAKES)
    kids = [subprocess.Popen([sys.executable, "-B", "-c", CHILD, str(Path(service.__file__).parents[2]), str(fakes),
                              json.dumps({"data": str(w.data), "now": w.now, "event": f"child-{n}", **job})],
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) for n, job in enumerate(jobs)]
    for kid in kids:
        assert kid.stdout.readline() == "ready\n"
    for kid in kids:
        kid.stdin.write("go\n")
        kid.stdin.flush()
    out = [kid.communicate(timeout=60)[0] for kid in kids]
    return [json.loads(text) if text else None for text in out], [kid.returncode for kid in kids]


def codes(answers):
    return sorted("ok" if a["ok"] else a["code"] for a in answers)


def test_two_processes_confirming_the_same_review(w):
    token = w.preview({"kind": "create", "definition": DEFINITION})["token"]
    answers, _ = race(w, [{"request": {"op": "confirm", "token": token}}] * 4)
    assert codes(answers) == ["already_applied"] * 3 + ["ok"]
    assert len(w.ok("list")["spaces"]) == 1


def test_two_processes_changing_the_same_revision(w):
    sid = w.create()
    tokens = [w.preview({"kind": "add", "id": sid, "rev": 1, "values": {"name": f"Row {n}"}})["token"] for n in range(4)]
    answers, _ = race(w, [{"request": {"op": "confirm", "token": t}} for t in tokens])
    assert codes(answers) == ["ok", "stale", "stale", "stale"]
    assert w.show(sid)["total"] == 1 and w.show(sid)["rev"] == 2


def test_confirm_racing_cancel_has_one_outcome(w):
    token = w.preview({"kind": "create", "definition": DEFINITION})["token"]
    (confirm, cancel), _ = race(w, [{"request": {"op": op, "token": token}} for op in ("confirm", "cancel")])
    assert confirm["ok"] is not cancel["ok"]
    assert len(w.ok("list")["spaces"]) == (1 if confirm["ok"] else 0)


@pytest.mark.parametrize("die", ["before", "after"])
def test_a_crash_around_commit_is_all_or_nothing(w, die):
    token = w.preview({"kind": "create", "definition": DEFINITION})["token"]
    answers, status = race(w, [{"request": {"op": "confirm", "token": token}, "die": die}])
    assert answers == [None] and status == [91 if os.name == "nt" else -signal.SIGKILL]
    assert len(w.ok("list")["spaces"]) == (1 if die == "after" else 0)
    if die == "after":
        refused(w.call("confirm", token=token), "already_applied")
    else:
        w.ok("confirm", token=token)
    assert len(w.ok("list")["spaces"]) == 1


def test_a_leftover_journal_is_rolled_back_before_reading(w):
    """A writer killed after its pages reached the file but before COMMIT leaves a hot journal."""
    sid = w.create()
    code = ("import os, signal, sqlite3, sys\n"
            "c = sqlite3.connect(sys.argv[1], isolation_level=None)\n"
            "c.execute('PRAGMA cache_size = 1'); c.execute('PRAGMA cache_spill = 1'); c.execute('BEGIN IMMEDIATE')\n"
            "c.execute(\"UPDATE spaces SET title = 'Half written'\")\n"
            "for n in range(200): c.execute('INSERT INTO records(id, space, position, vals) VALUES (?,?,?,?)',"
            " (f'rec_{n:012x}', sys.argv[2], n, '{\"name\": \"' + 'x' * 4000 + '\"}'))\n"
            "if os.name == 'nt': os._exit(91)\n"
            "os.kill(os.getpid(), signal.SIGKILL)\n")
    child = subprocess.run([sys.executable, "-B", "-c", code, str(w.db), sid], check=False)
    assert child.returncode == (91 if os.name == "nt" else -signal.SIGKILL)
    journal = w.db.with_name(w.db.name + "-journal")
    assert journal.exists() and journal.stat().st_size > 0
    space = w.show(sid)
    assert (space["title"], space["total"]) == ("Client pipeline", 0)
    assert not journal.exists()


def test_policy_digest_matches_the_controls_caller():
    assert policy.owner_digest(IDENTITY) == WEB
