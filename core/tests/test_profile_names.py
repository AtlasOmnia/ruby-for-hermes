"""``scan.json`` ``profile_names``: a user's own Hermes profile names fill the built-in business / work / work-email
roles (session and memory scanning, asks). Without the setting nothing changes; with it the named profile is treated
exactly as the built-in role it fills, and no mapping can move a work profile out of the restricted lane.
All names and data invented; the run API and the routers are fakes."""
from __future__ import annotations

import json
import sqlite3
import sys
from datetime import timedelta
from pathlib import Path

import pytest

from conftest import et
from router_helpers import FakeClock
from session_fixtures import db_for, make_root
from ruby import asks, extract, learned, router, scan_tick, scanner, store, validate

NOW = et(2026, 11, 23, 9, 30)  # Monday, weekday band
H = timedelta(hours=1)
NAMES = {"business": "acme", "work": "dayjob", "work-email": "dayjob-mail"}
REAL = ("default", "acme", "dayjob", "dayjob-mail")
KEY = "invented-api-key-0002"


def scan_doc(root, names=NAMES, **over):
    doc = {"schema": "ruby-scan/v1", "hermes_root": str(root), "memory": {"enabled": False}}
    if names is not None:
        doc["profile_names"] = names
    doc.update(over)
    return doc


def scfg(root, names=NAMES, **over):
    return scanner.parse_config(scan_doc(root, names, **over))


def by_profile(cfg):
    return {s["profile"]: s for s in cfg["stores"]}


@pytest.fixture
def root(tmp_path):
    r = make_root(tmp_path)
    for p in ("acme", "dayjob", "dayjob-mail", "side"):
        (r / "profiles" / p).mkdir()
    return r


# ---------- absent setting: nothing changes ----------

def test_absent_or_empty_setting_parses_exactly_as_before(root):
    plain = scfg(root, None)
    assert "profile_names" not in plain
    assert [s["profile"] for s in plain["stores"]] == list(scanner.PROFILES)
    for same in ({}, {"business": "business"}, {"work": "work", "work-email": "work-email"}):
        assert scfg(root, same) == plain
    adoc = {"schema": "ruby-asks/v1", "hermes_root": str(root)}
    aplain = asks.parse_config(adoc)
    assert aplain["targets"] == list(asks.TARGETS) and "profile_names" not in aplain
    assert asks.parse_config(adoc, {}) == aplain and asks.parse_config(adoc, None) == aplain
    assert scanner.effective_profiles() == scanner.PROFILES == scanner.effective_profiles({})
    assert [scanner.profile_role(p) for p in scanner.PROFILES] == list(scanner.PROFILES)
    assert scanner.profile_role("acme") is None


# ---------- scan config: the mapped profile IS the built-in store ----------

def test_mapped_profiles_are_the_builtin_stores(root):
    plain, mapped = by_profile(scfg(root, None)), by_profile(scfg(root))
    assert list(mapped) == list(REAL)
    for role, real in zip(scanner.PROFILES, REAL):
        want = dict(plain[role], profile=real)
        if real != role:
            want["path"] = root / "profiles" / real / "state.db"
            want["memories_dir"] = root / "profiles" / real / "memories"
        assert mapped[real] == want
    assert (mapped["acme"]["lane"], mapped["acme"]["local_only"]) == ("business", False)
    for p in ("dayjob", "dayjob-mail"):
        assert (mapped[p]["lane"], mapped[p]["local_only"], mapped[p]["extra"]) == ("work", True, False)
    assert scfg(root)["profile_names"] == NAMES


def test_partial_mapping_keeps_the_other_builtin_names(root):
    cfg = scfg(root, {"work": "dayjob"})
    assert [s["profile"] for s in cfg["stores"]] == ["default", "business", "dayjob", "work-email"]
    assert by_profile(cfg)["dayjob"]["lane"] == "work"


