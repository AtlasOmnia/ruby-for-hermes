"""Optional offline join for isolated synthetic previews. No store access.

The trusted host owns exact scan-to-native bindings, a complete current
snapshot and explicit calendar blocks. Never build these from candidate text.
Stage only Selection.eligible rows in a fresh pool BEFORE calling tick; a
missing lookup alone does not stop a normal offer. Serialize host changes.
Detached rows lack source_profile: the host must verify original ownership
before staging. Pass the same Selection's bound lookup and grant directly
for PreviewJudgment to recheck the pool owner and private profile.
"""
from copy import deepcopy
from dataclasses import dataclass
import re

from . import personal, wake
from .preview_cycle import Grant, Record


@dataclass(frozen=True, repr=False)
class Binding:
    grant: Grant
    row: dict  # detached candidate_records output
    uid: str
    revision: int
    observed: int
    until: int
    record: Record
    absence_confirmed: bool = False


@dataclass(frozen=True, repr=False)
class Block:
    """User-assigned calendar mode, independent of any particular item."""
    grant: Grant
    origin: str
    start: int
    until: int
    context: str


@dataclass(frozen=True, repr=False)
class Snapshot:
    grant: Grant
    entries: tuple[Binding, ...]
    blocks: tuple[Block, ...] = ()


@dataclass(frozen=True, repr=False)
class Result:
    status: str = "unknown"
    deadline: bool | None = None
    eligible: bool = False
    item: dict | None = None


def _epoch(v):
    return type(v) is int and 0 <= v < 253402300800


def _slug(v):
    return type(v) is str and re.fullmatch(r"[a-z][a-z0-9_-]{0,63}", v)


def _grant(g):
    return (type(g) is Grant and _slug(g.profile) and _slug(g.account)
            and type(g.epoch) is int and 0 < g.epoch < 2**63
            and type(g.sources) is tuple and all(type(x) is str for x in g.sources)
            and g.sources in (("native",), ("native", "calendar"), ("calendar", "native")))


def _context(s, now):
    if "calendar" not in s.grant.sources or type(s.blocks) is not tuple:
        return None
    active = []
    for block in s.blocks:
        if not (type(block) is Block and _grant(block.grant) and block.grant == s.grant
                and type(block.origin) is str and block.origin == "explicit_user"
                and _epoch(block.start) and _epoch(block.until)
                and block.start < block.until <= block.start + 86400
                and type(block.context) is str and block.context in personal._CONTEXTS):
            return None
        if block.start <= now < block.until:
            active.append(block.context)
    return active if len(active) == 1 else None


def _candidate(row):
    return (type(row) is dict and row.keys() - {"said_at"} == {"candidate_id", "ref", "lane", "source", "fetched_at",
                                                "kind", "text", "due", "local_only"}
            and type(row["candidate_id"]) is int and row["candidate_id"] > 0
            and all(type(row[k]) is str for k in ("ref", "lane", "source", "fetched_at", "kind", "text"))
            and type(row.get("said_at", "")) is str
            and type(row["local_only"]) is bool and type(row["due"]) in (str, type(None))
            and row["source"] == "session_scan" and row["kind"] == "commitment"
            and row["lane"] in ("personal", "work", "business")
            and re.fullmatch(r"scan:[0-9a-f]{24}", row["ref"]))


def _agrees(raw, due):
    if raw is None or due is None:
        return raw is due
    if not _epoch(due) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}", raw):
        return False
    when, _ = wake.parse_when(raw)
    return (when is not None and when.replace(fold=0).utcoffset() == when.replace(fold=1).utcoffset()
            and when.timestamp() == due)


