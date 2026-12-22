"""Opt-in wider mail search (issue #28): bills, renewals and deadlines that are read, filed elsewhere or in spam.

Off unless ``mail.wider.enabled`` is true. Runs beside the ordinary Apple Mail read, on the same read-only connection,
and offers at most ``limit`` finds per lane at a time (:func:`trim`). Nothing in the mailbox is ever changed.

- Folders: every folder of every account that is not set to ``ignore``, except Sent, Drafts, Outbox and Trash (and any
  the owner lists in ``skip_folders``). Spam folders are known by name in several languages, plus ``spam_folders``.
- Window: ``days`` (default 30), read or unread. Only mail whose *subject* looks like a bill, renewal or deadline
  (English terms, :func:`kind`) is taken. No body text is read into a record.
- Model: a find's subject, sender and folder sit under ``find``, which no prompt renders (``prompt.render_record``) and
  no stored snapshot keeps (``store.SNAPSHOT_DROP_FIELDS``). The model sees that a possible bill exists, when it came
  and whether it is read, so it cannot repeat or vouch for the rest. Code writes the message (:func:`wordings`).
- Spam: a number per lane and nothing else. No sender, subject, date or folder name leaves this module, and no spam
  message file is opened. A copy of the same message in spam keeps every other copy out as well.
- Sender check: for a find outside spam the start of the message file is read for its headers (unless
  ``bodies.enabled`` is false). One with a recorded failed check is only counted, like spam. Passing proves little: a
  find is never described as genuine.
- Repeats: ``cooldown`` raises a find once, and a count at most weekly and only when it has grown.
- Coverage: ``wider`` holds codes and counts only. A failed or cut search marks the mail coverage incomplete; ``more``
  counts matches past ``LANE_CAP``, ``unchecked`` those whose headers could not be read.
"""
from __future__ import annotations

import re
import sqlite3
import time
import unicodedata
from datetime import datetime, timezone

from ..schedule import WEEKDAY_LANES, current_zone, to_local, to_utc, weekday_lane_ok
from . import base, mailbody
from .config import WIDER_DEFAULTS as DEFAULTS, parse_wider as parse  # noqa: F401 — the one settings check

ROW_CAP = 1000          # newest subject matches read per query
KINDS = ("bill", "renewal", "deadline")
COUNTS = ("spam", "unverified")
LANE_CAP = 60           # finds read per lane; ``trim`` then applies ``limit`` to those not raised yet
DAY_CAP = 3             # finds raised per local day: a backlog is spread out, not sent at once
FILE_CAP = 200          # message files opened per search, headers only
FILE_BYTES = 65536
BUDGET_S = 4.0          # the search stops opening files after this long, so ordinary mail is not lost to a timeout
NOTE = "sender and content not verified; may already be handled; never cite or mention it in a message about another item"

_SPAM_WORD = re.compile(r"spam|junk|phishing|quarantine|bulk mail|indésirable|no deseado|unerwünscht|söppel|søppel")
_SPAM_NAMES = frozenset((
    "unerwünschte werbung", "unerwünscht", "werbung", "courrier indésirable", "indésirables", "pourriel",
    "correo no deseado", "no deseado", "correo basura", "posta indesiderata", "indesiderata", "lixo eletrônico",
    "lixo eletrónico", "lixo electrónico", "ongewenste e-mail", "ongewenste reclame", "ongewenst", "skräppost",
    "uønsket e-post", "uønsket mail", "uønsket", "roskaposti", "wiadomości-śmieci", "niechciane", "nevyžádaná pošta",
    "levélszemét", "gereksiz", "istenmeyen", "нежелательная почта", "спам", "迷惑メール", "垃圾邮件", "垃圾郵件",
    "정크 메일", "스팸", "스팸함", "bulk", "önemsiz e-posta", "önemsiz", "ανεπιθύμητη αλληλογραφία", "ανεπιθύμητα",
    "non désirés", "correo electrónico no deseado", "nevyžádané", "neželena pošta", "nepageidaujami", "gereksiz e-posta", "quarantäne", "nevyžiadaná pošta",
    "небажана пошта", "thư rác", "correu brossa", "lixo"))
