"""#43: Ruby Controls setup for speaking through the user's main assistant (``ruby-relay-assistant/v1`` addendum).

The user picks the assistant (a Hermes profile on this computer) and its private chat from lists by name, installs
the ``ruby_relay`` plugin there in one explicit step, sends one test message and replies to it in that chat (which
confirms the person), then turns the relay on. Before it is turned on, Ruby records the user's earlier way of
getting messages; turning it off names that way and, after a confirmation, restores exactly it (a way the user had
turned off, or one that changed meanwhile, is never brought back: Ruby holds instead). Nothing is written to another
profile except by the install / uninstall step. Work and local-only items never go through the relay.

Round 2: approvals through the assistant are a separate, confirmed choice (``{op: approvals, on}``, off by default):
it adds one entry to ``ruby-hands``' ``hands.json`` ``grant_source`` that names only this relay's chat and person
pointers (never another chat's ids, never a widened entry) and records the choice in the relay ledger; turning it
off, or turning the relay off, removes exactly that entry again. Every other ``hands.json`` key and entry keeps its
value (one entry left is written back in the single-entry form).
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
from datetime import datetime
from pathlib import Path

from . import host_relay, paths, relay_assistant

CONTRACT = "ruby-relay-assistant/v1"
PLUGIN = "ruby_relay"
PLUGIN_FILES = ("__init__.py", "plugin.yaml")
# Only where the plugin can prove the chat is private from the service itself and send with one attempt (Matrix: only
# an unencrypted room, refused by the plugin otherwise). Other platforms are not offered (and the plugin refuses them).
PLATFORMS = ("telegram", "discord", "matrix")
_PROFILE = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}")
_CHAT = re.compile(r"[0-9a-f]{64}")
_CODE = re.compile(r"[0-9a-f]{12}")
DISCONNECTED = "messages-disconnected"
LABELS = {"telegram": "Ruby's own Telegram chat", "imessage": "iMessage",
          "none": "No messages from Ruby (nothing was set up or you had turned them off)",
          "unknown": "No messages from Ruby (the earlier way was not recorded)"}


class SetupError(ValueError):
    """A refusal whose single argument is a fixed ``relay:*`` code."""


def _root(data) -> Path:
    home = paths.profile_home(Path(data))
    return home.parent.parent if home.parent.name == "profiles" else home


def _real_dir(p: Path) -> bool:
    return p.is_dir() and not p.is_symlink()


def _profiles(data) -> dict[str, Path]:
    """The other Hermes profiles on this computer: ``default`` (the root home) and ``profiles/<name>``, never Ruby's."""
    root = _root(data)
    out = {}
    if (root / "config.yaml").is_file():
        out["default"] = root
    base = root / "profiles"
    if _real_dir(base):
        for p in sorted(base.iterdir()):
            if p.name != "ruby" and _PROFILE.fullmatch(p.name) and _real_dir(p) and (p / "config.yaml").is_file():
                out[p.name] = p
    return out


def _source() -> Path:
    return Path(__file__).resolve().parents[1] / "plugins" / PLUGIN


def _plugin_state(home: Path) -> str:
    """``absent`` | ``outdated`` | ``installed`` (files only) | ``enabled`` (on that profile's plugins.enabled)."""
    dst = home / "plugins" / PLUGIN
    if not _real_dir(dst):
        return "absent"
    for name in PLUGIN_FILES:
        f = dst / name
        if not f.is_file() or f.is_symlink() or f.read_bytes() != (_source() / name).read_bytes():
            return "outdated"
    try:
        from .yamlcompat import safe_load
        doc = safe_load((home / "config.yaml").read_text(encoding="utf-8")) or {}
        plugins = doc.get("plugins") if isinstance(doc, dict) else None
        enabled = plugins.get("enabled") if isinstance(plugins, dict) else None
        disabled = plugins.get("disabled") if isinstance(plugins, dict) else None
        on = isinstance(enabled, list) and PLUGIN in enabled and not (isinstance(disabled, list) and PLUGIN in disabled)
    except Exception:  # noqa: BLE001 — an unreadable config enables nothing
        on = False
    return "enabled" if on else "installed"


