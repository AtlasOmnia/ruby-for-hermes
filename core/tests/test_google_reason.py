"""Google reasoning (``ruby.google_reason``): fixed-template agenda, next actions, prep checklists and nudges from the
bounded mail / agenda signals, plus the opt-in no-training model ranking.

Synthetic signals only. Every model request goes to an injected fake transport (or a fake ``outbound_http.request``);
nothing here reaches a network, a credential, a real profile or a real account.
"""
from __future__ import annotations

import ast
import copy
import json
import logging
import os
import random
import re
import subprocess
import sys
from pathlib import Path

import pytest

from child_env import child_env
from ruby import google_reason as gr
from ruby.collectors.base import CollectorError

SLOTS = ("brief", "midday", "wrap", "nudge", "preview")
SAFE = re.compile(r"[A-Za-z0-9 ,.;:()'+/\-\n]*")
MODEL = "synth-model-1"
SECRET = "SYNTH-SECRET-7f3a"


def mail(unread=0, important=0, reply=0, urgent=0) -> dict:
    return {"unread": unread, "important": important, "reply": reply, "urgent": urgent}


def agenda(busy=0, next_minutes=-1, conflicts=0, prep_minutes=-1, prep_kind="none") -> dict:
    return {"busy": busy, "next_minutes": next_minutes, "conflicts": conflicts, "prep_minutes": prep_minutes,
            "prep_kind": prep_kind}


def check(text: str) -> str:
    assert isinstance(text, str)
    assert len(text) <= gr.MAX_CHARS
    assert SAFE.fullmatch(text), text
    return text


@pytest.fixture(autouse=True)
def _unbound():
    gr.unbind_inference()
    yield
    gr.unbind_inference()


class FakeTransport:
    """``transport(url, body, timeout) -> bytes``; records every call; answers with ``reply`` (bytes / callable /
    exception)."""

    def __init__(self, reply=None):
        self.reply = reply
        self.calls: list[tuple[str, dict, float]] = []

    def __call__(self, url, body, timeout):
        assert isinstance(body, bytes)
        self.calls.append((url, json.loads(body), timeout))
        reply = self.reply
        if isinstance(reply, BaseException):
            raise reply
        if callable(reply):
            return reply(json.loads(body))
        return reply


def answer(order, *, model=MODEL, extra=None, content=None, finish="stop") -> bytes:
    message = {"role": "assistant", "content": json.dumps({"order": order}) if content is None else content}
    doc = {"id": "synth-resp", "model": model, "choices": [{"index": 0, "message": message, "finish_reason": finish}]}
    doc.update(extra or {})
    return json.dumps(doc).encode()


# ---------------------------------------------------------------- nothing / not configured / unavailable

@pytest.mark.parametrize("slot", SLOTS)
def test_nothing_configured_is_empty(slot):
    assert gr.compose(None, None, slot=slot) == ""


def test_invalid_slot_is_refused():
    for slot in ("morning", "", None, "BRIEF", 3):
        with pytest.raises(ValueError):
            gr.compose(mail(1), None, slot=slot)


def test_calendar_not_configured_says_nothing_about_calendar_or_free_time():
    text = check(gr.compose(mail(4, reply=1), None, slot="brief"))
    assert "Gmail" in text
    assert "Calendar" not in text and "calendar" not in text
    assert "focus" not in text.lower() and "free" not in text.lower()


