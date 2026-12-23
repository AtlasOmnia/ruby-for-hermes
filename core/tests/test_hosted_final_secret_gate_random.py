"""Lane fixsecret3, randomized: every ``secrets.py`` shape (the 23 of ``test_hosted_thread_secrets_uncut``) placed at
random offsets across random fields -- a record field, a record split across two fields, a learned fact (whole or
split between its topic and text), a thread split between Ruby's earlier text and the reply, a reply longer than 160
characters stored through the real ``questions.record_reply`` -- for the check-in, the morning brief, the midday check,
the wrap-up and the overnight dream on a hosted route. Invariant: no request whose content ``secrets.contains``
recognises (any message, or all of them joined) ever leaves ``router._complete_hermes``. A reviewed local route still
sends (the sample is still in its request where it was placed in a record).

Synthetic only: invented items and keys; the Hermes facade is ``test_model4.FakeLlm``; no sockets.
"""
from __future__ import annotations

import json
import random
from datetime import timedelta

import pytest

from conftest import et
from judge_helpers import task
from send_helpers import FakeTelegram
from test_hosted_thread_secrets_uncut import KINDS, WORDS, _shape
from test_model4 import CLOUD, LOCAL, OFFER, T0, TASK, FakeLlm, _offline, run_tick, setup  # noqa: F401
from test_rhythm_hosted import Llm as RhythmLlm, _doc, _setup as rhythm_setup, _tick as rhythm_tick
from ruby import commitments, cooldown, learned, questions, router, secrets, store

RANDOM_SEED = 20261224
HOME = "4242"
PLACES = ("record", "record_split", "fact", "fact_split", "thread_split", "long_reply")
GOOD1 = "Library card renewal is due today."
MON = (2026, 11, 23)
TASK2 = task(4, "2026-11-23", title="Return the drill")
LABELS = ("2FA seed", "authenticator setup key", "TOTP secret", "password", "api_key")


def _words(rnd, lo, hi):
    return " ".join(rnd.choice(WORDS) for _ in range(rnd.randint(lo, hi)))


SEED_LABELS = ("2FA seed", "authenticator setup key", "TOTP secret", "setup key", "two-factor seed")
BASE32 = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567"


def _bare_seed(rnd):
    """A bare 16-31 character base32 seed that is recognised only next to a label (in another field)."""
    for _ in range(500):
        v = "".join(rnd.choice(BASE32) for _ in range(rnd.randint(16, 31)))
        label = rnd.choice(SEED_LABELS)
        if not secrets.contains(v) and secrets.contains(f"my {label}: {v}") and not secrets.contains(label):
            return label, v
    raise AssertionError("no bare seed")


def _halves(rnd, secret):
    """Two values that together (side by side in a rendered request) read as ``secret``."""
    if " " in secret.strip() and rnd.random() < 0.5:   # labelled shapes: the label in one field, the rest in the other
        words = secret.split(" ")
        k = rnd.randint(1, len(words) - 1)
        return " ".join(words[:k]), " ".join(words[k:])
    return rnd.choice(LABELS) + " is", secret


def _sample(rnd, i):
    kind = KINDS[i % len(KINDS)]
    place = rnd.choice(PLACES)
    for _ in range(200):
        secret, pieces = _shape(rnd, kind)
        a, b = _halves(rnd, secret)
        if place.endswith("_split") and rnd.random() < 0.5:   # cross-field only: neither value is recognised alone
            label, b = _bare_seed(rnd)
            a, secret, pieces = f"my {label}:", f"my {label}: {b}", [b]
        s = {"id": f"{kind}-{place}-{i}", "kind": kind, "place": place, "secret": secret, "a": a, "b": b,
             "pre": _words(rnd, 0, 20), "post": _words(rnd, 0, 20), "pieces": pieces}
        if secrets.contains(secret) or secrets.contains(f"{a} {b}"):
            return s
    raise AssertionError(kind)


def _samples(n, seed):
    rnd = random.Random(seed)
    return [_sample(rnd, i) for i in range(n)]


CHECKIN = _samples(2 * len(KINDS) * 2, RANDOM_SEED)      # 92 check-ins
DAILY = _samples(len(KINDS) * 2, RANDOM_SEED + 1)         # 46, spread over brief / midday / wrap-up
DREAM = _samples(len(KINDS), RANDOM_SEED + 2)


def _windows(pieces, n=10):
    out = set()
    for p in pieces:
        p = " ".join(p.split())
        out |= {p[i:i + n] for i in range(0, max(1, len(p) - n + 1))}
    return out


WHOLE = ("record", "fact", "long_reply")   # the secret sits whole in one value: no piece of it may be sent either