def _chats(home: Path) -> list[dict]:
    """That profile's private chats by name (its Hermes channel directory), each as an opaque digest."""
    try:
        doc = json.loads((home / "channel_directory.json").read_text(encoding="utf-8-sig"))
        platforms = doc.get("platforms") if isinstance(doc, dict) else None
    except (OSError, ValueError):
        return []
    out = []
    for platform in PLATFORMS:
        for e in (platforms or {}).get(platform) or []:
            if (isinstance(e, dict) and e.get("type") == "dm" and not e.get("thread_id") and isinstance(e.get("id"), str)
                    and e["id"]):
                out.append({"platform": platform, "chat": relay_assistant.chat_digest(platform, e["id"]),
                            "name": relay_assistant._name(e.get("name")) or "Private chat"})
    return out


def _way(data):
    """The way Ruby's messages go right now without any relay: ``(kind, fingerprint)``."""
    from . import sender
    d = Path(data)
    if os.path.lexists(d / DISCONNECTED):
        return "none", "held"
    try:
        creds = sender.load_credentials(paths.profile_home(d))
    except Exception:  # noqa: BLE001 — nothing usable: no messages
        return "none", "no_credentials"
    if creds.channel not in ("telegram", "imessage"):
        return "none", "other"
    bot = str(getattr(creds, "token", "") or "").split(":", 1)[0] if creds.channel == "telegram" else ""
    return creds.channel, hashlib.sha256(json.dumps([creds.channel, str(creds.chat_id), bot]).encode()).hexdigest()


def _code(*parts) -> str:
    return hashlib.sha256(json.dumps(["ruby-relay-assistant", *parts]).encode()).hexdigest()[:12]


def _host_label(profile: str) -> str:
    label = re.sub(r"[^a-z0-9_]", "_", profile)[:24]
    return label if label[:1].isalpha() else ("a" + label)[:24]


def _hermes(home: Path, verb: str) -> tuple[bool, str]:
    """``hermes plugins <verb> ruby_relay`` with ``HERMES_HOME`` = that profile (Hermes' own supported route)."""
    exe = os.environ.get("RUBY_HERMES_BIN")
    if not exe:
        agent = paths.hermes_agent_dir()
        exe = str(agent / "venv" / ("Scripts" if os.name == "nt" else "bin") / ("hermes.exe" if os.name == "nt"
                                                                                 else "hermes"))
    env = {**os.environ, "HERMES_HOME": str(home), "HERMES_DISABLE_LAZY_INSTALLS": "1"}
    env.pop("RUBY_DATA", None)
    try:
        r = subprocess.run([exe, "plugins", verb, PLUGIN], capture_output=True, text=True, env=env,
                           stdin=subprocess.DEVNULL, timeout=120)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return False, type(exc).__name__
    return r.returncode == 0, ""


def status(data, now: datetime) -> dict:
    view = relay_assistant.assistant_view(data, now)
    e = relay_assistant.earlier(data) if view["state"] != "off" else None
    assistants = [{"profile": name, "plugin": _plugin_state(home), "chats": _chats(home)}
                  for name, home in _profiles(data).items()]
    from . import work_channel_setup
    try:
        sel = work_channel_setup.selection(data)
    except Exception:  # noqa: BLE001
        sel = None
    return {"contract": CONTRACT, "assistants": assistants, "pairing": relay_assistant.pairing_view(data),
            "relay": {"state": view["state"], "assistant": view["assistant"], "bound": view["bound"],
                      "profile": view["profile"], "platform": view["platform"], "chat_name": view["chat_name"],
                      "person": view["person"], "texts": view["texts"], "approvals": view["approvals"],
                      "approvals_blocked": _approvals_blocked(data) if view["bound"] else None,
                      "calendar": view["calendar"], "refused": view["refused"], "cleanup": view["cleanup"],
                      "earlier": LABELS[(e or {"kind": "unknown"})["kind"]] if view["state"] != "off" else None},
            "full_text_selected": bool(sel and sel[0] is not None),
            "excluded": "Work and local-only items never go through the assistant."}


