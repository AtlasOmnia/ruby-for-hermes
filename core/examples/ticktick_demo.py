"""Run from core with python -B -m examples.ticktick_demo."""
import json

from ruby.ticktick import review


if __name__ == "__main__":
    sample = (b"List Name,Title,Kind,Status,Due Date,Priority\n"
              b"Garden,Plant beans,TEXT,0,2027-04-02,3\n"
              b"Garden,Seed list,NOTE,0,,0\n"
              b"Garden,Buy pots,TEXT,2,,0\n")
    print(json.dumps(review(sample, show_tasks=True), indent=2))
    try:
        review(sample + b"Garden,Unknown,TEXT,?,,0\n")
    except ValueError:
        print("Unsupported status: backup refused")
    else:
        raise AssertionError("unexpected acceptance")
