# Categorized Collection Architecture (`05.07`)

## Schedules

| Category | Cron (UTC) | Workflow | Purpose |
|---|---|---|---|
| `tax_regulation_6h` | `0 */6 * * *` | `.github/workflows/collect-taxes-6h.yml` | Monitor official tax & FX regulation references (`taxes.json`) |
| `fx_rate_daily` | `30 13 * * *` | `.github/workflows/collect-rates-daily.yml` | Collect daily BCB DASFN, Central Bank APIs, HTML FX tables, and write `dist/v1/rates/latest.json` |
| `issuer_tariff_weekly` | `0 6 * * *` | `.github/workflows/collect-issuers-daily.yml` | Poll BR Open Finance card portfolios and conditional GET of official PDF/HTML sources, with changes reported for review |

## Reliability, Drift, and Staleness Rules

1. **Bounded Retries & Zero WAF Bypass:** `tools/collect.py` performs at most 2 retries with linear backoff (`1s`, `2s`) on transient network/5xx errors, uses `GET` only (never `HEAD`), enforces full TLS verification (a feed may name a `ca_file`: Caixa uses the Brazilian public root, ICP-Brasil v10, which common trust stores do not include), and immediately stops with `waf_blocked` on HTTP 403/429/567 or Cloudflare/Incapsula/Radware challenge pages.
2. **Format-Drift Isolation:** Missing JSON keys, missing `%PDF-` headers, or non-decimal strings mark only the affected feed as `format_drift` with `format_drift_reason` while preserving `last_good_payload`.
3. **Staleness & Delay Tracking:** `state/collector_status.json` records `last_attempt_at`, `last_success_at`, `quote_date`, `delay_hours`, `consecutive_failures`, and `stale` (`delay_hours > max_age_hours`).
4. **Manual Admin Dispatch:** Run locally via `python3 tools/collect.py --category <cat> [--feed <id>] [--dry-run]` or remotely via GitHub Actions `workflow_dispatch`. Scheduled cron triggers run only while `vars.COINCALC_DATA_SCHEDULES_ENABLED == 'true'`. Publication is described in the [Release Policy](release-policy.md#publication-0510).

## Changed Pages

Every read of a tariff or tax source is compared with the last version that a person reviewed. HTML pages are compared by the percentages in their visible text, because their bytes change on almost every read. A page without percentages is reported only if one appears, so a change of wording alone is not. PDFs and Open Finance data are compared by content. If a page rotates offers, list the percentages of its tariff in `watch_only` (`db/collectors.json`): only they are compared.

A difference stays in `state/collector_status.json` (`changed_at`) until it is reviewed or the page goes back. Apps are not told. The `review` job of `collect-rates-daily.yml` fails every day while something is pending, so GitHub notifies the maintainer.

```bash
python3 tools/review_changes.py                    # pages, what changed, and the rules that use them
python3 tools/history.py <id> --from <date> --percent <new>   # keeps the earlier percentage; --detected without an official date
python3 tools/review_changes.py --done <feed_id>   # after checking the page and correcting db/
```

Commit the state file after `--done`. The first read of a source is its starting point, so a change made before it is not reported.

## Known Gaps (reviewed on 2026-12-22, `05.23`)

- **The category is still named `issuer_tariff_weekly`.** It runs every day, as decision 13 asks for tariffs. The name is part of the published catalog, so it was kept.
- **A changed page does not change a rule.** It is only reported (see below). The percentage must be corrected by hand.
- **Some sources cannot be watched.** Pages that block automated reads never report a change. Tax feeds without a URL (`tax_linked_rule_watch`) are not read at all.
- **Tax feeds report changes but do not update rates.** None of the four `*.wise_fee` taxes has a feed.
- **Issuer rates are not collected for every issuer.** Rules that need such a rate, as Inter does, stay as a subtotal in the apps.
