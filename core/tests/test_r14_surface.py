from io import BytesIO, StringIO
import json
from examples.opportunity_review import main
from test_r14_integration import feed, NOW


def call(*docs):
    raw = b"".join(json.dumps(doc).encode()+b"\n" for doc in docs)
    out = StringIO()
    rc = main(["--fictional"], BytesIO(raw), out)
    return rc, [json.loads(s) for s in out.getvalue().splitlines()]


def test_explicit_only():
    out = StringIO()
    assert main([], BytesIO(b"not allowed"), out) == 2 and not out.getvalue()


def test_surface(feed):
    entry = dict(now=NOW, generation=1, snapshot=feed)
    rc, rows = call(entry, entry)
    assert rc == 0 and len(rows) == 2 and "Silver Tide" in rows[0]["message"]
    assert rows[1]["message"] is None and not any("band1" in str(r) for r in rows)
    assert call(dict(entry, extra="discard")) == (1, [{"status":"refused"}])
    assert call(dict(entry, generation=False))[0] == 1


def test_never_reveal_unknown_text(feed):
    feed["planning"]["tasks"][0]["label"] = "private input"
    rc, out = call(dict(now=NOW, generation=1, snapshot=feed))
    assert rc == 1 and 'private' not in str(out)
