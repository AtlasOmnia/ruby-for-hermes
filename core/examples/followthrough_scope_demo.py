"""Run a fictional day without a model, delivery, or a scheduler."""
from pathlib import Path
from tempfile import TemporaryDirectory

from ruby.followthrough import execute


def main():
    with TemporaryDirectory() as root:
        store = Path(root) / "day"
        scope = "fiction"
        goals = {"B1": "Get landscaping quote", "A2": "Verify payment", "K3": "Confirm location",
                 "S4": "Submit renewal", "R5": "Collect refund", "V6": "Obtain access code"}

        def event(i, op, **fields):
            return dict(scope=scope, item=i, op=op, **fields)

        def proof(i, t, result="achieved", owner=False):
            data = dict(scope=scope, item=i, goal=goals[i], observed_at=t, result=result)
            return event(i, "confirm", confirmation=data) if owner else event(i, "record", proof=data)

        def tick(t, *events):
            out = execute(store, t, dict(scope=scope, op="cycle", events=list(events)))
            assert not out["delivered"]
            print(f"tick {t} | rejected {out['rejected']} |", out["briefing"] or "quiet")
            return [line["item"] for line in out["items"]]

        print("Synthetic briefing only. Generation does not acknowledge delivery.")
        tick(0, *(event(i, "open", goal=g, check_at=10, deadline=d)
                  for (i, g), d in zip(goals.items(), (90, 40, 60, 10, 80, 50))))
        tick(1, event("A2", "update", observed_at=1, text="Reports disagree"))
        tick(2, proof("A2", 2, "conflict"))
        tick(3, proof("A2", 3))
        tick(4, event("K3", "update", observed_at=4, text="Location still missing"),
             event("V6", "update", observed_at=4, text="New deadline tick 8"))
        tick(5, proof("R5", 5), event("B1", "snooze", revision=1, until=15))
        change = event("V6", "reschedule", authority="record", revision=1, goal=goals["V6"],
                       observed_at=6, check_at=7, deadline=8)
        tick(6, change)
        assert tick(7) == ["V6"]
        assert tick(8) == ["V6"]
        assert not tick(9, change)
        assert tick(10) == ["S4", "A2", "K3"]
        assert not tick(11)
        tick(12, proof("S4", 12, owner=True), proof("A2", 12, owner=True),
             event("K3", "snooze", revision=1, until=19))
        tick(13, proof("R5", 13, "reversed"))
        assert tick(15) == ["B1"]
        assert tick(19) == ["K3"]


if __name__ == "__main__":
    main()