@pytest.mark.parametrize("names", [
    ["acme"], "acme", 3,                                    # not a mapping
    {"default": "acme"}, {"personal": "acme"}, {"side": "acme"}, {"": "acme"},   # unknown role (default included)
    {"work": "Day Job"}, {"work": ""}, {"work": 5}, {"work": None}, {"work": "../x"}, {"work": "a" * 65},
    {"work": ["dayjob"]},                                   # not a profile name
    {"business": "default"}, {"work": "default"},           # default is never a target of the mapping
    {"work": "ruby"},                                       # Ruby's own profile
    {"business": "work"}, {"work": "business"}, {"work": "work-email"},          # another role's built-in name
    {"business": "work", "work": "business"},               # a swap
    {"business": "acme", "work": "acme"}, {"work": "dayjob", "work-email": "dayjob"},   # one profile, two roles
])
def test_mapping_validation_fails_closed(root, names):
    with pytest.raises(scanner.ConfigError):
        scfg(root, names)
    with pytest.raises(asks.ConfigError):
        asks.parse_config({"schema": "ruby-asks/v1", "hermes_root": str(root)}, names)


def test_mapped_name_cannot_also_be_an_extra_store(root):
    for p in ("acme", "dayjob", "dayjob-mail"):
        with pytest.raises(scanner.ConfigError, match="built-in store"):
            scfg(root, extra_stores=[{"profile": p, "lane": "personal", "sources": ["tui"]}])
    ok = scfg(root, extra_stores=[{"profile": "side", "lane": "personal", "sources": ["tui"]}])
    assert by_profile(ok)["side"]["extra"] is True


def test_no_mapping_puts_a_work_profile_into_another_lane(root):
    """Every way a setting could try to give a work-role profile (or a role name) a non-restricted lane is refused."""
    for p in ("dayjob", "dayjob-mail"):
        for lane in ("personal", "business"):
            with pytest.raises(scanner.ConfigError, match="lane is fixed to 'work'"):
                scfg(root, stores=[{"profile": p, "lane": lane}])
        assert by_profile(scfg(root, stores=[{"profile": p, "local_only": False}]))[p]["local_only"] is True
    with pytest.raises(scanner.ConfigError, match="lane is fixed to 'business'"):
        scfg(root, stores=[{"profile": "acme", "lane": "personal"}])
    # the role names stay reserved: a profile literally called work can be neither an extra store nor a built-in one
    for p in ("business", "work", "work-email"):
        (root / "profiles" / p).mkdir()
        with pytest.raises(scanner.ConfigError, match="built-in store"):
            scfg(root, extra_stores=[{"profile": p, "lane": "personal", "sources": ["tui"]}])
        with pytest.raises(scanner.ConfigError, match="outside the approved scan scope"):
            scfg(root, stores=[{"profile": p}])
    # the work roles always exist: mapping only the business role leaves work / work-email built in and restricted
    partial = by_profile(scfg(root, {"business": "acme"}))
    assert (partial["work"]["lane"], partial["work-email"]["lane"]) == ("work", "work")
    for cfg in (scfg(root), scfg(root, {"business": "acme"}), scfg(root, {"work": "dayjob"})):
        lanes = [s["lane"] for s in cfg["stores"] if not s["extra"]]
        assert lanes == ["personal", "business", "work", "work"]


def test_stores_and_mnemosyne_name_the_real_profile(root, tmp_path):
    cfg = scfg(root, stores=[{"profile": "dayjob", "enabled": False}],
               memory={"enabled": True, "mnemosyne": {"acme": str(tmp_path / "a.db"), "dayjob-mail": str(tmp_path / "m.db")}})
    assert [s["profile"] for s in cfg["stores"]] == ["default", "acme", "dayjob-mail"]
    assert set(cfg["memory"]["mnemosyne"]) == {"acme", "dayjob-mail"}
    for stale in ("business", "work", "work-email"):
        with pytest.raises(scanner.ConfigError, match="outside scan scope"):
            scfg(root, memory={"mnemosyne": {stale: str(tmp_path / "x.db")}})


