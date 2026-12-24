"""Ruby Controls' Notes block (issue #40): which notes apps are set up, what a setup would read, and saving one.

``status(data)``: every notes app Ruby knows, with its saved settings and the plain-words contract each meets.
``preview(data, kind, settings)``: before anything is saved, the folders (notebooks, labels) that would be read and how
each is treated (personal, business, work, or not read). Obsidian folders and Google Keep labels are listed from the
folder on this computer; Apple Notes, Notion and Evernote folders cannot be listed without reading the app, so the
preview shows the rules instead. Nothing here reads over the network, asks for a password or starts a sign-in.
``save(data, kind, ...)``: one source's named keys through the shared safe writer (``collectors_setup.update``), so
every other setting stays as it was. OneNote is listed with the reason it cannot be connected.
"""
from __future__ import annotations

import os
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath

from . import collectors_setup as settings
from .collectors import base, config

CONTRACT = "ruby-notes-setup/v1"
APPS = (
    ("obsidian", "Obsidian or any folder of Markdown files", "vault"),
    ("apple", "Apple Notes", None),
    ("notion", "Notion", "server"),
    ("evernote", "Evernote", "server"),
    ("keep", "Google Keep (Google Takeout copy)", "export_dir"),
    ("keepworkspace", "Google Keep (Google Workspace, live)", "key_file"),
)
NOT_POSSIBLE = {"onenote": ("OneNote", "Microsoft offers no OneNote connection that Hermes can use, so Ruby cannot "
                                       "read it. Export the notebooks to Markdown and choose that folder instead.")}
HOW = {
    "obsidian": "Reads the .md files in the folder on this computer. Nothing is changed.",
    "apple": "Reads Apple Notes on this Mac through the Notes app. macOS asks once for permission. Locked notes are "
             "skipped.",
    "notion": "Reads through Notion's own server after you sign in with Hermes: hermes -p ruby mcp login <server>. "
              "Read-only: Ruby can only search and open pages. Needs a Notion Business or Enterprise plan.",
    "evernote": "Reads through Evernote's own server after you sign in with Hermes: hermes -p ruby mcp login "
                "<server>. Read-only: Ruby can only search and open notes. Evernote includes this with paid plans.",
    "keep": "Reads a Google Takeout export on this computer. It is a copy from the day you exported, not a live "
            "connection: export again to refresh it. Use this for a personal Google account, or a work account whose "
            "administrator has not set up the Keep API for Ruby.",
    "keepworkspace": "Reads Google Keep live for one Google Workspace address, read-only, with a service-account key "
                     "your administrator gives you (the Keep API is only for Workspace administrators). Google's Keep "
                     "API gives no labels, so every note counts as work. Personal accounts: use the Google Takeout "
                     "copy instead.",
}
# review revA1 F2: what the person allows with the administrator's key, said before it is saved.
ALLOWING = ("The key file lets its service account read Google Keep for every person in your organization that your "
            "administrator allowed. Ruby asks Google only for read-only Keep access, and only for {mailbox}. Keep the "
            "file private: anyone who can read it can do the same.")
TREATED = {"personal": "personal", "business": "business", "work": "work", base.IGNORE: "not read"}
MAX_ROWS = 100


def _notes(doc: dict) -> dict:
    nd = doc.get("notes")
    return nd if isinstance(nd, dict) else {}


ALL_OFF_WHY = ("Notes are switched off for every notes app (\"enabled\": false under \"notes\" in collectors.json), so "
               "no notes app is read, even one that is set up. Turning one app on below turns notes back on for that "
               "app only.")


def _saved_on(nd: dict, kind: str) -> bool:
    sec = nd.get(kind)
    return isinstance(sec, dict) and sec.get("enabled", True) is not False


def _wake(nd: dict, kind: str) -> list[dict]:
    """With notes switched off for every app: the other apps with saved settings of their own that are not off, i.e.
    the ones that would start being read if the switch went on. Only the settings are looked at; no app is read."""
    if nd.get("enabled", True) is not False:
        return []
    labels = {k: label for k, label, _ in APPS}
    kinds = [k for k in nd if k != kind and k != "enabled" and not k.startswith("_")
             and (k in labels or (isinstance(nd[k], dict) and nd[k].get("contract") == config.NOTES_CONTRACT))]
    return [{"kind": k, "label": labels.get(k, k)} for k in sorted(kinds) if _saved_on(nd, k)]


