#!/usr/bin/env python3
"""9-axis semantic validator and 4-class record isolator for CoinCalc-Data (05.08)."""

import argparse
import datetime as dt
import json
import re
from decimal import Decimal, InvalidOperation
from pathlib import Path
from zoneinfo import ZoneInfo

from history import history_issue

ROOT = Path(__file__).resolve().parent.parent
DEC_RE = re.compile(r"^[0-9]+(\.[0-9]+)?$")
READ_FAILURE_STATUSES = {"unavailable", "format_drift", "waf_blocked"}
SUCCESS_STATUSES = {"ok", "unchanged_304", "waf_fallback_active"}

# Plausible directional FX bounds (base -> quote) to catch inverted pairs as contradictions
FX_DIRECTION_BOUNDS: dict[tuple[str, str], tuple[Decimal, Decimal]] = {
    ("USD", "BRL"): (Decimal("2.0"), Decimal("15.0")),
    ("EUR", "USD"): (Decimal("0.5"), Decimal("2.0")),
    ("USD", "COP"): (Decimal("1000"), Decimal("10000")),
    ("USD", "ZAR"): (Decimal("5.0"), Decimal("40.0")),
    ("USD", "SGD"): (Decimal("0.7"), Decimal("2.5")),
}


def parse_iso_utc(ts: str | None) -> dt.datetime | None:
    if not ts:
        return None
    try:
        d = dt.datetime.fromisoformat(ts.replace("Z", "+00:00"))
        return d if d.tzinfo else d.replace(tzinfo=dt.timezone.utc)
    except ValueError:
        return None


def parse_dec(val: object) -> Decimal | None:
    if not isinstance(val, str) or isinstance(val, bool) or not DEC_RE.match(val):
        return None
    try:
        return Decimal(val)
    except InvalidOperation:
        return None


def load_json(path: Path, default: object = None) -> object:
    if not path.exists():
        return default
    return json.loads(path.read_text(encoding="utf-8"))


def log_failure_duration_hours(events_path: Path, feed_id: str, now_dt: dt.datetime) -> tuple[float, str | None]:
    """Compute consecutive read-failure duration (hours) from collector_events.jsonl timestamps."""
    if not events_path.exists():
        return 0.0, None
    feed_events: list[tuple[dt.datetime, str]] = []
    for line in events_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            ev = json.loads(line)
        except Exception:
            continue
        if ev.get("feed_id") != feed_id:
            continue
        ts = parse_iso_utc(ev.get("ts"))
        if ts is not None:
            feed_events.append((ts, str(ev.get("status") or "")))
    if not feed_events:
        return 0.0, None
    feed_events.sort(key=lambda x: x[0])
    first_fail: dt.datetime | None = None
    last_fail: dt.datetime | None = None
    for ts, st in reversed(feed_events):
        if st in READ_FAILURE_STATUSES:
            first_fail = ts
            if last_fail is None:
                last_fail = ts
        elif st in SUCCESS_STATUSES:
            break
    if first_fail is None:
        return 0.0, None
    end_dt = max(last_fail or first_fail, now_dt)
    hours = round(max(0.0, (end_dt - first_fail).total_seconds() / 3600.0), 2)
    return hours, first_fail.replace(microsecond=0).isoformat().replace("+00:00", "Z")


