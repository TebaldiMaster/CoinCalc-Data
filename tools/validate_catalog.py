#!/usr/bin/env python3
"""Strict integrity validator for CoinCalc-Data db/ and dist/v1/."""

import datetime as dt
import hashlib
import json
import re
import subprocess
from pathlib import Path

from history import history_issue

ROOT = Path(__file__).resolve().parent.parent
DB_DIR = ROOT / "db"
DIST_DIR = ROOT / "dist" / "v1"
DEC_RE = re.compile(r"^[0-9]+(\.[0-9]+)?$")


def load_json(path: Path) -> object:
    return json.loads(path.read_text(encoding="utf-8"))


def check_decimal_str(val: object, ctx: str) -> None:
    if val is None:
        return
    assert isinstance(val, str) and not isinstance(val, float), f"{ctx}: must be decimal str, got {type(val).__name__}={val!r}"
    assert DEC_RE.match(val), f"{ctx}: invalid decimal grammar {val!r}"


def check_date(val: object, ctx: str) -> None:
    if val is not None:
        assert isinstance(val, str) and dt.date.fromisoformat(val).isoformat() == val, f"{ctx}: invalid date {val!r}"


def main() -> None:
    manifest = load_json(DIST_DIR / "manifest.json")
    metadata = load_json(DIST_DIR / "metadata.json")
    taxes_doc = load_json(DIST_DIR / "taxes.json")

    networks = {n["network_id"]: n for n in metadata["networks"]}
    currencies = {c["currency_code"]: c for c in metadata["currencies"]}
    markets = {m["market_iso"]: m for m in metadata["markets"]}
    issuers = {i["issuer_id"]: i for i in metadata["issuers"]}
    sources = {s["source_id"]: s for s in metadata["sources"]}
    taxes = {t["tax_rule_id"]: t for t in taxes_doc["rules"]}

    assert len(networks) == 8, f"Expected 8 networks, got {len(networks)}"
    assert len(currencies) == 38, f"Expected 38 currencies, got {len(currencies)}"
    assert len(markets) == 62, f"Expected 62 markets, got {len(markets)}"
    assert len(networks) == len(metadata["networks"])
    assert len(currencies) == len(metadata["currencies"])
    assert len(markets) == len(metadata["markets"])
    assert len(issuers) == len(metadata["issuers"])
    assert len(sources) == len(metadata["sources"])
    assert len(taxes) == len(taxes_doc["rules"])

    for s in sources.values():
        assert "vertexaisearch" not in s["url"], f"vertexaisearch leak in {s}"

    for t in taxes.values():
        assert t["market_iso"] in markets, f"FK market missing in tax {t['tax_rule_id']}"
        check_decimal_str(t["rate_pct"], f"tax {t['tax_rule_id']}.rate_pct")
        for key in ("valid_from", "valid_until"):
            check_date(t[key], f"tax {t['tax_rule_id']}.{key}")
        for sr in t.get("scheduled_revisions", []):
            check_decimal_str(sr["rate_pct"], f"tax {t['tax_rule_id']}.scheduled_revisions.rate_pct")
            check_date(sr["valid_from"], f"tax {t['tax_rule_id']}.scheduled_revisions.valid_from")
        assert not history_issue(t), f"tax {t['tax_rule_id']}: {history_issue(t)}"
        for entry in t.get("history", []):
            check_decimal_str(entry["rate_pct"], f"tax {t['tax_rule_id']}.history.rate_pct")
        for sid in {*t.get("source_ids", []), *(s for e in t.get("history", []) for s in e.get("source_ids", []))}:
            assert sid in sources, f"FK source {sid} missing in tax {t['tax_rule_id']}"

    for i in issuers.values():
        assert i["market_iso"] in markets, f"FK market missing in issuer {i['issuer_id']}"
        if i["fx_source_id"] is not None:
            assert i["fx_source_id"] in sources, f"FK fx_source_id missing in issuer {i['issuer_id']}"

    for m in markets.values():
        assert m["billing_currency"] in currencies
        for tid in m["default_tax_rule_ids"]:
            assert tid in taxes

    db_shards = sorted((DB_DIR / "cards").glob("*.json"))
    dist_shards = sorted((DIST_DIR / "currencies").glob("*.json"))
    assert len(db_shards) == 38 and len(dist_shards) == 38, f"Expected 38 shards, got db={len(db_shards)}, dist={len(dist_shards)}"
    assert [p.name for p in db_shards] == [p.name for p in dist_shards]

    seen_rules = set()
    seen_entries = set()
    ver_count = unavail_count = sanc_count = elo_count = waf_count = absa_sched_count = 0

    for p in dist_shards:
        shard = load_json(p)
        cur = shard["currency"]
        assert cur in currencies and p.stem == cur
        for r in shard["rules"]:
            assert r["rule_id"] not in seen_rules, f"Duplicate rule_id {r['rule_id']}"
            seen_rules.add(r["rule_id"])
            assert r["issuer_id"] in issuers
            assert r["market_iso"] in markets
            assert r["billing_currency"] == cur
            assert r["network_id"] in networks
            for tid in r["tax_rule_ids"]:
                assert tid in taxes
            for sid in r["source_ids"]:
                assert sid in sources
            for key in ("valid_from", "valid_until", "verified_at", "confirmed_since", "unconfirmed_since"):
                check_date(r.get(key), f"{r['rule_id']}.{key}")
            fx = r["fx_model"]
            check_decimal_str(fx["markup_pct"], f"{r['rule_id']}.markup_pct")
            check_decimal_str(fx["fixed_fee_amount"], f"{r['rule_id']}.fixed_fee_amount")
            if r["benefit"]:
                check_decimal_str(r["benefit"].get("rebate_pct"), f"{r['rule_id']}.benefit.rebate_pct")
                check_decimal_str(r["benefit"].get("effective_tax_pct"), f"{r['rule_id']}.benefit.effective_tax_pct")
            for sr in r["scheduled_revisions"]:
                check_decimal_str(sr.get("markup_pct"), f"{r['rule_id']}.scheduled_revisions.markup_pct")
                check_date(sr["valid_from"], f"{r['rule_id']}.scheduled_revisions.valid_from")
                absa_sched_count += 1
            assert not history_issue(r), f"{r['rule_id']}: {history_issue(r)}"
            for entry in r.get("history", []):
                check_decimal_str(entry["fx_model"]["markup_pct"], f"{r['rule_id']}.history.markup_pct")
                assert set(entry.get("source_ids", [])) <= set(sources), f"FK source missing in history of {r['rule_id']}"
            ver_count += 1
            if r["network_id"] == "elo":
                elo_count += 1
            if r.get("fallback_notice") == "waf_daily_collection_fallback_to_estimate":
                waf_count += 1

        for e in shard["excluded"]:
            assert e["entry_id"] not in seen_entries, f"Duplicate entry_id {e['entry_id']}"
            seen_entries.add(e["entry_id"])
            assert e["issuer_id"] in issuers
            assert e["market_iso"] in markets
            assert e["billing_currency"] == cur
            if e["network_id"] is not None:
                assert e["network_id"] in networks
            for sid in e["source_ids"]:
                assert sid in sources
            if e["status"] == "sanctioned":
                sanc_count += 1
            else:
                unavail_count += 1

    # The register outlives the rules, so an ID that is no longer in the catalog is fine.
    revocations = load_json(DIST_DIR / "revocations.json")["revocations"]
    revoked = {(r["target_type"], r["target_id"]) for r in revocations}
    assert len(revocations) == len({(r["target_type"], r["target_id"], r["revoked_from"]) for r in revocations})
    for r in revocations:
        assert r["target_type"] in ("card_rule", "tax_rule")
        assert r["revoked_from"], f"{r['target_id']}: revoked_from missing"
        check_date(r["revoked_from"], f"{r['target_id']}.revoked_from")
        assert r["source_ids"] and all(s in sources for s in r["source_ids"]), f"{r['target_id']}: revocation without a source"
    for t in taxes.values():
        assert t["status"] != "revoked" or ("tax_rule", t["tax_rule_id"]) in revoked, f"{t['tax_rule_id']} is not in the register"

    assert ver_count == 640, f"Expected 640 verified, got {ver_count}"
    assert unavail_count == 79, f"Expected 79 unavailable, got {unavail_count}"
    assert sanc_count == 5, f"Expected 5 sanctioned, got {sanc_count}"
    assert elo_count == 15, f"Expected 15 Elo, got {elo_count}"
    assert waf_count == 28, f"Expected 28 waf_fallback, got {waf_count}"
    assert absa_sched_count == 3, f"Expected 3 scheduled_2027, got {absa_sched_count}"

    # Verify manifest SHA-256 & byte lengths
    assert len(manifest["files"]) == 43, f"Expected 43 dist files, got {len(manifest['files'])}"
    for _, meta in manifest["files"].items():
        fp = DIST_DIR / meta["path"]
        raw = fp.read_bytes()
        assert len(raw) == meta["bytes"], f"Byte mismatch for {meta['path']}"
        assert hashlib.sha256(raw).hexdigest() == meta["sha256"], f"SHA-256 mismatch for {meta['path']}"

    # Verify no private files tracked (only .gitkeep and README.md)
    tracked_priv = subprocess.run(
        ["git", "-C", str(ROOT), "ls-files", "private/"], capture_output=True, text=True
    ).stdout.splitlines()
    for tp in tracked_priv:
        assert tp in ("private/.gitkeep", "private/README.md"), f"Forbidden tracked private file: {tp}"

    # Validate 05.07 collector registry, state, and live FX snapshot if present
    coll_path = DB_DIR / "collectors.json"
    if coll_path.exists():
        coll = load_json(coll_path)
        assert set(coll["categories"].keys()) == {"tax_regulation_6h", "fx_rate_daily", "issuer_tariff_weekly"}
        for f in coll["feeds"]:
            if f.get("url"):
                assert "vertexaisearch" not in f["url"]
            if f.get("issuer_id"):
                assert f["issuer_id"] in issuers, f"FK issuer missing in collector {f['feed_id']}"
            if f.get("tax_rule_id"):
                assert f["tax_rule_id"] in taxes, f"FK tax_rule missing in collector {f['feed_id']}"

    rates_path = DIST_DIR / "rates" / "latest.json"
    if rates_path.exists():
        latest = load_json(rates_path)
        for fid, rf in latest["feeds"].items():
            if rf.get("issuer_id"):
                assert rf["issuer_id"] in issuers
            if "rate" in rf:
                check_decimal_str(rf["rate"], f"rates.latest.{fid}.rate")
            for cur, val in (rf.get("rates") or {}).items():
                check_decimal_str(val, f"rates.latest.{fid}.rates.{cur}")

    # Validate 05.08 quarantine and incidents invariants if present
    valid_classes = {"read_failure", "contradiction", "unconfirmed", "confirmed_revocation"}
    for qp, key in ((ROOT / "state" / "quarantine.json", "quarantined"), (DIST_DIR / "incidents.json", "incidents")):
        if qp.exists():
            qdoc = load_json(qp)
            for item in qdoc.get(key, []):
                fc = item["failure_class"]
                assert fc in valid_classes, f"Invalid failure_class {fc}"
                if fc == "confirmed_revocation":
                    assert item["error_code"] == "CC-DATA-010"
                    assert item["preserve_prior_data"] is False
                    assert item["feedback_eligible"] is True
                    assert item["prompt_error_dialog"] is True
                elif fc == "read_failure":
                    if "failure_duration_hours" in item:  # quarantine.json only
                        assert bool(item["error_code"]) == (float(item["failure_duration_hours"]) > 48.0)
                    if item["error_code"]:
                        assert item["error_code"] == "CC-DATA-009"
                        assert item["feedback_eligible"] is True
                        assert item["prompt_error_dialog"] is True
                    else:
                        assert item["feedback_eligible"] is False
                        assert item["prompt_error_dialog"] is False

    print(
        f"VALIDATED 100%: {ver_count + unavail_count + sanc_count} entries "
        f"({ver_count} verified [{elo_count} Elo, {waf_count} waf_fallback, {absa_sched_count} scheduled_2027], "
        f"{unavail_count} unavailable, {sanc_count} sanctioned), "
        f"{len(markets)} markets, {len(currencies)} currencies, {len(networks)} networks, "
        f"{len(manifest['files'])} dist files SHA-256 verified, 0 FK errors, 0 float decimals, 0 vertexaisearch URLs."
    )


if __name__ == "__main__":
    main()