def _profile(data, req) -> tuple[str, Path]:
    name = req.get("profile")
    homes = _profiles(data)
    if not isinstance(name, str) or name not in homes:
        raise SetupError("relay:unknown_assistant")
    return name, homes[name]


def install(data, req) -> dict:
    """The explicit install step: copy the plugin into that profile and enable it there (nothing else changes)."""
    name, home = _profile(data, req)
    dst = home / "plugins" / PLUGIN
    if os.path.lexists(dst) and not _real_dir(dst):
        raise SetupError("relay:unsafe_plugin_dir")
    if os.path.lexists(home / "plugins") and not _real_dir(home / "plugins"):
        raise SetupError("relay:unsafe_plugin_dir")
    dst.mkdir(parents=True, exist_ok=True)
    for f in PLUGIN_FILES:
        if os.path.lexists(dst / f) and (dst / f).is_symlink():
            raise SetupError("relay:unsafe_plugin_dir")
        shutil.copyfile(_source() / f, dst / f)
    ok, _ = _hermes(home, "enable")
    return {"installed": True, "enabled": ok, "profile": name, "restart": True}


def uninstall(data, req) -> dict:
    name, home = _profile(data, req)
    view = relay_assistant.assistant_view(data, datetime.now().astimezone())
    if view["state"] != "off" and view["profile"] in ("", name):
        raise SetupError("relay:turn_off_first")
    ok, _ = _hermes(home, "disable")
    dst = home / "plugins" / PLUGIN
    if _real_dir(dst):
        for f in PLUGIN_FILES:
            if (dst / f).is_file() and not (dst / f).is_symlink():
                (dst / f).unlink()
        shutil.rmtree(dst / "__pycache__", ignore_errors=True)
        try:
            dst.rmdir()
        except OSError:
            pass
    return {"removed": not os.path.lexists(dst), "disabled": ok, "profile": name}


def pair(data, req, now: datetime) -> dict:
    name, home = _profile(data, req)
    if _plugin_state(home) != "enabled":
        raise SetupError("relay:plugin_not_enabled")
    chat = next((c for c in _chats(home) if c["chat"] == req.get("chat") and c["platform"] == req.get("platform")),
                None)
    if chat is None:
        raise SetupError("relay:unknown_chat")
    try:
        return {"pairing": relay_assistant.pair(data, profile=name, platform=chat["platform"], chat_sha256=chat["chat"],
                                           chat_name=chat["name"], now=now)}
    except host_relay.RelayError as exc:
        raise SetupError("relay:" + exc.args[0]) from None


def turn_on(data, req, now: datetime) -> dict:
    """Two steps: without ``confirm`` it only names what happens and returns the code; with it the relay starts."""
    from . import provider_setup, work_channel_setup
    p = relay_assistant.paired(data)
    if p is None:
        raise SetupError("relay:not_paired")
    if host_relay.present(data):
        raise SetupError("relay:relay_present")
    if provider_setup.native_file_present(data) or "messages" in provider_setup.load(data):
        raise SetupError("relay:disconnect_other_messages_first")
    sel = work_channel_setup.selection(data)
    if sel is not None and sel[0] is not None:
        raise SetupError("relay:disconnect_full_text_first")
    profile, platform, chat = p
    kind, fp = _way(data)
    code = _code("on", profile, platform, chat, kind, fp)
    if req.get("confirm") is None:
        return {"confirm": code, "earlier": LABELS[kind]}
    if not isinstance(req["confirm"], str) or req["confirm"] != code:
        raise SetupError("relay:confirm_changed")
    relay_assistant.remember_earlier(data, kind=kind, fingerprint=fp, now=now)
    host = _host_label(profile)
    try:
        first = host_relay.enable(data, host=host, platform=platform, target_sha256=chat, now=now)["confirm_relay"]
        res = host_relay.enable(data, host=host, platform=platform, target_sha256=chat, now=now, confirm=first)
        relay_assistant.bind(data, now=now, generation=res["generation"])
    except host_relay.RelayError as exc:
        raise SetupError("relay:" + exc.args[0]) from None
    return {"on": True, "earlier": LABELS[kind]}


