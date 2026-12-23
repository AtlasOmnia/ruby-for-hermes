"""Review 9 P2-1: on a Hermes route treated as remote, whether an earlier-message thread "holds a recognised secret" is
decided once, in ``threads.collect``, on the whole stored values -- Ruby's earlier text, every reply (a question answer
or a commitment reply, also an older one on the same item or one on the other item of a two-item offer), the latest
commitment, the reaction and what changed since -- before any of them is cut for the prompt (``th["secret"]``). A
flagged thread is left out whole on every hosted request (first request, refocus re-judge, stale re-judge), so no
part of a secret that the cut would have hidden from the check reaches the model. A reviewed local route is unchanged.

Synthetic only: the Hermes LLM facade is ``test_model4.FakeLlm``; invented items, replies and keys; no sockets.
"""
from __future__ import annotations

import base64
import json
import logging
import random
import string
from datetime import timedelta

import pytest

from test_hosted_thread_secrets import OTHER, OTHER_OFFER, _gate, _sent
from test_model4 import CLOUD, LOCAL, OFFER, T0, TASK, FakeLlm, _offline, run_tick, setup  # noqa: F401
from ruby import cooldown, secrets, store, threads

FILLER = "Done, I set up the bank app on the new phone and wrote this down so I do not lose it later, ok: "
SEED = "JBSWY3DPEHPK3PXP"                          # invented 2FA seed (RFC 6238 example shape)
SEED_REPLY = FILLER + SEED + " is my 2FA seed"      # the label falls past the 120-character reply cut
TOKEN = "ghp_" + "Zq8Lm2Vx7Rt4Nw6Ks9Pd3Hf5Jb1Gc0Ya2Ue4Wo"[:36]   # invented, GitHub-shaped
TOKEN_REPLY = FILLER + TOKEN                        # the cut keeps the first ~23 characters of the token
WRAPPED_REPLY = FILLER + SEED + "\n" * 70 + " is my 2FA seed"   # stored with a long line gap; the prompt joins lines
LONG_TEXT = ("Your library card renewal is due on Monday; the front desk opens at nine and the self-service "
             "machine is by the door. The code they gave you: " + SEED + ", keep it in the drawer at home, it is "
             "the 2FA seed for the library account.")   # the label falls past the 200-character text cut
QUESTION_FACT = 'Asked "Which 2FA seed did the library app give you?"; answered: ' + SEED
SEEDED = {"offers", "offer_topics", "commitments", "questions", "learned_facts", "feedback"}

# where the secret sits (only in a form the prompt cuts or splits), and which pieces of it must never be sent
SHAPES = {
    "older_answer_seed": ("older", SEED_REPLY, [SEED]),
    "older_answer_token": ("older", TOKEN_REPLY, [TOKEN[4:16]]),
    "older_answer_wrapped": ("older", WRAPPED_REPLY, [SEED]),
    "two_item_offer_seed": ("two_item", SEED_REPLY, [SEED]),
    "two_item_offer_token": ("two_item", TOKEN_REPLY, [TOKEN[4:16]]),
    "earlier_text_seed": ("text", LONG_TEXT, [SEED]),
    "question_answer_seed": ("question", QUESTION_FACT, [SEED]),
}


def _offer(conn, at, shadow, topics, text="About renewing the library card", cooled=False):
    iso = store.iso(at)
    oid = conn.execute("INSERT INTO offers(tag, lane, item_ref, text, state, created_at, updated_at) "
                       "VALUES ('interrupt','personal',?,?,'resolved',?,?)", (topics[0], text, iso, iso)).lastrowid
    for ref in topics:
        state = cooldown.current_state([ref], [TASK], at)[ref] if cooled and ref == "todoist:1" else \
            {"f": cooldown.diff_fields(TASK)}
        conn.execute("INSERT INTO offer_topics(tick_id, offer_id, topic, state, shadow, created_at) VALUES (?,?,?,?,?,?)",
                     (f"seed-{shadow}-{oid}-{ref}", oid, ref, json.dumps({**state, "u": 0}, sort_keys=True), shadow,
                      iso))
    return oid


def _commit(conn, oid, item_ref, shadow, reply, at):
    iso = store.iso(at)
    conn.execute("INSERT INTO commitments(offer_id, item_ref, lane, shadow, state, reply, asked_at, replied_at, "
                 "closed_at, updated_at) VALUES (?,?,'personal',?,'done',?,?,?,?,?)",
                 (oid, item_ref, shadow, reply, iso, iso, iso, iso))


