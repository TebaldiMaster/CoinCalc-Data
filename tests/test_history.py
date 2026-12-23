"""A change keeps the earlier terms, and the build refuses one that does not."""
import copy
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
from history import change, history_issue, lost_history

TODAY = "2028-06-30"


class HistoryTest(unittest.TestCase):
    def setUp(self):
        rules = json.loads((ROOT / "db/cards/BRL.json").read_text())["rules"]
        self.rule = next(r for r in rules if r["fx_model"]["markup_mode"] == "added")
        self.old = copy.deepcopy(self.rule)

    def test_a_change_keeps_the_earlier_terms(self):
        change(self.rule, "2027-03-01", "9.5", True, False, TODAY)
        change(self.rule, "2028-01-10", "0", False, False, TODAY)
        first, second = self.rule["history"]
        self.assertEqual((first["fx_model"], first["valid_from"], first["replaced_on"], first["end_detected"]),
                         (self.old["fx_model"], None, "2027-03-01", True))
        self.assertEqual((second["fx_model"]["markup_pct"], second["valid_from"], second["replaced_on"]), ("9.5", "2027-03-01", "2028-01-10"))
        self.assertNotIn("end_detected", second)
        self.assertEqual((self.rule["fx_model"]["markup_mode"], self.rule["valid_from"], self.rule["revision"]), ("zero", "2028-01-10", self.old["revision"] + 2))
        self.assertEqual(lost_history([self.old], [self.rule], TODAY), [])

    def test_scheduled_terms_are_archived_with_the_rule(self):
        self.rule |= {"valid_until": "2026-12-31", "scheduled_revisions": [{"revision": 2, "valid_from": "2027-01-01", "markup_pct": "2.75"}]}
        old = copy.deepcopy(self.rule)
        change(self.rule, "2028-01-10", "3", False, False, TODAY)
        self.assertEqual((self.rule["scheduled_revisions"], self.rule["history"][0]["scheduled_revisions"]), ([], old["scheduled_revisions"]))
        dropped = old | {"scheduled_revisions": []}
        self.assertEqual(lost_history([old], [dropped], TODAY), [old["rule_id"]])  # it was already in force
        self.assertEqual(lost_history([old], [dropped], "2026-12-22"), [])

    def test_the_build_finds_a_lost_change(self):
        self.rule["fx_model"]["markup_pct"] = "9.5"
        self.assertEqual(lost_history([self.old], [self.rule], TODAY), [self.old["rule_id"]])
        corrected = copy.deepcopy(self.old)
        change(corrected, None, "9.5", False, True, TODAY)
        self.assertEqual((lost_history([self.old], [corrected], TODAY), corrected.get("history")), ([], None))
        change(self.old, "2027-03-01", "9.5", False, False, TODAY)
        self.assertEqual(lost_history([self.old], [self.old | {"history": []}], TODAY), [self.old["rule_id"]])

    def test_dates(self):
        for start in (None, "2028-07-01"):  # missing or in the future
            with self.assertRaises(SystemExit):
                change(self.rule, start, "9", False, False, TODAY)
        change(self.rule, "2027-03-01", "9", False, False, TODAY)
        with self.assertRaises(SystemExit):
            change(self.rule, "2027-03-01", "8", False, False, TODAY)
        self.assertIsNone(history_issue(self.rule))
        self.assertEqual(history_issue(self.rule | {"valid_from": "2027-04-01"}), "history_not_followed_by_the_current_terms")
        self.rule["history"][0]["replaced_on"] = "03/2027"
        self.assertEqual(history_issue(self.rule), "invalid_history")

    def test_dates_of_the_evidence(self):
        entry = {"revision": 1, "fx_model": {}, "benefit": None, "valid_from": None, "replaced_on": "2026-06-10", "last_seen": "2026-06-10"}
        rule = {"rule_id": "x", "revision": 2, "valid_from": "2026-06-10", "verified_at": "2026-12-21", "history": [entry]}
        self.assertEqual(history_issue(rule), "history_last_seen_out_of_order")
        entry["last_seen"] = "2026-06-09"
        self.assertIsNone(history_issue(rule))
        self.assertEqual(history_issue(rule | {"confirmed_since": "2026-12-22"}), "confirmed_after_verified")

    def test_brazilian_tax_has_no_gap(self):
        iof = next(t for t in json.loads((ROOT / "db/taxes.json").read_text()) if t["tax_rule_id"] == "br.iof.credit_intl")
        self.assertIsNone(history_issue(iof))
        self.assertEqual([e["rate_pct"] for e in iof["history"]], ["6.38", "5.38", "4.38", "3.38"])


if __name__ == "__main__":
    unittest.main()