def status(data) -> dict:
    raw, doc = settings._read(Path(data))
    nd = _notes(doc)
    all_off = nd.get("enabled", True) is False
    apps = []
    for kind, label, where in APPS:
        sec = nd.get(kind) if isinstance(nd.get(kind), dict) else None
        saved_on = _saved_on(nd, kind)
        apps.append({"kind": kind, "label": label, "enabled": saved_on and not all_off, "held": saved_on and all_off,
                     "how": HOW[kind], "location_key": where,
                     "location": (sec or {}).get(where) if where else None,
                     "folders": dict((sec or {}).get("folders") or {}),
                     "unmapped_lane": (sec or {}).get("unmapped_lane", base.STRICT_LANE),
                     **({"mailbox": (sec or {}).get("mailbox"), "labels": False} if kind == "keepworkspace" else {})})
    return {"contract": CONTRACT, "revision": settings._revision(raw), "apps": apps, "all_off": all_off,
            "all_off_why": ALL_OFF_WHY if all_off else None,
            "not_possible": [{"kind": k, "label": v[0], "why": v[1]} for k, v in NOT_POSSIBLE.items()]}


def _check(kind, folders, unmapped_lane, location, mailbox=None):
    spec = {k: w for k, _, w in APPS}
    if kind not in spec:
        raise ValueError(NOT_POSSIBLE[kind][1] if kind in NOT_POSSIBLE else "Choose a notes app.")
    if (kind == "keepworkspace") != (mailbox is not None):
        raise ValueError("Only Google Keep for Workspace takes an email address." if mailbox is not None
                         else "Give the Google Workspace email address whose notes Ruby reads.")
    if (not isinstance(folders, dict) or len(folders) > MAX_ROWS
            or not all(isinstance(k, str) and k.strip() and len(k) <= 200 and v in TREATED for k, v in folders.items())):
        raise ValueError("Give each folder personal, business, work or ignore.")
    if unmapped_lane not in TREATED:
        raise ValueError("Choose how folders you did not list are treated.")
    where = spec[kind]
    if where is None:
        if location is not None:
            raise ValueError("Apple Notes has no folder or server to choose.")
    elif not isinstance(location, str) or not location.strip() or len(location) > 1000:
        raise ValueError({"vault": "Choose the notes folder.", "export_dir": "Choose the unzipped Takeout folder.",
                          "server": "Name the Hermes MCP server.",
                          "key_file": "Choose the key file your administrator gave you."}[where])
    if kind == "keepworkspace":
        _check_workspace_keep(folders, unmapped_lane, location, mailbox)
    return where


def _check_workspace_keep(folders, unmapped_lane, location, mailbox):
    """Google Keep for Workspace: no labels to map, one address, and a key file that only this user can read. The file
    is checked with ``stat``-style calls only: its content is never read, shown or copied here."""
    from .missions import permissions
    if folders or unmapped_lane != base.STRICT_LANE:
        raise ValueError("Google's Keep API gives no labels, so every note counts as work: there are no labels to map.")
    if not isinstance(mailbox, str) or len(mailbox) > 254 or not config.NOTES_MAILBOX_RE.fullmatch(mailbox.strip()):
        raise ValueError("Give one Google Workspace email address, like name@your-company.example.")
    path = Path(location.strip())
    if not path.is_absolute():
        raise ValueError("Choose the key file your administrator gave you (its full path).")
    try:
        found = permissions.check_file(path, private=True)
    except permissions.UnsafeStorage:
        raise ValueError("That key file must be private to you: only your user may read it (chmod 600).") from None
    except OSError:
        raise ValueError("That key file could not be checked.") from None
    if not found:
        raise ValueError("That key file does not exist on this computer.")


def _row(name, lane):
    return {"folder": name, "treated": TREATED[lane]}


def _obsidian_rows(vault, folders, unmapped):
    from .collectors import notes_obsidian
    root = Path(vault).expanduser()
    if not root.is_absolute() or not root.is_dir():
        raise ValueError("That notes folder does not exist on this computer.")
    rows = [_row("(top of the folder)", notes_obsidian._lane("", folders, unmapped))]
    for dirpath, dirnames, _ in os.walk(root, followlinks=False):
        dirnames[:] = sorted(d for d in dirnames if not d.startswith(".")
                             and not os.path.islink(os.path.join(dirpath, d)))
        rel = PurePosixPath(Path(dirpath).relative_to(root).as_posix())
        if len(rel.parts) >= 2:
            dirnames[:] = []
        for d in dirnames:
            name = str(rel / d) if str(rel) != "." else d
            rows.append(_row(name, notes_obsidian._lane(name, folders, unmapped)))
            if len(rows) > MAX_ROWS:
                return rows[:MAX_ROWS], True
    return rows, False