def _question(conn, oid, shadow, fact, at):
    iso = store.iso(at)
    fid = conn.execute("INSERT INTO learned_facts(fact, category, source, learned_at, lane) "
                       "VALUES (?, 'preference', 'question', ?, 'personal')", (fact, iso)).lastrowid
    conn.execute("INSERT INTO questions(offer_id, qkey, item_ref, lane, state, shadow, asked_at, expires_at, "
                 "answered_at, answer_fact_id, updated_at) VALUES (?,?,'todoist:1','personal','answered',?,?,?,?,?,?)",
                 (oid, f"q-{shadow}-{oid}", shadow, iso, iso, iso, fid, iso))


def _seed(data, where, value, *, recent=False):
    """An older message about TASK this week holds ``value`` at ``where``; a newer plain one about TASK follows (an
    hour ago and cooled down when ``recent``, so the judge's pick of TASK is refocused)."""
    conn = store.open_store(data)
    try:
        for shadow in (0, 1):
            old = T0 - timedelta(days=4)
            if where == "text":
                _offer(conn, old, shadow, ["todoist:1"], text=value)
            elif where == "question":
                _question(conn, _offer(conn, old, shadow, ["todoist:1"]), shadow, value, old)
            elif where == "two_item":
                a = _offer(conn, old, shadow, ["todoist:1", "todoist:77"])
                _commit(conn, a, "todoist:77", shadow, value, old)
            else:
                _commit(conn, _offer(conn, old, shadow, ["todoist:1"]), "todoist:1", shadow, value, old)
            at = T0 - (timedelta(hours=1) if recent else timedelta(days=2))
            b = _offer(conn, at, shadow, ["todoist:1"], text="Library card: still on for Monday?", cooled=recent)
            _commit(conn, b, "todoist:1", shadow, "yes, Monday", at)
        conn.commit()
    finally:
        conn.close()


def _stored_elsewhere(data, needles) -> list:
    """Every table except the ones the test seeded: where does any needle appear?"""
    conn = store.open_store(data)
    try:
        hits = []
        for (name,) in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall():
            if name in SEEDED:
                continue
            for r in conn.execute(f'SELECT * FROM "{name}"'):
                # the local bench snapshot keeps a copy of the learned facts the test seeded (question shape)
                text = json.dumps([str(r[k]) for k in r.keys() if (name, k) != ("tick_snapshots", "facts")],
                                  ensure_ascii=False)
                hits += [name for n in needles if n in text]
        return hits
    finally:
        conn.close()


THREAD = '<thread ref=\\"todoist:1\\"'


def test_premise_each_shape_is_recognised_whole_and_not_in_the_form_the_prompt_shows():
    for name, (where, value, pieces) in SHAPES.items():
        assert secrets.contains(" ".join(value.split())), name       # whole, as the prompt joins its lines
        shown = threads._trunc(value, threads.TEXT_MAX if where == "text" else threads.REPLY_MAX)
        if where == "question":
            shown = threads._trunc(value.split("answered: ", 1)[1], threads.REPLY_MAX)
        assert not secrets.contains(shown), name                     # the check on the cut thread misses it
        assert all(p in shown for p in pieces), name                 # ... and the cut copy still carries it
    # stored with its line gap, the label is too far from the seed; joined into one line (as the prompt shows it) it
    # is not: the flag is decided on both forms of the whole value
    assert not secrets.contains(WRAPPED_REPLY) and secrets.contains(" ".join(WRAPPED_REPLY.split()))