def test_a_role_given_twice_in_the_file_is_refused(root, data_dir):
    head = '{"schema": "ruby-scan/v1", "hermes_root": %s, "memory": {"enabled": false}, ' % json.dumps(str(root))
    for tail in ('"profile_names": {"work": "dayjob", "work": "acme"}}',
                 '"profile_names": {"work": "dayjob"}, "profile_names": {"work": "acme"}}'):
        (data_dir / "scan.json").write_text(head + tail)
        with pytest.raises(scanner.ConfigError, match="given twice"):
            scanner.load(data_dir)
        with pytest.raises(scanner.ConfigError, match="given twice"):
            scanner.load_profile_names(data_dir)
    (data_dir / "scan.json").write_text(head + '"profile_names": {"work": "dayjob"}}')
    assert scanner.load(data_dir)["profile_names"] == {"work": "dayjob"}
    assert scanner.load_profile_names(data_dir) == {"work": "dayjob"}


def test_missing_mapped_profile_behaves_like_a_missing_builtin(tmp_path):
    root = make_root(tmp_path)  # no profile directories at all
    plain, mapped = scfg(root, None), scfg(root)
    a = scanner.read_store(by_profile(plain)["work"], None, NOW, plain)
    b = scanner.read_store(by_profile(mapped)["dayjob"], None, NOW, mapped)
    assert a["error"] == b["error"] == "missing"
    assert {**b, "profile": "work"} == a


# ---------- scanning: sessions ----------

class ScanRouter:
    def __init__(self):
        self.payloads = []

    def complete(self, messages, schema, schema_name="", deadline_s=0.0):
        payload = json.loads(messages[-1]["content"])
        self.payloads.append(payload)
        items = [{"kind": "todo", "text": "A filing is due for the invented project.", "due": "2026-12-01",
                  "message_ref": m["ref"], "confidence": 0.5} for m in payload["messages"] if m["role"] == "user"][:1]
        return router.RouterResult(outcome="ok", data={"items": items}, model="daily/test-model", tokens_in=10,
                                   tokens_out=5, latency_ms=5, wait_ms=0)


def _scan(tmp_path, names, real: dict, sub: str):
    """One scan of sessions in the business / work / work-email stores -> comparable rows (names as given)."""
    root = make_root(tmp_path / sub)
    for role, text in (("business", "ZQXA please prepare the invented filing"), ("work", "ZQXB ward rota question"),
                       ("work-email", "ZQXC reply to the invented thread")):
        db = db_for(root, real[role])
        old = db.session(started=NOW - 5 * H)
        db.msg(old, "user", "ZQXOLD already scanned", NOW - 5 * H)
        sid = db.session(started=NOW - 3 * H)
        db.msg(sid, "user", text, NOW - 3 * H)
        db.msg(sid, "assistant", "noted", NOW - 3 * H)
        db.close()
    data = tmp_path / sub / "data"
    data.mkdir()
    conn = store.open_store(data)
    for role in ("business", "work", "work-email"):
        store.set_watermark(conn, real[role], 1, NOW - 4 * H)   # an existing watermark under the stored name
    fr = ScanRouter()
    out = scan_tick.run_scan(conn, scfg(root, names), fr, NOW)
    cands = [tuple(r) for r in conn.execute("SELECT lane, local_only, source_profile, session_ref, message_ref, kind, "
                                            "due FROM candidates ORDER BY id")]
    marks = [tuple(r) for r in conn.execute("SELECT profile, watermark FROM scan_state ORDER BY watermark, profile")]
    sent = json.dumps(fr.payloads)
    conn.close()
    return out, cands, marks, sent


