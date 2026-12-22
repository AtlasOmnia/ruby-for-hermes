"""Mail collector: Apple Mail's ``Envelope Index`` opened strictly read-only, plus local message bodies.

Selects INBOX messages from the last ``since_h`` hours that are unread or flagged. A WAL-mode Envelope Index / Accounts
DB (Mail keeps it live) is read only through the approved observer (``scanner.ObservedConnection``), never opened
in-process; a WAL without its SHM or an unavailable observer is ``store_unavailable``. A record carries the
sender's role (person / automated / list) and domain (never the name or address), subject, received
time, unread/flagged, a ``needs_reply`` heuristic and — per the spec §4 decision of 2026-11-27 — the cleaned
body read from the message's ``.emlx`` file (``mailbody``): capped per message and per snapshot,
attachments by name/type only, ``untrusted_content`` true. The Envelope Index ``summary`` snippet is never
read. Bodies live only in the in-memory snapshot for one tick and are never persisted (the tick stores
counts + coverage only). R6 r4: the one exception is a labelled place value in a WORK-lane body ("Where:", "Location:",
ICS LOCATION ...), which is withheld from every prompt and kept, alone, in the validator's place denylist
(``ruby.validate.remember_body_places``, ``work_places.json``, 30 days). R6 r5: that value is the whole rest of the
labelled line -- in a collected body (line breaks removed) the rest of the body -- withheld whole; at most its first
120 characters are kept (``validate.PLACE_STORE_MAX``), so the kept text can include words that followed the place.

Account -> lane from config (account name or email); unmapped accounts fall to the strict lane. WORK-lane
records keep full content in memory for the local model, carry ``pointer_only=true`` and a ``subject_hash``. Output
policy: until R6 any offer derived from them was pointer text only (S4 validator). Since R6 (owner, 2026-12-04,
confirmed 2026-12-05) WORK-lane mail is no longer held to the pointer template: a
text about it may quote its subject / body, names included (``ruby.validate``); such texts go by iMessage only, never
the Telegram fallback (owner decision 3, ``sender.send_text(imessage_only=True)``).
"""
from __future__ import annotations

import hashlib
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import unquote
from urllib.request import pathname2url

from ..schedule import current_zone, to_utc
from .. import scanner
from . import base, mailbody

SOURCE = "mail"
MAIL_HOME = Path.home() / "Library" / "Mail"
ACCOUNTS_DB = Path.home() / "Library" / "Accounts" / "Accounts4.sqlite"
_AUTOMATED = re.compile(r"^(no-?reply|do-?not-?reply|donotreply|notifications?|alerts?|mailer-daemon|bounces?|"
                        r"news(letter)?|info|support|billing|receipts?|updates?|team|hello|marketing|postmaster)\b",
                        re.I)
_PREFIX = re.compile(r"^\s*((re|fw|fwd|aw|sv)\s*:\s*)+", re.I)
_ASKS = re.compile(r"\?|\b(please|can you|could you|action required|reply|respond|confirm|rsvp|approve|"
                   r"need your|waiting on)\b", re.I)


def connect_ro(path):
    """Open a SQLite file strictly read-only: a WAL store only through the observer, else ``mode=ro`` + ``query_only``."""
    try:
        if scanner.is_wal_store(path):
            return scanner.ObservedConnection(path)
        conn = sqlite3.connect(f"file:{pathname2url(str(path))}?mode=ro", uri=True, timeout=2.0)
        conn.execute("PRAGMA query_only = ON")
        conn.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchall()
    except sqlite3.Error as exc:
        raise base.CollectorError("store_unavailable") from exc
    return conn


def default_index_path(mail_home=None) -> Path:
    root = Path(mail_home).expanduser() if mail_home is not None else Path.home() / "Library" / "Mail"
    best = None
    try:
        for child in root.iterdir():
            n = child.name
            if n.startswith("V") and n[1:].isdigit() and (child / "MailData" / "Envelope Index").exists():
                if best is None or int(n[1:]) > best[0]:
                    best = (int(n[1:]), child)
    except OSError as exc:
        raise base.CollectorError("store_unavailable") from exc
    if best is None:
        raise base.CollectorError("store_unavailable")
    return best[1] / "MailData" / "Envelope Index"


def default_accounts(uuids: list, accounts_db=None) -> dict:
    """Mail account UUID -> {name, email} from the Accounts DB (read-only); unknown -> {}."""
    out: dict = {}
    accounts_path = (Path(accounts_db).expanduser() if accounts_db is not None
                     else Path.home() / "Library" / "Accounts" / "Accounts4.sqlite")
    try:
        conn = connect_ro(accounts_path)
    except base.CollectorError:
        return out
    try:
        marks = ",".join("?" * len(uuids)) or "''"
        for ident, name, user in conn.execute(
                "SELECT a.ZIDENTIFIER, COALESCE(a.ZACCOUNTDESCRIPTION, p.ZACCOUNTDESCRIPTION), "
                "COALESCE(a.ZUSERNAME, p.ZUSERNAME) FROM ZACCOUNT a LEFT JOIN ZACCOUNT p ON p.Z_PK = a.ZPARENTACCOUNT "
                f"WHERE a.ZIDENTIFIER IN ({marks})", list(uuids)):
            if ident:
                out[ident] = {"name": name or "", "email": user or ""}
    except sqlite3.Error:
        pass
    finally:
        conn.close()
    return out


