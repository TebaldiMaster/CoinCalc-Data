# CoinCalc-Data Release Policy

## Decoupled Releases

`CoinCalc-Data` releases are completely independent from `CoinCalc` app binary releases (`platforms/*/v0.5.3`).

- **Tag format:** `data-vYYYY.MM.DD-rN` (for example, `data-v2026.12.21-r1`).
- **Channel state:** Currently `release_channel: "unreleased_local"`. Initial public GitHub repository creation and first release activation are gated on **`05.25`**.
- **No-op skip rule (`05.10`):** Scheduled checks that produce zero validated changes record verification metadata without creating redundant GitHub Releases.
- **Anti-regression (`05.09` / `05.16`):** Clients reject incomplete, tampered (SHA-256 mismatch), incompatible (`schema_version` / `min_core_version`), or older `catalog_version` manifests, and manifests without a trusted signature. Corrections ship forward as a new revision (`-rN+1`). See [Distribution Security](distribution-security.md).
