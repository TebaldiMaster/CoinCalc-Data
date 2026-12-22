# Categorized Collection Architecture (`05.07`)

## Schedules

| Category | Cron (UTC) | Workflow | Purpose |
|---|---|---|---|
| `tax_regulation_6h` | `0 */6 * * *` | `.github/workflows/collect-taxes-6h.yml` | Monitor official tax & FX regulation references (`taxes.json`) |
| `fx_rate_daily` | `30 13 * * *` | `.github/workflows/collect-rates-daily.yml` | Collect daily BCB DASFN, Central Bank APIs, HTML FX tables, and write `dist/v1/rates/latest.json` |
| `issuer_tariff_weekly` | `0 6 * * 0` | `.github/workflows/collect-issuers-weekly.yml` | Poll BR Open Finance card portfolios and conditional-GET SHA-256 of official PDF/HTML sources |

## Reliability, Drift, and Staleness Rules

1. **Bounded Retries & Zero WAF Bypass:** `tools/collect.py` performs at most 2 retries with linear backoff (`1s`, `2s`) on transient network/5xx errors, uses `GET` only (never `HEAD`), enforces full TLS verification, and immediately stops with `waf_blocked` on HTTP 403/429/567 or Cloudflare/Incapsula/Radware challenge pages.
2. **Format-Drift Isolation:** Missing JSON keys, missing `%PDF-` headers, or non-decimal strings mark only the affected feed as `format_drift` with `format_drift_reason` while preserving `last_good_payload`.
3. **Staleness & Delay Tracking:** `state/collector_status.json` records `last_attempt_at`, `last_success_at`, `quote_date`, `delay_hours`, `consecutive_failures`, and `stale` (`delay_hours > max_age_hours`).
4. **Manual Admin Dispatch:** Run locally via `python3 tools/collect.py --category <cat> [--feed <id>] [--dry-run]` or remotely via GitHub Actions `workflow_dispatch`. Scheduled cron triggers remain gated behind `vars.COINCALC_DATA_SCHEDULES_ENABLED == 'true'` until `05.25`. Publication is described in the [Release Policy](release-policy.md#publication-0510).

## Known Gaps (reviewed on 2026-12-22, `05.23`)

- **Tariffs are checked weekly.** Approved decision 13 asks for daily issuer tariffs and weekly banks, networks, and products. Both currently share `issuer_tariff_weekly`.
- **A changed page does not change a rule.** Issuer pages and PDFs are compared by hash. A change is stored as `changed_hash`, which counts as a success: no rule is updated and no incident is created. The percentage must be reviewed by hand.
- **Tax feeds detect changes but do not read percentages.** None of the four `*.wise_fee` taxes has a feed.
- **Issuer rates are not collected for every issuer.** Rules that need such a rate, as Inter does, stay as a subtotal in the apps.
