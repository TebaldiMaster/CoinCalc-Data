# CoinCalc-Data

Normalized, versioned card FX and tax catalog repository for **CoinCalc** (`v0.5.3+`), decoupled from application binary releases.

## Structure

- `db/` — Normalized 3NF source tables (`networks.json`, `currencies.json`, `markets.json`, `taxes.json`, `revocations.json`, `sources.json`, `issuers.json`, and 38 `cards/<CUR>.json` shards)
- `schemas/` — JSON Schema Draft 2020-12 contracts
- `tools/` — Python 3 stdlib-only importer (`import_from_0505.py`, first import only: it refuses to run when `db/` already has a catalog), canonical compiler (`build_catalog.py`), and strict validator (`validate_catalog.py`)
- `dist/v1/` — Compiled distribution artifacts (`manifest.json`, `manifest.sig.json` once signed, `metadata.json`, `taxes.json`, `revocations.json`, `currencies/<CUR>.json`, `rates/latest.json`, `incidents.json`)
- `state/` — Collector health, rolling 7-day event log, and quarantine isolation (`collector_status.json`, `collector_events.jsonl`, `quarantine.json`)
- `keys/` — Public keys that clients trust (`trusted_keys.json`)
- `docs/` — [Schema & ER](docs/schema-and-database.md), [Rust Contract](docs/rust-reader-contract.md), [Permissions & Boundaries](docs/permissions-and-boundaries.md), [Release Policy](docs/release-policy.md), [Collection Architecture](docs/collection-architecture.md), [Costs & Contracts](docs/costs-and-contracts.md), [Validation & Isolation](docs/validation-and-isolation.md), [Distribution Security](docs/distribution-security.md)
- `tests/` — Stdlib unit tests (`python3 -m unittest discover -s tests -v`)
- `private/` — Gitignored boundary for secrets, signing keys, and raw third-party documents

## Build, Collect & Validate

```bash
python3 tools/collect.py --category fx_rate_daily
python3 tools/validate_and_isolate.py
python3 tools/build_catalog.py
python3 tools/validate_catalog.py
python3 -m unittest discover -s tests -v
```