def test_scan_of_mapped_profiles_equals_the_builtin_scan(tmp_path):
    ident = {r: r for r in scanner.ROLES}
    out_a, cands_a, marks_a, sent_a = _scan(tmp_path, None, ident, "plain")
    out_b, cands_b, marks_b, sent_b = _scan(tmp_path, NAMES, NAMES, "mapped")
    assert out_a["outcome"] == out_b["outcome"] == "ok"
    assert "ZQXOLD" not in sent_a + sent_b                               # resumed above the existing watermark
    assert [c[2] for c in cands_b] == ["acme", "dayjob", "dayjob-mail"]  # stored values are the REAL names
    assert [(c[0], c[1]) for c in cands_b] == [("business", 0), ("work", 1), ("work", 1)]
    assert all(c[3].startswith(c[2] + ":") and c[4].startswith(c[2] + ":") for c in cands_b)
    assert dict(marks_b) == {"acme": 3, "dayjob": 3, "dayjob-mail": 3}

    def renamed(x):
        s = json.dumps(x, default=str)
        for role in ("work-email", "work", "business"):   # longest first
            s = s.replace(f'"{NAMES[role]}', f'"{role}')
        return s
    summaries = lambda out: {k: {f: v for f, v in s.items()} for k, s in out["stores"].items()}  # noqa: E731
    assert renamed(cands_b) == json.dumps(cands_a, default=str)
    assert renamed(marks_b) == json.dumps(sorted(marks_a, key=lambda m: (m[1], NAMES.get(m[0], m[0]))), default=str)
    assert json.loads(renamed(summaries(out_b))) == json.loads(json.dumps(summaries(out_a), default=str))
    assert renamed(json.loads(sent_b)) == json.dumps(json.loads(sent_a), default=str)   # same model input, same lanes


def test_mapped_work_candidates_are_restricted_everywhere(tmp_path):
    """Scan lane, taint, pointer-only and the export boundary all see a mapped work profile's items as WORK."""
    _out, cands, _marks, _sent = _scan(tmp_path, NAMES, NAMES, "m")
    work = [c for c in cands if c[2] in ("dayjob", "dayjob-mail")]
    assert len(work) == 2
    for lane, local_only, *_ in work:
        rec = {"lane": lane, "local_only": bool(local_only)}
        assert lane in validate.POINTER_LANES and validate.pointer_only(rec) and validate.template_only(rec)
        assert validate.work_tainted(records=[{"lane": lane}])
    conn = store.open_store(tmp_path / "m" / "data")
    try:
        assert conn.execute("SELECT count(*) FROM candidates").fetchone()[0] == 3
        exported = [r["lane"] for r in conn.execute("SELECT lane FROM export_v1_candidates")]
        assert exported == ["business"]                                 # never a work-role profile's item
    finally:
        conn.close()


def test_sessions_are_matched_by_the_real_profile_name(root):
    db = db_for(root, "dayjob")
    mine = db.session(started=NOW - 3 * H)
    db.msg(mine, "user", "mine", NOW - 3 * H)
    other = db.session(started=NOW - 3 * H, profile_name="work")       # another profile's rows in this store
    db.msg(other, "user", "not mine", NOW - 3 * H)
    db.close()
    cfg = scfg(root)
    ex = scanner.read_store(by_profile(cfg)["dayjob"], None, NOW, cfg)
    assert [m["text"] for m in ex["messages"]] == ["mine"]
    assert ex["messages"][0]["profile"] == "dayjob" and ex["messages"][0]["lane"] == "work"
    assert ex["messages"][0]["local_only"] is True and ex["messages"][0]["session_ref"] == f"dayjob:{mine}"


# ---------- scanning: memory files and mnemosyne ----------

