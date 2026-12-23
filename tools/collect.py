#!/usr/bin/env python3
"""Categorized collector engine for CoinCalc-Data (stdlib only, no WAF bypass)."""

import argparse
import concurrent.futures
import datetime as dt
import hashlib
import html
import json
import re
import socket
import ssl
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from decimal import Decimal, InvalidOperation
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DB_DIR = ROOT / "db"
DIST_RATES_DIR = ROOT / "dist" / "v1" / "rates"
STATE_PATH = ROOT / "state" / "collector_status.json"
EVENTS_LOG_PATH = ROOT / "state" / "collector_events.jsonl"

WAF_MARKERS = ("just a moment", "access denied", "incapsula", "validate.perfdrive.com", "attention required! | cloudflare")
DEC_RE = re.compile(r"^[0-9]+(\.[0-9]+)?$")
USER_AGENT = "CoinCalc-Data-Collector/1.0 (+https://github.com/TebaldiMaster/CoinCalc)"


def utc_now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0)


def iso_now() -> str:
    return utc_now().isoformat().replace("+00:00", "Z")


def to_decimal_str(val: object) -> str | None:
    if val is None or isinstance(val, bool):
        return None
    s = str(val).strip().replace(",", ".")
    try:
        d = Decimal(s)
    except InvalidOperation:
        return None
    if not d.is_finite() or d < 0:
        return None
    norm = format(d, "f")
    if "." in norm:
        norm = norm.rstrip("0").rstrip(".") or "0"
    return norm if DEC_RE.match(norm) else None


def resolve_url(url: str) -> str:
    now = utc_now()
    if "{start_mmddyyyy}" in url or "{end_mmddyyyy}" in url:
        start = (now - dt.timedelta(days=10)).strftime("%m-%d-%Y")
        end = now.strftime("%m-%d-%Y")
        url = url.replace("{start_mmddyyyy}", start).replace("{end_mmddyyyy}", end)
    if "{yyyy_mm}" in url:
        url = url.replace("{yyyy_mm}", now.strftime("%Y-%m"))
    return url


def http_get(url: str, prev_state: dict, timeout: int = 12, ca_file: str | None = None) -> dict:
    headers = {"User-Agent": USER_AGENT, "Accept": "application/json,application/xml,text/html,*/*"}
    if prev_state.get("etag"):
        headers["If-None-Match"] = prev_state["etag"]
    if prev_state.get("last_modified"):
        headers["If-Modified-Since"] = prev_state["last_modified"]

    # Force IPv4 resolution to avoid broken IPv6 routes in CI/local hosts while preserving full TLS verification
    orig_getaddrinfo = socket.getaddrinfo
    def ipv4_only(host, port, family=0, type=0, proto=0, flags=0):
        return orig_getaddrinfo(host, port, socket.AF_INET, type, proto, flags)

    # With a CA of its own, a feed trusts only that one. Verification is never turned off.
    context = ssl.create_default_context(cafile=str(ROOT / ca_file)) if ca_file else None
    last_err = None
    for attempt in range(3):
        try:
            socket.getaddrinfo = ipv4_only
            req = urllib.request.Request(url, headers=headers, method="GET")
            with urllib.request.urlopen(req, timeout=timeout, context=context) as resp:
                body = resp.read()
                code = resp.status
                resp_headers = {k.lower(): v for k, v in resp.headers.items()}
                low_head = body[:1024].decode("utf-8", errors="ignore").lower()
                if any(m in low_head for m in WAF_MARKERS):
                    return {"status": "waf_blocked", "http_status": code, "body": b"", "headers": resp_headers}
                return {"status": "ok", "http_status": code, "body": body, "headers": resp_headers}
        except urllib.error.HTTPError as e:
            if e.code == 304:
                return {"status": "unchanged_304", "http_status": 304, "body": b"", "headers": {}}
            if e.code in (403, 429, 567):
                return {"status": "waf_blocked", "http_status": e.code, "body": b"", "headers": {}}
            last_err = f"HTTP {e.code}"
            if e.code < 500:
                return {"status": "unavailable", "http_status": e.code, "error": last_err, "body": b"", "headers": {}}
        except Exception as e:
            last_err = str(e)[:160]
        finally:
            socket.getaddrinfo = orig_getaddrinfo
        if attempt < 2:
            time.sleep(1.0 * (attempt + 1))
    return {"status": "unavailable", "http_status": None, "error": last_err or "network_error", "body": b"", "headers": {}}