@pytest.mark.parametrize("bad", [
    CollectorError("timeout"), "unavailable", 0, [], {},
    agenda(busy=-1), agenda(busy=501), agenda(next_minutes=-2), agenda(next_minutes=1441),
    agenda(conflicts=501), agenda(prep_minutes=1441, prep_kind="meeting"), agenda(prep_kind="party"),
    agenda(busy=True), agenda(busy=2.0), agenda(prep_kind=None),
    agenda(prep_minutes=30, prep_kind="none"), agenda(prep_minutes=-1, prep_kind="review"),
    agenda(busy=0, next_minutes=5), agenda(busy=0, conflicts=1), agenda(busy=0, prep_minutes=5, prep_kind="meeting"),
    {**agenda(), "title": SECRET}, {k: v for k, v in agenda().items() if k != "conflicts"},
])
def test_unavailable_calendar_never_claims_free_time_and_suppresses_scheduling(bad):
    text = check(gr.compose(mail(), bad, slot="brief"))
    assert "Google Calendar unavailable" in text and "free time not confirmed" in text
    assert SECRET not in text
    low = text.lower()
    for word in ("focus", "no events", "block ", "overlap", "starts in"):
        assert word not in low
    # nothing time-sensitive is invented for a nudge either
    assert gr.compose(mail(), bad, slot="nudge") == ""


@pytest.mark.parametrize("bad", [
    CollectorError("data_use_restricted"), mail(unread=-1), mail(unread=501), mail(unread=2, urgent=3),
    mail(unread=2, reply=3), mail(unread=2, important=3), mail(unread=True), mail(unread="3"),
    {**mail(), "subject": SECRET}, {k: v for k, v in mail().items() if k != "urgent"},
])
def test_unavailable_mail_is_stated_not_guessed(bad):
    text = check(gr.compose(bad, agenda(), slot="brief"))
    assert "Gmail unavailable" in text
    assert "unread" not in text and SECRET not in text
    assert gr.compose(bad, None, slot="nudge") == ""


def test_inputs_are_not_mutated():
    m, a = mail(30, 4, 3, 2), agenda(3, 25, 1, 25, "interview")
    before = copy.deepcopy((m, a))
    gr.compose(m, a, slot="brief")
    assert (m, a) == before


# ---------------------------------------------------------------- morning brief

def test_morning_brief_summarises_and_prioritises():
    text = check(gr.compose(mail(23, important=4, reply=3, urgent=2), agenda(5, 40, 1, 40, "presentation"),
                            slot="brief"))
    lines = text.split("\n")
    assert lines[0].startswith("Calendar: 5 timed events in the next 24 h on your primary Google Calendar, "
                               "next in 40 min, 1 overlapping event")
    assert lines[1] == "Gmail: 23 unread - 2 urgent, 3 need a reply, 4 important."
    actions = [line for line in lines if line.startswith("- ")]
    assert 1 <= len(actions) <= 3
    # the overlap is decided before the presentation prep, prep before the urgent mail
    assert actions[0].startswith("- Resolve 1 overlapping event on your primary Google Calendar")
    assert actions[1].startswith("- Presentation in 40 min - prep now: run through the slides")
    assert actions[2].startswith("- Urgent mail: 2 unread")


def test_brief_with_nothing_on_says_so_without_claiming_other_calendars():
    text = check(gr.compose(mail(), agenda(), slot="brief"))
    assert ("Calendar: no timed events in the next 24 h on your primary Google Calendar (all-day events and other "
            "calendars not counted).") in text
    assert "focus" not in text.lower()
    assert "Gmail: no unread mail." in text


def test_preview_matches_brief():
    m, a = mail(9, 1, 2, 0), agenda(2, 200, 0, 200, "meeting")
    assert gr.compose(m, a, slot="preview") == gr.compose(m, a, slot="brief")


# ---------------------------------------------------------------- overlaps, replies vs urgent

def test_overlapping_events_are_distinguished():
    plain = check(gr.compose(None, agenda(3, 90), slot="brief"))
    clash = check(gr.compose(None, agenda(3, 90, conflicts=2), slot="brief"))
    assert "overlap" not in plain.lower()
    assert ", 2 overlapping events." in clash and "- Resolve 2 overlapping events on your primary Google Calendar" in clash
    # an overlap with the next event starting soon is time-sensitive; a later one is not a nudge
    assert gr.compose(None, agenda(3, 30, conflicts=1), slot="nudge").startswith("Resolve 1 overlapping event")
    assert gr.compose(None, agenda(3, 200, conflicts=1), slot="nudge") == ""
    # a calendar with an overlap never suggests a focus window
    assert "focus" not in clash.lower()


