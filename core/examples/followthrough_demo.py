"""Run from core: python -m examples.followthrough_demo --port PORT --model ID."""
import argparse
import json
from pathlib import Path
import subprocess
import sys
import tempfile


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--model", required=True)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as root:
        key = dict(scope="fiction", item="M4")
        goal = "Get the supplier delivery date for order M4"

        def step(now, op, **fields):
            command = [sys.executable, "-B", "-m", "ruby.followthrough", "--simulation",
                       str(Path(root) / "simulation"), "--now", str(now),
                       "--port", str(args.port), "--model", args.model]
            data = json.dumps(dict(key, op=op, **fields))
            response = subprocess.run(command, input=data, capture_output=True, text=True,
                                      timeout=85, check=True)
            print(now, response.stdout.strip(), flush=True)
            return json.loads(response.stdout)

        step(0, "open", goal=goal, check_at=1000, deadline=2000)
        step(500, "update", observed_at=500, text="Automatic reply: away until Monday.")
        update = dict(observed_at=1000, text="We are still checking availability.")
        due = step(1000, "update", **update)
        replay = step(1001, "update", **update)
        proof = dict(key, goal=goal, observed_at=1900, result="achieved")
        resolved = step(1900, "record", proof=proof, text="Order M4 arrives May 8.")
        final = step(2000, "check")
        if (not due.get("interpretation") or not due.get("draft") or
                [r["action"] for r in (due, replay, resolved, final)] != ["prepare", "quiet", "complete", "quiet"]):
            raise SystemExit("Local follow-through example did not pass")


if __name__ == "__main__":
    main()