_SKIP_NAMES = {
    "sent": ("sent", "sent messages", "sent items", "sent mail", "gesendet", "gesendete objekte", "gesendete elemente",
             "envoyés", "messages envoyés", "éléments envoyés", "enviados", "elementos enviados", "mensajes enviados",
             "inviati", "posta inviata", "itens enviados", "verzonden", "verzonden items", "送信済み", "已发送", "已傳送",
             "skickat", "skickade objekt", "sendt", "sendte elementer", "sendt post", "lähetetyt", "wysłane",
             "elementy wysłane", "отправленные", "odeslaná pošta", "odeslané", "gönderilmiş öğeler", "보낸 편지함"),
    "drafts": ("drafts", "draft", "entwürfe", "brouillons", "borradores", "bozze", "rascunhos", "concepten",
               "下書き", "草稿",
               "utkast", "kladder", "luonnokset", "szkice", "wersje robocze", "черновики", "koncepty", "taslaklar"),
    "outbox": ("outbox", "postausgang", "boîte d'envoi", "bandeja de salida", "posta in uscita", "postvak uit"),
    "trash": ("trash", "deleted messages", "deleted items", "bin", "papierkorb", "gelöschte elemente",
              "gelöschte objekte", "corbeille", "éléments supprimés", "messages supprimés", "papelera",
              "elementos eliminados", "cestino", "posta eliminata", "lixeira", "itens excluídos", "prullenbak",
              "verwijderde items", "ゴミ箱", "已删除邮件", "垃圾桶", "deleted", "deleted mail",
              "papperskorgen", "borttagna objekt", "papirkurv", "slettede elementer", "slettet post", "roskakori", "kosz",
              "elementy usunięte", "корзина", "удаленные", "koš", "odstraněná pošta", "çöp kutusu", "itens apagados",
              "elementi eliminati", "휴지통")}
_SKIP = {name: code for code, names in _SKIP_NAMES.items() for name in names}
SKIP_WORDS = {"drafts": "Drafts", "outbox": "Outbox", "sent": "Sent", "trash": "Trash",
              "named": "folders you chose to skip", "ignored": "accounts you set to ignore",
              "unnamed": "accounts I couldn't identify"}

_STEMS = ("bill", "invoice", "statement", "payment", "due", "late fee", "final notice", "renew", "expir", "deadline",
          "last day", "balance", "autopay", "disconnect", "lapse", "declined", "shut off", "collections", "rent reminder", "unpaid", "shutoff")
_SETTLED = re.compile(
    r"\b(receipt|refund\w*|thank you for (your )?payment|(has been|was|been|is|already|invoice|bill) paid|paid in full|"
    r"(we )?received your payment|payment (was |has been |is )?(received|confirmed|confirmation|successful|processed|"
    r"posted|complete|completed|sent|scheduled)|no (payment|balance|amount)( is)? (due|owed)|nothing (is )?due|zero balance|"
    r"balance (is|of) [$£€]?0([.,]00)?(?![\d.,])|no payments? until|pay ?(check|stub|slip)|payroll|401\W?k)\b", re.I)
_PROMOTION = re.compile(
    r"\d\s?% off|[$£€]\d+ off|\b(sale|coupon|promo\w*|discount|deals?|webinar|giveaway|offers? (ends?|expires?)|free|"
    r"templates?|tips|spending bill|\w+ bill explained|earnings|calculator|create an? invoice|points|passwords?)\b|"
    r"\bsave (up to|now|big|on|[$£€]?\d)|\b(cut|lower|slash|reduce|halve) (your|our)\b|\b\w+ (faster|smarter) with\b|"
    r"\bhow to\b|\brenewal of vows\b", re.I)
_OWED = (r"(payment|amount|balance|rent|mortgage|loan|tuition|premium|tax|taxes|fees?|invoice|bill|account|dues|"
         r"instal?lment|deposit|assessment|statement)")
# So plainly a bill that a stray promotional word ("go paper-free") does not hide it.
_PLAIN = re.compile(
    r"\b(bill|statement|payment|account|balance|premium|rent) (is |are |now |\d+ days )*(ready|due|overdue|past due|available)\b|"
    r"\binvoice( (from|for|no\.?)\b| ?[#:\d]| [a-z]*-?\d)|\bpayment (failed|declined|overdue)\b", re.I)
