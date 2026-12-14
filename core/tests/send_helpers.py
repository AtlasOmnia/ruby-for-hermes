"""Shared invented fixtures for S5 delivery tests. The token and chat id are invented; nothing reaches the network."""
from __future__ import annotations

import json
from pathlib import Path

TOKEN = "987654321:TEST-invented-token-AbCdEfGhIj"
CHAT = "424242"


def write_env(profile_home: Path, token: str = TOKEN, chat: str = CHAT) -> Path:
    path = Path(profile_home) / ".env"
    path.write_text(f"# invented test env\nexport TELEGRAM_BOT_TOKEN=\"{token}\"\nTELEGRAM_HOME_CHANNEL={chat}\n"
                    "OTHER_KEY=ignored\n")
    return path


def ok_body(message_id: int) -> bytes:
    return json.dumps({"ok": True, "result": {"message_id": message_id, "chat": {"id": int(CHAT)}}}).encode()


class FakeTelegram:
    """Injected HTTP transport ``(url, payload, timeout) -> (status, body)``. Scripted responses (a tuple or an
    exception instance) are consumed first; then every call succeeds with increasing message ids."""

    def __init__(self, responses=None, on_call=None, first_id=100):
        self.calls: list[dict] = []
        self.responses = list(responses or [])
        self.on_call = on_call
        self.next_id = first_id

    def __call__(self, url, payload, timeout):
        self.calls.append({"url": url, "payload": dict(payload), "timeout": timeout})
        if self.on_call:
            self.on_call(url, payload)
        if self.responses:
            r = self.responses.pop(0)
            if isinstance(r, BaseException):
                raise r
            return r
        self.next_id += 1
        return 200, ok_body(self.next_id)

    def texts(self) -> list[str]:
        return [c["payload"]["text"] for c in self.calls]


class Boom:
    """A transport that must never be reached."""

    def __init__(self):
        self.calls = []

    def __call__(self, url, payload, timeout):  # pragma: no cover - reaching it is the failure
        self.calls.append(payload)
        raise AssertionError("sendMessage must not be reached")
