"""``imsg`` Hermes gateway platform adapter (plugin path, ``ctx.register_platform``; no core edits).

Transport: one supervised ``imsg rpc`` child per connected profile (stdin/stdout JSON-RPC; no TCP port, no listener,
no daemon, no dylib injection, no private Messages API, SIP untouched). Inbound uses ``watch.subscribe`` on exactly
the bound chat rowid and participant, starting at the CURRENT TAIL (never history) and dropping anything older than
the adapter start; every message is classified by :mod:`imsgcore.inbound` (bound chat/service/sender, durable
first-seen dedup BEFORE dispatch, reply target must be a GUID this profile registered) and only then handed to the
gateway through ``self.handle_message`` (the gateway's native ``pre_gateway_dispatch`` hooks, auth and session
routing follow). Under an ``any;-;`` binding a dispatch additionally needs a read-only ``message.send_status`` proof
that the inbound row is iMessage (fail closed). Outbound ``send`` (the profile's chat replies) goes through
:mod:`imsgcore.outbound`: bound chat only, by handle with the service forced to iMessage, exact uppercase prefix,
durable journal, one attempt, owned-GUID registration, never a retry; a non-iMessage row trips the durable service
stop, which refuses every later send.

Tapbacks (0.2.0, Ruby Phase A): the watch includes reactions. A tapback that :mod:`imsgcore.inbound` binds to a GUID
this profile owns in the bound chat (``reaction`` decision; under ``any;-;`` after the same read-only service proof as
a dispatch) is forwarded ONLY as a normalized ``gateway_platform_event`` envelope (``imsg`` / ``reaction``:
``chat_id``, ``message_id`` = the owned target GUID, ``reaction_type``, ``is_add``; no text) through the gateway's own
auth boundary (``_platform_event_handler``). It never reaches ``handle_message``: no chat turn, reply, consent or
command can come from a tapback.

Logs carry fixed reason codes and counts only: never a body, handle or chat GUID.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from gateway.config import Platform
from gateway.platforms.base import BasePlatformAdapter, SendResult
from gateway.platforms.event import MessageEvent, MessageType

from .imsgcore import config as icfg
from .imsgcore import inbound, ledger, outbound

logger = logging.getLogger(__name__)
PLATFORM = "imsg"
WATCH_DEBOUNCE_MS = 500
STATUS_TIMEOUT_S = 10.0


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _code(raw: str) -> str:
    """A hook's drop code for a counter key and a log line: [A-Za-z0-9_:] only, at most 60 characters."""
    return re.sub(r"[^A-Za-z0-9_:]", "_", raw)[:60]


def _profile_home() -> Path:
    from hermes_constants import get_hermes_home
    return Path(get_hermes_home())


def _binding_path(config) -> tuple[Path, Path]:
    home = _profile_home()
    extra = getattr(config, "extra", None) or {}
    raw = extra.get("binding")
    return home, (Path(raw) if isinstance(raw, str) and Path(raw).is_absolute() else home / icfg.CONFIG_NAME)


def load_binding(config) -> icfg.ImsgConfig:
    """The bound chat for the profile this adapter runs in. Ownership is the profile's own name: a binding whose
    ``owner`` is another profile is refused (no profile can receive or send as another)."""
    home, path = _binding_path(config)
    doc = json.loads(path.read_text())
    cfg = icfg.parse(doc, profile_home=home)
    if cfg.owner != home.name:
        raise icfg.ConfigError("binding owner is not this profile")
    return cfg