def test_reply_needed_and_urgent_are_separate_actions():
    reply_only = check(gr.compose(mail(6, reply=3), None, slot="brief"))
    urgent_only = check(gr.compose(mail(6, urgent=2), None, slot="brief"))
    assert "Reply queue: 3 threads waiting on your answer" in reply_only and "Urgent" not in reply_only
    assert "Urgent mail: 2 unread messages flagged urgent" in urgent_only and "Reply queue" not in urgent_only
    # urgent is a nudge, replies are not
    assert "Urgent mail" in gr.compose(mail(6, reply=3, urgent=2), None, slot="nudge")
    assert gr.compose(mail(6, reply=3), None, slot="nudge") == ""


def test_wrap_keeps_open_replies_and_drops_focus_suggestions():
    text = check(gr.compose(mail(8, reply=2, important=1), agenda(0, -1), slot="wrap"))
    assert text.startswith("Before you wrap up:")
    assert "Reply queue: 2 threads" in text
    assert "focus" not in text.lower()
    assert gr.compose(mail(), agenda(), slot="wrap") == ""


def test_midday_is_empty_when_nothing_is_pending():
    assert gr.compose(mail(), agenda(1, 300), slot="midday") == ""
    assert "Reply queue" in gr.compose(mail(3, reply=1), agenda(1, 300), slot="midday")


# ---------------------------------------------------------------- preparation

CHECKLIST = {
    "meeting": "agenda",
    "review": "document under review",
    "interview": "questions",
    "travel": "departure",
    "presentation": "slides",
}


@pytest.mark.parametrize("kind", sorted(CHECKLIST))
def test_prep_checklist_is_concrete_per_event_type(kind):
    lead = gr.PREP_LEAD_MIN[kind]
    now = check(gr.compose(None, agenda(1, lead, 0, lead, kind), slot="nudge"))
    assert now.startswith(f"{kind.capitalize()} in {lead} min - prep now:")
    assert CHECKLIST[kind] in now
    later = check(gr.compose(None, agenda(1, lead + 90, 0, lead + 90, kind), slot="brief"))
    assert f"block {lead} min to prep" in later and CHECKLIST[kind] in later
    assert gr.compose(None, agenda(1, lead + 90, 0, lead + 90, kind), slot="nudge") == ""
    others = [w for k, w in CHECKLIST.items() if k != kind]
    assert not any(w in later for w in others)


def test_no_prep_line_without_a_prep_event():
    text = gr.compose(None, agenda(2, 30), slot="brief")
    assert "prep" not in text.lower()


def test_imminent_event_nudge():
    assert gr.compose(None, agenda(1, 5), slot="nudge") == "Next event starts in 5 min - wrap up and get ready."
    assert gr.compose(None, agenda(1, 0), slot="nudge") == "Next event starts now."
    assert gr.compose(None, agenda(1, 45), slot="nudge") == ""


def test_focus_window_only_with_calendar_coverage():
    text = check(gr.compose(None, agenda(1, 180), slot="brief"))
    assert "Next primary-calendar event starts in 3 h - a workable focus window (other calendars not checked)." in text
    assert "focus" not in gr.compose(None, agenda(2, 60), slot="brief").lower()
    assert gr.compose(None, agenda(2, 180), slot="nudge") == ""


# ---------------------------------------------------------------- output bounds over many combinations