def _keep_rows(export_dir, folders, unmapped):
    from .collectors import notes_contract, notes_keep
    try:
        items = notes_keep.KeepExport().read({"export_dir": export_dir}, datetime.now(timezone.utc))
    except base.CollectorError as exc:
        raise ValueError({"export_unavailable": "That folder does not exist on this computer.",
                          "no_export_files": "No Google Keep notes were found in that folder.",
                          "bad_export_file": "A file in that folder is not a Google Keep note.",
                          "too_many_files": "That folder has too many files."}.get(exc.code, "That folder could not "
                                                                                              "be read.")) from None
    labels = sorted({f for it in items for f in it["folder"] or ()})
    cfg = {"folders": folders, "unmapped_lane": unmapped}
    rows = [_row(x, notes_contract.lane_of([x], cfg)) for x in labels[:MAX_ROWS]]
    return rows, len(labels) > MAX_ROWS


def preview(data, kind, *, folders, unmapped_lane, location=None, mailbox=None) -> dict:
    """What a setup would read, before it is saved. Reads only the local folder (Obsidian, Keep). Google Keep for
    Workspace: nothing is read or sent; the preview says what the key allows."""
    where = _check(kind, folders, unmapped_lane, location, mailbox)
    more = False
    if where == "vault":
        rows, more = _obsidian_rows(location, folders, unmapped_lane)
    elif where == "export_dir":
        rows, more = _keep_rows(location, folders, unmapped_lane)
    else:
        rows = [_row(k, v) for k, v in sorted(folders.items())]
    no_folder = None if kind == "obsidian" else ("not read" if unmapped_lane == base.IGNORE else "work")
    nd = _notes(settings._read(Path(data))[1])
    return {"contract": CONTRACT, "kind": kind, "rows": rows, "more": more, "other": TREATED[unmapped_lane],
            "no_folder": no_folder, "listed": where in ("vault", "export_dir"), "how": HOW[kind],
            "all_off": nd.get("enabled", True) is False, "wake": _wake(nd, kind),
            **({"allowing": ALLOWING.format(mailbox=mailbox.strip())} if kind == "keepworkspace" else {})}


def save(data, kind, *, enabled, folders, unmapped_lane, location=None, revision, confirm_off=None,
         declare=None, mailbox=None) -> dict:
    """Save one app's settings (only these keys of ``notes.<kind>``); every other setting is kept as it was.

    Notes switched off for every app (review revA1 F1): turning one app on turns the switch back on in the same single
    write, and every other app with saved settings that would wake up (:func:`_wake`, listed by the preview) is saved
    as off. ``confirm_off`` must name exactly those apps; anything else is refused and nothing is written.
    ``declare``: the firewall declaration Ruby offered for this app, confirmed by the person (``collectors_setup``)."""
    if type(enabled) is not bool:
        raise ValueError("Choose on or off.")
    where = _check(kind, folders, unmapped_lane, location, mailbox)
    changes = {"enabled": enabled, "folders": dict(folders), "unmapped_lane": unmapped_lane}
    if where is not None:
        changes[where] = location.strip()
    if mailbox is not None:
        changes["mailbox"] = mailbox.strip()
    raw, doc = settings._read(Path(data))
    if revision != settings._revision(raw):
        raise ValueError("Collector settings changed. Review again.")
    nd = _notes(doc)
    also = None
    if enabled and nd.get("enabled", True) is False:
        wake = sorted(w["kind"] for w in _wake(nd, kind))
        if confirm_off is None and wake or confirm_off is not None and (
                not isinstance(confirm_off, list) or sorted(confirm_off) != wake):
            raise ValueError("Not saved: notes are switched off for every notes app. Review the apps that stay off, "
                             "confirm, and save again.")
        also = {"notes": {"enabled": True}, **{f"notes.{k}": {"enabled": False} for k in wake}}
    elif confirm_off not in (None, []):
        raise ValueError("Not saved: there is nothing to confirm for this setting. Review again.")
    try:
        settings.update(data, f"notes.{kind}", changes, expected_revision=revision, also=also, declare=declare)
    except config.ConfigError as exc:
        raise ValueError(str(exc)) from None
    return status(data)