def test_memory_and_mnemosyne_of_a_mapped_work_profile(root, tmp_path, data_dir):
    d = root / "profiles" / "dayjob" / "memories"
    d.mkdir()
    (d / "USER.md").write_text("invented ward habit", encoding="utf-8")
    mdb = tmp_path / "mn.db"
    c = sqlite3.connect(str(mdb))
    c.execute("CREATE TABLE working_memory (id TEXT PRIMARY KEY, content TEXT NOT NULL, importance REAL)")
    c.execute("INSERT INTO working_memory VALUES ('m1', 'invented durable work fact', 0.9)")
    c.commit()
    c.close()
    cfg = scfg(root, memory={"enabled": True, "mnemosyne": {"dayjob": str(mdb)}})
    entries = [e for e in learned.collect_entries(cfg, NOW) if e["profile"] == "dayjob"]
    assert sorted(e["text"] for e in entries) == ["invented durable work fact", "invented ward habit"]
    assert all(e["lane"] == "work" for e in entries)
    assert sorted(e["ref"].split(":")[:2] for e in entries) == [["memory", "dayjob"], ["mnemosyne", "dayjob"]]

    class Mem:
        def complete(self, messages, schema, schema_name="", deadline_s=0.0):
            refs = [e["ref"] for e in json.loads(messages[-1]["content"])["entries"]]
            facts = [{"fact": "Keeps a regular routine at the invented workplace.", "category": "routine",
                      "topic": "w", "entry_ref": refs[0], "confidence": 0.8}]
            return router.RouterResult(outcome="ok", data={"facts": facts}, model="m", tokens_in=1, tokens_out=1)
    conn = store.open_store(data_dir)
    try:
        learned.ingest_memories(conn, cfg, Mem(), NOW, deadline_s=60)
        rows = conn.execute("SELECT lane, local_only FROM learned_facts").fetchall()
        assert [tuple(r) for r in rows] == [("work", 1)]
        assert {r["profile"] for r in conn.execute("SELECT profile FROM memory_entries")} == {"dayjob"}
    finally:
        conn.close()


# ---------- asks ----------

def item(lane="personal", profile="default", local_only=None, source="session_scan", ref="scan:abc",
         text="Wants a cheap recent car for a family member"):
    return {"ref": ref, "lane": lane, "source": source, "source_profile": profile,
            "local_only": (lane == "work") if local_only is None else local_only, "kind": "todo", "text": text,
            "due": "2026-11-30", "session_ref": "s001", "confidence": 0.5}


def items(real):
    return {"personal": item("personal", "default"),
            "personal_local_only": item("personal", "default", local_only=True),
            "business": item("business", real["business"]),
            "work_session": item("work", real["work"]),
            "work_mail_session": item("work", real["work-email"]),
            "work_mail_record": item("work", None, source="mail", ref="mail:9"),
            "work_calendar": item("work", None, source="calendar", ref="cal:U")}


MATRIX = {  # item -> role -> mode: the built-in policy (tests/test_asks.py MATRIX)
    "personal":            {"default": "full", "business": None, "work": None, "work-email": None},
    "personal_local_only": {"default": "pointer", "business": None, "work": None, "work-email": None},
    "business":            {"default": "pointer", "business": "full", "work": None, "work-email": None},
    "work_session":        {"default": "pointer", "business": None, "work": "pointer", "work-email": "full"},
    "work_mail_session":   {"default": None, "business": None, "work": None, "work-email": "full"},
    "work_mail_record":    {"default": None, "business": None, "work": None, "work-email": "full"},
    "work_calendar":       {"default": "pointer", "business": None, "work": "pointer", "work-email": "full"},
}
IDENT = {r: r for r in scanner.ROLES}
PAIRS = [(n, role) for n in MATRIX for role in scanner.PROFILES]


@pytest.mark.parametrize("name,role", PAIRS)
def test_locality_of_a_mapped_target_is_the_builtin_roles(name, role):
    real = NAMES.get(role, role)
    plain = asks.locality(items(IDENT)[name], role)
    mapped = asks.locality(items(NAMES)[name], real, NAMES)
    assert plain[0] == mapped[0] == MATRIX[name][role]
    assert asks.origin(items(NAMES)[name], NAMES) == asks.origin(items(IDENT)[name])
    if role != "default":                                    # the role name is no target once another profile fills it
        assert asks.locality(items(NAMES)[name], role, NAMES) == (None, "locality:unknown_target")


@pytest.mark.parametrize("name,role", [(n, r) for n, r in PAIRS if MATRIX[n][r]])
def test_request_wording_for_a_mapped_target_is_byte_identical(name, role):
    mode = MATRIX[name][role]
    plain = asks.build_request(items(IDENT)[name], role, mode)
    mapped = asks.build_request(items(NAMES)[name], NAMES.get(role, role), mode, NAMES)
    assert mapped == plain
    assert not any(n in mapped for n in NAMES.values())      # a user's profile name never enters the request
    if mode == "pointer":
        assert items(NAMES)[name]["text"] not in mapped