def compute_delay_hours(quote_date_str: str | None, fallback_ts: str | None) -> float | None:
    now = utc_now()
    if quote_date_str:
        m = re.match(r"^(\d{4}-\d{2}-\d{2})", quote_date_str.strip())
        if m:
            qd = dt.datetime.strptime(m.group(1), "%Y-%m-%d").replace(tzinfo=dt.timezone.utc)
            return round(max(0.0, (now - qd).total_seconds() / 3600.0), 2)
    if fallback_ts:
        try:
            ts = dt.datetime.fromisoformat(fallback_ts.replace("Z", "+00:00"))
            return round(max(0.0, (now - ts).total_seconds() / 3600.0), 2)
        except ValueError:
            pass
    return None


def parse_fx_feed(feed: dict, body: bytes) -> tuple[dict | None, str | None]:
    adapter = feed["adapter"]
    try:
        if adapter == "bcb_dasfn_json":
            doc = json.loads(body.decode("utf-8"))
            hist = doc.get("historicoTaxas") or []
            credit = [h for h in hist if "crédito" in (h.get("taxaTipoGasto") or "").lower()] or hist
            if not credit:
                return None, "missing_historicoTaxas"
            item = credit[0]
            rate = to_decimal_str(item.get("taxaConversao"))
            qdate = item.get("taxaData")
            if not rate or not qdate:
                return None, "missing_taxaConversao_or_taxaData"
            return {"rate": rate, "quote_date": qdate, "tipo_gasto": item.get("taxaTipoGasto")}, None

        if adapter == "bcb_ptax_json":
            doc = json.loads(body.decode("utf-8"))
            vals = doc.get("value") or []
            if not vals:
                return None, "empty_ptax_value"
            last = vals[-1]
            sell = to_decimal_str(last.get("cotacaoVenda"))
            buy = to_decimal_str(last.get("cotacaoCompra"))
            qdate = (last.get("dataHoraCotacao") or "")[:10]
            if not sell or not qdate:
                return None, "missing_cotacaoVenda"
            return {"rate": sell, "buy_rate": buy, "quote_date": qdate}, None

        if adapter == "ecb_daily_xml":
            root = ET.fromstring(body)
            ns = {"gesmes": "http://www.gesmes.org/xml/2002-08-01", "ecb": "http://www.ecb.int/vocabulary/2002-08-01/eurofxref"}
            time_cube = root.find(".//ecb:Cube[@time]", ns)
            if time_cube is None:
                return None, "missing_ecb_time_cube"
            qdate = time_cube.attrib.get("time")
            rates = {}
            for c in time_cube.findall("ecb:Cube", ns):
                cur, r = c.attrib.get("currency"), to_decimal_str(c.attrib.get("rate"))
                if cur and r:
                    rates[cur] = r
            if not rates:
                return None, "empty_ecb_rates"
            return {"rates": rates, "quote_date": qdate, "currency_count": len(rates)}, None

        if adapter == "sfc_trm_json":
            arr = json.loads(body.decode("utf-8"))
            if not isinstance(arr, list) or not arr:
                return None, "empty_sfc_trm"
            row = arr[0]
            rate = to_decimal_str(row.get("valor"))
            qdate = (row.get("vigenciadesde") or "")[:10]
            if not rate or not qdate:
                return None, "missing_sfc_valor"
            return {"rate": rate, "quote_date": qdate}, None

        if adapter == "bsi_daily_json":
            doc = json.loads(body.decode("utf-8"))
            arr = doc.get("data") or []
            if not arr:
                return None, "empty_bsi_data"
            last = max(arr, key=lambda x: x.get("date") or "")
            rate = to_decimal_str(last.get("value"))
            qdate = last.get("date")
            if not rate or not qdate:
                return None, "missing_bsi_value"
            return {"rate": rate, "quote_date": qdate}, None

        if adapter == "sarb_indicators_json":
            arr = json.loads(body.decode("utf-8"))
            if not isinstance(arr, list) or not arr:
                return None, "empty_sarb_list"
            usd_zar = [x for x in arr if "rand per us dollar" in (x.get("Name") or "").lower() or "usd" in (x.get("Name") or "").lower()]
            target = usd_zar[0] if usd_zar else arr[0]
            rate = to_decimal_str(target.get("Value"))
            qdate = (target.get("Date") or "")[:10]
            if not rate:
                return None, "missing_sarb_value"
            return {"rate": rate, "quote_date": qdate, "indicator": target.get("Name")}, None

        if adapter == "html_fingerprint":
            if len(body) < 200:
                return None, "html_too_short"
            return {"bytes": len(body)}, None
    except Exception as e:
        return None, f"parse_exception:{str(e)[:100]}"
    return None, "unknown_adapter"


