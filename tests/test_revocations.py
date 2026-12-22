#!/usr/bin/env python3
"""Unit tests for 05.13: revocation register, local dates and expiry."""

import datetime as dt
import json
import tempfile
import unittest
from pathlib import Path

from test_validate_and_isolate import build_minimal_workspace, vi, write_json
import build_catalog as bc

RULE = "br.good_bank.visa.gold.credit"
TAX = "br.iof.credit_intl"


class TestRevocations(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        build_minimal_workspace(self.root)
        write_json(self.root / "db" / "markets.json", [{"market_iso": "BR", "timezone": "America/Sao_Paulo"}])

    def edit(self, name: str, change) -> None:
        path = self.root / "db" / name
        data = json.loads(path.read_text())
        change(data)
        write_json(path, data)

    def revoke(self, kind: str, target: str, day: str) -> None:
        write_json(self.root / "db" / "revocations.json", [
            {"target_type": kind, "target_id": target, "revoked_from": day, "source_ids": ["src.ok1"]}])

    def incidents(self, now: str) -> dict:
        doc = vi.evaluate_workspace(self.root, dt.datetime.fromisoformat(now))
        return {q["target_id"]: (q["failure_class"], q["preserve_prior_data"], q["reason"]) for q in doc["quarantined"]}

    def test_revocation_starts_at_local_midnight_even_if_the_rule_looks_verified(self) -> None:
        self.revoke("card_rule", RULE, "2026-12-22")
        self.assertEqual(self.incidents("2026-12-22T02:59:00+00:00"), {})
        self.assertEqual(self.incidents("2026-12-22T03:00:00+00:00"),
                         {RULE: ("confirmed_revocation", False, "revoked_from:2026-12-22")})

    def test_only_a_later_revision_ends_a_revocation(self) -> None:
        self.revoke("tax_rule", TAX, "2026-12-22")
        self.assertIn(TAX, self.incidents("2026-12-23T12:00:00+00:00"))
        self.edit("taxes.json", lambda t: t[0].update(valid_from="2026-12-22"))
        self.assertEqual(self.incidents("2026-12-23T12:00:00+00:00"), {})

    def test_expired_and_unconfirmed(self) -> None:
        self.edit("taxes.json", lambda t: t[0].update(valid_until="2026-12-21"))
        self.edit("cards/BRL.json", lambda c: c["rules"][0].update(unconfirmed_since="2026-12-22"))
        self.assertEqual(self.incidents("2026-12-22T02:59:00+00:00"), {})
        self.assertEqual(self.incidents("2026-12-22T03:00:00+00:00"), {
            TAX: ("unconfirmed", False, "tax_validity_expired:2026-12-21"),
            RULE: ("unconfirmed", True, "rule_unconfirmed_since:2026-12-22"),
        })

    def test_scheduled_revision_replaces_the_ended_one_only_from_its_start(self) -> None:
        self.edit("cards/BRL.json", lambda c: c["rules"][0].update(
            valid_until="2026-12-31", scheduled_revisions=[{"revision": 2, "valid_from": "2027-01-04", "markup_pct": "5"}]))
        self.assertIn(RULE, self.incidents("2027-01-02T12:00:00+00:00"))
        self.assertEqual(self.incidents("2027-01-04T12:00:00+00:00"), {})

    def test_published_revocations_are_permanent(self) -> None:
        old = [{"target_type": "tax_rule", "target_id": TAX, "revoked_from": "2026-12-22", "source_ids": ["a"]}]
        bc.check_revocations_kept(old, old + [old[0] | {"target_id": "other"}])
        for changed in ([], [old[0] | {"revoked_from": "2027-12-22"}]):
            with self.assertRaises(SystemExit):
                bc.check_revocations_kept(old, changed)


if __name__ == "__main__":
    unittest.main()
