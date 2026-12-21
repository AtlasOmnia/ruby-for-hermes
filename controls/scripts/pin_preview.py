"""Print offline Controls pins from a provenance-checked core; --check verifies only."""
import argparse
import ast
import hashlib
from pathlib import Path

COMMON = ("__init__", "preview_controls", "win_io", "missions/__init__", "missions/permissions")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("core", type=Path)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    plugin = Path(__file__).resolve().parents[1] / "dashboard/plugin_api.py"
    for feature in ("personal", "community"):
        name = feature.upper() + "_PREVIEW_TRUST"
        files = ["ruby/" + mod + ".py" for mod in (*COMMON, feature)]
        if not (args.core / files[-1]).exists():
            print("#", feature, "absent")
            continue
        pins = {rel: hashlib.sha256((args.core / rel).read_bytes()).hexdigest() for rel in files}
        if args.check:
            values = [ast.literal_eval(node.value) for node in ast.parse(plugin.read_text(encoding="utf8")).body
                      if isinstance(node, ast.Assign) and getattr(node.targets[0], "id", None) == name]
            if values != [pins]:
                raise SystemExit(name + " mismatch")
            print(name, "current")
        else:
            print(name + " = {")
            for rel, digest in pins.items():
                print(f'    "{rel}": "{digest}",')
            print("}")


if __name__ == "__main__":
    main()
