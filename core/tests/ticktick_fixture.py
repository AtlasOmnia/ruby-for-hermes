"""Fictional per-task blocks. Field types from issue #50; all values invented."""
import json


def task_blocks(count=4):
    rows = [dict(id=f"example-{i}", title=f"Errand {i}", priority=5, status=0,
                 due_date="2026-11-23T00:00:00-0500", project_id="private", is_all_day=True,
                 timezone="America/New_York", kind="TEXT", is_floating=False)
            for i in range(count)]
    if rows:  # Optional keys need not appear on every task.
        rows[0].update(column_id="example", column_name="Later", content="private", desc="private",
                       created_time="2026-11-19T12:00:00-0500", modified_time="2026-11-20T12:00:00-0500",
                       start_date="2026-11-23T00:00:00-0500", etag="example", progress=0, sort_order=1,
                       repeat_flag="", repeat_from="", reminders=["example"], tags=["example"])
    return {"_meta": {}, "isError": False, "structuredContent": {"result": rows},
            "content": [{"type": "text", "text": json.dumps(row)} for row in rows]}