class ImsgAdapter(BasePlatformAdapter):
    serial_receive_loop = True
    MAX_MESSAGE_LENGTH = 4000

    def __init__(self, config, **kwargs):
        super().__init__(config=config, platform=Platform(PLATFORM))
        self._cfg: Optional[icfg.ImsgConfig] = None
        self._proc: Optional[asyncio.subprocess.Process] = None
        self._reader_task: Optional[asyncio.Task] = None
        self._inbox_task: Optional[asyncio.Task] = None
        self._inbox: Optional[asyncio.Queue] = None
        self._pending: dict[int, asyncio.Future] = {}
        self._next_id = 0
        self._started_at: Optional[datetime] = None
        self._conn = None
        self.counters: dict[str, int] = {}

    @property
    def name(self) -> str:
        return "iMessage (imsg)"

    def _count(self, key: str) -> None:
        self.counters[key] = self.counters.get(key, 0) + 1

    # ---------- lifecycle ----------

    async def connect(self, *, is_reconnect: bool = False) -> bool:
        try:
            self._cfg = load_binding(self.config)
        except Exception as exc:  # noqa: BLE001 — never echo the binding contents
            self._set_fatal_error("config_invalid", f"imsg binding invalid: {type(exc).__name__}", retryable=False)
            return False
        if not self._cfg.enabled:
            self._set_fatal_error("disabled", "imsg binding disabled", retryable=False)
            return False
        if not self._acquire_platform_lock(PLATFORM, f"{self._cfg.owner}:{self._cfg.chat_rowid}",
                                           "imsg binding"):
            return False
        self._conn = ledger.open_ledger(self._cfg.ledger)
        argv = [self._cfg.imsg_bin, "rpc"] + (["--db", self._cfg.db] if self._cfg.db else [])
        try:
            self._proc = await asyncio.create_subprocess_exec(
                *argv, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL, limit=4 * 1024 * 1024)
        except OSError as exc:
            self._set_fatal_error("imsg_unavailable", f"imsg not startable: {type(exc).__name__}", retryable=True)
            return False
        # Events are handled in order by one consumer task, so a handler's own read-only RPC (inbound service proof,
        # outgoing adoption) is answered by the reader instead of waiting on it.
        self._inbox = asyncio.Queue()
        self._inbox_task = asyncio.create_task(self._consume())
        self._reader_task = asyncio.create_task(self._read_loop())
        self._started_at = _now()
        try:
            # since_rowid omitted = current tail: history is never replayed as new input
            await self._request("watch.subscribe", {
                "chat_id": self._cfg.chat_rowid, "participants": [self._cfg.allowed_sender],
                "attachments": False, "include_reactions": True, "debounce_ms": WATCH_DEBOUNCE_MS},
                timeout=30.0)
        except Exception as exc:  # noqa: BLE001
            await self.disconnect()
            self._set_fatal_error("watch_failed", f"imsg watch failed: {type(exc).__name__}", retryable=True)
            return False
        self._mark_connected()
        self._wire_plugin_handlers(None)
        logger.info("imsg: connected (owner=%s plain_owner=%s)", self._cfg.owner, self._cfg.plain_owner)
        return True

    async def disconnect(self) -> None:
        try:
            self._release_platform_lock()
        except Exception:  # noqa: BLE001
            pass
        self._mark_disconnected()
        proc, self._proc = self._proc, None
        if proc is not None and proc.returncode is None:
            try:
                proc.stdin.close()
                await asyncio.wait_for(proc.wait(), timeout=15)
            except Exception:  # noqa: BLE001
                proc.kill()
        for attr in ("_reader_task", "_inbox_task"):
            task = getattr(self, attr)
            if task is not None:
                task.cancel()
                try:
                    await task
                except BaseException:  # noqa: BLE001
                    pass
                setattr(self, attr, None)
        for fut in self._pending.values():
            if not fut.done():
                fut.set_exception(ConnectionError("closed"))
        self._pending.clear()
        if self._conn is not None:
            self._conn.close()
            self._conn = None

    # ---------- rpc plumbing ----------

    async def _request(self, method: str, params: dict, timeout: float):
        if self._proc is None or self._proc.stdin is None:
            raise ConnectionError("imsg not running")
        self._next_id += 1
        rid = self._next_id
        fut = asyncio.get_running_loop().create_future()
        self._pending[rid] = fut
        self._proc.stdin.write((json.dumps({"jsonrpc": "2.0", "id": rid, "method": method, "params": params})
                                + "\n").encode())
        await self._proc.stdin.drain()
        try:
            return await asyncio.wait_for(fut, timeout)
        finally:
            self._pending.pop(rid, None)

    async def _read_loop(self) -> None:
        assert self._proc is not None and self._proc.stdout is not None
        while True:
            line = await self._proc.stdout.readline()
            if not line:
                break
            try:
                doc = json.loads(line)
            except ValueError:
                self._count("bad_line")
                continue
            if not isinstance(doc, dict):
                continue
            if "id" in doc and doc.get("id") in self._pending:
                fut = self._pending[doc["id"]]
                if not fut.done():
                    if "error" in doc:
                        fut.set_exception(RuntimeError("rpc_error"))
                    else:
                        fut.set_result(doc.get("result"))
                continue
            method = doc.get("method")
            if method == "message":
                params = doc.get("params") if isinstance(doc.get("params"), dict) else {}
                if self._inbox is not None:
                    self._inbox.put_nowait(params.get("message"))
            elif method in ("watch.overflow", "watch.error"):
                self._count(method)
                logger.warning("imsg: watch ended (%s); reconnect starts at the tail", method)
                break
        if self._running_flag():
            self._set_fatal_error("watch_ended", "imsg watch stream ended", retryable=True)

    async def _consume(self) -> None:
        assert self._inbox is not None
        while True:
            msg = await self._inbox.get()
            try:
                await self._on_message(msg)
            except Exception as exc:  # noqa: BLE001 — one bad event never stops the stream
                self._count("handler_error")
                logger.warning("imsg: event not handled: %s", type(exc).__name__)

    def _send_retry_is_final(self, result) -> bool:
        """Every failed iMessage send is final: a retry or Hermes core's plain-text fallback would be a second
        iMessage after one that may already have arrived (``imsg_unconfirmed``) or a send the stop refuses."""
        return True

    def _running_flag(self) -> bool:
        return self._proc is not None

    # ---------- inbound ----------

    async def _on_message(self, msg) -> None:
        cfg = self._cfg
        if cfg is None or self._conn is None or self._started_at is None:
            return
        proof = inbound.needs_service_proof(cfg)
        d = inbound.classify(msg, cfg, self._conn, started_at=self._started_at, now=_now(), record=not proof)
        self._count(d.action if d.action != "drop" else f"drop:{d.reason}")
        if d.action == "outgoing":
            await self._adopt(d)
            return
        if proof and d.recordable and d.action not in ("dispatch", "reaction"):
            inbound.record_seen(self._conn, cfg, _now(), d)
        if d.action not in ("dispatch", "reaction"):
            return
        if proof:
            try:
                status = await self._request("message.send_status", {"guid": d.guid}, timeout=STATUS_TIMEOUT_S)
            except Exception:  # noqa: BLE001 — no proof, no dispatch
                status = None
            why = inbound.service_verdict(status)
            if why == "service_unknown":
                # not recorded as seen and the cursor does not move: a replay can still deliver it (fail closed now)
                self._count(f"drop:{why}")
                logger.info("imsg: inbound dropped (%s)", why)
                return
            if why != "ok":
                inbound.record_seen(self._conn, cfg, _now(), inbound.Decision("drop", why, d.guid, d.rowid))
                self._count(f"drop:{why}")
                logger.info("imsg: inbound dropped (%s)", why)
                return
            d = inbound.record_seen(self._conn, cfg, _now(), d)
            if d.action not in ("dispatch", "reaction"):
                self._count(f"drop:{d.reason}")
                return
        if d.action == "reaction":
            await self._forward_reaction(d)
            return
        source = self.build_source(chat_id=cfg.chat_guid, chat_name="iMessage", chat_type="dm",
                                   user_id=cfg.allowed_sender, user_name="user", message_id=d.guid)
        event = MessageEvent(text=d.text or "", message_type=MessageType.TEXT, source=source, message_id=d.guid,
                             reply_to_message_id=d.reply_to, reply_to_is_own_message=d.reply_to is not None,
                             timestamp=datetime.now())
        try:
            await self.handle_message(event)
        finally:
            ledger.mark_inbound(self._conn, d.guid, "dispatched")

    async def _forward_reaction(self, d) -> None:
        """An owned tapback -> one ``gateway_platform_event`` (the gateway authorizes the source, then plugin hooks
        observe it). Never ``handle_message``. No handler wired -> nothing (fail closed).
        The payload carries an ``ack`` dict the owner's hook fills with ``result`` (``labelled`` or a drop code): only
        a written label counts as ``reaction_forwarded``; anything else is ``reaction_dropped:<code>`` (``unreported``
        when no hook answered, e.g. the gateway refused the source or no hook is loaded)."""
        cfg, handler = self._cfg, getattr(self, "_platform_event_handler", None)
        try:
            if handler is None or cfg is None:
                self._count("reaction_unrouted")
                return
            source = self.build_source(chat_id=cfg.chat_guid, chat_name="iMessage", chat_type="dm",
                                       user_id=cfg.allowed_sender, user_name="user", message_id=d.guid)
            ack: dict = {}
            event = {"platform": PLATFORM, "event_type": "reaction",
                     "payload": {"chat_id": cfg.chat_guid, "message_id": d.reaction_to,
                                 "reaction_type": d.reaction_type, "is_add": d.reaction_add, "ack": ack}}
            await handler(event, source)
            result = ack.get("result")
            if result == "labelled":
                self._count("reaction_forwarded")
            else:
                code = _code(result) if isinstance(result, str) and result else "unreported"
                self._count(f"reaction_dropped:{code}")
                logger.info("imsg: reaction not labelled (code=%s)", code)
        except Exception as exc:  # noqa: BLE001 — an observer event never stops the stream
            self._count("reaction_error")
            logger.warning("imsg: reaction not forwarded (code=reaction_error:%s)", type(exc).__name__)
        finally:
            if self._conn is not None:
                ledger.mark_inbound(self._conn, d.guid, "observed")

    async def _adopt(self, d) -> None:
        """Our own outgoing row: may late-confirm exactly one unconfirmed intent (read-only status check)."""
        if not d.text or self._conn is None or self._cfg is None:
            return
        dig = ledger.digest(self._cfg.owner, self._cfg.chat_guid, d.text)
        if not any(r["digest"] == dig for r in ledger.pending_unconfirmed(
                self._conn, self._cfg.owner, self._cfg.chat_guid, _now(), self._cfg.reconcile_window_s)):
            return
        try:
            status = await self._request("message.send_status", {"guid": d.guid}, timeout=STATUS_TIMEOUT_S)
        except Exception:  # noqa: BLE001
            return
        if inbound.adopt_outgoing(self._cfg, self._conn, guid=d.guid, text=d.text, status=status, now=_now()):
            self._count("late_confirmed")

    # ---------- outbound (the profile's chat replies) ----------

    async def send(self, chat_id: str, content: str, reply_to: Optional[str] = None,
                   metadata: Optional[dict[str, Any]] = None) -> SendResult:
        cfg = self._cfg
        if cfg is None:
            return SendResult(success=False, error="not_connected", retryable=False)
        if str(chat_id) != cfg.chat_guid:
            self._count("refused:recipient")
            return SendResult(success=False, error="recipient_not_bound", retryable=False)
        text = str(content or "").strip()
        if not text:
            return SendResult(success=False, error="empty", retryable=False)
        out = await asyncio.to_thread(outbound.send, cfg, text[: self.MAX_MESSAGE_LENGTH], now=_now(),
                                      correlation="chat")
        self._count(f"send:{out.state}")
        if out.confirmed:
            return SendResult(success=True, message_id=out.message_id)
        return SendResult(success=False, error=f"imsg_{out.state}", retryable=False)

    async def send_typing(self, chat_id: str, metadata=None) -> None:
        return None   # typing needs the injected bridge (SIP off); intentionally unsupported

    async def get_chat_info(self, chat_id: str) -> dict[str, Any]:
        return {"name": "iMessage", "type": "dm", "chat_id": chat_id}


# ---------- registration ----------

def check_requirements() -> bool:
    """Passive: a binding exists for this profile (never installs anything)."""
    try:
        return (_profile_home() / icfg.CONFIG_NAME).exists()
    except Exception:  # noqa: BLE001
        return False


def validate_config(config) -> bool:
    try:
        return load_binding(config).enabled
    except Exception:  # noqa: BLE001
        return False


def register(ctx) -> None:
    ctx.register_platform(
        name=PLATFORM,
        label="iMessage (imsg)",
        adapter_factory=ImsgAdapter,
        check_fn=check_requirements,
        validate_config=validate_config,
        required_env=[],
        install_hint="Requires the imsg CLI (brew install steipete/tap/imsg) with Full Disk Access; SIP stays on.",
        allowed_users_env="IMSG_ALLOWED_USERS",
        emoji="💬",
        pii_safe=True,
        max_message_length=ImsgAdapter.MAX_MESSAGE_LENGTH,
        platform_hint=("You are chatting over iMessage. Plain text only; keep replies short. Every message you send "
                       "is prefixed with your name by code."),
    )