@pytest.mark.parametrize("path", ["first", "refocus", "stale"])
@pytest.mark.parametrize("shape", list(SHAPES))
def test_hosted_requests_never_carry_a_secret_hidden_by_the_cut(setup, monkeypatch, capsys, caplog, shape, path):
    where, value, pieces = SHAPES[shape]
    data = setup(CLOUD)
    _seed(data, where, value, recent=path == "refocus")
    tasks, llm = [TASK], FakeLlm(OFFER)
    if path == "refocus":
        tasks, llm = [TASK, OTHER], FakeLlm(OFFER, OTHER_OFFER)
    if path == "stale":
        from ruby import judge
        real, n = judge.judge, {"calls": 0}

        def stale(*a, **kw):
            j = real(*a, **kw)
            n["calls"] += 1
            if n["calls"] == 1:
                j.result.wait_ms = 400_000   # longer than rejudge_after_s: judged on a stale snapshot
            return j
        monkeypatch.setattr(judge, "judge", stale)
    with caplog.at_level(logging.DEBUG):
        rec, _ = run_tick(CLOUD, {"todoist": tasks}, llm)
    assert len(llm.calls) == (1 if path == "first" else 2), (rec["decision"], rec["reason"], rec.get("gate_reason"))
    if path == "refocus":
        assert "refocus" in (rec["gate_reason"] or "") and rec["item_ref"] == "todoist:9"
    for call in llm.calls:
        one = json.dumps(call["messages"], ensure_ascii=False)
        assert "Renew library card" in one                           # the item itself is still judged
        assert not [p for p in pieces if p in one], one
        assert THREAD not in one                                     # the whole thread is left out
    # the thread; for the question shape also the two seeded answer facts (live, shadow), which hold the seed whole
    assert f"work_excluded:{3 if where == 'question' else 1}" in _gate(data)
    assert _stored_elsewhere(data, pieces) == []                     # tick row, snapshot, new offers ... nothing
    out = capsys.readouterr()
    assert not [p for p in pieces if p in out.out + out.err + caplog.text]
    assert not [p for p in pieces if p in json.dumps(rec, default=str)]


@pytest.mark.parametrize("shape", list(SHAPES))
def test_reviewed_local_route_still_sees_the_thread(setup, shape):
    where, value, pieces = SHAPES[shape]
    data = setup(LOCAL)
    _seed(data, where, value)
    llm = FakeLlm(OFFER)
    run_tick(LOCAL, {"todoist": [TASK]}, llm)
    assert THREAD in _sent(llm) and all(p in _sent(llm) for p in pieces)
    assert not any(x.startswith("work_excluded") for x in _gate(data))


def test_control_the_same_threads_without_a_secret_are_shown(setup):
    data = setup(CLOUD)
    _seed(data, "older", FILLER + "renewed it at the front desk, all fine and the card works again.")
    llm = FakeLlm(OFFER)
    run_tick(CLOUD, {"todoist": [TASK]}, llm)
    assert THREAD in _sent(llm) and "yes, Monday" in _sent(llm)
    assert not any(x.startswith("work_excluded") for x in _gate(data))


# ---------- threads.collect: each part is flagged on its whole stored value ----------

PARTS = ("text", "older_reply", "other_item_reply", "question_fact", "latest_reply", "commitment_only", "reaction",
         "since")


def _part_store(data, part, value):
    conn = store.open_store(data)
    try:
        at = T0 - timedelta(days=3)
        topics = ["todoist:1", "todoist:77"] if part == "other_item_reply" else ["todoist:1"]
        oid = _offer(conn, at, 1, topics, text=value if part == "text" else "About renewing the library card")
        if part in ("older_reply", "other_item_reply"):
            _commit(conn, oid, "todoist:77" if part == "other_item_reply" else "todoist:1", 1, value, at)
            later = _offer(conn, T0 - timedelta(days=1), 1, ["todoist:1"])
            _commit(conn, later, "todoist:1", 1, "yes, Monday", T0 - timedelta(days=1))
        elif part == "question_fact":
            _question(conn, oid, 1, value, at)
        elif part == "latest_reply":
            _commit(conn, oid, "todoist:1", 1, value, at)
        elif part == "commitment_only":   # the item's latest commitment, asked by a message about another item only
            _commit(conn, _offer(conn, at, 1, ["todoist:77"]), "todoist:1", 1, value, at)
        elif part == "reaction":
            conn.execute("INSERT INTO feedback(offer_id, label, reaction, recorded_at) VALUES (?, 'useful', ?, ?)",
                         (oid, value, store.iso(at)))
        conn.commit()
        return conn
    except BaseException:
        conn.close()
        raise


@pytest.mark.parametrize("part", PARTS)
def test_collect_flags_a_secret_in_each_part_on_its_uncut_value(data_dir, part):
    value = {"text": LONG_TEXT, "question_fact": QUESTION_FACT}.get(part, SEED_REPLY)
    conn = _part_store(data_dir, part, value)
    try:
        rec = dict(TASK, status=TOKEN) if part == "since" else TASK   # what changed since: a stored value, uncut
        th = threads.collect(conn, [rec], T0, shadow=True)["todoist:1"]
        assert th.get("secret") is True
        clean = threads.collect(conn, [TASK], T0, shadow=True)["todoist:1"]
        assert clean.get("secret") is (part != "since")
    finally:
        conn.close()