def make_incident(
    *,
    target_type: str,
    target_id: str,
    failure_class: str,
    reason: str,
    first_detected_at: str,
    last_checked_at: str,
    failure_duration_hours: float,
    affected_issuer_ids: list[str],
    affected_rule_ids: list[str],
) -> dict:
    if failure_class == "confirmed_revocation":
        error_code, short_name = "CC-DATA-010", "SOURCE_RULE_REVOKED"
        retry_next, preserve_prior, feedback = False, False, True
    elif failure_class == "read_failure":
        escalated = failure_duration_hours > 48.0
        error_code = "CC-DATA-009" if escalated else None
        short_name = "SOURCE_READ_STALLED" if escalated else None
        retry_next, preserve_prior, feedback = True, True, escalated
    elif failure_class == "contradiction":
        error_code, short_name = "CC-DATA-011", "SOURCE_DATA_CONFLICT"
        retry_next, preserve_prior, feedback = False, False, False
    elif failure_class == "unconfirmed":
        error_code, short_name = "CC-DATA-012", "SOURCE_UNCONFIRMED"
        retry_next, preserve_prior, feedback = True, True, False
    else:
        raise ValueError(f"Unknown failure_class: {failure_class}")

    return {
        "incident_id": f"inc.{target_type}.{target_id}",
        "target_type": target_type,
        "target_id": target_id,
        "failure_class": failure_class,
        "error_code": error_code,
        "short_name": short_name,
        "reason": reason,
        "first_detected_at": first_detected_at,
        "last_checked_at": last_checked_at,
        "failure_duration_hours": round(failure_duration_hours, 2),
        "retry_next_run": retry_next,
        "preserve_prior_data": preserve_prior,
        "feedback_eligible": feedback,
        "prompt_error_dialog": feedback,
        "affected_issuer_ids": sorted(set(affected_issuer_ids)),
        "affected_rule_ids": sorted(set(affected_rule_ids)),
    }


def current_start(rule: dict, today: str) -> str:
    """First day of the revision in force. Empty when it is unknown."""
    starts = [rule.get("valid_from") or ""] + [s.get("valid_from") or "" for s in rule.get("scheduled_revisions") or []]
    return max((s for s in starts if s <= today), default="")


def has_ended(rule: dict, today: str) -> bool:
    until = rule.get("valid_until")
    return bool(until) and until < today and current_start(rule, today) <= until


