"""Resume at the first opportunity after an admission check sees a pause."""
from contextlib import contextmanager

import pytest

from ruby.spaces import news, policy, storage
from test_spaces_review_binding import NEWS, no, w  # noqa: F401


@pytest.mark.parametrize("actor", ["worker", "web", "desktop"])
@pytest.mark.parametrize("late", [False, True], ids=["initial", "final"])
@pytest.mark.parametrize("again", [False, True], ids=["no_click", "same_second_click"])
def test_resume_after_admission_refusal(w, monkeypatch, actor, late, again):
    sid = w.space(NEWS)
    from test_spaces_news import tech_news
    review = w.ok("preview", change={"kind": "create", "definition": tech_news("gadgets")})
    other = w.ok("confirm", token=review["token"])["id"]
    for space in (sid, other):
        assert w.feed(space, "refresh")["pending"]
    if not late:
        w.hold()
    seen, lifted, calls = [], [], []
    gate, due, authorize = policy.gate, news._due, policy.authorize

    def resume():
        if seen and not lifted and not storage._GUARD.locked():
            lifted.append(True)
            w.lift()
            if again:
                w.feed(sid, "refresh")

    def observe(*args, **kw):
        try:
            return gate(*args, **kw)
        except policy.Refused as exc:
            if exc.code == "held":
                seen.append(True)
                resume()
            raise

    def at_exit(transaction):
        @contextmanager
        def run(*args, **kw):
            try:
                with transaction(*args, **kw) as conn:
                    yield conn
            finally:
                resume()
        return run

    def after_scan(*args, **kw):
        result = due(*args, **kw)
        w.hold()
        return result

    def after_access(*args, **kw):
        authorize(*args, **kw)
        if not seen and not lifted:
            w.hold()

    def collect(focus, now):
        calls.append(focus)
        return []

    with monkeypatch.context() as m:
        m.setattr(storage, "reading", at_exit(storage.reading))
        m.setattr(storage, "writing", at_exit(storage.writing))
        m.setattr(policy, "gate", observe)
        if actor == "worker":
            if late:
                m.setattr(news, "_due", after_scan)
            counts = news.run_due(w.data, w.now, collect=collect)
        else:
            if late:
                m.setattr(policy, "authorize", after_access)
            assert w.call("list", actor) == no("held")
    assert seen and lifted and not calls
    news.run_due(w.data, w.now, collect=collect)
    news.run_due(w.data, w.now, collect=collect)
    assert calls == (["ai_only"] if again else [])
    if actor == "worker":
        assert counts["cancelled"] == 2
    for space in (sid, other):
        feed = w.feed(space)
        assert not feed["pending"] and not feed["daily"] and not feed["brief"]
