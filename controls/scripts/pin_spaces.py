"""Rebuild or verify the reviewed Spaces child file allowlist (stdlib only)."""
import argparse
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PIN = ROOT / 'dashboard/spaces_trust.json'
MODULES = """__init__ collectors/__init__ collectors/base collectors/config goal_help goal_offers goals handling hours
paths planning_firewall research_mode research_worker schedule secrets sqlite_observer stable_read store win_io
hands/__init__ hands/authority hold_lock review_epoch missions/__init__ missions/permissions spaces/__init__ spaces/contract
spaces/cli spaces/policy spaces/service spaces/storage spaces/schema spaces/templates spaces/builder spaces/refresh
spaces/handoff spaces/conversation spaces/news spaces/worker spaces/feeds spaces/relevance outbound_http"""


def build(core):
    names = ['ruby_spaces.py', *('ruby/' + name + '.py' for name in MODULES.split())]
    return {name: hashlib.sha256((core / name).read_bytes()).hexdigest() for name in names}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('core', type=Path)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    raw = (json.dumps(build(args.core), indent=2, sort_keys=True) + '\n').encode()
    if args.check:
        if PIN.read_bytes() != raw:
            raise SystemExit('Spaces trust manifest drift')
    else:
        PIN.write_bytes(raw)