def test_collect_without_a_secret_is_not_flagged(data_dir):
    conn = _part_store(data_dir, "older_reply", FILLER + "renewed it at the front desk, all fine.")
    try:
        assert threads.collect(conn, [TASK], T0, shadow=True)["todoist:1"].get("secret") is False
    finally:
        conn.close()


# ---------- randomized: every secrets.py shape, at random offsets in long replies ----------

LOWER, UPPER, DIGITS = string.ascii_lowercase, string.ascii_uppercase, string.digits
ALNUM, BASE32, B64 = string.ascii_letters + DIGITS, UPPER + "234567", string.ascii_letters + DIGITS + "+/"
WORDS = ("the", "card", "front", "desk", "renewed", "Monday", "after", "lunch", "library", "phone", "fine", "ok",
         "and", "I", "will", "bring", "it", "tomorrow", "morning", "with", "a", "bag", "of", "books", "back", "done")


def _pick(rnd, alphabet, n):
    return "".join(rnd.choice(alphabet) for _ in range(n))


def _fours(s):
    return " ".join(s[i:i + 4] for i in range(0, len(s), 4))


def _shape(rnd, kind):
    """-> (secret text, random pieces of it that would identify it)."""
    if kind == "pem":
        c = _pick(rnd, B64, 64)
        return f"-----BEGIN RSA PRIVATE KEY-----\n{c}\n-----END RSA PRIVATE KEY-----", [c]
    if kind == "google":
        c = _pick(rnd, ALNUM + "_-", 35)
        return "AIza" + c, [c]
    if kind == "openai":
        c = _pick(rnd, ALNUM, 40)
        return "sk-" + c, [c]
    if kind == "github":
        c = _pick(rnd, ALNUM, 36)
        return f"gh{rnd.choice('pousr')}_" + c, [c]
    if kind == "github_pat":
        c = _pick(rnd, ALNUM, 50)
        return "github_pat_" + c, [c]
    if kind == "slack":
        c = _pick(rnd, ALNUM, 24)
        return f"xoxb-{_pick(rnd, DIGITS, 12)}-{c}", [c]
    if kind == "aws_id":
        c = _pick(rnd, UPPER + DIGITS, 16)
        return "AKIA" + c, [c]
    if kind == "jwt":
        a, b, c = _pick(rnd, ALNUM, 20), _pick(rnd, ALNUM, 30), _pick(rnd, ALNUM, 30)
        return f"eyJ{a}.eyJ{b}.{c}", [a, b, c]
    if kind == "bearer":
        c = _pick(rnd, ALNUM, 30)
        return "Bearer " + c, [c]
    if kind == "basic":
        c = base64.b64encode(f"{_pick(rnd, LOWER, 7)}:{_pick(rnd, ALNUM, 9)}".encode()).decode()
        return "Authorization: Basic " + c, [c]
    if kind == "key_value":
        c = _pick(rnd, ALNUM, 14)
        return "password=" + c, [c]
    if kind == "webhook":
        c = _pick(rnd, ALNUM, 24)
        return f"https://hooks.example.com/services/T{_pick(rnd, UPPER + DIGITS, 8)}/B{_pick(rnd, UPPER, 8)}/{c}", [c]
    if kind == "signed_url":
        c = _pick(rnd, ALNUM, 32)
        return "https://files.example.com/report.pdf?X-Amz-Signature=" + c, [c]
    if kind == "share_url":
        c = _pick(rnd, ALNUM, 40)
        return "https://drive.example.com/share/" + c, [c]
    if kind == "high_entropy":
        c = _pick(rnd, ALNUM, 40)
        return c, [c]
    if kind == "aws_secret":
        c = _pick(rnd, ALNUM + "/+", 40)
        return c, [c]
    if kind == "lower_key":
        c = _pick(rnd, LOWER + DIGITS, 32)
        return c, [c]
    if kind == "upper_letters":
        c = _pick(rnd, UPPER, 32)
        return c, [c]
    if kind == "lower_letters":
        c = _pick(rnd, LOWER, 32)
        return c, [c]
    if kind == "seed_labelled":
        c = _pick(rnd, BASE32, rnd.choice((16, 20, 26)))
        return rnd.choice(("my 2FA seed is {s}", "{s} is my 2FA seed", "authenticator setup key: {s}",
                           "TOTP secret {s} for the router")).format(s=c), [c]
    if kind == "seed_fours":
        c = _fours(_pick(rnd, BASE32, 24))
        return c, [c]
    if kind == "split_token":
        a, b = _pick(rnd, ALNUM, 18), _pick(rnd, ALNUM, 18)
        return f"ghp_{a}\n    {b}", [a, b]
    if kind == "base64_token":
        c = base64.b64encode(("ghp_" + _pick(rnd, ALNUM, 36)).encode()).decode()
        return c, [c]
    raise AssertionError(kind)