def _binding_shape(b, g):
    # Establish identities across the entire snapshot, even for expired rows.
    # Keep scalar types strict: snapshot equality alone equates True and 1.
    if not (type(b) is Binding and _grant(b.grant) and b.grant == g and _candidate(b.row)
            and _slug(b.uid) and type(b.revision) is int and 0 < b.revision < 2**63
            and _epoch(b.observed) and _epoch(b.until) and type(b.absence_confirmed) is bool):
        return False
    r = b.record
    if not (type(r) is Record and _slug(r.profile) and _slug(r.account)
            and (r.profile, r.account) == (g.profile, g.account)
            and type(r.revision) is int and r.revision == b.revision and r.fact is None
            and type(r.hotels) is tuple and not r.hotels and type(r.contexts) is tuple and not r.contexts):
        return False
    f = r.native
    return (type(f) is dict and f.keys() == {"id", "topic", "observed", "due", "cents", "verified", "routine", "status"}
            and _slug(f["id"]) and f["id"] == b.uid and type(f["verified"]) is bool
            and _epoch(f["observed"]) and f["observed"] == b.observed
            and type(f["status"]) is str and f["status"] in ("ready", "resolved")
            and type(f["topic"]) is str and f["topic"] in personal._TOPICS and type(f["routine"]) is bool
            and (f["cents"] is None or type(f["cents"]) is int and 0 <= f["cents"] <= 10**12)
            and not (b.absence_confirmed and f["due"] is not None) and (f["due"] is None or _epoch(f["due"])))


def _valid(s, now):
    if not (type(s) is Snapshot and _grant(s.grant) and _epoch(now) and type(s.entries) is tuple
            and all(_binding_shape(b, s.grant) for b in s.entries)):
        return False
    return (len(s.entries) == len({b.uid for b in s.entries}) == len({b.row["ref"] for b in s.entries})
            == len({b.row["candidate_id"] for b in s.entries}))


def project(row, snapshot, now):
    """Partial facts are not permission. An elapsed deadline is not completion."""
    if not _candidate(row) or not _valid(snapshot, now):
        return Result()
    for b in snapshot.entries:
        if b.row != row:
            continue
        f = b.record.native
        if not (f["verified"] and b.observed <= now < b.until and now - b.observed <= 86400
                and _agrees(row["due"], f["due"])):
            return Result()
        deadline = True if f["due"] is not None else False if b.absence_confirmed else None
        if f["status"] != "ready" or deadline is None or (deadline and f["due"] <= now):
            return Result(f["status"], deadline)
        contexts = _context(snapshot, now)
        item = None if not contexts else dict(topic=f["topic"], contexts=contexts, routine=f["routine"],
                                              deadline=deadline, cents=f["cents"])
        return Result("ready", deadline, True, item)
    return Result()


class Selection:
    """One fixed-second preview. Pass lookup and grant together to PreviewJudgment."""
    def __init__(self, expected, read, clock):
        self._read, self._clock = read, clock
        self._now = clock()
        self._snapshot = deepcopy(read())
        self._ok = bool(_grant(expected) and _valid(self._snapshot, self._now)
                        and self._snapshot.grant == expected)
        self._admitted = []

    def grant(self):
        if not self._ok:
            return None
        self._ok = False  # a failed read also permanently invalidates this selection
        current = self._read()
        now = self._clock()
        if (now != self._now or not _valid(current, now) or current != self._snapshot
                or _context(current, now) != _context(self._snapshot, now)):
            return None
        self._ok = True
        return str(current.grant.epoch)

    def eligible(self, row):
        if self.grant() is None or not project(row, self._snapshot, self._now).eligible:
            return False
        self._admitted.append(row.copy())
        return True

    @property
    def profile(self):
        return self._snapshot.grant.profile

    def lookup(self, row):
        return self.resolve(row).item

    def resolve(self, row):
        """Like lookup, but retain verified deadline facts without a calendar label."""
        if self.grant() and _candidate(row) and row in self._admitted:
            result = project(row, self._snapshot, self._now)
            if result.eligible:
                return result
        self._ok = False
        raise ValueError("preview evidence unavailable")
