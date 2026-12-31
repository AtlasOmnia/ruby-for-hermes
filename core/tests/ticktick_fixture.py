"""Fictional per-task blocks. The result array is a compatibility case, not a live capture."""
import json


def task_blocks(count=4):
    rows = [dict(id=f"example-{i}", title=f"Errand {i}", priority=5, status=0,
                 due_date="2026-11-23", project_id="private", is_all_day=True)
            for i in range(count)]
    return {"_meta": {}, "isError": False, "structuredContent": {"result": rows},
            "content": [{"type": "text", "text": json.dumps(row)} for row in rows]}