_BILL = re.compile(
    r"\be-?bills?\b|\binvoice\b|\bunpaid\b|\boutstanding balance\b|\blate (fee|payment)\b|\bfinal notice\b|"
    r"\b" + _OWED + r"( (is|are|now|was|soon|currently|\d+ days)){0,2} (due|past[- ]due|overdue|payable)\b|"
    r"^\W*((re|fwd?|reminder|urgent)\W+)*(overdue|past[- ]due)\b|"
    r"\b(overdue|past[- ]due) (notice|reminder|" + _OWED[1:] + r"|\b" + _OWED + r"\b.*\bdue date\b|"
    r"\bdue date\b.*\b" + _OWED + r"\b|"
    r"\b(couldn't|could not|unable to|can't|cannot) (process|collect|take) (your )?(\w+ )?payment\b|"
    r"\bautopay (did not|didn't|failed|was declined|has failed|could not|couldn't)|\bdisconnect(ion|ed)\b|"
    r"\bshut[- ]?off\b|\b(suspended|cancell?ed|terminated|closed) for non-?payment\b|\bcard (was |has been )?declined\b|"
    r"\b(sent|referred) to collections\b|\bcollection notice\b|"
    r"\bpayment (reminder|request|required|declined|failed|unsuccessful)\b|\b(problem|issue) with your payment\b|"
    r"\bpayment (was|has been|is) (declined|unsuccessful|required)\b|"
    r"\bpayment (could not|couldn't|did not|didn't)\b|\b(hoa|membership|association|union|club) dues\b|\brent reminder\b|"
    r"\bpay (your|the|this)( \w+){0,2} bill\b|"
    r"\b(your|new|the|latest|monthly|final|electric\w*|gas|water|power|energy|phone|internet|utility|medical|"
    r"hospital|tax|insurance|credit card|january|february|march|april|may|june|july|august|september|october|november|"
    r"december)( \w+){0,2} bill\b(?! of\b)|\bbill (is|for|from|due|ready|reminder|payment|available|now)\b|"
    r"\b(your|patient|account|billing|monthly|card|bank)( \w+){0,2} statement\b|"
    r"\bstatement (balance )?(is |now )*(ready|available)\b", re.I)
_RENEWAL = re.compile(r"\b(auto-?)?renew(s|al|als|ing|ed)?\b|\bexpir(es?|ing|ation|ed)\b|\babout to lapse\b", re.I)
_DEADLINE = re.compile(r"\bdeadlines?\b|\blast day (to|for)\b", re.I)

_LINK = re.compile(r"(?i)\b(?:[a-z][a-z0-9+.-]{1,12}://\S+|(?:mailto|tel|sms|data|javascript):\S+|www\.\S+|"
                   r"(?:[\w-]+[.。．])+[^\W\d_]{2,}(?:[/:?#]\S*)?)")
_ADDRESS = re.compile(r"\S+@\S+")
_NUMBER = re.compile(r"\+?\(?\d[\d\s().-]{6,}\d|\+?(?:\d[-. ])?\(?\d{3}\)?[-. ][A-Z\d]{2,}(?:[-. ][A-Z\d]{2,})+|"
                     r"\b(?:1[-. ])?\(?[2-9]\d{2}\)?[-. ][A-Z][A-Z\d]{5,}\b")


def enabled(cfg: dict) -> bool:
    return (cfg.get("wider") or {}).get("enabled") is True


# ---------- folders ----------

def _fold(name) -> str:
    return " ".join(unicodedata.normalize("NFKC", str(name)).casefold().replace("i\u0307", "i").split())


def folder_state(path: str, wider: dict) -> str:
    """``ok`` | ``spam`` | a :data:`SKIP_WORDS` code, from every part of the folder's path (a folder kept inside Junk is
    spam too). Spam wins over everything else."""
    whole = _fold(path)
    # INBOX.Trash, Junk_Email and Sent-1 are the same folders under other servers' names
    parts = {p for part in whole.split("/") for name in (part, *part.split("."))
             for p in (name, " ".join(re.sub(r"[_-]+\d*$|_", " ", name).split())) if p}
    spam, skip = ({_fold(x) for x in wider[k]} for k in ("spam_folders", "skip_folders"))
    if whole in spam or any(p in spam or p in _SPAM_NAMES or _SPAM_WORD.search(p) for p in parts):
        return "spam"
    if whole in skip or any(p in skip for p in parts):
        return "named"
    return next((_SKIP[p] for p in parts if p in _SKIP), "ok")


def lane_of(meta: dict, cfg: dict) -> str:
    return base.resolve_lane([meta.get("name"), meta.get("email")], cfg.get("accounts", {}),
                             cfg.get("unmapped_lane", base.STRICT_LANE))


