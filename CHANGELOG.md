# Changelog

## [Unreleased]

- Reviewed the whole card catalog on 2027-01-02 (`docs/review-2027-01.md`). Corrected BAC Panama (3.15%), easybank Gold in Germany (0% since 2026-12-21), the start date of the new Absa tariff (2027-01-05) and the end of the Caixa Geral de Depósitos campaign (2027-01-15). Replaced the sources that had moved.
- Added 131 card rules and 52 issuers confirmed on official sources, for 771 rules and 320 issuers. Indonesia has its first rule, and Spain, Ireland, Malaysia, the Netherlands, South Africa, Switzerland and Taiwan now have five issuers or more.
- Corrected Nedbank American Express Gold (2.50% since 2027-01-01) and kept the 2% in its history.
- Activated publication (`05.25`): `release_channel` is now `stable`.
- Fixed the reading of Caixa's Open Finance data. The feed trusts only the ICP-Brasil v10 root, whose SHA-256 fingerprint matches the copy published by ITI.
- Stopped the daily reading of Caixa's card rate: its server answers 403 to GitHub. Like Bradesco and Santander, Caixa now has a declared fallback, so apps do not report a permanent failure.
- Pages without percentages no longer wait for review when only their text changes. In two readings 10 minutes apart, 3 of 4 reported changes were of this kind.
- Added `watch_only`, for pages whose rotating offers looked like a change of tariff (BCP and BROU).
- Clarified `in.gst.wise_fee`: India also charges GST on part of the amount sent. Checked the Mexican IVA against a total published by Wise.
- Added `history[]` to card rules and taxes, with the terms that were replaced, and `tools/history.py` to record a change. The build stops if published terms change without being archived. It starts with the IOF rates since 2022-07-29 and the Saudi VAT since 2018-01-01. The Argentine perception now starts on 2024-12-19, the date of RG 5617/2024.
- Added tariffs of earlier years, read from archived copies of the official pages (`docs/history-evidence.md`): 9 card rules with their earlier percentage, and `confirmed_since` in 240 rules, the oldest date on which the source showed the current tariff. Added `last_seen` to `history[]`, and the Ecuadorian ISD since 2019-01-01 from the SRI table.
- Issuer tariffs are now collected every day instead of once a week (`collect-issuers-daily.yml`).
- Added a review list for tariff and tax pages whose percentages changed (`tools/review_changes.py`). A change stays pending until a person confirms it, and the daily workflow fails while the list is not empty. It replaces the `changed_hash` status, which was lost on the next read.
- Added the local taxes that Wise charges on its own fee and leaves out of its quote: `ae.vat.wise_fee`, `in.gst.wise_fee`, `mx.iva.wise_fee`, and `ph.vat.wise_fee`.
- Added the permanent revocation register (`db/revocations.json`, published as `revocations.json`), optional `scheduled_revisions` for taxes and `unconfirmed_since` for card rules. Validity and revocation now follow the local date of the market, an ended tax has no tolerance, and an ended rule is reported until its next revision starts (`05.13`).
- Fixed older rates replacing newer ones when a source alternates between answers, as Caixa does.
- Added incremental versions per file, `tools/publish_release.py`, and `publish-catalog.yml` (record, sign, and release jobs, off until `05.25`), which replaces `sign-catalog.yml`. Removed run timestamps, delays, and failure durations from `rates/latest.json` and `incidents.json`, and `tax_catalog_version` from `taxes.json`, because they forced a new version without new data (`05.10`).
- Added detached Ed25519 manifest signing and the reference client verification (`tools/sign_catalog.py`, `keys/trusted_keys.json`), a signing workflow isolated from collection, and `docs/distribution-security.md`. The manifest now also covers `rates/latest.json` and `incidents.json`, and no longer has the embedded `signature` slot (`05.09`).
- Added 9-axis semantic validator and 4-class record isolator (`tools/validate_and_isolate.py`, `state/quarantine.json`, `dist/v1/incidents.json`), 7-day rolling event log (`state/collector_events.jsonl`) with >48h `read_failure` (`CC-DATA-009`) and `confirmed_revocation` (`CC-DATA-010`) user-feedback escalation, MAS `data.gov.sg` tail-offset fix, and 7 stdlib unit tests (`05.08`).
- Added categorized collection engine (`tools/collect.py`, `db/collectors.json`), `state/collector_status.json` tracking, `dist/v1/rates/latest.json` daily FX snapshot, 3 GitHub Actions workflows (`collect-taxes-6h.yml`, `collect-rates-daily.yml`, `collect-issuers-weekly.yml`), and `docs/costs-and-contracts.md` (`05.07`).
- Initialized independent `CoinCalc-Data` repository structure (`05.06`).
- Imported 724 audited entries from `05.05` across 62 markets, 38 currencies, and 8 networks (`640` verified including `15` Elo Internacional, `79` unavailable, `5` sanctioned).
- Added independent `taxes.json` catalog, 38 currency shards in `dist/v1/currencies/`, canonical SHA-256 `manifest.json`, JSON Schemas, Rust reader contract, and gitignored `private/` boundary.