PERCENT_RE = re.compile(r"(?<![\d.,])(?:\d{1,3}(?:[.,]\d{1,4})?\s?[%％]|%\s?\d{1,3}(?:[.,]\d{1,4})?)")


def content_facts(adapter: str, body: bytes) -> list[str]:
    """What a tariff change alters: the percentages of a page. Its bytes change on every read."""
    if adapter == "open_finance_br_cards":
        body = json.dumps(json.loads(body)["data"], sort_keys=True).encode()
    elif not body.startswith(b"%PDF-"):
        text = re.sub(r"(?is)<(script|style|noscript|template|svg)\b.*?</\1\s*>|<!--.*?-->", " ", body.decode("utf-8", "ignore"))
        text = " ".join(html.unescape(re.sub(r"<[^>]+>", " ", text)).split())
        # shortcut: a page without percentages is reported only if one appears. Its text changes almost every day.
        return sorted({re.sub(r"\s", "", item) for item in PERCENT_RE.findall(text)})
    return ["sha256:" + hashlib.sha256(body).hexdigest()]


def mark_failure_streak(entry: dict, prev_entry: dict, now_str: str) -> None:
    first_at = prev_entry.get("first_failure_at") or now_str
    entry["first_failure_at"] = first_at
    entry["failure_duration_hours"] = compute_delay_hours(None, first_at) or 0.0


def reset_failure_streak(entry: dict) -> None:
    entry["first_failure_at"] = None
    entry["failure_duration_hours"] = 0.0
    entry["consecutive_failures"] = 0


def append_and_prune_events(events: list[dict], log_path: Path = EVENTS_LOG_PATH) -> None:
    cutoff = utc_now() - dt.timedelta(hours=168)
    kept: list[str] = []
    if log_path.exists():
        for line in log_path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                ev = json.loads(line)
                ts = dt.datetime.fromisoformat(ev["ts"].replace("Z", "+00:00"))
                if ts >= cutoff:
                    kept.append(line)
            except Exception:
                continue
    for ev in events:
        kept.append(json.dumps(ev, sort_keys=True, ensure_ascii=False))
    log_path.parent.mkdir(parents=True, exist_ok=True)
    log_path.write_text("\n".join(kept) + ("\n" if kept else ""), encoding="utf-8")