def test_stale_role_named_rows_stay_restricted():
    """A row still naming the role itself (work-email) keeps its work-mail origin under a mapping."""
    it = item("work", "work-email")
    assert asks.origin(it, NAMES) == "work_mail"
    assert asks.locality(it, "dayjob", NAMES)[0] is None and asks.locality(it, "default", NAMES)[0] is None
    assert asks.locality(it, "dayjob-mail", NAMES)[0] == "full"


def test_unmapped_work_profiles_are_never_targets():
    """Without the setting a differently named profile is no target at all (today's behaviour)."""
    for p in NAMES.values():
        assert asks.locality(item("work", p), p) == (None, "locality:unknown_target")
        assert asks.guard_status(Path("/nonexistent"), p) == (False, "guard_missing:unknown_target")


def write_yaml(path: Path, doc: dict) -> None:
    import yaml
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(doc))


def make_hermes(tmp_path, targets=REAL):
    root = make_root(tmp_path)
    write_yaml(root / "plugins" / "specialist-routing" / "plugin.yaml",
               {"name": "specialist-routing", "version": "1.1.0",
                "ruby_readonly": {"version": 1, "callers": ["ruby"], "targets": list(targets)}})
    for t in REAL:
        home = root if t == "default" else root / "profiles" / t
        write_yaml(home / "config.yaml", {"plugins": {"enabled": ["specialist-routing"]},
                                          "platforms": {"api_server": {"enabled": True, "key": KEY, "port": 8642}}})
    return root


class Runs:
    def __init__(self):
        self.calls = []

    def __call__(self, method, url, key, body=None, timeout=20):
        self.calls.append((method, url, key, body))
        if method == "POST":
            return 202, {"run_id": "run_abc", "status": "started"}
        return 200, {"status": "completed", "output": "Yes, it is still open and nothing else is known about it.",
                     "usage": {"input_tokens": 900, "output_tokens": 60, "total_tokens": 960}}

    def posts(self):
        return [c for c in self.calls if c[0] == "POST" and c[1].endswith("/v1/runs")]


class Para:
    def complete(self, messages, schema, schema_name="", deadline_s=0.0):
        facts = [{"fact": "The open item is still current for the invented project.", "category": "work",
                  "topic": "w", "entry_ref": "answer", "confidence": 0.7}]
        return router.RouterResult(outcome="ok", data={"facts": facts}, tokens_in=50, tokens_out=20, model="m")


@pytest.fixture
def env(tmp_path, data_dir):
    root = make_hermes(tmp_path)
    conn = store.open_store(data_dir)
    cfg = asks.parse_config({"schema": "ruby-asks/v1", "enabled": True, "hermes_root": str(root)}, NAMES)
    yield root, conn, cfg
    conn.close()


def do_ask(conn, cfg, it, target, now=NOW):
    clock, runs = FakeClock(), Runs()
    out = asks.ask(conn, cfg, it, target, router=Para(), now=now, http=runs, sleep=clock.sleep,
                   clock=clock.monotonic, trigger="test")
    return out, runs


def test_ask_a_mapped_local_target_uses_the_real_name_and_stays_local(env):
    root, conn, cfg = env
    out, runs = do_ask(conn, cfg, items(NAMES)["work_mail_session"], "dayjob-mail")
    assert out["status"] == "answered" and out["mode"] == "full" and out["origin"] == "work_mail"
    _m, url, key, body = runs.posts()[0]
    assert url == "http://127.0.0.1:8642/p/dayjob-mail/v1/runs" and key == KEY
    assert body["session_id"].startswith("spec-ro-ruby-dayjob-mail-") and body["input"].startswith("[ruby-ask]")
    row = conn.execute("SELECT target, cloud, lane, origin, mode FROM asks").fetchone()
    assert tuple(row) == ("dayjob-mail", 0, "work", "work_mail", "full")   # local model: never counted as cloud
    fact = conn.execute("SELECT source, lane, local_only FROM learned_facts").fetchone()
    assert tuple(fact) == ("profile:dayjob-mail", "work", 1)