def _parse_url(url):
    if not isinstance(url, str) or "://" not in url:
        return None
    scheme, rest = url.split("://", 1)
    if "/" not in rest:
        return None
    acct, path = rest.split("/", 1)
    return scheme, acct, unquote(path)


def subject_hash(subject: str) -> str:
    norm = " ".join(_PREFIX.sub("", subject or "").split()).casefold()
    return hashlib.sha256(norm.encode()).hexdigest()[:12]


def sender_role(address: str | None, list_id, automated) -> str:
    if list_id:
        return "list"
    local = (address or "").split("@", 1)[0]
    if automated or _AUTOMATED.match(local):
        return "automated"
    return "person"


class EmlxLoader:
    """``loader(rowid, mailbox_url) -> bytes | None``: the message's ``.emlx`` under ``mail_dir`` (V<n>).

    Layout: ``<account>/<box>.mbox[/<sub>.mbox]/<store>/Data/<reversed digits of rowid//1000>/Messages/
    <rowid>[.partial].emlx`` (rowid < 1000: ``Data/Messages``). Read-only, size-capped.
    """

    MAX_BYTES = 5_000_000

    def __init__(self, mail_dir: Path):
        self.mail_dir = Path(mail_dir)

    def __call__(self, rowid: int, mailbox_url: str):
        parsed = _parse_url(mailbox_url)
        if not parsed:
            return None
        _, acct, path = parsed
        mbox = self.mail_dir / acct
        for part in [p for p in path.split("/") if p]:
            mbox = mbox / f"{part}.mbox"
        n = int(rowid)
        sub = "/".join(reversed(str(n // 1000))) if n >= 1000 else ""
        try:
            stores = [d for d in mbox.iterdir() if d.is_dir() and (d / "Data").is_dir()]
        except OSError:
            return None
        if (mbox / "Data").is_dir():
            stores.insert(0, mbox)
        for store in stores:
            msgs = store / "Data" / sub / "Messages" if sub else store / "Data" / "Messages"
            for name in (f"{n}.emlx", f"{n}.partial.emlx"):
                f = msgs / name
                if f.is_file():
                    with open(f, "rb") as fh:
                        return fh.read(self.MAX_BYTES)
        return None


def _body_fields(load_body, rowid, url, budget: dict, bcfg: dict) -> dict:
    out = {"body": None, "body_status": "disabled", "body_truncated": False, "attachments": []}
    if not bcfg.get("enabled", True):
        return out
    if budget["left"] <= 0 or budget["n"] >= int(bcfg.get("max_messages", 50)):
        out["body_status"] = "budget_exhausted"
        return out
    try:
        raw = load_body(rowid, url) if url else None
    except Exception:  # noqa: BLE001 — permission/IO failure is a per-message status
        out["body_status"] = "error"
        return out
    if raw is None:
        out["body_status"] = "unavailable"
        return out
    parsed = mailbody.extract(raw)
    if parsed is None:
        out["body_status"] = "unparseable"
        return out
    text = parsed["text"]
    cap = min(int(bcfg.get("per_message_chars", 2000)), budget["left"])
    out["body_truncated"] = len(text) > cap
    out["body"] = text[:cap]
    out["attachments"] = parsed["attachments"]
    out["body_status"] = "ok"
    budget["left"] -= len(out["body"])
    budget["n"] += 1
    return out


def collect(cfg: dict, now: datetime, *, open_index=None, accounts=None, load_body=None) -> base.Result:
    mail_home = cfg.get("mail_home")
    accounts_db = cfg.get("accounts_db")
    selected_index = None

    def index_path() -> Path:
        nonlocal selected_index
        if selected_index is None:
            selected_index = default_index_path(mail_home)
        return selected_index

    if open_index is None:
        open_index = lambda: connect_ro(index_path())
    if accounts is None:
        accounts = lambda uuids: default_accounts(uuids, accounts_db)
    bcfg = cfg.get("bodies") or {}
    wide = (cfg.get("wider") or {}).get("enabled") is True   # issue #28: the opt-in search in ``mail_wider``

    def body() -> base.Result:
        base.admit(cfg)
        loader = load_body
        if loader is None and bcfg.get("enabled", True):
            try:
                loader = EmlxLoader(index_path().parent.parent)
            except base.CollectorError:
                def loader(rowid, url):
                    raise OSError("mail store unavailable")
        try:
            conn = open_index()
        except (sqlite3.Error, OSError) as exc:
            raise base.CollectorError("store_unavailable") from exc
        try:
            urls, boxes = {}, {}
            for rowid, url in conn.execute("SELECT ROWID, url FROM mailboxes"):
                parsed = _parse_url(url)
                if parsed:
                    urls[rowid] = url
                    if parsed[2].rsplit("/", 1)[-1].casefold() == "inbox":
                        boxes[rowid] = parsed[1]
            if not boxes and not wide:
                return base.Result([], base.coverage(SOURCE, True, None, 0))
            cols = {r[1] for r in conn.execute("PRAGMA table_info(messages)")}
            list_col = "m.list_id_hash" if "list_id_hash" in cols else "NULL"
            auto_col = "m.automated_conversation" if "automated_conversation" in cols else "NULL"
            marks = ",".join("?" * len(boxes))
            since = int(to_utc(now).timestamp() - float(cfg.get("since_h", 24)) * 3600)
            sql = (f"WITH sel(mid, box) AS (SELECT ROWID, mailbox FROM messages WHERE mailbox IN ({marks}) "
                   f"UNION SELECT message_id, mailbox_id FROM labels WHERE mailbox_id IN ({marks})) "
                   f"SELECT m.ROWID, MIN(sel.box), m.mailbox, a.address, m.subject_prefix, s.subject, "
                   f"m.date_received, m.read, m.flagged, {list_col}, {auto_col} FROM sel "
                   "JOIN messages m ON m.ROWID = sel.mid "
                   "LEFT JOIN addresses a ON a.ROWID = m.sender LEFT JOIN subjects s ON s.ROWID = m.subject "
                   "WHERE m.deleted = 0 AND m.date_received >= ? AND (m.read = 0 OR m.flagged = 1) "
                   "GROUP BY m.ROWID ORDER BY m.date_received DESC, m.ROWID DESC LIMIT ?")
            rows = conn.execute(sql, [*boxes, *boxes, since, int(cfg.get("limit", 200))]).fetchall()
            extra, detail = [], None
            if wide:
                from . import mail_wider
                try:
                    section = {**cfg, "wider": mail_wider.parse(cfg["wider"])}
                    heads = loader
                    if load_body is None and isinstance(loader, EmlxLoader):   # headers only
                        heads = EmlxLoader(loader.mail_dir)
                        heads.MAX_BYTES = mail_wider.FILE_BYTES
                    extra, detail = mail_wider.search(conn, section, now, urls=urls, accounts=accounts, load=heads,
                                                      seen={r[0] for r in rows})
                except Exception as exc:  # noqa: BLE001 — reported as not checked; the ordinary mail is kept
                    extra, detail = [], mail_wider.failure(exc)
        finally:
            conn.close()

        info = accounts(sorted(set(boxes.values()))) or {}
        default = cfg.get("unmapped_lane", base.STRICT_LANE)
        fetched = base.stamp(now)
        budget = {"left": int(bcfg.get("total_chars", 20000)), "n": 0}
        records = []
        for rowid, box, home_box, address, prefix, subject, received, read, flagged, list_id, auto in rows:
            acct = boxes.get(box)
            meta = info.get(acct) or {}
            lane = base.resolve_lane([meta.get("name"), meta.get("email")], cfg.get("accounts", {}), default)
            if lane == base.IGNORE:
                continue
            role = sender_role(address, list_id, auto)
            full_subject = f"{prefix or ''}{subject or ''}"
            fields = _body_fields(loader, rowid, urls.get(home_box) or urls.get(box), budget, bcfg)
            asks = bool(_ASKS.search(full_subject)) or bool(fields["body"] and _ASKS.search(fields["body"][:500]))
            needs_reply = role == "person" and (bool(flagged) or asks or bool(_PREFIX.match(full_subject)))
            when = datetime.fromtimestamp(int(received), timezone.utc).astimezone(current_zone()).isoformat(timespec="seconds")
            domain = (address or "").rsplit("@", 1)[-1].casefold() if "@" in (address or "") else None
            records.append(base.record(
                lane, SOURCE, f"mail:{rowid}", fetched, account=base.clip(meta.get("name"), 80),
                sender_role=role, sender_domain=base.clip(domain, 80), subject=base.clip(full_subject, 160),
                subject_hash=subject_hash(subject or ""), received=when, unread=not read, flagged=bool(flagged),
                needs_reply=needs_reply, pointer_only=lane == "work", untrusted_content=True, **fields))
        records += extra
        records.sort(key=lambda r: r["ref"])
        cov = base.coverage(SOURCE, True, None, len(records))
        return base.Result(records, mail_wider.attach(cov, detail) if detail is not None else cov)

    return base.guarded(SOURCE, body)