def run_feed(feed: dict, prev_entry: dict) -> dict:
    now_str = iso_now()
    entry = dict(prev_entry)
    entry["category"] = feed["category"]
    entry["adapter"] = feed["adapter"]
    entry["last_attempt_at"] = now_str
    max_age = feed.get("max_age_hours", 96)

    # Declarative entries with no URL (WAF fallbacks or linked tax rule watches)
    if feed["adapter"] == "waf_fallback_declared":
        entry.update({"last_status": "waf_fallback_active", "http_status": None, "stale": False, "format_drift_reason": None})
        reset_failure_streak(entry)
        return entry
    if feed["adapter"] == "tax_linked_rule_watch" or not feed.get("url"):
        entry.update({"last_status": "ok", "last_success_at": now_str, "http_status": None, "stale": False, "format_drift_reason": None})
        reset_failure_streak(entry)
        return entry

    url = resolve_url(feed["url"])
    watched = feed["category"] != "fx_rate_daily"
    # Without stored facts the whole page is needed, so a 304 is no use.
    res = http_get(url, prev_entry if not watched or "content_facts" in prev_entry else {}, ca_file=feed.get("ca_file"))
    st = res["status"]
    entry["http_status"] = res.get("http_status")

    if st == "unchanged_304":
        entry["last_status"] = "unchanged_304"
        entry["last_success_at"] = now_str
        reset_failure_streak(entry)
        entry["delay_hours"] = compute_delay_hours(entry.get("quote_date"), now_str)
        entry["stale"] = bool(entry["delay_hours"] is not None and entry["delay_hours"] > max_age)
        return entry

    if st != "ok":
        entry["last_status"] = st
        entry["consecutive_failures"] = int(prev_entry.get("consecutive_failures", 0)) + 1
        mark_failure_streak(entry, prev_entry, now_str)
        entry["format_drift_reason"] = res.get("error")
        entry["delay_hours"] = compute_delay_hours(entry.get("quote_date"), entry.get("last_success_at"))
        entry["stale"] = True
        return entry

    body = res["body"]
    sha = hashlib.sha256(body).hexdigest()
    entry["etag"] = res["headers"].get("etag")
    entry["last_modified"] = res["headers"].get("last-modified")

    # Category-specific validation
    drift_reason = None
    parsed_payload = None
    if feed["category"] == "fx_rate_daily":
        parsed_payload, drift_reason = parse_fx_feed(feed, body)
    elif feed["adapter"] == "open_finance_br_cards":
        try:
            doc = json.loads(body.decode("utf-8"))
            if "data" not in doc:
                drift_reason = "missing_open_finance_data"
            else:
                parsed_payload = {"record_count": len(doc["data"])}
        except Exception as e:
            drift_reason = f"open_finance_json_error:{str(e)[:80]}"
    elif feed["adapter"] == "tax_html_watch":
        txt = body.decode("utf-8", errors="ignore").lower()
        if not any(kw.lower() in txt for kw in feed.get("keywords", [])):
            drift_reason = "tax_keyword_missing"
    elif feed["adapter"] == "tariff_source_watch":
        if url.lower().split("#")[0].endswith(".pdf") and not body.startswith(b"%PDF-"):
            drift_reason = "expected_pdf_magic_missing"

    if drift_reason:
        entry["last_status"] = "format_drift"
        entry["consecutive_failures"] = int(prev_entry.get("consecutive_failures", 0)) + 1
        mark_failure_streak(entry, prev_entry, now_str)
        entry["format_drift_reason"] = drift_reason
        entry["delay_hours"] = compute_delay_hours(entry.get("quote_date"), entry.get("last_success_at"))
        entry["stale"] = True
        return entry

    entry["content_sha256"] = sha
    entry["last_success_at"] = now_str
    reset_failure_streak(entry)
    entry["format_drift_reason"] = None
    entry["last_status"] = "ok"
    if watched:
        # The change stays pending until a person confirms it with tools/review_changes.py.
        facts = content_facts(feed["adapter"], body)
        only = feed.get("watch_only")
        entry["content_facts"] = [f for f in facts if f in only] if only else facts
        if entry["content_facts"] == entry.setdefault("reviewed_facts", entry["content_facts"]):
            entry.pop("changed_at", None)
        else:
            entry.setdefault("changed_at", now_str)
    # Some servers (Caixa) alternate with the previous day's answer. A saved future date is a source error, so it does not block.
    if parsed_payload and (parsed_payload.get("quote_date") or "") < (prev_entry.get("quote_date") or "") <= now_str[:10]:
        parsed_payload = None
    if parsed_payload:
        entry["last_good_payload"] = parsed_payload
        if "quote_date" in parsed_payload:
            entry["quote_date"] = parsed_payload["quote_date"]
    entry["delay_hours"] = compute_delay_hours(entry.get("quote_date"), now_str)
    entry["stale"] = bool(entry["delay_hours"] is not None and entry["delay_hours"] > max_age)
    return entry


def build_weekly_source_feeds(limit: int | None) -> list[dict]:
    sources = json.loads((DB_DIR / "sources.json").read_text(encoding="utf-8"))
    # Pages with rotating offers: only these percentages, of the tariff itself, are compared.
    only = json.loads((DB_DIR / "collectors.json").read_text(encoding="utf-8"))["watch_only"]
    watch = [
        {
            "feed_id": f"watch.{s['source_id']}",
            "watch_only": only.get(s["source_id"]),
            "category": "issuer_tariff_weekly",
            "adapter": "tariff_source_watch",
            "url": s["url"].split("#")[0],
            "domain": s["domain"],
            "max_age_hours": 192,
        }
        for s in sources
        if s["collector_category"] == "issuer_tariff_weekly" and s["kind"] in ("official_pdf", "official_html")
    ]
    return watch[:limit] if limit is not None else watch