def test_every_combination_is_bounded_and_safe():
    rng = random.Random(1214)
    kinds = list(gr.PREP_KINDS)
    for _ in range(3000):
        unread = rng.choice([0, 1, 2, 30, 499, 500])
        m = mail(unread, rng.randint(0, unread), rng.randint(0, unread), rng.randint(0, unread))
        kind = rng.choice(kinds)
        prep = -1 if kind == "none" else rng.choice([0, 1, 14, 15, 59, 61, 600, 1440])
        a = agenda(rng.choice([0, 1, 7, 500]), rng.choice([-1, 0, 5, 10, 11, 60, 119, 120, 1440]),
                   rng.choice([0, 1, 500]), prep, kind)
        for slot in SLOTS:
            check(gr.compose(rng.choice([m, None, "x"]), rng.choice([a, None, "x"]), slot=slot))


def test_output_charset_guard_fails_closed():
    assert gr._finish(["Calendar: fine."]) == "Calendar: fine."
    assert gr._finish(["bad \u202e text"]) == ""
    assert gr._finish(["x" * 300, "y" * 300]) == "x" * 300


# ---------------------------------------------------------------- inference: off, unbound, request shape

def ranked_case():
    return mail(12, important=2, reply=3, urgent=0), agenda(4, 200, 0, 200, "review")


def test_inference_off_never_calls_the_transport():
    fake = FakeTransport(AssertionError("must not be called"))
    gr.bind_inference(fake, model=MODEL)
    m, a = ranked_case()
    for value in (False, None, "true", 1):
        gr.compose(m, a, slot="brief", inference=value)
    assert fake.calls == []


def test_inference_unbound_is_the_deterministic_result():
    m, a = ranked_case()
    assert gr.compose(m, a, slot="brief", inference=True) == gr.compose(m, a, slot="brief")


def test_request_enforces_no_training_and_carries_only_action_ids():
    fake = FakeTransport(answer(["mail_reply"]))
    gr.bind_inference(fake, model=MODEL, timeout_s=7)
    m, a = mail(437, important=211, reply=173, urgent=0), agenda(83, 200, 0, 200, "review")
    gr.compose(m, a, slot="brief", inference=True)
    assert len(fake.calls) == 1
    url, body, timeout = fake.calls[0]
    assert url == gr.PORTAL_URL == "https://inference-api.nousresearch.com/v1/chat/completions"
    assert timeout == 7
    assert set(body) == {"model", "messages", "provider", "temperature", "max_tokens", "stream"}
    assert body["provider"] == {"data_collection": "deny", "zdr": True}
    assert body["model"] == MODEL and body["stream"] is False and body["temperature"] == 0
    assert [msg["role"] for msg in body["messages"]] == ["system", "user"]
    payload = json.loads(body["messages"][1]["content"])
    assert payload["slot"] == "brief"
    ids = {c["id"] for c in payload["candidates"]}
    assert ids <= set(gr.ACTIONS)
    wire = json.dumps(body)
    for number in ("437", "211", "173", "83"):
        assert number not in wire        # counts never leave the process; only action ids and coarse tiers
    for banned in ("session_id", "tags", "tools", "user", "metadata", "models", "route"):
        assert banned not in body


def test_check_request_refuses_any_policy_drift():
    good = gr._request([("mail_reply", "soon"), ("mail_important", "today")], "brief", MODEL)
    gr._check_request(good, MODEL)
    for mutate in (
        lambda b: b["provider"].pop("data_collection"),
        lambda b: b["provider"].update(data_collection="allow"),
        lambda b: b["provider"].update(order=["x"]),
        lambda b: b.update(session_id="s"),
        lambda b: b.update(stream=True),
        lambda b: b.update(tools=[]),
        lambda b: b.update(model="other"),
    ):
        body = copy.deepcopy(good)
        mutate(body)
        with pytest.raises(gr.InferenceBlocked):
            gr._check_request(body, MODEL)


def test_single_candidate_needs_no_model():
    fake = FakeTransport(answer(["mail_reply"]))
    gr.bind_inference(fake, model=MODEL)
    gr.compose(mail(3, reply=1), None, slot="midday", inference=True)
    assert fake.calls == []


# ---------------------------------------------------------------- inference: model selects, Ruby revalidates

