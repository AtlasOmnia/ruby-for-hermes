"""Local-only JSONL console for a single fictional practice profile. Never dispatches."""
from contextlib import closing
import json
import sqlite3
import sys

from ruby.preview_opportunities import Permit, Practice, decode


def main(args, input_stream, out):
    if args != ["--fictional"]:
        return 2
    with closing(sqlite3.connect(":memory:")) as db:
        while True:
            raw = input_stream.readline(1048577)
            if not raw:
                return 0
            try:
                row = decode(raw)
                if row.keys() != {"now", "generation", "snapshot"}:
                    raise ValueError
                permit = Permit("practice", row["generation"], True, True, True)
                host = Practice(db, lambda: permit, lambda: row["snapshot"], lambda: row["now"])
                result = host.review()
                item = next(iter(result["items"]), {})
                output = {"status": "practice", "message": result["reply"] or item.get("text"),
                          "receipt": item.get("id"), "evidence": item.get("evidence", []),
                          "counts": result["counts"]}
            except (ValueError, RecursionError):
                print(json.dumps({"status": "refused"}), file=out, flush=True)
                return 1
            print(json.dumps(output, ensure_ascii=True), file=out, flush=True)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:], sys.stdin.buffer, sys.stdout))
