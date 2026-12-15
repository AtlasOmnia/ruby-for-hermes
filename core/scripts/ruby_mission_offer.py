"""Trusted local CLI for mission actions (Beta 5 W2 reply lane). Prepares and delivers exact offers; never approves.

    python ruby_mission_offer.py --data-dir ABS enroll --chat-id ID --user-id ID [--user-id ID] --lane LANE
                                                       [--lane LANE] [--profile NAME]
    python ruby_mission_offer.py --data-dir ABS propose --mission ID --input ABS_PLAN_FILE
    python ruby_mission_offer.py --data-dir ABS propose --mission ID      (legacy: the plan on the terminal's stdin)
    python ruby_mission_offer.py --data-dir ABS deliver --offer OID
    python ruby_mission_offer.py --data-dir ABS undo --request RID         (separate undo offer, then delivery)
    python ruby_mission_offer.py --data-dir ABS status | sync

``enroll``, ``propose`` and ``undo`` need an interactive local human challenge (a terminal; the printed code typed
back). Approval itself only ever comes from the enrolled user's authenticated Telegram reply ``approve <code>`` to the
delivered message (``ruby.mission_bridge.on_reply``): this CLI cannot approve, publish a grant or hold a token.
Output: one JSON object on stdout; exit 0 on success, 1 on a refusal, 2 on bad usage. Content-free.

``propose --input FILE`` (preferred: the terminal stays free for the challenge) reads the plan
``{"action_type", "tasks", "evidence_sources"}`` from an absolute path naming an owner-only (POSIX 0600, no macOS
extended ACL, Windows owner + DACL), single-link regular file, opened without following links and checked on the
open descriptor, at most 64 KiB of strict UTF-8 JSON (no duplicate keys, no NaN / Infinity). The plan is validated,
printed on the terminal for review (escaped, with its sha256) and only then is the challenge asked, naming that
digest. Refusals: ``input_unsafe`` (``reason``: a permissions code), ``input_too_large``, ``input_invalid``.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import secrets
import stat
import sys
from datetime import datetime, timezone
from pathlib import Path

_HERE = Path(__file__).resolve().parent
for _candidate in (_HERE, _HERE.parent):            # installed layout (package beside the script), then the checkout
    if (_candidate / "ruby" / "mission_bridge.py").is_file():
        sys.path.insert(0, str(_candidate))
        break

from ruby import mission_bridge as bridge  # noqa: E402

MAX_STDIN = 64 * 1024
PLAN_KEYS = frozenset({"action_type", "tasks", "evidence_sources"})


class InputRefused(Exception):
    def __init__(self, code: str, reason: str | None = None):
        super().__init__(code)
        self.code, self.reason = code, reason


def _no_constant(name):
    raise ValueError("non-finite number")


def _pairs(items):
    out = {}
    for key, value in items:
        if key in out:
            raise ValueError("duplicate key")
        out[key] = value
    return out


def parse_plan(raw: bytes) -> dict:
    """Strict plan JSON: UTF-8, one object, exactly the plan keys, no duplicate keys, no NaN / Infinity."""
    try:
        plan = json.loads(raw.decode("utf-8"), object_pairs_hook=_pairs, parse_constant=_no_constant)
    except (UnicodeDecodeError, ValueError):
        raise InputRefused("input_invalid") from None
    if not isinstance(plan, dict) or set(plan) != PLAN_KEYS:
        raise InputRefused("input_invalid")
    return plan


def read_plan_file(path_text: str) -> dict:
    """The plan from an absolute, owner-only, single-link regular file (see module docstring). Never follows a link,
    never blocks on a FIFO or device, never repairs permissions."""
    from ruby import win_io
    from ruby.missions import permissions
    path = Path(path_text)
    if not path.is_absolute():
        raise InputRefused("input_unsafe", "relative_path")
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        raise InputRefused("input_unsafe", "missing") from None
    except OSError:
        raise InputRefused("input_unsafe", "unverifiable") from None
    if win_io.is_link_stat(st):
        raise InputRefused("input_unsafe", "unsafe_link")
    if not stat.S_ISREG(st.st_mode):
        raise InputRefused("input_unsafe", "unsafe_type")
    flags = os.O_RDONLY if os.name == "nt" else os.O_RDONLY | os.O_NONBLOCK | getattr(os, "O_NOCTTY", 0)
    try:
        fd = win_io.open_file(path, flags)
    except OSError:
        raise InputRefused("input_unsafe", "unsafe_link") from None
    try:
        try:
            opened = permissions.check_fd(fd, private=True)      # owner, mode / ACL / DACL, one hard link
        except permissions.UnsafeStorage as exc:
            raise InputRefused("input_unsafe", exc.code) from None
        if not stat.S_ISREG(opened.st_mode) or not os.path.samestat(st, opened) or not win_io.same_file(fd, path):
            raise InputRefused("input_unsafe", "unsafe_link")      # swapped between lstat and open
        chunks, left = [], MAX_STDIN + 1
        while left > 0:
            chunk = os.read(fd, min(65536, left))
            if not chunk:
                break
            chunks.append(chunk)
            left -= len(chunk)
    finally:
        os.close(fd)
    raw = b"".join(chunks)
    if len(raw) > MAX_STDIN:
        raise InputRefused("input_too_large")
    return parse_plan(raw)


def plan_digest(plan: dict) -> str:
    canonical = json.dumps(plan, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)
    return hashlib.sha256(canonical.encode("ascii")).hexdigest()


def validate_plan(plan: dict, now) -> None:
    """The issuer's own act checks, run before anything is shown (nothing is stored)."""
    from ruby.hands import authority, protocol
    try:
        sources = authority.clean_sources(plan["evidence_sources"])
        if sources is None or not isinstance(plan["action_type"], str) or protocol.never_reason(plan["action_type"]):
            raise ValueError("plan")
        protocol.build_mission_request(plan["action_type"], plan["tasks"], request_id="msn_" + "0" * 32,
                                       binding_id="b" + "0" * 32, origin_lane="personal", now=now,
                                       evidence_sources=sources, ttl_s=3600)
    except (protocol.ProtocolError, TypeError, ValueError, KeyError):
        raise InputRefused("input_invalid") from None