def actions_of(text):
    return [line for line in text.split("\n") if line.startswith("- ")]


def test_model_order_is_used_among_relevant_candidates():
    m, a = ranked_case()
    base = actions_of(gr.compose(m, a, slot="brief"))
    assert base[0].startswith("- Reply queue")
    gr.bind_inference(FakeTransport(answer(["prep_plan", "mail_important", "mail_reply"])), model=MODEL)
    ranked = actions_of(check(gr.compose(m, a, slot="brief", inference=True)))
    assert ranked[0].startswith("- Review in 3 h 20 min: block 30 min to prep")
    assert ranked[1].startswith("- Important:") and ranked[2].startswith("- Reply queue")


def test_model_may_drop_low_value_items_but_not_time_critical_ones():
    m, a = mail(10, important=2, reply=2, urgent=1), agenda(3, 5, 0, -1, "none")
    gr.bind_inference(FakeTransport(answer(["mail_important"])), model=MODEL)
    text = check(gr.compose(m, a, slot="brief", inference=True))
    acts = actions_of(text)
    # both time-critical items are kept and stay ahead of the model's choice; the dropped reply queue is gone
    assert acts[0].startswith("- Next event starts in 5 min")
    assert acts[1].startswith("- Urgent mail")
    assert acts[2].startswith("- Important:")
    assert not any(x.startswith("- Reply queue") for x in acts)


BAD_REPLIES = {
    "unsupported_id": answer(["mail_send"]),                              # not a supported action id
    "irrelevant_id": answer(["cal_conflict"]),                            # supported id, not relevant now
    "duplicate": answer(["mail_reply", "mail_reply"]),
    "empty_selection": answer([]),
    "other_model": answer(["mail_reply"], model="other-model"),           # silent model fallback
    "free_text": answer(["mail_reply"], content="Reply to the boss first"),
    "extra_note": answer(["mail_reply"], content=json.dumps({"order": ["mail_reply"], "note": SECRET})),
    "truncated": answer(["mail_reply"], finish="length"),
    "no_choices": answer(["mail_reply"], extra={"choices": []}),
    "not_json": b"not json", "empty_body": b"", "json_list": b"[]",
    "oversized": b"x" * (gr.MAX_RESPONSE_BYTES + 1),
    "provider_error": json.dumps({"error": {"code": "data_policy_denied", "message": SECRET}}).encode(),
    "blocked": gr.InferenceBlocked("policy_denied"), "timeout": TimeoutError(SECRET), "os_error": OSError(SECRET),
    "crash": RuntimeError(SECRET),
}


# Short explicit ids: pytest exports "<node id> (<phase>)" as PYTEST_CURRENT_TEST for every phase, and Windows refuses
# an environment value over 32767 characters, so a reply's bytes must never become its test id (the oversized reply
# errored at setup and teardown on the native Windows run).
@pytest.mark.parametrize("reply", list(BAD_REPLIES.values()), ids=list(BAD_REPLIES))
def test_blocked_or_invalid_model_falls_back_to_deterministic_without_retry(reply, caplog, capsys):
    m, a = ranked_case()
    expected = gr.compose(m, a, slot="brief")
    fake = FakeTransport(reply)
    gr.bind_inference(fake, model=MODEL)
    with caplog.at_level(logging.DEBUG):
        assert gr.compose(m, a, slot="brief", inference=True) == expected
    assert len(fake.calls) == 1                     # one request, never a retry or another model
    assert caplog.records == []
    out = capsys.readouterr()
    assert out.out == "" and out.err == ""


WINDOWS_ENV_VALUE_MAX = 32767     # characters Windows accepts for one environment variable value
GOOGLE_TEST_ID_MAX = 1024          # far below that limit, so a test id stays a readable name, never a payload