def test_ask_a_mapped_cloud_work_target_gets_only_a_pointer(env):
    root, conn, cfg = env
    it = items(NAMES)["work_session"]
    out, runs = do_ask(conn, cfg, it, "dayjob")
    assert out["status"] == "answered" and out["mode"] == "pointer"
    text = runs.posts()[0][3]["input"]
    assert it["text"] not in text and "the work assistant" in text and "dayjob" not in text
    assert conn.execute("SELECT cloud FROM asks").fetchone()[0] == 1
    out, runs = do_ask(conn, cfg, dict(it, ref="scan:2"), "default")
    assert out["mode"] == "pointer" and it["text"] not in runs.posts()[0][3]["input"]


@pytest.mark.parametrize("name,role", [(n, r) for n, r in PAIRS if not MATRIX[n][r]])
def test_refused_locality_never_calls_a_mapped_target(env, name, role):
    root, conn, cfg = env
    out, runs = do_ask(conn, cfg, items(NAMES)[name], NAMES.get(role, role))
    assert out["status"] == "refused" and out["reason"].startswith("locality:") and runs.calls == []


def test_role_names_are_refused_as_targets_under_a_mapping(env):
    root, conn, cfg = env
    for role in ("business", "work", "work-email"):
        out, runs = do_ask(conn, cfg, items(NAMES)["work_session"], role)
        assert (out["status"], out["reason"]) == ("refused", "locality:unknown_target") and runs.calls == []
        assert asks.guard_status(root, role, names=NAMES) == (False, "guard_missing:unknown_target")


def test_guard_must_list_the_real_profile(tmp_path, data_dir):
    root = make_hermes(tmp_path, targets=asks.TARGETS)       # the manifest only knows the role names
    conn = store.open_store(data_dir)
    try:
        cfg = asks.parse_config({"schema": "ruby-asks/v1", "enabled": True, "hermes_root": str(root)}, NAMES)
        out, runs = do_ask(conn, cfg, items(NAMES)["work_mail_session"], "dayjob-mail")
        assert (out["status"], out["reason"]) == ("refused", "guard_missing:target_not_guarded") and runs.calls == []
    finally:
        conn.close()


def test_budgets_count_by_the_real_target_name_including_old_rows(env):
    root, conn, cfg = env
    conn.execute("INSERT INTO asks(target, question, status, asked_at) VALUES ('dayjob-mail', '', 'answered', ?)",
                 (store.iso(NOW - H),))                       # history written under the real name
    b = asks.budget(conn, NOW, cfg)
    assert list(b["by_target"]) == list(REAL) and b["by_target"]["dayjob-mail"] == 1 and b["used"] == 1
    out, _ = do_ask(conn, cfg, items(NAMES)["work_mail_session"], "dayjob-mail")
    assert out["status"] == "answered"
    out, runs = do_ask(conn, cfg, dict(items(NAMES)["work_mail_session"], ref="scan:3"), "dayjob-mail")
    assert (out["status"], out["reason"]) == ("refused", "budget:target") and runs.calls == []


def test_asks_config_targets_are_real_names_under_a_mapping(root):
    doc = {"schema": "ruby-asks/v1", "hermes_root": str(root)}
    cfg = asks.parse_config(doc, NAMES)
    assert cfg["targets"] == list(REAL) and cfg["profile_names"] == NAMES
    assert asks.DEFAULTS["targets"] == list(asks.TARGETS)                # the shared default is never altered
    assert asks.parse_config({**doc, "targets": ["default", "dayjob-mail"]}, NAMES)["targets"] == ["default",
                                                                                                    "dayjob-mail"]
    for bad in (["work"], ["default", "work-email"], ["business"], ["side"]):
        with pytest.raises(asks.ConfigError, match="subset"):
            asks.parse_config({**doc, "targets": bad}, NAMES)
    for bad in (["acme"], ["dayjob"]):                                   # and never without the setting
        with pytest.raises(asks.ConfigError, match="subset"):
            asks.parse_config({**doc, "targets": bad})