def review_text(mission_id: str, plan: dict, digest: str) -> str:
    """The exact plan for local review on the terminal; every value JSON-escaped (no terminal control sequence)."""
    def q(value):
        return json.dumps(value, ensure_ascii=True, sort_keys=True)
    lines = ["Mission action plan for local review (nothing is approved here; only the enrolled user's Telegram",
             "reply 'approve <code>' to the delivered offer can approve it):",
             f"  mission:  {q(mission_id)}", f"  action:   {q(plan['action_type'])}",
             f"  tasks:    {len(plan['tasks'])}"]
    for i, task in enumerate(plan["tasks"], 1):
        lines.append(f"    {i}. " + " ".join(f"{k}={q(task[k])}" for k in sorted(task)))
    lines += [f"  evidence: {q(plan['evidence_sources'])}", f"  plan sha256: {digest}", ""]
    return "\n".join(lines)


def tty_challenge(action: str) -> bool:
    """Print a one-time code on the controlling terminal and require it typed back. No terminal = refused."""
    if not (sys.stdin.isatty() and sys.stderr.isatty()):
        return False
    code = secrets.token_hex(3).upper()
    sys.stderr.write(f"Local confirmation for '{action}': type {code} and press Enter: ")
    sys.stderr.flush()
    typed = sys.stdin.readline().strip().upper()
    return secrets.compare_digest(typed.encode(), code.encode())


def _emit(doc: dict, code: int) -> int:
    sys.stdout.write(json.dumps(doc, sort_keys=True) + "\n")
    return code


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="ruby_mission_offer.py", add_help=True)
    p.add_argument("--data-dir", required=True)
    sub = p.add_subparsers(dest="cmd", required=True)
    e = sub.add_parser("enroll")
    e.add_argument("--chat-id", required=True)
    e.add_argument("--user-id", action="append", required=True)
    e.add_argument("--lane", action="append", required=True)
    e.add_argument("--profile", default="ruby")
    pr = sub.add_parser("propose")
    pr.add_argument("--mission", required=True)
    pr.add_argument("--input", default=None)
    sub.add_parser("deliver").add_argument("--offer", required=True)
    sub.add_parser("undo").add_argument("--request", required=True)
    sub.add_parser("status")
    sub.add_parser("sync")
    return p


def main(argv=None, *, challenge=None, transport=None, now=None, stdin=None, stderr=None) -> int:
    try:
        args = _parser().parse_args(argv)
    except SystemExit:
        return 2
    data = Path(args.data_dir)
    if not data.is_absolute() or data.is_symlink() or not data.is_dir():
        return _emit({"ok": False, "code": "unsafe_path"}, 2)
    now = now or datetime.now(timezone.utc)
    challenge = challenge or tty_challenge
    action, plan = args.cmd, None
    if args.cmd == "propose" and args.input is not None:
        try:                                          # read, validate and show the plan BEFORE the challenge
            plan = read_plan_file(args.input)
            validate_plan(plan, now)
        except InputRefused as exc:
            return _emit({"ok": False, "code": exc.code, **({"reason": exc.reason} if exc.reason else {})}, 2)
        digest = plan_digest(plan)
        err = stderr or sys.stderr
        err.write(review_text(args.mission, plan, digest))
        err.flush()
        action = f"propose {digest[:12]}"
    if args.cmd in ("enroll", "propose", "undo") and challenge(action) is not True:
        return _emit({"ok": False, "code": "local_challenge_failed"}, 1)
    try:
        if args.cmd == "enroll":
            out = bridge.enroll(data, profile=args.profile, lanes=args.lane,
                                authorized=[{"chat_id": args.chat_id, "user_ids": args.user_id}], now=now)
        elif args.cmd == "propose":
            if plan is None:                          # legacy: the plan typed / pasted after the challenge
                raw = (stdin or sys.stdin).read(MAX_STDIN + 1)
                if len(raw) > MAX_STDIN:
                    return _emit({"ok": False, "code": "input_too_large"}, 2)
                try:
                    plan = json.loads(raw)
                except ValueError:
                    return _emit({"ok": False, "code": "input_invalid"}, 2)
                if not isinstance(plan, dict) or set(plan) != PLAN_KEYS:
                    return _emit({"ok": False, "code": "input_invalid"}, 2)
            view = bridge.propose(data, mission_id=args.mission, action_type=plan["action_type"],
                                  tasks=plan["tasks"], evidence_sources=plan["evidence_sources"], now=now)
            out = {"ok": True, "offer": view}
        elif args.cmd == "deliver":
            out = bridge.deliver(data, args.offer, now=now, transport=transport)
        elif args.cmd == "undo":
            view = bridge.propose_undo(data, request_id=args.request, now=now)
            sent = bridge.deliver(data, view["offer_id"], now=now, transport=transport)
            out = {"ok": bool(sent.get("ok")), "offer": view, "delivery": sent}
        elif args.cmd == "status":
            out = bridge.status(data, now=now)
        else:
            out = bridge.sync(data, now=now)
    except bridge.BridgeError as exc:
        return _emit({"ok": False, "code": exc.code}, 1)
    return _emit(out, 0 if out.get("ok") else 1)


if __name__ == "__main__":
    os.umask(0o077)
    sys.exit(main())