def test_every_google_test_id_fits_the_windows_test_environment(request):
    items = [i for i in request.session.items if i.path.name.startswith("test_google")]
    assert any(i.path.name == "test_google_reason.py" for i in items)
    assert len(BAD_REPLIES) == 18                  # every refused reply shape stays covered under its short id
    too_long = {i.nodeid[:120]: len(i.nodeid) for i in items if len(i.nodeid) > GOOGLE_TEST_ID_MAX}
    assert too_long == {}
    assert GOOGLE_TEST_ID_MAX + len(" (teardown)") < WINDOWS_ENV_VALUE_MAX


def test_tool_calls_in_answer_are_refused():
    m, a = ranked_case()
    expected = gr.compose(m, a, slot="brief")
    doc = json.loads(answer(["prep_plan", "mail_reply"]))
    doc["choices"][0]["message"]["tool_calls"] = [{"id": "t", "type": "function"}]
    gr.bind_inference(FakeTransport(json.dumps(doc).encode()), model=MODEL)
    assert gr.compose(m, a, slot="brief", inference=True) == expected


def test_model_text_never_reaches_output():
    m, a = ranked_case()
    doc = json.loads(answer(["prep_plan", "mail_reply"]))
    doc["choices"][0]["message"]["reasoning"] = SECRET
    doc["note"] = SECRET
    gr.bind_inference(FakeTransport(json.dumps(doc).encode()), model=MODEL)
    text = gr.compose(m, a, slot="brief", inference=True)
    assert SECRET not in text and actions_of(text)[0].startswith("- Review")


def test_bind_inference_validates():
    for bad in (None, "transport", 3):
        with pytest.raises(ValueError):
            gr.bind_inference(bad, model=MODEL)
    for model in ("", " x", "x" * 200, "a b", "../x", None, 3):
        with pytest.raises(ValueError):
            gr.bind_inference(FakeTransport(), model=model)
    for timeout in (0, -1, float("nan"), 61, True, "5"):
        with pytest.raises(ValueError):
            gr.bind_inference(FakeTransport(), model=MODEL, timeout_s=timeout)


# ---------------------------------------------------------------- the real transport, with a fake socket layer

def test_portal_transport_posts_once_to_the_fixed_route(monkeypatch):
    sent = []

    def fake_request(method, url, **kw):
        sent.append((method, url, kw))
        return 200, answer(["mail_reply"])

    monkeypatch.setattr(gr.outbound_http, "request", fake_request)
    send = gr.portal_transport(lambda: "synth-token-123")
    assert send(gr.PORTAL_URL, b"{}", 5.0) == answer(["mail_reply"])
    (method, url, kw), = sent
    assert method == "POST" and url == gr.PORTAL_URL
    assert kw["headers"] == {"Authorization": "Bearer synth-token-123", "Content-Type": "application/json",
                             "Accept": "application/json"}
    assert kw["timeout"] == 5.0 and kw["max_bytes"] == gr.MAX_RESPONSE_BYTES + 1
    assert kw.get("follow_redirects", False) is False


def test_portal_transport_refuses_other_routes_bad_tokens_and_errors(monkeypatch):
    sent = []
    monkeypatch.setattr(gr.outbound_http, "request", lambda *a, **k: sent.append(a) or (200, b"{}"))
    send = gr.portal_transport(lambda: "synth-token-123")
    with pytest.raises(gr.InferenceBlocked):
        send("https://example.org/v1/chat/completions", b"{}", 5.0)
    for token in ("", "a b", "x\n", None, 5):
        with pytest.raises(gr.InferenceBlocked):
            gr.portal_transport(lambda t=token: t)(gr.PORTAL_URL, b"{}", 5.0)

    def boom():
        raise RuntimeError(SECRET)

    with pytest.raises(gr.InferenceBlocked) as exc:
        gr.portal_transport(boom)(gr.PORTAL_URL, b"{}", 5.0)
    assert SECRET not in str(exc.value) and exc.value.__cause__ is None and exc.value.__suppress_context__
    assert sent == []
    for status, code in ((403, "policy_denied"), (500, "http_error"), (302, "http_error")):
        body = json.dumps({"error": {"code": "data_policy_denied" if status == 403 else "x", "message": SECRET}})
        monkeypatch.setattr(gr.outbound_http, "request", lambda *a, s=status, b=body, **k: (s, b.encode()))
        with pytest.raises(gr.InferenceBlocked) as exc:
            send(gr.PORTAL_URL, b"{}", 5.0)
        assert exc.value.code == code and SECRET not in str(exc.value)