# ---------------------------------------------------------------- approvals through the assistant (round 2)

def _hands_doc(data):
    """``(path, raw dict or None when absent)`` of ``ruby-hands``' ``hands.json``; :class:`SetupError` when Hands is
    not installed or the file is not a plain, valid JSON object (it is then never rewritten)."""
    path = relay_assistant.hands_file(data)
    ws = path.parent
    if not _real_dir(ws) or not (ws / "hands-manifest.json").is_file():
        raise SetupError("relay:hands_not_installed")
    if not os.path.lexists(path):
        return path, None
    if path.is_symlink() or not path.is_file() or path.lstat().st_nlink != 1:
        raise SetupError("relay:hands_config_unsafe")
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise SetupError("relay:hands_config_invalid") from None
    if not isinstance(raw, dict) or not _sources_ok(raw.get("grant_source")):
        raise SetupError("relay:hands_config_invalid")
    return path, raw


def _sources_ok(src) -> bool:
    """The executor's own ``grant_source`` shape (``ruby.hands.executor.load_config``), checked before any rewrite."""
    from .hands import authority
    if src is None:
        return True
    items = src if isinstance(src, list) else [src]
    if not items or len(items) > authority.MAX_GRANT_SOURCES:
        return False
    for item in items:
        users = item.get("user_ids") if isinstance(item, dict) else None
        if (not isinstance(item, dict) or set(item) != {"chat_id", "user_ids"} or not authority.id_ok(item["chat_id"])
                or not isinstance(users, list) or not 1 <= len(users) <= 8
                or not all(authority.id_ok(u) and u.startswith("imsg:") == item["chat_id"].startswith("imsg:")
                           for u in users)):
            return False
    return True


def _write_hands(path: Path, raw: dict) -> None:
    """Atomic owner-only replace of ``hands.json`` (every other key unchanged)."""
    from . import win_io
    temp = path.with_name(f".hands.json.{os.getpid()}.relay.tmp")
    fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(json.dumps(raw, indent=1, sort_keys=True) + "\n")
            fh.flush()
            os.fsync(fh.fileno())
        win_io.replace(temp, path)
    finally:
        if temp.exists():
            temp.unlink()


def _with_entry(src, entry):
    items = [] if src is None else (list(src) if isinstance(src, list) else [src])
    return items if entry in items else items + [entry]


def _without_entry(src, entry):
    items = [] if src is None else (list(src) if isinstance(src, list) else [src])
    if entry not in items:
        return src
    left = [x for x in items if x != entry]
    return None if not left else (left[0] if len(left) == 1 else left)


def _approvals_blocked(data) -> str | None:
    """Why approvals through the assistant cannot be turned on now (a fixed code), or None."""
    from .hands import authority
    b = relay_assistant.approvals_binding(data)
    if b is None:
        return "relay:not_bound"
    folder = relay_assistant.unsafe_folder(data)
    if folder is not None:         # the same shared-folder check as calendar setup: nothing is added anywhere
        return "relay:unsafe_folder:" + folder
    try:
        _path, raw = _hands_doc(data)
    except SetupError as exc:
        return exc.args[0]
    items = _with_entry((raw or {}).get("grant_source"), relay_assistant.grant_entry(b))
    return "relay:hands_sources_full" if len(items) > authority.MAX_GRANT_SOURCES else None