KINDS = ("pem", "google", "openai", "github", "github_pat", "slack", "aws_id", "jwt", "bearer", "basic", "key_value",
         "webhook", "signed_url", "share_url", "high_entropy", "aws_secret", "lower_key", "upper_letters",
         "lower_letters", "seed_labelled", "seed_fours", "split_token", "base64_token")
PER_KIND = 3
RANDOM_SEED = 20261223


def _windows(pieces, n=10):
    """Every ``n``-character window of each piece as the prompt would show it (lines joined, cut or not)."""
    out = set()
    for p in pieces:
        p = " ".join(p.split())
        out |= {p[i:i + n] for i in range(0, max(1, len(p) - n + 1))}
    return sorted(out)


def sample_reply(rnd, kind, near_cut):
    """A long reply (ordinary words) holding one secret of ``kind``, recognised whole: at a random word offset, or
    (``near_cut``) starting at a random offset from which it runs across the reply cut."""
    for _ in range(200):
        secret, pieces = _shape(rnd, kind)
        if near_cut:
            target = rnd.randint(max(0, threads.REPLY_MAX - 4 - len(" ".join(secret.split()))), threads.REPLY_MAX - 4)
            before = []
            while len(" ".join(before)) < target:
                before.append(rnd.choice(WORDS))
            after = [rnd.choice(WORDS) for _ in range(rnd.randint(10, 40))]
        else:
            words = [rnd.choice(WORDS) for _ in range(rnd.randint(25, 60))]
            at = rnd.randint(0, len(words))
            before, after = words[:at], words[at:]
        filler = " ".join(before + after)
        reply = " ".join(before + [secret] + after)
        if secrets.contains(reply) and not secrets.contains(filler):
            return reply, pieces
    raise AssertionError(f"no recognised sample for {kind}")


def _samples():
    rnd = random.Random(RANDOM_SEED)
    out = []
    for kind in KINDS:
        for i in range(PER_KIND):
            reply, pieces = sample_reply(rnd, kind, near_cut=i > 0)
            out.append({"id": f"{kind}-{i}", "shape": kind, "reply": reply, "windows": _windows(pieces)})
    return out


SAMPLES = _samples()


def test_random_samples_cover_every_shape_and_exercise_the_cut():
    assert {s["shape"] for s in SAMPLES} == set(KINDS)
    cut_hides = [s["id"] for s in SAMPLES
                 if any(w in threads._trunc(s["reply"], threads.REPLY_MAX) for w in s["windows"])
                 and not secrets.contains(threads._trunc(s["reply"], threads.REPLY_MAX))]
    # a check on the cut reply would let these through: the randomized test must not be vacuous
    assert len(cut_hides) >= 10, cut_hides


@pytest.mark.parametrize("sample", SAMPLES, ids=[s["id"] for s in SAMPLES])
def test_random_secret_in_an_older_long_reply_is_never_sent(setup, sample):
    data = setup(CLOUD)
    _seed(data, rnd_where(sample), sample["reply"])
    llm = FakeLlm(OFFER)
    run_tick(CLOUD, {"todoist": [TASK]}, llm)
    sent = _sent(llm)
    leaked = [w for w in sample["windows"] if w in sent]
    print("RAND", sample["id"], "piece_sent", bool(leaked), "thread_shown", THREAD in sent)
    assert len(llm.calls) == 1 and "Renew library card" in sent
    assert not leaked
    assert THREAD not in sent
    assert _stored_elsewhere(data, sample["windows"]) == []


def rnd_where(sample) -> str:
    """Older answer on the same item or on the other item of a two-item offer (both reach the prompt only cut)."""
    return "two_item" if int(sample["id"].rsplit("-", 1)[1]) % 2 else "older"