@pytest.mark.parametrize("binding", ["runtime", "explicit"])
def test_end_to_end_with_portal_transport_and_fake_socket_layer(monkeypatch, binding):
    seen = []

    def fake_request(method, url, *, body, headers, timeout, max_bytes, follow_redirects=False):
        seen.append(json.loads(body))
        return 200, answer(["mail_important", "prep_plan", "mail_reply"])

    monkeypatch.setattr(gr.outbound_http, "request", fake_request)
    if binding == "runtime":
        monkeypatch.setenv("RUBY_GOOGLE_RANK_MODEL", MODEL)
        monkeypatch.setattr(gr, "_profile_token", lambda: "synth-token-123")
    else:
        gr.bind_inference(gr.portal_transport(lambda: "synth-token-123"), model=MODEL)
    m, a = ranked_case()
    text = check(gr.compose(m, a, slot="brief", inference=True))
    assert actions_of(text)[0].startswith("- Important:")
    assert seen[0]["provider"] == {"data_collection": "deny", "zdr": True}


# ---------------------------------------------------------------- module hygiene and host policy drift

@pytest.mark.skipif(os.name != 'posix', reason='requires POSIX ownership')
def test_profile_token_not_inherited_by_children(monkeypatch, tmp_path):
    monkeypatch.setenv('HERMES_HOME', str(tmp_path))
    monkeypatch.delenv('RUBY_DATA', raising=False)
    secret = tmp_path / 'google-rank.token'
    secret.write_text('synthetic-rank-value')
    secret.chmod(0o600)
    assert gr._profile_token() == 'synthetic-rank-value'
    subprocess.run([sys.executable, '-I', '-c',
                    'import os; assert "synthetic-rank-value" not in os.environ.values()'], check=True)
    secret.chmod(0o644)
    from ruby.google_brief import GoogleBriefError
    with pytest.raises(GoogleBriefError):
        gr._profile_token()


def test_module_imports_no_storage_logging_router_or_hermes_llm_client():
    tree = ast.parse(Path(gr.__file__).read_text())
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            names.add(("." * node.level) + (node.module or ""))
            names.update(alias.name for alias in node.names)
    banned = {"logging", "sqlite3", "pickle", "shelve", "router", "store", "snapshot", "learn", "learned",
              "feedback", "outcomes", "sender", "urllib.request", "requests", "httpx", "openai",
              "agent.auxiliary_client", "subprocess", "tempfile"}
    assert not names & banned, names & banned
    src = Path(gr.__file__).read_text()
    assert "open(" not in src and "print(" not in src and "write_text" not in src


