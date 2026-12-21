# Permissions and Public/Private Boundaries

## File Map and Access Control

| Path | Visibility | Purpose |
|---|---|---|
| `db/`, `schemas/`, `tools/`, `dist/v1/`, `docs/` | Public (when published in `05.25`) | Normalized catalog, schemas, deterministic compiler/validator, and factual distribution shards |
| `private/*` (except `.gitkeep`, `README.md`) | Strictly Private (gitignored) | Collector tokens, signing keys (`05.09`), raw third-party PDFs/HTML/spreadsheets |

## Third-Party Data Reuse Rules

1. **No Raw Document Redistribution:** `CoinCalc-Data` never commits or redistributes third-party PDFs, HTML pages, or proprietary tariff spreadsheets (`*.pdf`, `*.html`, `*.xls`, `*.xlsx` are gitignored).
2. **Factual Parameters Only:** Every verified rule carries `reuse_permission: "factual_parameters_only"` and links directly to the primary official URL (`source_ids` in `sources.json`).
3. **Open Public APIs:** Official public JSON/SOAP endpoints (`open_public_api` — e.g. BCB DASFN `taxas_cartoes`, BCB PTAX, SFC `datos.gov.co`, Banka Slovenije, MAS, MNB, SARB) are referenced by endpoint metadata only; no API keys or private credentials live in Git.
4. **Separation of Duties:** Collection jobs (`05.07`) and signing keys (`05.09`) remain strictly separated; `dist/v1/manifest.json` reserves the `ed25519` signature slot (`status: "pending_05_09"`).