def _calendar_addable(data, entry) -> bool:
    """Ruby's own calendar profile is set up for the plan's calendar (``relay_assistant.calendar_config``) and its
    ``grant_sources`` with this entry still pass the executor's own parser (shape and its limit of 8)."""
    from .calendar import authority as cauth
    got = relay_assistant.calendar_config(data)
    if got is None:
        return False
    try:
        cauth.parse_sources(_with_entry(got[1]["grant_sources"], entry))
    except Exception:  # noqa: BLE001 — full or malformed: never rewritten
        return False
    return True


def _calendar_add(data, entry) -> str:
    """One ``grant_sources`` entry for exactly this relay in Ruby's own calendar profile, by that setup's own
    owner-only atomic save (``ruby.calendar.setup.save``), read back. ``added`` | ``failed``; nothing else changes."""
    from .calendar import authority as cauth, setup as csetup
    try:
        got = relay_assistant.calendar_config(data)
        if got is None:
            return "failed"
        path, cfg = got
        if entry not in cfg["grant_sources"]:
            sources = _with_entry(cfg["grant_sources"], entry)
            cauth.parse_sources(sources)
            csetup.save(path, {**cfg, "grant_sources": sources})
        back = relay_assistant.calendar_config(data)
        return "added" if back is not None and entry in back[1]["grant_sources"] else "failed"
    except Exception:  # noqa: BLE001 — Controls shows which part is on
        return "failed"


def _calendar_remove(data, entry) -> bool:
    """Exactly this relay's entry out of Ruby's own calendar profile (True when it is gone, or when that profile is
    not installed). Nothing else is changed; another calendar tool's settings are never read for writing."""
    from .calendar import setup as csetup
    ws = relay_assistant.calendar_workspace(data)
    if not os.path.lexists(ws / "calendar.json"):
        return True
    try:
        got = relay_assistant.calendar_config(data, strict=False)
        if got is None:
            return False                 # present but not Ruby's own readable setup: not known
        path, cfg = got
        if entry in cfg["grant_sources"]:
            csetup.save(path, {**cfg, "grant_sources": [x for x in cfg["grant_sources"] if x != entry]})
        back = relay_assistant.calendar_config(data, strict=False)
        return back is not None and entry not in back[1]["grant_sources"]
    except Exception:  # noqa: BLE001 — Stop approvals can be pressed again
        return False


def approvals(data, req, now: datetime) -> dict:
    """Two steps, like turning on: without ``confirm`` it names what changes and returns the code; with it the
    choice is applied. On: one new ``grant_source`` entry in ``hands.json`` for exactly this relay's chat and person
    (pointers), and, when Ruby's own calendar profile is set up for the plan's calendar, one ``grant_sources`` entry
    there too (the confirmation names it); then the choice in the relay ledger. Off: the choice first (approvals stop
    at once), then exactly those entries are removed. Each part reports on its own; removal can be repeated."""
    on = req.get("on")
    if type(on) is not bool:
        raise SetupError("relay:invalid_request")
    b = relay_assistant.approvals_binding(data)
    if b is None and not on and relay_assistant.cleanup_entries(data):
        return _cleanup(data, req, "approvals")
    if b is None:
        raise SetupError("relay:not_bound")
    entry = relay_assistant.grant_entry(b)
    centry = relay_assistant.calendar_entry(b)
    calendar = on and _calendar_addable(data, centry)
    if on:
        why = _approvals_blocked(data)
        if why:
            raise SetupError(why)
    code = _code("approvals", on, b["generation"], entry, calendar)
    if req.get("confirm") is None:
        return {"confirm": code, "approvals": "on" if on else "off", "calendar": calendar,
                "says": (f"{b['owner_name']} can then approve Ruby's suggested changes from {b['chat_name']} through "
                         f"{b['profile']}, as from Ruby's own chat. Ruby adds one entry for exactly that chat and "
                         "person to ruby-hands" + (", and one to your Ruby calendar profile (ruby-calendar), so day "
                                                   "plans you accept there can add blocks to your Ruby calendar"
                                                   if calendar else "") + "; nothing else changes.") if on else
                        "Approvals through your assistant stop now; Ruby removes its entry from ruby-hands, and from "
                        "your Ruby calendar profile if it is there."}
    if not isinstance(req["confirm"], str) or req["confirm"] != code:
        raise SetupError("relay:confirm_changed")
    if on:
        path, raw = _hands_doc(data)
        raw = dict(raw or {})
        raw["grant_source"] = _with_entry(raw.get("grant_source"), entry)
        _write_hands(path, raw)
        added = _calendar_add(data, centry) if calendar else None
        relay_assistant.set_approvals(data, on=True, now=now)
        return {"approvals": relay_assistant.approvals_view(data),
                **({"calendar": relay_assistant.calendar_view(data), "calendar_entry": added} if calendar else {})}
    relay_assistant.set_approvals(data, on=False, now=now)
    return {"approvals": "off", "hands_entry_removed": _remove_entry(data, entry), **_calendar_removed(data, centry)}