def test_installed_hermes_nous_profile_matches_the_request_policy(tmp_path):
    """Drift check against the Hermes host: its Nous profile is the only provider profile that turns a connector
    data-use requirement into a request policy; OpenRouter's ignores it (so it is not a supported route here)."""
    agent = os.environ.get("HERMES_AGENT_DIR")
    if not agent or not (Path(agent) / "plugins" / "model-providers" / "nous" / "__init__.py").is_file():
        pytest.skip("Hermes agent with the Nous provider profile not present")
    probe = (
        "import json\n"
        "from providers import get_provider_profile as g\n"
        "n, o = g('nous'), g('openrouter')\n"
        "need = frozenset({'no_training', 'zero_retention'})\n"
        "print(json.dumps({'base': n.base_url, 'mode': n.api_mode,"
        " 'nous': n.build_extra_body(data_use=need).get('provider'),"
        " 'nous_nt': n.build_extra_body(data_use=frozenset({'no_training'})).get('provider'),"
        " 'openrouter': (o.build_extra_body(data_use=need) or {}).get('provider')}))\n"
    )
    home = tmp_path / "hermes"
    home.mkdir()
    env = {"PATH": "/usr/bin:/bin", "HOME": str(tmp_path), "HERMES_HOME": str(home), "PYTHONPATH": agent,
           "PYTHONDONTWRITEBYTECODE": "1", "TMPDIR": str(tmp_path)}
    run = subprocess.run([sys.executable, "-B", "-c", probe], env=child_env(env), capture_output=True, text=True, timeout=120)
    assert run.returncode == 0, run.stderr[-400:]
    got = json.loads(run.stdout.strip().splitlines()[-1])
    assert got["base"].rstrip("/") + "/chat/completions" == gr.PORTAL_URL
    assert got["mode"] == "chat_completions"
    assert got["nous"] == gr.PROVIDER_POLICY
    assert got["nous_nt"] == {"data_collection": "deny"}
    assert got["openrouter"] is None


# ---------------------------------------------------------------- Review0 F3 / F4: wording accuracy

def test_no_timed_events_is_not_called_no_events():
    """All-day events never count as busy, so busy 0 means no *timed* events, not an empty calendar (F3)."""
    text = check(gr.compose(None, agenda(), slot="brief"))
    assert text == ("Calendar: no timed events in the next 24 h on your primary Google Calendar "
                    "(all-day events and other calendars not counted).")
    assert "no events" not in text.lower()


def test_count_line_never_says_ahead_for_events_already_under_way():
    """``busy`` also counts events already in progress; with no later start every one of them is under way."""
    assert check(gr.compose(None, agenda(1), slot="brief")) == (
        "Calendar: 1 timed event in the next 24 h on your primary Google Calendar, all already under way.")
    text = check(gr.compose(None, agenda(3, 40), slot="brief"))
    assert text.startswith("Calendar: 3 timed events in the next 24 h on your primary Google Calendar, next in 40 min")
    assert "ahead" not in text


@pytest.mark.parametrize("busy", [2, 3, 500])
def test_focus_window_never_offered_when_an_event_may_be_in_progress(busy):
    """With more than one busy event and a far next start, one of them may be running right now (F3): no focus
    window. With exactly one busy event that event is the next one, so the stretch before it is real."""
    for slot in ("brief", "preview", "midday"):
        assert "focus" not in gr.compose(None, agenda(busy, 150), slot=slot).lower()
    one = check(gr.compose(None, agenda(1, 150), slot="brief"))
    assert "Next primary-calendar event starts in 2 h 30 min - a workable focus window" in one


def test_prep_block_suggestion_carries_the_coverage_caveat():
    text = check(gr.compose(None, agenda(1, 200, 0, 200, "review"), slot="brief"))
    assert ("- Review in 3 h 20 min: block 30 min to prep (other calendars not checked) - re-read the document "
            "under review and note your top three comments.") in text


def test_saturated_counts_are_shown_as_at_least():
    """500 is the reader's ceiling ("500 or more"): never shown as an exact count (F4)."""
    text = check(gr.compose(mail(500, important=500, reply=500, urgent=500), agenda(500, 30, 500), slot="brief"))
    assert "Gmail: 500+ unread - 500+ urgent, 500+ need a reply, 500+ important." in text
    assert "Calendar: 500+ timed events in the next 24 h" in text and "500+ overlapping events" in text
    assert not re.search(r"\b500(?!\+)", text)
    sweep = check(gr.compose(mail(500), None, slot="brief"))
    assert "- Inbox: 500+ unread - a 10 minute sweep keeps it manageable." in sweep
    assert "Gmail: 499 unread." in gr.compose(mail(499), None, slot="brief")
