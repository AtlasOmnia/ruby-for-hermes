"""Which Apple Mail folders does Ruby check? Read-only, for the owner's own terminal; no message is read.

    python -m ruby.mail_scope              # as Ruby is set up now
    python -m ruby.mail_scope --preview    # as it would be with the wider search on; changes no setting

Lists every folder of every account as checked, counted only (spam) or not checked, for the settings in
``collectors.json`` now. Folder and account names are printed here and stored nowhere.
"""
from __future__ import annotations

import argparse
import sqlite3
import sys

from . import paths
from .collectors import base, config, mail, mail_wider

WORDS = {"checked": "Checked", "recent_only": "Checked for new unread or flagged mail only",
         "counted": "Counted only (spam)", "not_checked": "Not checked"}


def table(urls, info: dict, sec: dict) -> list[dict]:
    """One row per folder: ``{account, folder, state, work}`` (states: :data:`WORDS`)."""
    on = mail_wider.enabled(sec)
    where = {url: mail._parse_url(url) for url in urls if mail._parse_url(url)}
    states = mail_wider.folder_states(where, info, {**sec, "wider": config.parse_wider(sec.get("wider") or {})})
    names = {acct: (info.get(acct) or {}).get("name") or (info.get(acct) or {}).get("email") or "Unnamed account"
             for _, acct, _ in where.values()}
    out = []
    for url, (_, acct, path) in where.items():
        name = names[acct]
        if list(names.values()).count(name) > 1:   # two accounts with one name
            name = f"{name} ({(info.get(acct) or {}).get('email') or acct[:8]})"
        state = {"ok": "checked", "spam": "counted"}.get(states[url], "not_checked") if on else "not_checked"
        inbox = path.rsplit("/", 1)[-1].casefold() == "inbox"
        if state != "checked" and inbox and mail_wider.lane_of(info.get(acct) or {}, sec) != base.IGNORE:
            state = "recent_only"
        out.append({"account": name, "folder": path, "state": state,
                    "work": mail_wider.lane_of(info.get(acct) or {}, sec) == "work"})
    return sorted(out, key=lambda r: (r["account"].casefold(), r["folder"].casefold()))


def _stores(sec: dict):
    index = mail.default_index_path(sec.get("mail_home"))
    return lambda: mail.connect_ro(index), lambda uuids: mail.default_accounts(uuids, sec.get("accounts_db"))


def _printable(text: str) -> str:
    return "".join(c if c.isprintable() else " " for c in text)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="python -m ruby.mail_scope", description=__doc__.split("\n")[0],
                                     allow_abbrev=False)
    parser.add_argument("--preview", action="store_true", help="show the folders as if the wider search were on")
    preview = parser.parse_args(argv).preview
    try:
        cfg = config.load(paths.data_dir())
        if cfg is None or not config.enabled(cfg, "mail"):
            print("Ruby isn't set up to read mail.")
            return 0
        sec = cfg["mail"]
        if sec.get("provider"):
            print("Ruby reads mail through Hermes: new unread inbox mail only. The wider search needs Apple Mail.")
            return 0
        base.admit(sec)
        if preview:
            sec = {**sec, "wider": {**config.parse_wider(sec.get("wider") or {}), "enabled": True}}
        open_index, accounts = _stores(sec)
        conn = open_index()
        try:
            urls = [u for (u,) in conn.execute("SELECT url FROM mailboxes") if mail._parse_url(u)]
        finally:
            conn.close()
        info = accounts(sorted({mail._parse_url(u)[1] for u in urls})) or {}
    except config.ConfigError as exc:
        print(f"Ruby can't read collectors.json: {exc}", file=sys.stderr)
        return 1
    except (base.CollectorError, sqlite3.Error, OSError) as exc:
        print(f"Couldn't check: {base.error_code(exc)}", file=sys.stderr)
        return 1
    on = mail_wider.enabled(sec)
    if preview:
        print("Preview, no setting changed.")
    print(f"Wider mail search: on, last {sec['wider']['days']} days" if on else "Wider mail search: off")
    rows = table(urls, info, sec)
    if on and any(r["state"] in ("checked", "counted") and r["work"] for r in rows):
        print("Bills in work mail, or in accounts without a category, are raised only if Ruby texts you by iMessage, "
              "without a Telegram fallback, and uses a model on your own machine.")
    for account in dict.fromkeys(r["account"] for r in rows):
        print(f"\n{_printable(account)}")
        for state, word in WORDS.items():
            names = [_printable(r["folder"]) for r in rows if r["account"] == account and r["state"] == state]
            if names:
                print(f"  {word}: {', '.join(names)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())