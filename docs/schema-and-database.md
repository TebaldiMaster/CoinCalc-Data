# CoinCalc-Data Schema and Database Architecture

`CoinCalc-Data` uses a normalized 3NF source layer (`db/`) compiled into immutable, SHA-256-verified distribution shards (`dist/v1/`).

## Entity-Relationship Diagram

```mermaid
erDiagram
    NETWORKS ||--o{ CARD_RULES : "network_id"
    CURRENCIES ||--o{ MARKETS : "billing_currency"
    CURRENCIES ||--o{ CARD_RULES : "billing_currency"
    MARKETS ||--o{ ISSUERS : "market_iso"
    MARKETS ||--o{ TAX_RULES : "market_iso"
    MARKETS ||--o{ CARD_RULES : "market_iso"
    ISSUERS ||--o{ CARD_RULES : "issuer_id"
    ISSUERS ||--o{ EXCLUDED_ENTRIES : "issuer_id"
    SOURCES ||--o{ ISSUERS : "fx_source_id"
    SOURCES }o--o{ CARD_RULES : "source_ids"
    SOURCES }o--o{ TAX_RULES : "source_ids"
    TAX_RULES }o--o{ CARD_RULES : "tax_rule_ids"

    NETWORKS {
        string network_id PK
        string display_name
        string scope
        string alliance
        boolean default_selected
    }
    CURRENCIES {
        string currency_code PK
        int minor_units
        string rounding_mode
        boolean has_verified_cards
    }
    MARKETS {
        string market_iso PK
        string name_pt_br
        string billing_currency FK
        string timezone
    }
    TAX_RULES {
        string tax_rule_id PK
        int revision
        string market_iso FK
        string rate_pct
        string tax_base
        string valid_from
        string valid_until
    }
    ISSUERS {
        string issuer_id PK
        string market_iso FK
        string brand_name
        string fx_provider_mode
        string fx_source_id FK
        string fallback_policy
    }
    SOURCES {
        string source_id PK
        string url
        string domain
        string kind
        string collector_category
        string access_mode
        string reuse_permission
    }
    CARD_RULES {
        string rule_id PK
        int revision
        string issuer_id FK
        string market_iso FK
        string billing_currency FK
        string network_id FK
        string operation
        string valid_from
        string valid_until
    }
```

## Key Design Rules

1. **Permanent Stable IDs:** `rule_id`, `issuer_id`, `tax_rule_id`, and `source_id` are ASCII identifiers independent of translated UI names.
2. **Independent Tax Versioning:** `dist/v1/taxes.json` is versioned independently from `dist/v1/currencies/<CUR>.json` so statutory tax updates apply immediately across all affected cards without waiting for commercial issuer approvals.
3. **Taxes on a Transfer Fee:** Taxes whose `tax_rule_id` ends with `.wise_fee` are charged on the fee of Wise when the currency of that market is sent. Wise leaves them out of its public quote, so the apps add them. No card or market refers to them, so they never enter a card purchase.
4. **Zero Floats for Money/Rates:** All percentages and fixed fees (`markup_pct`, `rate_pct`, `fixed_fee_amount`, `rebate_pct`, `effective_tax_pct`) are serialized as ASCII decimal strings matching `^[0-9]+(\.[0-9]+)?$` for exact parsing in `coincalc-core`.
5. **Scheduled Revisions:** Known future changes (for example, `za.absa` increasing from `2.50` to `2.75` on `2027-01-01`) are stored in `scheduled_revisions[]` with explicit `valid_from` / `valid_until` dates and never take effect early.
6. **History:** Terms that were replaced stay in `history[]`, oldest first, in the card rule or tax itself. Each entry has the costs, dates, and sources of that time, and was in force until the day before `replaced_on`. The apps use it for purchases made on an earlier date. `end_detected` says that the issuer gave no date and `replaced_on` is the day on which the change was seen; `last_seen` is the last day on which the earlier terms were still seen. `confirmed_since` is the oldest date on which the official source showed the terms, from an archived copy or a date stated by the issuer. For purchases before it, the apps warn that the tariff may have been different. The archived copies are listed in `docs/history-evidence.md`. Taxes always use the date of the law.
7. **WAF Fallback Transparency:** Issuers with verified contracts whose daily web tables block automated collection (`br.bradesco`, `br.santander`) carry `fallback_policy: "ptax_estimate_with_notice"` and `fallback_notice: "waf_daily_collection_fallback_to_estimate"`.
