"""Review an explicitly selected TickTick CSV backup in memory only."""
from __future__ import annotations

import argparse
import csv
import io
import json
import os
from pathlib import Path
import stat
import sys

MAX_BYTES = 8 * 1024 * 1024
MAX_ROWS = 50_000


def _read(path: Path) -> bytes:
    if (str(path).startswith(("//", "\\\\")) or path.suffix.lower() != ".csv"
            or not stat.S_ISREG(path.lstat().st_mode)):
        raise ValueError("expected a regular CSV file")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    with os.fdopen(os.open(path, flags | getattr(os, "O_BINARY", 0)), "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_BYTES:
            raise ValueError("invalid backup file")
        data = stream.read(MAX_BYTES + 1)
        if len(data) != info.st_size or b"\0" in data:
            raise ValueError("invalid backup data")
        return data


def review(data: bytes, *, show_tasks: bool = False) -> dict:
    if len(data) > MAX_BYTES:
        raise ValueError("backup too large")
    rows = csv.reader(io.StringIO(data.decode("utf-8-sig"), newline=""), strict=True)
    for index, row in enumerate(rows):
        if index >= 32:
            raise ValueError("missing header")
        header = [key.strip().lower() for key in row]
        if {"list name", "title", "status"}.issubset(header):
            if len(set(header)) != len(header) or len(header) > 128:
                raise ValueError("ambiguous header")
            break
        if row and any(header) and not header[0].startswith(("date:", "version:", "status:")):
            raise ValueError("unexpected preamble")
    else:
        raise ValueError("missing header")

    tasks = []
    total = opened = 0
    for row in rows:
        if not row:
            continue
        total += 1
        if total > MAX_ROWS or len(row) != len(header):
            raise ValueError("invalid row count or width")
        fields = dict(zip(header, row))
        status = fields["status"].strip()
        kind = fields.get("kind", "TEXT").strip().upper()
        if status not in {"0", "1", "2", "-1"} or kind not in {"TEXT", "CHECKLIST", "NOTE"}:
            raise ValueError("unsupported status or kind")
        if status != "0" or kind == "NOTE":
            continue
        if not fields["title"].strip():
            raise ValueError("missing open task title")
        opened += 1
        if show_tasks:
            tasks.append({"title": fields["title"], "list": fields["list name"],
                          "due": fields.get("due date", ""), "priority": fields.get("priority", "")})
    result = {"open": opened, "excluded": total - opened}
    return {**result, "tasks": tasks} if show_tasks else result


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("backup", type=Path, help="local TickTick .csv file")
    parser.add_argument("--show-tasks", action="store_true", help="include private task details on stdout")
    args = parser.parse_args(argv)
    try:
        result = review(_read(args.backup), show_tasks=args.show_tasks)
    except (OSError, ValueError, csv.Error):
        print("Cannot review backup: check file access, CSV format and limits (docs/TICKTICK.md).", file=sys.stderr)
        return 2
    print(json.dumps(result, ensure_ascii=True, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