# ---------- subjects ----------

def folder_states(where: dict, info: dict, cfg: dict) -> dict:
    """key -> :func:`folder_state`, ``ignored`` or ``unnamed`` for ``where`` (key -> (scheme, account, path)). With any
    account set to ``ignore``, one whose name can't be read might be that one, so it is not searched."""
    guarded = base.IGNORE in (*(cfg.get("accounts") or {}).values(), cfg.get("unmapped_lane"))
    out = {}
    for key, (_, acct, path) in where.items():
        meta = info.get(acct) or {}
        out[key] = ("ignored" if lane_of(meta, cfg) == base.IGNORE else
                    "unnamed" if guarded and not (meta.get("name") or meta.get("email")) else
                    folder_state(path, cfg["wider"]))
    return out


def kind(subject) -> str | None:
    text = " ".join(unicodedata.normalize("NFKC", str(subject or "")).replace("\u2019", "'").split())
    if _SETTLED.search(text) or (_PROMOTION.search(text) and not _PLAIN.search(text)):
        return None
    for name, pattern in zip(KINDS, (_BILL, _RENEWAL, _DEADLINE)):
        if pattern.search(text):
            return name
    return None


def clean(text, limit: int) -> str:
    """Sender-written text for one line: no control or direction marks, links, addresses, long numbers or quotes."""
    s = unicodedata.normalize("NFKC", str(text or ""))
    s = "".join(" " if unicodedata.category(c) in ("Cc", "Cf", "Zl", "Zp") else c for c in s)
    s = _NUMBER.sub("[number]", _ADDRESS.sub("[address]", _LINK.sub("[link]", s)))
    s = "".join("'" if unicodedata.category(c) in ("Pi", "Pf") or c in "\"„❛❜❝❞〝〞〟＂" else c for c in s)
    return base.clip(s, limit) or ""


def clean_domain(domain) -> str:
    """A sender's domain in a form phones don't turn into a link: ``shop[.]example``."""
    s = "".join(c for c in unicodedata.normalize("NFKC", str(domain or "")) if c.isalnum() or c in ".-")
    return s.replace(".", "[.]")


# ---------- search ----------

def _marks(values) -> str:
    return ",".join("?" * len(values))


def _rows(conn, boxes: list, since: int) -> list:
    """Newest subject matches whose home folder is one of ``boxes``."""
    cols = {r[1] for r in conn.execute("PRAGMA table_info(messages)")}
    pick = [f"m.{c}" if c in cols else "NULL" for c in ("list_id_hash", "automated_conversation", "message_id")]
    like = " OR ".join("s.subject LIKE ?" for _ in _STEMS)
    return conn.execute(
        "SELECT m.ROWID, m.mailbox, a.address, m.subject_prefix, s.subject, m.date_received, m.read, m.flagged, "
        f"{', '.join(pick)} "
        "FROM messages m JOIN subjects s ON s.ROWID = m.subject LEFT JOIN addresses a ON a.ROWID = m.sender "
        f"WHERE m.mailbox IN ({_marks(boxes)}) AND m.deleted = 0 AND m.date_received >= ? AND ({like}) "
        "ORDER BY m.date_received DESC, m.ROWID DESC LIMIT ?",
        [*boxes, since, *(f"%{x}%" for x in _STEMS), ROW_CAP]).fetchall()


def _labels(conn, rowids: list) -> dict:
    """message row id -> its label mailboxes, in one pass (the table may have no index)."""
    out: dict = {}
    if rowids:
        for mid, box in conn.execute(f"SELECT message_id, mailbox_id FROM labels WHERE message_id IN ({_marks(rowids)})",
                                     rowids):
            out.setdefault(mid, []).append(box)
    return out


def _also_in(conn, ids: list, boxes: list) -> set:
    """Those of ``ids`` (Message-ID hashes) that also have a copy in ``boxes``, whatever its age or subject."""
    if not ids or not boxes:
        return set()
    return {r[0] for r in conn.execute(
        f"SELECT DISTINCT message_id FROM messages WHERE message_id IN ({_marks(ids)}) AND mailbox IN ({_marks(boxes)}) "
        "AND deleted = 0", [*ids, *boxes])}


_QUOTED = re.compile(r'(?s)"(?:\\.|[^"\\])*(?:"|(\\?\Z))')