def test_asks_load_reads_the_mapping_from_scan_json(root, data_dir):
    (data_dir / "asks.json").write_text(json.dumps({"schema": "ruby-asks/v1", "hermes_root": str(root)}))
    assert asks.load(data_dir)["targets"] == list(asks.TARGETS)          # no scan.json: built-in names
    (data_dir / "scan.json").write_text(json.dumps(scan_doc(root, None)))
    plain = asks.load(data_dir)
    assert plain["targets"] == list(asks.TARGETS) and "profile_names" not in plain
    (data_dir / "scan.json").write_text(json.dumps(scan_doc(root)))
    cfg = asks.load(data_dir)
    assert cfg["targets"] == list(REAL) and cfg["profile_names"] == NAMES
    for broken in ("{not json", json.dumps(scan_doc(root, {"work": "default"})), "[]"):
        (data_dir / "scan.json").write_text(broken)
        with pytest.raises(asks.ConfigError):                            # unknown mapping: no asks at all
            asks.load(data_dir)


def test_trigger_asks_the_mapped_source_profile(env):
    root, conn, cfg = env
    conn.execute("INSERT INTO candidates(item_ref, lane, source, status, created_at, kind, text, due, source_profile, "
                 "session_ref, message_ref, confidence, local_only) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                 ("scan:wm", "work", "session_scan", "open", store.iso(NOW), "todo", "Invented work item",
                  "2026-11-30", "dayjob-mail", "dayjob-mail:s001", "dayjob-mail:1", 0.5, 1))
    clock, runs = FakeClock(), Runs()
    out = asks.maybe_ask(conn, cfg, Para(), NOW, http=runs, sleep=clock.sleep, clock=clock.monotonic)
    assert out["target"] == "dayjob-mail" and "/p/dayjob-mail/v1/runs" in runs.posts()[0][1]
    plain = asks.parse_config({"schema": "ruby-asks/v1", "enabled": True, "hermes_root": str(root)})
    conn.execute("UPDATE candidates SET item_ref = 'scan:wm2'")
    assert asks.maybe_ask(conn, plain, Para(), NOW, http=runs, sleep=clock.sleep, clock=clock.monotonic) is None


def test_status_budget_line_names_the_real_profiles(env, data_dir):
    root, conn, cfg = env
    (data_dir / "asks.json").write_text(json.dumps({"schema": "ruby-asks/v1", "hermes_root": str(root)}))
    (data_dir / "scan.json").write_text(json.dumps(scan_doc(root)))
    do_ask(conn, cfg, items(NAMES)["work_mail_session"], "dayjob-mail")
    conn.commit()
    import rubyctl
    out = rubyctl.budgets_report(data_dir, NOW)
    assert "default 0/2, acme 0/2, dayjob 0/2, dayjob-mail 1/2" in out
    (data_dir / "scan.json").unlink()
    assert "default 0/2, business 0/2, work 0/2, work-email 0/2" in rubyctl.budgets_report(data_dir, NOW)


def test_extract_stores_the_real_profile_and_its_role_lane(root, data_dir):
    db = db_for(root, "dayjob-mail")
    sid = db.session(started=NOW - 3 * H)
    db.msg(sid, "user", "ZQXD answer the invented thread by Friday", NOW - 3 * H)
    db.close()
    cfg = scfg(root)
    conn = store.open_store(data_dir)
    try:
        summary, _ = extract.run_store(conn, by_profile(cfg)["dayjob-mail"], cfg, ScanRouter(), NOW,
                                       remaining_s=lambda: 60.0, budget=scanner.Budget(60000), scan_id="s1")
        assert summary["candidates_added"] == 1
        r = conn.execute("SELECT * FROM candidates").fetchone()
        assert (r["source_profile"], r["lane"], r["local_only"]) == ("dayjob-mail", "work", 1)
        it = asks._item(r)
        assert asks.origin(it, NAMES) == "work_mail"
        assert [asks.locality(it, t, NAMES)[0] for t in REAL] == [None, None, None, "full"]
    finally:
        conn.close()