def _cleanup(data, req, op: str) -> dict:
    """Stop approvals (or Turn off) again after a Turn off that left Ruby's own entries behind: removes exactly the
    entries in the cleanup-only record, drops each one confirmed gone, and says what is left. Grants nothing."""
    left = relay_assistant.cleanup_entries(data)
    code = _code("cleanup", op, [[k, e] for k, e in left])
    names = [("ruby-hands" if k == "hands" else "your Ruby calendar profile") for k, _ in left]
    if req.get("confirm") is None:
        return {"confirm": code, "approvals": "off", "calendar": False, "earlier": None, "restores": False,
                "says": "Ruby removes the entry it left in " + " and ".join(names) + "; nothing else changes."}
    if not isinstance(req["confirm"], str) or req["confirm"] != code:
        raise SetupError("relay:confirm_changed")
    out = {}
    for kind, entry in left:
        gone = _remove_entry(data, entry) if kind == "hands" else _calendar_remove(data, entry)
        if gone:
            relay_assistant.drop_cleanup(data, kind, entry)
        out["hands_entry_removed" if kind == "hands" else "calendar_entry_removed"] = gone
    return {**({"off": True, "restored": None} if op == "off" else {"approvals": "off"}), **out,
            "cleanup": sorted({k for k, _ in relay_assistant.cleanup_entries(data)})}


def _calendar_removed(data, entry) -> dict:
    """``{"calendar_entry_removed": bool}`` when Ruby's own calendar profile has settings, else nothing (an answer
    without a calendar profile stays exactly as before)."""
    if not os.path.lexists(relay_assistant.calendar_workspace(data) / "calendar.json"):
        return {}
    return {"calendar_entry_removed": _calendar_remove(data, entry)}


def _remove_entry(data, entry) -> bool:
    """Exactly this relay's entry out of ``hands.json`` (True when it is gone). Nothing else is changed."""
    try:
        path, raw = _hands_doc(data)
    except SetupError as exc:
        return exc.args[0] == "relay:hands_not_installed"     # no Hands: no entry to remove; unreadable: not known
    old = None if raw is None else raw.get("grant_source")
    if old is None or entry not in (old if isinstance(old, list) else [old]):
        return True
    src = _without_entry(old, entry)
    out = {k: v for k, v in raw.items() if k != "grant_source"}
    if src is not None:
        out["grant_source"] = src
    _write_hands(path, out)
    return True