def sender_failed(raw) -> bool:
    """A recorded sender check failed. Any DMARC fail counts, whichever server's header holds it: a sender can add a
    false pass but gains nothing from a false fail. Only the verdict that opens each part is read, never the comments
    or addresses after it, which the sender chooses."""
    msg = mailbody._message(raw)
    if str(msg.get("X-Spam-Flag") or "").strip().casefold() == "yes":
        return True
    first: dict = {}
    top = None
    for head in msg.get_all("Authentication-Results") or []:
        # Quoted text, escaped quotes included. A quote that never closes takes the rest, so this stays linear on a
        # hostile header; no server writes one, so it counts as failed.
        head = str(head).casefold()
        if re.search(r";\s*dmarc\s*=\s*fail\b", head):   # before quotes go: stray ones must not hide it
            return True
        if any(m[1] is not None for m in _QUOTED.finditer(head)):
            return True
        head = _QUOTED.sub(" ", head)
        server = (head.split(";")[0].split() or [""])[0]
        top = server if top is None else top
        for part in head.split(";"):
            m = re.match(r"\s*(spf|dkim|dmarc)\s*=\s*([a-z]+)", part)
            if m and m.groups() == ("dmarc", "fail"):
                return True
            if m and (server == top or m[2] != "pass"):   # a pass counts only from the server that wrote the top header
                first.setdefault(*m.groups())
    if first.get("dmarc") == "pass":
        return False
    return first.get("spf") in ("fail", "softfail") and first.get("dkim") != "pass"


def search(conn, cfg: dict, now: datetime, *, urls: dict, accounts, load=None, seen=(),
           clock=time.monotonic) -> tuple[list, dict]:
    """-> (records, coverage detail). ``urls``: mailbox row id -> URL; ``seen``: message row ids already collected."""
    from . import mail
    wider, stop = cfg["wider"], clock() + BUDGET_S
    where = {b: mail._parse_url(u) for b, u in urls.items()}
    info = accounts(sorted({acct for _, acct, _ in where.values()})) or {}
    lanes = {b: lane_of(info.get(acct) or {}, cfg) for b, (_, acct, _) in where.items()}
    state = folder_states(where, info, cfg)
    own = {str(m.get("email") or "").strip().casefold() for m in info.values()} - {""}
    since = int(to_utc(now).timestamp()) - wider["days"] * 86400
    groups = {s: sorted(b for b in state if state[b] == s) for s in ("ok", "spam")}
    rows = {s: _rows(conn, boxes, since) if boxes else [] for s, boxes in groups.items()}
    cut = any(len(r) >= ROW_CAP for r in rows.values())
    labels = _labels(conn, [r[0] for r in rows["ok"]])

    counts: dict = {}
    found = []

    def count(code, lane):
        counts[code, lane] = counts.get((code, lane), 0) + 1

    for row in rows["spam"]:
        if kind(row[4]):
            count("spam", lanes[row[1]])
    for row in rows["ok"]:
        what, lane = kind(row[4]), lanes[row[1]]
        states = {state.get(x, "ok") for x in labels.get(row[0], ())} | {"ok"}
        if what and "spam" in states:
            count("spam", lane)
        elif what and states == {"ok"} and row[0] not in seen and str(row[2] or "").strip().casefold() not in own:
            found.append((what, lane, row))
    in_spam = _also_in(conn, sorted({f[2][10] for f in found if f[2][10]}), groups["spam"])

    fetched, taken, per_lane, records = base.stamp(now), set(), {}, []
    opened = more = unchecked = 0
    failed_ids, unread_ids, mids = set(), set(), {}
    read_files = load is not None and (cfg.get("bodies") or {}).get("enabled", True)
    for what, lane, (rowid, box, address, prefix, subject, received, read, flagged, list_id, auto, mid) in found:
        address = str(address or "")
        domain = address.rsplit("@", 1)[-1].casefold() if "@" in address else None
        same = (lane, domain, mail.subject_hash(subject or ""))
        again = same in taken
        if (mid and mid in in_spam) or (again and mid not in unread_ids):
            continue
        if not again and per_lane.get(lane, 0) >= LANE_CAP:
            more += 1
            continue
        if read_files:
            if opened >= FILE_CAP or clock() >= stop:
                cut = True
                break
            opened += 1
            try:
                failed = sender_failed(load(rowid, urls[box]))
            except Exception:  # noqa: BLE001 — no readable file: counted as unchecked, and the wording never vouches
                failed, unchecked = False, unchecked + 1
                unread_ids.update({mid} - {None, 0})
            if failed:
                count("unverified", lane)
                failed_ids.add(mid)
                continue
        if again:
            continue
        taken.add(same)
        mids[f"mail:{rowid}"] = mid
        per_lane[lane] = per_lane.get(lane, 0) + 1
        _, acct, path = where[box]
        when = datetime.fromtimestamp(int(received), timezone.utc).astimezone(current_zone())
        records.append(_record(lane, f"mail:{rowid}", fetched, f"Possible {what} in mail", mail_check=what, note=NOTE,
                               account=base.clip((info.get(acct) or {}).get("name"), 80),
                               sender_role=mail.sender_role(address, list_id, auto),
                               received=when.isoformat(timespec="seconds"), unread=not read, flagged=bool(flagged),
                               find={"subject": clean(f"{prefix or ''}{subject or ''}", 160),
                                     "domain": clean_domain(domain),
                                     "folder": clean(path.rstrip("/").rsplit("/", 1)[-1], 60)}))
    failed_ids -= {None, 0}     # another copy of a message that failed its check is not shown either
    records = [r for r in records if mids[r["ref"]] not in failed_ids]
    for (code, lane), n in sorted(counts.items()):
        title = "Possible bills in spam" if code == "spam" else "Possible bills that failed a sender check"
        records.append(_record(lane, f"mail:{code}:{lane}", fetched, title, mail_check=code, matches=n))
    return records, {"ok": True, "days": wider["days"], "cut": cut, "more": more, "unchecked": unchecked,
                     "folders": len(groups["ok"]), "spam_folders": len(groups["spam"]),
                     "skipped": sorted(set(state.values()) - {"ok", "spam"})}


