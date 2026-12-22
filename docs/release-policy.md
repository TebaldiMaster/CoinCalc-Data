# CoinCalc-Data Release Policy

## Decoupled Releases

`CoinCalc-Data` releases are completely independent from `CoinCalc` app binary releases (`platforms/*/v0.5.3`).

- **Tag format:** `data-vYYYY.MM.DD-rN` (for example, `data-v2026.12.21-r1`).
- **Channel state:** Currently `release_channel: "unreleased_local"`. Initial public GitHub repository creation and first release activation are gated on **`05.25`**.
- **Versions (`05.10`):** `build_catalog.py` compares the new files with the manifest already in `dist/v1`. If a file changed, it creates the next version (`r1` for a new day, else `rN+1`) and gives it to the changed files only. Unchanged files keep the version in which they last changed.
- **No-op skip rule (`05.10`):** Without an effective change, the manifest stays the same and there is no release. The check is still recorded in `state/`. For this reason, distributed files hold no field that changes with time alone, such as run timestamps or delays.
- **Anti-regression (`05.09` / `05.16`):** Clients reject incomplete, tampered (SHA-256 mismatch), incompatible (`schema_version` / `min_core_version`), or older `catalog_version` manifests, and manifests without a trusted signature. Corrections ship forward as a new revision (`-rN+1`). See [Distribution Security](distribution-security.md).

## Publication (`05.10`)

Each collection workflow calls `publish-catalog.yml`:

1. **Record** (write access, no key): validates the collection, builds the version, and commits `state/` and `dist/` to `main`.
2. **Sign** (key, no write access): runs only when the version on `main` has no release yet.
3. **Release** (write access, no key): `tools/publish_release.py publish` uploads all files to a draft, downloads the draft, verifies it with the client rules, and only then publishes it.

- **Complete releases:** every release has all files, so a client needs one release only. It downloads just the files whose SHA-256 differs from its local copy.
- **Asset names:** GitHub assets have no folders. `currencies/BRL.json` is published as `currencies-BRL.json`.
- **Client download:** read `manifest.json` and `manifest.sig.json` from the latest release, then take the other files from the tag `data-v<catalog_version>`. A newer release during the download then cannot mix versions.
- **Interruption:** clients never see a draft. The next collection, or a manual run of any collection workflow, deletes the unfinished draft and publishes the version on `main`. If the data changed meanwhile, only the newer version is published.
- **Concurrency:** the collection workflows share the `catalog` concurrency group, so they run one at a time. GitHub keeps only one waiting run and cancels an older one that is waiting. The schedules allow at most two at once.
- **Future changes:** they are published early in `scheduled_revisions[]` and clients apply them only from `valid_from`. A revision without a start date, or that starts before the current rule, is isolated.
- **Past changes:** use `tools/history.py` to change a published percentage. It archives the earlier terms in `history[]` and raises `revision`. `build_catalog.py` stops if published terms changed without it. `--correction` is for a value that was wrong and never in force, so nothing is archived.

Publication is off until `05.25`, with two locks: the variable `COINCALC_DATA_SCHEDULES_ENABLED`, and `release_channel: "unreleased_local"` in `build_catalog.py`, which `publish_release.py` refuses.
