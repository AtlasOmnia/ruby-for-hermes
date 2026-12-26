"""Tests for ruby.selective_identity (synthetic records only, stdlib only)."""

import copy
import unittest

from ruby.selective_identity import relevant, valid

NOW = 1_800_000_000


def rec(**over):
    base = {
        "source": "calendar",
        "lane": "personal",
        "account": "owner_a",
        "entity": "item_1",
        "occurrence": "occ_1",
        "status": "open",
        "at": NOW + 3600,
        "observed": NOW - 60,
        "revision": 1,
        "coverage": "complete",
        "origin": "synthetic",
    }
    base.update(over)
    return base


class DictSub(dict):
    pass


class StrSub(str):
    pass


class ValidTests(unittest.TestCase):
    def test_baseline_valid(self):
        self.assertTrue(valid(rec(), NOW))

    def test_all_enums_accepted(self):
        for s in ("calendar", "todoist", "reminders"):
            self.assertTrue(valid(rec(source=s), NOW))
        for st in ("open", "confirmed", "pending", "cancelled", "partial", "done"):
            self.assertTrue(valid(rec(status=st), NOW))

    def test_freshness_boundaries(self):
        self.assertTrue(valid(rec(observed=NOW), NOW))
        self.assertTrue(valid(rec(observed=NOW - 900), NOW))
        self.assertFalse(valid(rec(observed=NOW - 901), NOW))  # stale
        self.assertFalse(valid(rec(observed=NOW + 1), NOW))  # future

    def test_missing_and_extra_keys(self):
        for key in rec():
            r = rec()
            del r[key]
            self.assertFalse(valid(r, NOW), key)
        self.assertFalse(valid(rec(title="Dentist"), NOW))
        self.assertFalse(valid(rec(raw={"id": "x"}), NOW))

    def test_non_plain_containers(self):
        self.assertFalse(valid(DictSub(rec()), NOW))
        self.assertFalse(valid(list(rec().items()), NOW))
        self.assertFalse(valid(None, NOW))
        self.assertFalse(valid("record", NOW))

    def test_bad_enums_and_scope(self):
        self.assertFalse(valid(rec(source="gmail"), NOW))
        self.assertFalse(valid(rec(source="Calendar"), NOW))
        self.assertFalse(valid(rec(lane="work"), NOW))
        self.assertFalse(valid(rec(status="booked"), NOW))
        self.assertFalse(valid(rec(coverage="partial"), NOW))
        self.assertFalse(valid(rec(origin="live"), NOW))
        self.assertFalse(valid(rec(source=StrSub("calendar")), NOW))

    def test_bad_identifiers(self):
        for key in ("account", "entity", "occurrence"):
            for bad in ("", "A", "has space", "x" * 33, "caf\u00e9", "a-b",
                        "a\n", 7, None, b"abc", StrSub("abc")):
                self.assertFalse(valid(rec(**{key: bad}), NOW), (key, bad))
            self.assertTrue(valid(rec(**{key: "x" * 32}), NOW))
            self.assertTrue(valid(rec(**{key: "0_z"}), NOW))

    def test_bad_ints(self):
        for key in ("at", "observed", "revision"):
            for bad in (True, False, 0, -1, 2147483648, 1.0, "5", None):
                self.assertFalse(valid(rec(**{key: bad}), NOW), (key, bad))
        self.assertTrue(valid(rec(at=1), NOW))
        self.assertTrue(valid(rec(at=2147483647), NOW))

    def test_bad_now(self):
        for bad in (True, 0, -5, 2147483648, float(NOW), str(NOW), None):
            self.assertFalse(valid(rec(), bad), bad)

    def test_input_not_mutated(self):
        r = rec()
        snap = copy.deepcopy(r)
        valid(r, NOW)
        self.assertEqual(r, snap)


class RelevantTests(unittest.TestCase):
    def test_different_source_same_identity_relevant(self):
        self.assertTrue(relevant(rec(), rec(source="todoist"), NOW))
        self.assertTrue(relevant(rec(source="reminders"), rec(status="done", at=5), NOW))

    def test_moved_occurrence_still_relevant(self):
        # occurrence is stable across moves; a different `at` is still the same item
        self.assertTrue(relevant(rec(), rec(source="reminders", at=NOW + 86400), NOW))

    def test_same_source_rejected(self):
        self.assertFalse(relevant(rec(), rec(revision=2), NOW))

    def test_identity_mismatch_rejected(self):
        for key, val in (("account", "owner_b"), ("entity", "item_2"), ("occurrence", "occ_2")):
            self.assertFalse(relevant(rec(), rec(source="todoist", **{key: val}), NOW), key)

    def test_invalid_target_or_record_rejected(self):
        good = rec(source="todoist")
        self.assertFalse(relevant(rec(observed=NOW - 901), good, NOW))
        self.assertFalse(relevant(rec(), rec(source="todoist", observed=NOW + 5), NOW))
        self.assertFalse(relevant(rec(title="x"), good, NOW))
        self.assertFalse(relevant(rec(), rec(source="todoist", lane="work"), NOW))
        self.assertFalse(relevant(None, good, NOW))
        self.assertFalse(relevant(rec(), good, True))

    def test_no_title_heuristic(self):
        # similar-looking identifiers are not matched
        self.assertFalse(relevant(rec(entity="item_1"), rec(source="todoist", entity="item_10"), NOW))


if __name__ == "__main__":
    unittest.main()