def _record(lane: str, ref: str, fetched: str, subject: str, **fields) -> dict:
    """The ordinary mail record's shape. ``subject`` is a fixed phrase, never the sender's words."""
    blank = {"account": None, "sender_role": "automated", "sender_domain": None, "subject_hash": None, "received": None,
             "unread": False, "flagged": False, "needs_reply": False, "body": None, "body_status": "disabled",
             "body_truncated": False, "attachments": []}
    return base.record(lane, "mail", ref, fetched, **{**blank, "subject": subject, "pointer_only": lane == "work",
                                                     "untrusted_content": True, **fields})


def attach(coverage: dict, detail: dict) -> dict:
    out = {**coverage, "wider": detail}
    if not detail["ok"] or detail["cut"]:
        out["complete"] = False
    return out


def failure(exc: BaseException) -> dict:
    code = "store_unavailable" if isinstance(exc, sqlite3.Error) else base.error_code(exc)
    return {"ok": False, "error": code, "cut": False}


# ---------- what Ruby says ----------

def is_find(rec) -> bool:
    return isinstance(rec, dict) and rec.get("source") == "mail" and rec.get("mail_check") in (*KINDS, *COUNTS)


def _count_wording(what: str, n: int, brief: bool, lane=None) -> str:
    looks = "look like bills or renewals" if n != 1 else "looks like a bill or renewal"
    many = "s" if n != 1 else ""
    mine = " in your business mail" if lane == "business" else ""   # two lanes' counts never read as one message
    if what == "spam":
        lead, where = f"{n} message{many} in{' business' if mine else ''} spam {looks}.", "the spam folder"
    else:
        lead, where = f"{n} email{many}{mine} outside spam {looks} but failed a sender check.", "your mail"
    if brief:
        return f"{lead} Could be fake: look in {where} yourself and don't use links there."
    return (f"{lead} Real ones and fakes can look the same, so I'm not showing details. Look in {where} yourself, "
            "and go to the company's own site instead of using a link.")


