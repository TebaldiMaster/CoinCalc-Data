# Costs, Contracts, and Source Dependencies

## Source Classification

| Category | Cost | Contract Required | Examples in `CoinCalc-Data` | Policy |
|---|---|---|---|---|
| **Free Public Open APIs** | $0 | No | BCB DASFN (`taxas_cartoes` for 7 BR banks), BCB PTAX, ECB Daily XML (covers SGD and ~28 other currencies), SFC TRM (`datos.gov.co`), Banka Slovenije (`api.bsi.si`), MNB SOAP, SARB WebApi, Open Finance Brasil PF (5 BR banks) | Primary automated feeds (archived 2015 MAS `data.gov.sg` dataset removed) |
| **Free Public Web/PDF Monitors** | $0 | No | 728 official issuer PDF/HTML URLs (`issuer_tariff_weekly`), 4 HTML daily FX tables (`Inter`, `card complete`, `PKO BP`, `Akbank`) | Conditional GET + in-memory SHA-256 hash only; never redistribute raw files |
| **WAF-Blocked Sources** | $0 | No | `br.bradesco`, `br.santander` | Never bypass WAF/403; declared `ptax_estimate_with_notice` fallback |
| **Contract-Required / Paid APIs** | Paid / Partner | Yes | Visa Developer FX API, Mastercard Currency Conversion API, Amex/JCB/UnionPay/Discover/Diners/Elo proprietary APIs, Wise Business API, OpenExchangeRates / Fixer / XE / LSEG | **Do not depend on** until explicit commercial contract & key approval |

## GitHub Actions Runner Cost

- **Public repository (`05.25` target):** **$0/month** (unlimited standard Ubuntu runner minutes on public GitHub repositories).
- **Private staging repository (if used before `05.25`):** the earlier estimate of 180–240 minutes/month assumed weekly tariff collection. `collect-issuers-daily` now runs every day, so measure one full run and redo the estimate before using a private repository (2,000 free monthly minutes).
