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
2. Compare the `sha256` of every file with the local copies and download only the files that changed.
3. Verify the exact `bytes` and `sha256` of each one, store it by its SHA-256, and only then replace the active manifest. An interrupted or invalid download changes nothing.
4. Each card keeps the commercial terms already applied to it (`revision`, `fx_model`, `benefit`, validity dates and `scheduled_revisions`) until the user authorizes the new ones. Taxes, revocations and quotes follow the newest catalog.

The core operations are `CATALOG_MANIFEST`, `CATALOG_FILE` and `CARD_RECORDS`, in `core/README.md` of CoinCalc.

### Restoring a copy

- The apps keep the manifests, signatures and files of the three previous downloads, besides the active one and the copy inside the app.
- Before listing a copy, check its signature, compatibility and the hash of every file again. The copy inside the app has no signature.
- Restoring needs a choice and a confirmation. Cards with terms newer than the restored version go back to its terms. Older terms and all revocations stay.
- Downloads are still compared with the newest version ever accepted. The published version does not undo a restore, and only a newer one replaces it.
- After an app update, a download older than the new copy inside the app is no longer used, but it can still be restored.

## Copy inside the apps

Before an app build, copy the whole `dist/v1/` over the catalog folder of each app:

| App | Folder |
|---|---|
| Linux | `assets/catalog/` |
| Android | `platforms/android/app/src/main/assets/catalog/` |
| Flutter | `flutter/assets/catalog/` |
