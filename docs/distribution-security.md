# Distribution Security (`05.09`)

A release is data only: `manifest.json`, `manifest.sig.json`, and the JSON files the manifest lists. The Ed25519 signature covers the exact bytes of `manifest.json`. The manifest carries the size and SHA-256 of every other file, including `rates/latest.json` and `incidents.json`.

## Client rules

Clients apply these checks in order and keep the active catalog when any of them fails. `tools/sign_catalog.py verify` is the reference implementation.

| # | Check | Rejection |
|---|---|---|
| 1 | `manifest.json` and `manifest.sig.json` exist | `incomplete` |
| 2 | At least one signature is valid for a key embedded in the app, checked over the raw bytes before parsing the manifest | `signature` |
| 3 | `schema_version` is supported and `min_core_version` is not newer than the installed core | `incompatible` |
| 4 | `catalog_version` is not older than the active one, compared as numbers (`r10` is newer than `r9`). The same version with different bytes is also rejected | `regressive` |
| 5 | Every file has the fixed path `<key>.json`, exists, and matches `bytes` and `sha256` | `incomplete` or `tampered` |

- With selective updates (`05.15`), check 5 applies to the files being installed.
- Trusted keys ship inside the app. Never trust a copy of `trusted_keys.json` downloaded with the catalog.
- When restoring an older local copy (`05.16`), check 4 still compares downloads with the highest version ever accepted.
- The signature proves origin, not correctness. `sign` runs `validate_catalog.py` first, and clients still validate values.

`schema_version` changes only when an old client would misread the data. A new field that old clients can ignore keeps the version.

## Separation of duties

| | Collection job | `record` and `release` jobs | `sign` job |
|---|---|---|---|
| Reads external sources | Yes | No, only the validated collection | No, only the recorded commit |
| Can read the signing key | No | No | Yes, through the `catalog-signing` environment |
| Repository permission | `contents: read` | `contents: write` | `contents: read` |

The jobs are described in the [Release Policy](release-policy.md#publication-0510).

The first signed release (`05.25`) needs the `catalog-signing` environment on GitHub, restricted to `main`, with `COINCALC_SIGNING_KEY` and `COINCALC_SIGNING_PASSPHRASE` as secrets of that environment, never of the repository. The owner stores both:

```bash
gh secret set COINCALC_SIGNING_KEY -R TebaldiMaster/CoinCalc-Data --env catalog-signing < private/signing-1.pem
gh secret set COINCALC_SIGNING_PASSPHRASE -R TebaldiMaster/CoinCalc-Data --env catalog-signing
```

## Create a key

The owner runs this, so the passphrase is never seen by anyone else:

```bash
openssl genpkey -algorithm ed25519 -aes-256-cbc -out private/signing-1.pem
python3 tools/sign_catalog.py pubkey --key private/signing-1.pem
```

Add the printed entry to `keys` in `keys/trusted_keys.json`. Create a second key the same way as a reserve and keep it offline only. Embed both public keys in the app from its first release. Back up both `.pem` files and their passphrases separately, outside this computer.

## Rotate a key

1. Create the next reserve key and add its public key to `trusted_keys.json` and to a new app release.
2. Sign with both keys during the transition: `sign --key <old> --key <new>`.
3. When supported app versions trust the new key, sign only with it and remove the old public key from both places.

**Lost key:** sign with the reserve key. Installed apps already trust it.

**Leaked key:** delete the GitHub secret, sign with the reserve key, and ship an app release without the leaked public key. Apps that are not updated keep trusting the leaked key, so this release is urgent.

## Correct a bad release

Never replace or delete a published version. Fix the data, publish it with a higher `catalog_version`, and clients move forward. To undo a change, publish the earlier content under a new version.
