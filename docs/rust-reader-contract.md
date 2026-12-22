# Rust Reader Contract (`coincalc-core` Compatibility)

`dist/v1/` artifacts map 1:1 to `serde` structs using `rust_decimal::Decimal` (`rust_decimal = "=1.39.0"` in `CoinCalc/core/Cargo.toml`) so every percentage and monetary fee parses without IEEE-754 floating-point drift.

## Decimal Compatibility

`coincalc-core::money::decimal` accepts ASCII digits with an optional `.` decimal separator (`^[0-9]+(\.[0-9]+)?$`). `tools/validate_catalog.py` enforces this exact grammar on every non-null numeric string in `taxes.json` and `currencies/<CUR>.json`.

## Core Struct Mapping

```rust
use rust_decimal::Decimal;
use std::collections::BTreeMap;

pub struct ManifestV1 {
    pub schema_version: u32,
    pub catalog_version: String,
    pub min_core_version: String,
    pub release_channel: String,
    pub generated_at: String,
    pub files: BTreeMap<String, ManifestFileEntry>,
    pub totals: ManifestTotals,
}

// manifest.sig.json: { "signatures": [ManifestSignature] }
pub struct ManifestSignature {
    pub algorithm: String, // "ed25519"
    pub key_id: String,
    pub signature: String, // base64, 64 bytes
}

pub struct ManifestFileEntry {
    pub path: String,
    pub version: String,
    pub sha256: String,
    pub bytes: u64,
    pub record_count: u64,
}

pub struct TaxRule {
    pub tax_rule_id: String,
    pub revision: u32,
    pub market_iso: String,
    pub tax_code: String,
    pub name: String,
    pub sphere: String,
    pub rate_pct: Decimal,
    pub tax_base: String,
    pub valid_from: Option<String>,
    pub valid_until: Option<String>,
    pub status: String,
    pub scheduled_revisions: Option<Vec<ScheduledTaxRevision>>,
}

// revocations.json: { "schema_version": 1, "revocations": [Revocation] }
pub struct Revocation {
    pub target_type: String, // "card_rule" or "tax_rule"
    pub target_id: String,
    pub revoked_from: String,
    pub source_ids: Vec<String>,
}

pub struct CardRule {
    pub rule_id: String,
    pub revision: u32,
    pub issuer_id: String,
    pub market_iso: String,
    pub billing_currency: String,
    pub network_id: String,
    pub product_id: String,
    pub product_name: String,
    pub operation: String,
    pub fx_model: FxModel,
    pub tax_rule_ids: Vec<String>,
    pub benefit: Option<CardBenefit>,
    pub scheduled_revisions: Vec<ScheduledRevision>,
    pub fallback_notice: Option<String>,
    pub valid_from: Option<String>,
    pub valid_until: Option<String>,
    pub status: String,
    pub verified_at: String,
    pub unconfirmed_since: Option<String>,
}

pub struct FxModel {
    pub base_rate_kind: String,
    pub intermediate_currency: Option<String>,
    pub quote_timing: String,
    pub markup_mode: String,
    pub markup_pct: Option<Decimal>,
    pub fixed_fee_amount: Option<Decimal>,
    pub fixed_fee_currency: Option<String>,
}
```

## Atomic Update and Rollback Flow (`05.15` / `05.16`)

1. Fetch `manifest.json` and `manifest.sig.json`. Verify the signature over the raw bytes of `manifest.json` before parsing it, then `schema_version`, `min_core_version`, and monotonic `catalog_version`. The full rules and their order are in [Distribution Security](distribution-security.md).
2. Compare `files["taxes"].sha256` and only the user's active `files["currencies/<CUR>"].sha256` against local cache.
3. Download modified shards into a staging directory, verify exact `bytes` and `sha256`, then atomically swap into the active store while preserving up to 3 prior valid snapshots for rollback.
