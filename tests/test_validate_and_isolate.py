#!/usr/bin/env python3
"""Unit tests for 05.08 semantic validation, 4-class isolation, and >48h log escalation."""

import datetime as dt
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import validate_and_isolate as vi  # noqa: E402


def write_json(path: Path, obj: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, indent=2), encoding="utf-8")


def build_minimal_workspace(tmp: Path) -> None:
    write_json(tmp / "db" / "networks.json", [{"network_id": "visa"}, {"network_id": "mastercard"}])
    write_json(tmp / "db" / "currencies.json", [{"currency_code": "BRL"}, {"currency_code": "USD"}])
    write_json(tmp / "db" / "markets.json", [{"market_iso": "BR"}, {"market_iso": "US"}])
    write_json(tmp / "db" / "sources.json", [{"source_id": "src.ok1"}])
    write_json(tmp / "db" / "issuers.json", [
        {"issuer_id": "br.good_bank", "market_iso": "BR"},
        {"issuer_id": "br.bad_bank", "market_iso": "BR"},
    ])
    write_json(tmp / "db" / "taxes.json", [{
        "tax_rule_id": "br.iof.credit_intl", "revision": 1, "market_iso": "BR",
        "rate_pct": "3.50", "valid_from": "2025-05-23", "valid_until": None, "status": "active",
    }])
    write_json(tmp / "db" / "cards" / "BRL.json", {
        "schema_version": 1, "currency": "BRL",
        "rules": [
            {
                "rule_id": "br.good_bank.visa.gold.credit", "revision": 1,
                "issuer_id": "br.good_bank", "market_iso": "BR", "billing_currency": "BRL",
                "network_id": "visa", "product_id": "br.good_bank.gold", "product_name": "Gold",
                "operation": "credit_spot_purchase",
                "fx_model": {"markup_mode": "added", "markup_pct": "4.00"},
                "tax_rule_ids": ["br.iof.credit_intl"], "benefit": None,
                "scheduled_revisions": [], "valid_from": None, "valid_until": None,
                "status": "verified", "source_ids": ["src.ok1"],
            }
        ],
        "excluded": [],
    })
    write_json(tmp / "db" / "collectors.json", {
        "feeds": [
            {"feed_id": "fx.br.good", "category": "fx_rate_daily", "adapter": "bcb_dasfn_json", "issuer_id": "br.good_bank", "base_currency": "USD", "quote_currency": "BRL", "max_age_hours": 96},
            {"feed_id": "fx.br.bad", "category": "fx_rate_daily", "adapter": "bcb_dasfn_json", "issuer_id": "br.bad_bank", "base_currency": "USD", "quote_currency": "BRL", "max_age_hours": 96},
        ]
    })