def wordings(rec: dict, *, brief: bool = False) -> list[str]:
    """Every text Ruby may send about a find, most specific first. Built from the record alone, never model text."""
    what = rec["mail_check"]
    if what in COUNTS:
        return [_count_wording(what, max(1, int(rec.get("matches") or 1)), brief, rec.get("lane"))]
    find = rec.get("find") or {}
    subject = clean(find.get("subject"), 44 if brief else 68)
    domain = base.clip(find.get("domain"), 30 if brief else 36)
    folder = clean(find.get("folder"), 20 if brief else 24)
    try:
        at = datetime.fromisoformat(str(rec.get("received")))
        day = f"{at.strftime('%b')} {at.day}"
    except ValueError:
        day = ""
    sender = f" claiming to be from {domain}" if domain else ""
    place = f" in “{folder}”" if folder else ""
    if brief:
        tail = "May be handled already; sender not verified."
        lead = f"Possible {what}{place}{', ' + day if day else ''}{sender}"
        out = [f"{lead}: “{subject}”. {tail}"] if subject else []
        return out + [f"{lead}. {tail}", f"Possible {what} in your mail. {tail}"]
    tail = f"It looks like a {what}. I can't tell who really sent it or if it's handled, so check before using any link."
    lead = f"You may want to check an email{place}{sender}{', received ' + day if day else ''}"
    out = [f"{lead}: “{subject}”. {tail}"] if subject else []
    return out + [f"{lead}. {tail}", f"You may want to check an email. {tail}"]


def choose(rec: dict, ok, *, brief: bool = False) -> str | None:
    """The first wording ``ok`` (the caller's unchanged validator) accepts, else None: nothing is said."""
    return next((t for t in wordings(rec, brief=brief) if ok(t)), None)


def trim(conn, records: list, now: datetime, *, shadow: bool, ccfg, work: bool = True, band=None,
         personal_only: bool = False, fits: bool = True) -> list:
    """The records without finds already raised, and at most ``limit`` finds per lane of the rest. Every other day
    only the oldest that still fit in the day are offered, so a backlog is raised before it leaves the search window; on
    the days between, the newest, so ones the model passes over never block the rest. A bill Ruby has mentioned never
    keeps the place of one she hasn't. ``work=False`` (``sender.work_deliverable``): no work-lane find or count, because
    one in the prompt would stop every message, personal ones too, until it left the window. Off the weekday ``band``
    no find of a weekday lane takes a place, and on a ``personal_only`` route none outside the personal lane. Without
    ``fits`` (the day's last text is kept for other messages) nothing is offered but an owed check-in. None once ``DAY_CAP`` were raised today, except one a
    check-in is owed on. Everything else is returned as it was."""
    from .. import commitments, cooldown
    if not any(is_find(r) for r in records):
        return records
    limit = (((ccfg or {}).get("mail") or {}).get("wider") or DEFAULTS).get("limit", DEFAULTS["limit"])
    keep, used = [], {}
    away = {"work"} if not work else set()
    if band is not None and not weekday_lane_ok(band):
        away |= set(WEEKDAY_LANES)
    if personal_only:
        away |= {"business", "work"}
    left = DAY_CAP - cooldown.finds_today(conn, now, shadow)
    oldest = to_local(now).toordinal() % 2 == 1
    room = left if oldest else len(records)
    for r in sorted((r for r in records if is_find(r)), key=lambda r: str(r.get("received") or ""),
                    reverse=not oldest):
        if r.get("lane") in away or cooldown.find_held(conn, r, now, shadow):
            continue
        owed = bool(commitments.due_open(conn, [r["ref"]], now, shadow))
        if not fits and not owed:
            continue
        if r["mail_check"] in KINDS and not owed:
            if left <= 0 or used.get(r["lane"], 0) >= limit or sum(used.values()) >= room:
                continue
            used[r["lane"]] = used.get(r["lane"], 0) + 1
        keep.append(r)
    return [r for r in records if not is_find(r)] + keep


def cites_find(related, refs: dict) -> bool:
    """A message about another item cites a find: its text is the model's, so it may not speak about one."""
    return any(is_find(refs.get(r)) for r in related or ())


def _detail(coverage) -> dict | None:
    return next((c["wider"] for c in coverage or [] if isinstance(c, dict) and c.get("source") == "mail"
                 and isinstance(c.get("wider"), dict)), None)


def not_checked_line(coverage) -> str | None:
    d = _detail(coverage)
    if d is None or not d.get("ok"):
        return None
    words = [word for code, word in SKIP_WORDS.items() if code in d.get("skipped", ())]
    listed = " and ".join([", ".join(words[:-1]), words[-1]] if len(words) > 1 else words)
    parts = [f"Mail not checked: {listed}."] if words else []
    if d.get("spam_folders"):
        parts.append("Spam is only counted.")
    if d.get("more"):
        parts.append(f"{d['more']} more possible bill{'s' if d['more'] != 1 else ''} not shown.")
    return " ".join(parts) or None


def failed_line(coverage) -> str | None:
    d = _detail(coverage)
    return "I couldn't check mail outside the inbox." if d is not None and not d.get("ok") else None