def evaluate_workspace(root: Path, now_dt: dt.datetime | None = None) -> dict:
    db_dir = root / "db"
    dist_dir = root / "dist" / "v1"
    state_dir = root / "state"
    now_dt = (now_dt or dt.datetime.now(dt.timezone.utc)).replace(microsecond=0)
    now_str = now_dt.isoformat().replace("+00:00", "Z")

    networks = {n["network_id"] for n in load_json(db_dir / "networks.json", [])}
    currencies = {c["currency_code"] for c in load_json(db_dir / "currencies.json", [])}
    markets = {m["market_iso"]: m.get("timezone", "UTC") for m in load_json(db_dir / "markets.json", [])}
    revocations = load_json(db_dir / "revocations.json", [])
    issuers = {i["issuer_id"]: i for i in load_json(db_dir / "issuers.json", [])}
    sources = {s["source_id"] for s in load_json(db_dir / "sources.json", [])}
    taxes_list = load_json(db_dir / "taxes.json", [])
    taxes = {t["tax_rule_id"]: t for t in taxes_list}
    collectors = load_json(db_dir / "collectors.json", {"feeds": []})
    collector_status = load_json(state_dir / "collector_status.json", {"feeds": {}})
    rates_latest = load_json(dist_dir / "rates" / "latest.json", {"feeds": {}})
    events_path = state_dir / "collector_events.jsonl"

    def local_today(rule: dict) -> str:
        return now_dt.astimezone(ZoneInfo(markets.get(rule.get("market_iso"), "UTC"))).strftime("%Y-%m-%d")

    def revoked_on(target_type: str, target_id: str, rule: dict, today: str) -> str | None:
        days = [
            r["revoked_from"] for r in revocations
            if (r["target_type"], r["target_id"]) == (target_type, target_id)
            and current_start(rule, today) < r["revoked_from"] <= today
        ]
        return max(days, default=None)

    quarantined: list[dict] = []
    rules_by_issuer: dict[str, list[str]] = {}
    rules_by_tax: dict[str, list[str]] = {}
    valid_rules = 0

    # 1. Validate card rules across all 38 currency shards
    seen_rules: set[str] = set()
    for shard_path in sorted((db_dir / "cards").glob("*.json")):
        shard = load_json(shard_path, {})
        cur = shard.get("currency")
        for r in shard.get("rules", []):
            rid = r.get("rule_id") or "unknown_rule"
            iid = r.get("issuer_id") or ""
            rules_by_issuer.setdefault(iid, []).append(rid)
            for tid in r.get("tax_rule_ids") or []:
                rules_by_tax.setdefault(tid, []).append(rid)

            today_str = local_today(r)
            revoked_day = revoked_on("card_rule", rid, r, today_str)
            if r.get("status") == "revoked" or revoked_day:
                quarantined.append(make_incident(
                    target_type="card_rule", target_id=rid, failure_class="confirmed_revocation",
                    reason=f"revoked_from:{revoked_day}" if revoked_day else "card_rule_status_revoked", first_detected_at=now_str, last_checked_at=now_str,
                    failure_duration_hours=0.0, affected_issuer_ids=[iid] if iid else [], affected_rule_ids=[rid],
                ))
                continue

            issues: list[str] = []
            # Axes 1, 3, 4, 5: identity, currency, product, operation
            if rid in seen_rules:
                issues.append("duplicate_rule_id")
            seen_rules.add(rid)
            if iid not in issuers:
                issues.append("unknown_issuer_id")
            if r.get("market_iso") not in markets:
                issues.append("unknown_market_iso")
            if r.get("billing_currency") not in currencies or r.get("billing_currency") != cur:
                issues.append("currency_mismatch")
            if r.get("network_id") not in networks:
                issues.append("unknown_network_id")
            if not r.get("product_name") or not str(r.get("product_id") or "").startswith(f"{iid}."):
                issues.append("invalid_product_identity")
            if r.get("operation") != "credit_spot_purchase":
                issues.append("invalid_operation")

            # Axes 6 & 7: units & cost composition (no double-counting)
            fx = r.get("fx_model") or {}
            mode = fx.get("markup_mode")
            mp = fx.get("markup_pct")
            if mp is not None:
                d_mp = parse_dec(mp)
                if d_mp is None or d_mp < 0 or d_mp > Decimal("100"):
                    issues.append("invalid_markup_pct_unit")
            if mode == "embedded" and mp is not None:
                issues.append("double_count_embedded_and_added_markup")
            if mode == "zero" and mp != "0.00":
                issues.append("zero_mode_nonzero_markup")
            if mode == "added" and mp is None:
                issues.append("added_mode_missing_markup")
            tids = r.get("tax_rule_ids") or []
            if len(tids) != len(set(tids)) or any(t not in taxes for t in tids):
                issues.append("invalid_or_duplicate_tax_rule_ids")
            ben = r.get("benefit")
            if ben and ben.get("target_tax_rule_id") and ben["target_tax_rule_id"] not in tids:
                issues.append("benefit_target_tax_missing")

            # Axis 8: validity window & scheduled revisions
            vf, vu = r.get("valid_from"), r.get("valid_until")
            if vf and vu and vf > vu:
                issues.append("inverted_validity_window")
            for sr in r.get("scheduled_revisions") or []:
                sr_vf = sr.get("valid_from")
                if not sr_vf or (vf and sr_vf <= vf):
                    issues.append("scheduled_revision_without_later_start")
                if vu and sr_vf and sr_vf <= vu:
                    issues.append("scheduled_revision_overlap")
                if parse_dec(sr.get("markup_pct")) is None:
                    issues.append("scheduled_revision_invalid_decimal")

            if history_issue(r):
                issues.append(history_issue(r))

            # Axis 9: source coherence
            sids = r.get("source_ids") or []
            if not sids or any(s not in sources for s in sids):
                issues.append("missing_or_unknown_source_ids")

            if issues:
                quarantined.append(make_incident(
                    target_type="card_rule", target_id=rid, failure_class="contradiction",
                    reason="; ".join(issues), first_detected_at=now_str, last_checked_at=now_str,
                    failure_duration_hours=0.0, affected_issuer_ids=[iid] if iid else [], affected_rule_ids=[rid],
                ))
            elif has_ended(r, today_str) or (r.get("unconfirmed_since") or "9999") <= today_str:
                quarantined.append(make_incident(
                    target_type="card_rule", target_id=rid, failure_class="unconfirmed",
                    reason=f"rule_validity_expired:{vu}" if has_ended(r, today_str) else f"rule_unconfirmed_since:{r['unconfirmed_since']}", first_detected_at=now_str, last_checked_at=now_str,
                    failure_duration_hours=0.0, affected_issuer_ids=[iid] if iid else [], affected_rule_ids=[rid],
                ))
            else:
                valid_rules += 1

    # 2. Validate tax rules
    valid_taxes = 0
    for t in taxes_list:
        tid = t.get("tax_rule_id") or "unknown_tax"
        today_str = local_today(t)
        revoked_day = revoked_on("tax_rule", tid, t, today_str)
        if t.get("status") == "revoked" or revoked_day:
            quarantined.append(make_incident(
                target_type="tax_rule", target_id=tid, failure_class="confirmed_revocation",
                reason=f"revoked_from:{revoked_day}" if revoked_day else "tax_rule_status_revoked", first_detected_at=now_str, last_checked_at=now_str,
                failure_duration_hours=0.0, affected_issuer_ids=[], affected_rule_ids=rules_by_tax.get(tid, []),
            ))
            continue
        d_rate = parse_dec(t.get("rate_pct"))
        vf, vu = t.get("valid_from"), t.get("valid_until")
        if d_rate is None or d_rate > Decimal("100") or t.get("market_iso") not in markets or (vf and vu and vf > vu) or history_issue(t):
            quarantined.append(make_incident(
                target_type="tax_rule", target_id=tid, failure_class="contradiction",
                reason="invalid_tax_rule_fields", first_detected_at=now_str, last_checked_at=now_str,
                failure_duration_hours=0.0, affected_issuer_ids=[], affected_rule_ids=rules_by_tax.get(tid, []),
            ))
        elif has_ended(t, today_str):
            # The commercial tolerance does not cover taxes.
            quarantined.append(make_incident(
                target_type="tax_rule", target_id=tid, failure_class="unconfirmed",
                reason=f"tax_validity_expired:{vu}", first_detected_at=now_str, last_checked_at=now_str,
                failure_duration_hours=0.0, affected_issuer_ids=[], affected_rule_ids=rules_by_tax.get(tid, []),
            ) | {"preserve_prior_data": False})
        else:
            valid_taxes += 1

    # 3. Validate collector feeds (direction, bounds, staleness, read_failure >48h log check, revocation)
    status_feeds = collector_status.get("feeds") or {}
    latest_feeds = rates_latest.get("feeds") or {}
    valid_feeds = 0

    for f in collectors.get("feeds", []):
        fid = f["feed_id"]
        st = status_feeds.get(fid)
        if not st:
            continue
        iid = f.get("issuer_id")
        aff_issuers = [iid] if iid else []
        aff_rules = rules_by_issuer.get(iid, []) if iid else []
        last_st = st.get("last_status")

        if last_st == "revoked":
            quarantined.append(make_incident(
                target_type="feed", target_id=fid, failure_class="confirmed_revocation",
                reason=st.get("format_drift_reason") or "feed_confirmed_revocation",
                first_detected_at=st.get("first_failure_at") or now_str, last_checked_at=st.get("last_attempt_at") or now_str,
                failure_duration_hours=0.0, affected_issuer_ids=aff_issuers, affected_rule_ids=aff_rules,
            ))
            continue

        if last_st in READ_FAILURE_STATUSES:
            log_hours, log_first = log_failure_duration_hours(events_path, fid, now_dt)
            st_first = st.get("first_failure_at") or log_first or st.get("last_attempt_at") or now_str
            st_first_dt = parse_iso_utc(st_first)
            st_hours = round(max(0.0, (now_dt - st_first_dt).total_seconds() / 3600.0), 2) if st_first_dt else 0.0
            dur_hours = max(log_hours, st_hours, float(st.get("failure_duration_hours") or 0.0))
            quarantined.append(make_incident(
                target_type="feed", target_id=fid, failure_class="read_failure",
                reason=f"{last_st}:{st.get('format_drift_reason') or st.get('http_status')}",
                first_detected_at=log_first or st_first, last_checked_at=st.get("last_attempt_at") or now_str,
                failure_duration_hours=dur_hours, affected_issuer_ids=aff_issuers, affected_rule_ids=aff_rules,
            ))
            continue

        # Direction & unit sanity check for live FX feeds
        if f["category"] == "fx_rate_daily" and f["adapter"] not in ("waf_fallback_declared", "html_fingerprint"):
            base, quote = f.get("base_currency"), f.get("quote_currency")
            rate_val = (latest_feeds.get(fid) or {}).get("rate") or (st.get("last_good_payload") or {}).get("rate")
            if base and quote and base == quote:
                quarantined.append(make_incident(
                    target_type="feed", target_id=fid, failure_class="contradiction",
                    reason="identical_base_and_quote_currency", first_detected_at=now_str,
                    last_checked_at=st.get("last_attempt_at") or now_str, failure_duration_hours=0.0,
                    affected_issuer_ids=aff_issuers, affected_rule_ids=aff_rules,
                ))
                continue
            if rate_val is not None:
                d_val = parse_dec(rate_val)
                bounds = FX_DIRECTION_BOUNDS.get((base, quote))
                if d_val is None or d_val <= 0 or (bounds and not (bounds[0] <= d_val <= bounds[1])):
                    quarantined.append(make_incident(
                        target_type="feed", target_id=fid, failure_class="contradiction",
                        reason=f"fx_direction_or_bounds_violation:{base}->{quote}={rate_val}",
                        first_detected_at=now_str, last_checked_at=st.get("last_attempt_at") or now_str,
                        failure_duration_hours=0.0, affected_issuer_ids=aff_issuers, affected_rule_ids=aff_rules,
                    ))
                    continue

        if st.get("stale") is True:
            quarantined.append(make_incident(
                target_type="feed", target_id=fid, failure_class="unconfirmed",
                reason=f"stale_quote_date:{st.get('quote_date')}", first_detected_at=st.get("last_attempt_at") or now_str,
                last_checked_at=st.get("last_attempt_at") or now_str, failure_duration_hours=0.0,
                affected_issuer_ids=aff_issuers, affected_rule_ids=aff_rules,
            ))
            continue

        valid_feeds += 1

    quarantined.sort(key=lambda x: x["incident_id"])
    counts = {c: sum(1 for q in quarantined if q["failure_class"] == c) for c in ("read_failure", "contradiction", "unconfirmed", "confirmed_revocation")}

    quarantine_doc = {
        "schema_version": 1,
        "evaluated_at": now_str,
        "valid_counts": {"card_rules": valid_rules, "tax_rules": valid_taxes, "feeds": valid_feeds},
        "counts_by_class": counts,
        "quarantined": quarantined,
    }
    incidents_doc = {
        "schema_version": 1,
        "incidents": [
            {
                "incident_id": q["incident_id"],
                "target_type": q["target_type"],
                "target_id": q["target_id"],
                "failure_class": q["failure_class"],
                "error_code": q["error_code"],
                "short_name": q["short_name"],
                "reason": q["reason"],
                "preserve_prior_data": q["preserve_prior_data"],
                "feedback_eligible": q["feedback_eligible"],
                "prompt_error_dialog": q["prompt_error_dialog"],
                "affected_issuer_ids": q["affected_issuer_ids"],
                "affected_rule_ids": q["affected_rule_ids"],
            }
            for q in quarantined
        ],
    }

    state_dir.mkdir(parents=True, exist_ok=True)
    dist_dir.mkdir(parents=True, exist_ok=True)
    (state_dir / "quarantine.json").write_text(json.dumps(quarantine_doc, indent=2, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")
    (dist_dir / "incidents.json").write_text(json.dumps(incidents_doc, indent=2, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")
    return quarantine_doc


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default=str(ROOT))
    args = ap.parse_args()
    doc = evaluate_workspace(Path(args.root))
    vc, cc = doc["valid_counts"], doc["counts_by_class"]
    print(
        f"ISOLATION OK: valid(rules={vc['card_rules']}, taxes={vc['tax_rules']}, feeds={vc['feeds']}) | "
        f"quarantined(read_failure={cc['read_failure']}, contradiction={cc['contradiction']}, "
        f"unconfirmed={cc['unconfirmed']}, confirmed_revocation={cc['confirmed_revocation']})"
    )


if __name__ == "__main__":
    main()