class TestValidateAndIsolate(unittest.TestCase):
    def setUp(self) -> None:
        self.now = dt.datetime(2026, 12, 22, 12, 0, 0, tzinfo=dt.timezone.utc)

    def test_1_read_failure_under_48h_no_feedback_popup(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            build_minimal_workspace(tmp)
            write_json(tmp / "state" / "collector_status.json", {"feeds": {
                "fx.br.good": {"last_status": "ok", "stale": False, "last_attempt_at": "2026-12-22T12:00:00Z", "last_good_payload": {"rate": "5.90"}},
                "fx.br.bad": {"last_status": "unavailable", "http_status": 503, "first_failure_at": "2026-12-21T12:00:00Z", "last_attempt_at": "2026-12-22T12:00:00Z", "failure_duration_hours": 24.0},
            }})
            doc = vi.evaluate_workspace(tmp, now_dt=self.now)
            self.assertEqual(doc["counts_by_class"]["read_failure"], 1)
            q = doc["quarantined"][0]
            self.assertEqual(q["failure_class"], "read_failure")
            self.assertIsNone(q["error_code"])
            self.assertTrue(q["preserve_prior_data"])
            self.assertTrue(q["retry_next_run"])
            self.assertFalse(q["feedback_eligible"])
            self.assertFalse(q["prompt_error_dialog"])

    def test_2_read_failure_over_48h_escalates_cc_data_009(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            build_minimal_workspace(tmp)
            (tmp / "state").mkdir(parents=True, exist_ok=True)
            (tmp / "state" / "collector_events.jsonl").write_text(
                json.dumps({"ts": "2026-12-20T11:00:00Z", "feed_id": "fx.br.bad", "status": "unavailable"}) + "\n"
                + json.dumps({"ts": "2026-12-22T12:00:00Z", "feed_id": "fx.br.bad", "status": "unavailable"}) + "\n",
                encoding="utf-8",
            )
            write_json(tmp / "state" / "collector_status.json", {"feeds": {
                "fx.br.bad": {"last_status": "unavailable", "http_status": 503, "first_failure_at": "2026-12-20T11:00:00Z", "last_attempt_at": "2026-12-22T12:00:00Z"},
            }})
            doc = vi.evaluate_workspace(tmp, now_dt=self.now)
            q = doc["quarantined"][0]
            self.assertEqual(q["failure_class"], "read_failure")
            self.assertEqual(q["error_code"], "CC-DATA-009")
            self.assertEqual(q["short_name"], "SOURCE_READ_STALLED")
            self.assertGreater(q["failure_duration_hours"], 48.0)
            self.assertTrue(q["feedback_eligible"])
            self.assertTrue(q["prompt_error_dialog"])

    def test_3_contradiction_double_count_and_inverted_fx_isolated(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            build_minimal_workspace(tmp)
            shard = json.loads((tmp / "db" / "cards" / "BRL.json").read_text(encoding="utf-8"))
            shard["rules"].append({
                "rule_id": "br.bad_bank.visa.double.credit", "revision": 1,
                "issuer_id": "br.bad_bank", "market_iso": "BR", "billing_currency": "BRL",
                "network_id": "visa", "product_id": "br.bad_bank.double", "product_name": "Double",
                "operation": "credit_spot_purchase",
                "fx_model": {"markup_mode": "embedded", "markup_pct": "4.00"},
                "tax_rule_ids": ["br.iof.credit_intl"], "benefit": None,
                "scheduled_revisions": [], "valid_from": None, "valid_until": None,
                "status": "verified", "source_ids": ["src.ok1"],
            })
            write_json(tmp / "db" / "cards" / "BRL.json", shard)
            write_json(tmp / "state" / "collector_status.json", {"feeds": {
                "fx.br.good": {"last_status": "ok", "stale": False, "last_good_payload": {"rate": "5.90"}},
                "fx.br.bad": {"last_status": "ok", "stale": False, "last_good_payload": {"rate": "0.17"}},
            }})
            doc = vi.evaluate_workspace(tmp, now_dt=self.now)
            self.assertEqual(doc["counts_by_class"]["contradiction"], 2)
            self.assertEqual(doc["valid_counts"]["card_rules"], 1)
            self.assertEqual(doc["valid_counts"]["feeds"], 1)
            for q in doc["quarantined"]:
                self.assertEqual(q["error_code"], "CC-DATA-011")
                self.assertFalse(q["preserve_prior_data"])

    def test_4_unconfirmed_stale_feed_isolated(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            build_minimal_workspace(tmp)
            write_json(tmp / "state" / "collector_status.json", {"feeds": {
                "fx.br.bad": {"last_status": "ok", "stale": True, "delay_hours": 120.0, "last_attempt_at": "2026-12-22T12:00:00Z", "last_good_payload": {"rate": "5.90"}},
            }})
            doc = vi.evaluate_workspace(tmp, now_dt=self.now)
            q = doc["quarantined"][0]
            self.assertEqual(q["failure_class"], "unconfirmed")
            self.assertEqual(q["error_code"], "CC-DATA-012")
            self.assertTrue(q["retry_next_run"])
            self.assertTrue(q["preserve_prior_data"])
            self.assertFalse(q["feedback_eligible"])

    def test_5_confirmed_revocation_blocks_prior_and_enables_feedback(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            build_minimal_workspace(tmp)
            shard = json.loads((tmp / "db" / "cards" / "BRL.json").read_text(encoding="utf-8"))
            shard["rules"][0]["status"] = "revoked"
            write_json(tmp / "db" / "cards" / "BRL.json", shard)
            taxes = json.loads((tmp / "db" / "taxes.json").read_text(encoding="utf-8"))
            taxes[0]["status"] = "revoked"
            write_json(tmp / "db" / "taxes.json", taxes)
            doc = vi.evaluate_workspace(tmp, now_dt=self.now)
            self.assertEqual(doc["counts_by_class"]["confirmed_revocation"], 2)
            for q in doc["quarantined"]:
                self.assertEqual(q["error_code"], "CC-DATA-010")
                self.assertEqual(q["short_name"], "SOURCE_RULE_REVOKED")
                self.assertFalse(q["preserve_prior_data"])
                self.assertTrue(q["feedback_eligible"])
                self.assertTrue(q["prompt_error_dialog"])

    def test_6_independent_valid_sibling_passes_unblocked(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            build_minimal_workspace(tmp)
            write_json(tmp / "state" / "collector_status.json", {"feeds": {
                "fx.br.good": {"last_status": "ok", "stale": False, "last_good_payload": {"rate": "5.95"}},
                "fx.br.bad": {"last_status": "format_drift", "format_drift_reason": "missing_key", "first_failure_at": "2026-12-22T11:00:00Z"},
            }})
            doc = vi.evaluate_workspace(tmp, now_dt=self.now)
            self.assertEqual(doc["valid_counts"]["feeds"], 1)
            self.assertEqual(doc["valid_counts"]["card_rules"], 1)
            self.assertEqual(len(doc["quarantined"]), 1)
            self.assertEqual(doc["quarantined"][0]["target_id"], "fx.br.bad")

    def test_7_log_timestamps_authoritative_when_status_rebuilt(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            build_minimal_workspace(tmp)
            (tmp / "state").mkdir(parents=True, exist_ok=True)
            (tmp / "state" / "collector_events.jsonl").write_text(
                json.dumps({"ts": "2026-12-20T09:00:00Z", "feed_id": "fx.br.bad", "status": "format_drift"}) + "\n"
                + json.dumps({"ts": "2026-12-21T09:00:00Z", "feed_id": "fx.br.bad", "status": "format_drift"}) + "\n"
                + json.dumps({"ts": "2026-12-22T12:00:00Z", "feed_id": "fx.br.bad", "status": "format_drift"}) + "\n",
                encoding="utf-8",
            )
            # Even if status forgot first_failure_at, log timestamps prove 51h > 48h
            write_json(tmp / "state" / "collector_status.json", {"feeds": {
                "fx.br.bad": {"last_status": "format_drift", "last_attempt_at": "2026-12-22T12:00:00Z"},
            }})
            doc = vi.evaluate_workspace(tmp, now_dt=self.now)
            q = doc["quarantined"][0]
            self.assertGreaterEqual(q["failure_duration_hours"], 51.0)
            self.assertEqual(q["error_code"], "CC-DATA-009")
            self.assertTrue(q["feedback_eligible"])
            self.assertTrue(q["prompt_error_dialog"])

    def test_8_scheduled_revision_needs_a_later_start(self) -> None:
        for start, isolated in (("2027-01-01", 0), (None, 1), ("2026-01-01", 1)):
            with self.subTest(start=start), tempfile.TemporaryDirectory() as td:
                tmp = Path(td)
                build_minimal_workspace(tmp)
                path = tmp / "db" / "cards" / "BRL.json"
                shard = json.loads(path.read_text(encoding="utf-8"))
                shard["rules"][0]["valid_from"] = "2026-01-01"
                shard["rules"][0]["scheduled_revisions"] = [{"markup_pct": "2.75", "valid_from": start}]
                write_json(path, shard)
                doc = vi.evaluate_workspace(tmp, now_dt=self.now)
                self.assertEqual(doc["counts_by_class"]["contradiction"], isolated)

    def test_9_incidents_do_not_change_with_time_alone(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            build_minimal_workspace(tmp)
            write_json(tmp / "state" / "collector_status.json", {"feeds": {
                "fx.br.bad": {"last_status": "ok", "stale": True, "quote_date": "2026-12-10", "last_good_payload": {"rate": "5.90"}},
            }})
            incidents = tmp / "dist" / "v1" / "incidents.json"
            vi.evaluate_workspace(tmp, now_dt=self.now)
            before = incidents.read_bytes()
            vi.evaluate_workspace(tmp, now_dt=self.now + dt.timedelta(hours=6))
            self.assertEqual(incidents.read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