def write_rates_latest(collectors_cfg: dict, state_feeds: dict) -> None:
    fx_feeds_cfg = [f for f in collectors_cfg["feeds"] if f["category"] == "fx_rate_daily"]
    out_feeds = {}
    fallbacks = {}
    for f in fx_feeds_cfg:
        fid = f["feed_id"]
        st = state_feeds.get(fid, {})
        if f["adapter"] == "waf_fallback_declared":
            fallbacks[f["issuer_id"]] = {
                "feed_id": fid,
                "fallback_feed_id": f["fallback_feed_id"],
                "reason": f["reason"],
                "notice": "waf_daily_collection_fallback_to_estimate",
                "status": st.get("last_status", "waf_fallback_active"),
            }
            continue
        payload = st.get("last_good_payload") or {}
        rec = {
            "adapter": f["adapter"],
            "issuer_id": f.get("issuer_id"),
            "base_currency": f.get("base_currency"),
            "quote_currency": f.get("quote_currency"),
            "quote_date": st.get("quote_date"),
            "source_url": f.get("url"),
            # Only facts: a field that changes on every run would force a release without new data.
            "status": "ok" if st.get("last_status") == "unchanged_304" else st.get("last_status", "unavailable"),
            "stale": bool(st.get("stale", True)),
        }
        if "rate" in payload:
            rec["rate"] = payload["rate"]
        if "rates" in payload:
            rec["rates"] = payload["rates"]
        out_feeds[fid] = rec

    latest = {
        "schema_version": 1,
        "feeds": out_feeds,
        "fallbacks": fallbacks,
    }
    DIST_RATES_DIR.mkdir(parents=True, exist_ok=True)
    (DIST_RATES_DIR / "latest.json").write_text(json.dumps(latest, indent=2, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--category", required=True, choices=["tax_regulation_6h", "fx_rate_daily", "issuer_tariff_weekly", "all"])
    ap.add_argument("--feed", default=None)
    ap.add_argument("--weekly-limit", type=int, default=None)
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    cfg = json.loads((DB_DIR / "collectors.json").read_text(encoding="utf-8"))
    state = json.loads(STATE_PATH.read_text(encoding="utf-8")) if STATE_PATH.exists() else {"schema_version": 1, "feeds": {}}
    state_feeds = state.setdefault("feeds", {})

    feeds = [f for f in cfg["feeds"] if args.category == "all" or f["category"] == args.category]
    if args.category in ("issuer_tariff_weekly", "all") and not args.feed:
        feeds.extend(build_weekly_source_feeds(args.weekly_limit))
    if args.feed:
        feeds = [f for f in feeds if f["feed_id"] == args.feed]
        assert feeds, f"Feed not found: {args.feed}"

    results = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as ex:
        fut_map = {ex.submit(run_feed, f, state_feeds.get(f["feed_id"], {})): f["feed_id"] for f in feeds}
        for fut in concurrent.futures.as_completed(fut_map):
            fid = fut_map[fut]
            results[fid] = fut.result()

    summary: dict[str, int] = {}
    for fid, entry in results.items():
        st = entry["last_status"]
        summary[st] = summary.get(st, 0) + 1
        if not args.dry_run:
            state_feeds[fid] = entry

    if not args.dry_run:
        state["updated_at"] = iso_now()
        STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
        STATE_PATH.write_text(json.dumps(state, indent=2, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")
        new_events = [
            {
                "ts": entry["last_attempt_at"],
                "feed_id": fid,
                "category": entry["category"],
                "status": entry["last_status"],
                "http_status": entry.get("http_status"),
                "detail": entry.get("format_drift_reason"),
            }
            for fid, entry in sorted(results.items())
        ]
        append_and_prune_events(new_events)
        if args.category in ("fx_rate_daily", "all"):
            write_rates_latest(cfg, state_feeds)

    print(f"COLLECT [{args.category}] ({len(results)} feeds, dry_run={args.dry_run}): {summary}")
    for fid in sorted(results):
        if not fid.startswith("watch."):
            e = results[fid]
            rate_info = ""
            lg = e.get("last_good_payload") or {}
            if "rate" in lg:
                rate_info = f" rate={lg['rate']} ({e.get('quote_date')})"
            elif "currency_count" in lg:
                rate_info = f" currencies={lg['currency_count']} ({e.get('quote_date')})"
            print(f"  {fid:28s} | {e['last_status']:19s} | http={e['http_status']}{rate_info}")


if __name__ == "__main__":
    main()