def turn_off(data, req, now: datetime) -> dict:
    """Two steps: without ``confirm`` it names the earlier way; with it the relay is removed (pending messages are
    not sent, taken ones stay unknown) and exactly the earlier way comes back, or Ruby holds."""
    from . import store
    st = host_relay.status(data)
    if st["state"] == "off" and relay_assistant.cleanup_entries(data):
        return _cleanup(data, req, "off")
    if st["state"] == "off":
        raise SetupError("relay:not_set_up")
    e = relay_assistant.earlier(data) or {"kind": "unknown", "fingerprint": ""}
    code = _code("off", st["generation"], e["kind"], e["fingerprint"])
    if req.get("confirm") is None:
        return {"confirm": code, "earlier": LABELS[e["kind"]], "restores": e["kind"] in ("telegram", "imessage")}
    if not isinstance(req["confirm"], str) or req["confirm"] != code:
        raise SetupError("relay:confirm_changed")
    b = relay_assistant.approvals_binding(data)
    removed, cal = True, {}
    if b is not None:          # approvals through the assistant end with it: the choice, then its entries
        relay_assistant.set_approvals(data, on=False, now=now)
        entry, centry = relay_assistant.grant_entry(b), relay_assistant.calendar_entry(b)
        # first a cleanup-only record of exactly Ruby's own entries (kept until each is confirmed removed, so Stop
        # approvals can remove a leftover again after the binding is gone), then the removal
        relay_assistant.keep_cleanup(data, [("hands", entry), ("calendar", centry)], now=now)
        removed = _remove_entry(data, entry)
        cal = _calendar_removed(data, centry)
        if removed:
            relay_assistant.drop_cleanup(data, "hands", entry)
        if cal.get("calendar_entry_removed", True):
            relay_assistant.drop_cleanup(data, "calendar", centry)
    conn = store.open_existing(Path(data))
    try:
        host_relay.disconnect(data, now=now, conn=conn)
    except host_relay.RelayError as exc:
        raise SetupError("relay:" + exc.args[0]) from None
    finally:
        if conn is not None:
            conn.close()
    kind, fp = _way(data)
    restored = e["kind"] if e["kind"] in ("telegram", "imessage") and (kind, fp) == (e["kind"], e["fingerprint"]) \
        else None
    if restored is None and kind in ("telegram", "imessage"):
        # Something else would resume (a way the user had not used before, or a changed chat): hold instead.
        from . import provider_setup
        provider_setup._write_bytes(data, DISCONNECTED, b"held\n")
    relay_assistant.forget_setup(data)
    left = sorted({k for k, _ in relay_assistant.cleanup_entries(data)})
    return {"off": True, "restored": LABELS[restored] if restored else None, "hands_entry_removed": removed, **cal,
            **({"cleanup": left} if left else {})}


def command(data, req, *, now: datetime) -> dict:
    keys = {"status": {"op"}, "install": {"op", "profile"}, "uninstall": {"op", "profile"},
            "pair": {"op", "profile", "platform", "chat"}, "on": {"op"}, "off": {"op"}, "approvals": {"op", "on"}}
    if not isinstance(req, dict) or req.get("op") not in keys:
        raise SetupError("relay:invalid_request")
    op = req["op"]
    if not (keys[op] <= set(req) <= keys[op] | ({"confirm"} if op in ("on", "off", "approvals") else set())):
        raise SetupError("relay:invalid_request")
    if "confirm" in req and not (isinstance(req["confirm"], str) and _CODE.fullmatch(req["confirm"])):
        raise SetupError("relay:invalid_request")
    if op == "status":
        return status(data, now)
    if op == "install":
        return install(data, req)
    if op == "uninstall":
        return uninstall(data, req)
    if op == "pair":
        if not (isinstance(req["chat"], str) and _CHAT.fullmatch(req["chat"])):
            raise SetupError("relay:invalid_request")
        return pair(data, req, now)
    if op == "approvals":
        return approvals(data, req, now)
    return turn_on(data, req, now) if op == "on" else turn_off(data, req, now)
