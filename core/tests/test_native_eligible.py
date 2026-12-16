from ruby import native_targets as nt


class StockResolver:
    def __init__(self, chat, thread):
        self.chat, self.thread = chat, thread

    def resolve_cron_destination(self, job, token):
        return dict(platform="example", chat_id=self.chat, thread_id=self.thread,
                    _resolved_from="explicit" if ":" in token else "home"), None


def test_no_handles_or_threads_even_when_platform_parser_accepts(monkeypatch):
    for chat, thread in [("@user", None), ("#room", None), ("123", "42"), ("123", None)]:
        monkeypatch.setattr(nt, "_explicit", lambda *args: (chat, thread))
        resolver = StockResolver(chat, thread)
        assert nt._token(resolver, None, {}, "example")
        assert nt._token(resolver, None, {}, "example", notices=True) == (
            "example:123" if (chat, thread) == ("123", None) else None)


def test_host_error_does_not_enable_a_backup(monkeypatch):
    def unavailable():
        raise RuntimeError("unavailable")
    monkeypatch.setattr(nt, "_hermes", unavailable)
    assert nt.eligible() == {}