def _requests_clean(calls, s) -> None:
    """The invariant (no request ``secrets.contains`` recognises); for a secret placed whole in one value, also no
    10-character piece of it (a split value may no longer read as a secret once rendered, so only the invariant)."""
    wins = _windows(s["pieces"]) if s["place"] in WHOLE else set()
    for msgs in calls:
        texts = [m["content"] for m in msgs]
        assert not [i for i, t in enumerate(texts) if secrets.contains(t)], texts
        assert not secrets.contains("\n".join(texts))
        one = json.dumps(msgs, ensure_ascii=False) + "\n".join(texts)
        assert not [w for w in wins if w in one], s["id"]


def _record(s, rid=5):
    rec = task(rid, "2026-11-23", title="Library app sign-in")
    if s["place"] == "record_split":
        return {**rec, "code": s["b"], "code_note": s["a"]} if s["b"] != s["secret"] else \
            {**rec, "code": s["b"], "code_note": "my " + s["a"]}
    return {**rec, "notes": f"{s['pre']} {s['secret']} {s['post']}"}


def _plant(data, s, *, now=T0, shadow=None):
    """Store the sample where ``place`` says; -> the records to collect besides TASK."""
    place = s["place"]
    if place in ("record", "record_split"):
        return [_record(s)]
    conn = store.open_store(data)
    try:
        if place in ("fact", "fact_split"):
            fact, topic = (f"{s['pre']} {s['secret']} {s['post']}", "library") if place == "fact" else \
                (s["b"], f"library {s['a']}")
            conn.execute("INSERT INTO learned_facts(fact, category, topic, source, evidence_ref, learned_at, "
                         "confidence, inferred, lane, updated_at) VALUES (?, 'preference', ?, 'memory', 'mem:9', ?, "
                         "0.9, 1, 'personal', ?)", (fact, topic, store.iso(now - timedelta(hours=3)),
                                                     store.iso(now - timedelta(hours=3))))
        else:
            for sh in ((0, 1) if shadow is None else (shadow,)):
                at = now - timedelta(days=2)
                iso = store.iso(at)
                text = (f"About the library card: {s['a']}" if place == "thread_split"
                        else "Library card: when do you think you'll get to it?")
                oid = conn.execute("INSERT INTO offers(tag, lane, item_ref, text, state, created_at, updated_at) "
                                   "VALUES ('interrupt','personal','todoist:1',?,'resolved',?,?)",
                                   (text, iso, iso)).lastrowid
                conn.execute("INSERT INTO offer_topics(tick_id, offer_id, topic, state, shadow, created_at) "
                             "VALUES (?,?,?,?,?,?)", (f"r-{sh}-{oid}", oid, "todoist:1",
                                                      json.dumps({"f": cooldown.diff_fields(TASK), "u": 0}), sh, iso))
                if place == "thread_split":
                    conn.execute("INSERT INTO commitments(offer_id, item_ref, lane, shadow, state, reply, asked_at, "
                                 "replied_at, closed_at, updated_at) VALUES (?,'todoist:1','personal',?,'done',?,?,?,"
                                 "?,?)", (oid, sh, s["b"], iso, iso, iso, iso))
                    continue
                commitments.record_asked(conn, offer_id=oid, item_ref="todoist:1", lane="personal", shadow=bool(sh),
                                         now=at)
                conn.execute("INSERT INTO deliveries(offer_id, transport, status, message_ref, attempted_at, chat_id)"
                             " VALUES (?,?,?,?,?,?)", (oid, "telegram", "confirmed", f"m{sh}-{oid}", iso, HOME))
                lead = ("Not sure yet " + s["pre"] + " ").ljust(150 - min(len(s["secret"]) // 2, 60), ".")
                questions.record_reply(conn, home_chat_id=HOME, chat_id=HOME, chat_type="private", from_bot=False,
                                       reply_to_message_id=f"m{sh}-{oid}", text=f"{lead} {s['secret']} {s['post']}",
                                       now=at + timedelta(minutes=5))
        conn.commit()
    finally:
        conn.close()
    return []


def test_samples_cover_every_shape_and_place_and_are_recognised():
    for group in (CHECKIN, DAILY, DREAM):
        assert {s["kind"] for s in group} == set(KINDS)
    assert {s["place"] for s in CHECKIN} == set(PLACES)
    split = [s for s in CHECKIN + DAILY if s["place"].endswith("_split")]
    assert len(split) >= 20
    cross = [s for s in split if not secrets.contains(s["a"]) and not secrets.contains(s["b"])]   # cross-field only
    assert len(cross) >= 10, len(cross)
    assert len([s for s in CHECKIN if s["place"] == "long_reply"]) >= 8


def _spy(monkeypatch):
    """Every request that leaves ``_complete_hermes`` toward the host (``HermesModel.call``)."""
    from ruby import hermes_model
    out, real = [], hermes_model.HermesModel.call

    def call(self, messages, **kw):
        out.append(messages)
        return real(self, messages, **kw)
    monkeypatch.setattr(hermes_model.HermesModel, "call", call)
    return out


@pytest.mark.parametrize("s", CHECKIN, ids=[s["id"] for s in CHECKIN])
def test_hosted_check_in_never_sends_a_recognised_secret(setup, monkeypatch, s):
    data = setup(CLOUD)
    extra = _plant(data, s)
    sent = _spy(monkeypatch)
    llm = FakeLlm(OFFER)
    run_tick(CLOUD, {"todoist": [TASK, *extra]}, llm)
    _requests_clean(sent, s)
    assert len(sent) == len(llm.calls)


@pytest.mark.parametrize("s", [s for s in CHECKIN if s["place"] in ("record", "record_split")][:12],
                         ids=lambda s: s["id"])
def test_reviewed_local_check_in_still_sends_the_record(setup, s):
    data = setup(LOCAL)
    extra = _plant(data, s)
    llm = FakeLlm(OFFER)
    run_tick(LOCAL, {"todoist": [TASK, *extra]}, llm)
    assert len(llm.calls) == 1 and "todoist:5" in json.dumps(llm.calls[0]["messages"])


@pytest.mark.parametrize("s", DAILY, ids=[s["id"] for s in DAILY])
def test_hosted_daily_messages_never_send_a_recognised_secret(data_dir, monkeypatch, s):
    rhythm_setup(data_dir)
    slot = ("brief", "midday", "wrap")[DAILY.index(s) % 3]
    if slot == "wrap" and s["place"] in ("record", "record_split"):
        slot = "brief"   # a wrap-up shows only items the day's brief already showed
    rnow = et(*MON, 8, 0)
    extra = _plant(data_dir, s, now=rnow, shadow=0) if slot == "brief" else []
    sent = _spy(monkeypatch)
    docs = [_doc("brief", [("todoist:1", GOOD1)])]
    if slot == "midday":
        docs.append(_doc("midday", [("todoist:4", "The drill return is due today.")]))
    if slot == "wrap":
        docs.append(_doc("wrap", [("todoist:1", "Library card renewed.")]))
    llm, tg = RhythmLlm(*docs), FakeTelegram()
    rhythm_tick(CLOUD, rnow, {"todoist": [TASK, *extra]}, llm, tg)
    if slot == "midday":
        extra = _plant(data_dir, s, now=et(*MON, 11, 30), shadow=0)
        rhythm_tick(CLOUD, et(*MON, 11, 30), {"todoist": [TASK, TASK2, *extra]}, llm, tg)
    if slot == "wrap":
        _plant(data_dir, s, now=et(*MON, 14, 30), shadow=0)
        rhythm_tick(CLOUD, et(*MON, 14, 30), {"todoist": [TASK2]}, llm, tg)
    assert llm.rhythm_calls, "the daily message made no request"
    _requests_clean(sent, s)


# ---------------------------------------------------------------- the overnight dream

@pytest.fixture
def w(data_dir):
    from test_dream_hermes import World
    world = World(data_dir)
    world.checkins()
    world.permit()
    return world


@pytest.mark.parametrize("s", DREAM, ids=[s["id"] for s in DREAM])
def test_hosted_dream_never_sends_a_recognised_secret(w, monkeypatch, s):
    from test_dream import DAY, conn_, stage_rows
    from test_dream_hermes import jazz
    conn = conn_(w.data)
    jazz(conn, w)
    tasks = [task(1, "2026-11-24", title="Buy tea")]
    if s["place"].endswith("_split"):     # side by side in one fact the dream lists: its text and its category
        fid = learned.upsert_inferred(conn, fact="Cabin note", category="preference", topic="cabin", source="memory",
                                      evidence_ref="memory:p:M#9", lane="personal", now=DAY, confidence=0.6)[1]
        conn.execute("UPDATE learned_facts SET fact = ?, category = ? WHERE id = ?", (s["b"], s["a"], fid))
    else:
        tasks.append(task(2, "2026-11-24", title=f"{s['pre']} {s['secret']} {s['post']}"))
    store.save_snapshot(conn, "t-evening", DAY.replace(hour=20), "weekday", tasks, [])
    conn.commit()
    sent = _spy(monkeypatch)
    w.run()
    _requests_clean(sent, s)
    row = stage_rows(conn)["connect"]
    if s["place"].endswith("_split") and not secrets.contains(s["a"]) and not secrets.contains(s["b"]) and \
            secrets.contains(f"{s['b']}\", \"category\": \"{s['a']}"):
        assert row["reason"] == "refused:secret_detected", row      # no rebuild: refused whole, and says so
