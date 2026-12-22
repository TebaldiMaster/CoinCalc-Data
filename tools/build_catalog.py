#!/usr/bin/env python3
"""Deterministic compiler: db/ -> dist/v1/ (canonical JSON + SHA-256 manifest).

The manifest already in dist/v1 is the previous version: without an effective change it stays as it is.
"""

import datetime as dt
import hashlib
import json
from pathlib import Path

from history import lost_history
from sign_catalog import version_key

ROOT = Path(__file__).resolve().parent.parent
DB_DIR = ROOT / "db"
DIST_DIR = ROOT / "dist" / "v1"


def load_json(path: Path) -> object:
    return json.loads(path.read_text(encoding="utf-8"))


def write_canonical(path: Path, data: object) -> tuple[str, int]:
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = (json.dumps(data, indent=2, sort_keys=True, ensure_ascii=False) + "\n").encode("utf-8")
    path.write_bytes(raw)
    return hashlib.sha256(raw).hexdigest(), len(raw)


def next_version(previous: str | None, today: dt.date) -> str:
    date = (today.year, today.month, today.day)
    revision = 1
    if previous:
        *old_date, old_revision = version_key(previous)
        # Never go back, even if the clock does.
        if tuple(old_date) >= date:
            date, revision = old_date, old_revision + 1
    return "{:04}.{:02}.{:02}-r{}".format(*date, revision)


def link_versions(manifest: dict, previous: dict, now: dt.datetime) -> dict:
    """Give changed files a new version and keep the others. Return `previous` if nothing changed."""
    old_files = previous.get("files", {})
    for name, meta in manifest["files"].items():
        if old_files.get(name, {}).get("sha256") == meta["sha256"]:
            meta["version"] = old_files[name]["version"]
    if {**previous, **manifest} == previous:
        return previous
    version = next_version(previous.get("catalog_version"), now.date())
    for meta in manifest["files"].values():
        meta.setdefault("version", version)
    return manifest | {"catalog_version": version, "generated_at": now.strftime("%Y-%m-%dT%H:%M:%SZ")}


def check_revocations_kept(previous: list[dict], current: list[dict]) -> None:
    """A published revocation is permanent. A new revision of the rule is what allows its use again."""
    lost = [r for r in previous if not any(
        all(r[k] == c[k] for k in ("target_type", "target_id", "revoked_from")) for c in current
    )]
    if lost:
        raise SystemExit("Published revocations cannot be removed or changed: " + ", ".join(r["target_id"] for r in lost))


def check_history_kept(published: Path, rules: list[dict]) -> None:
    """Published terms can only be replaced through tools/history.py, so that earlier purchases still find them."""
    if published.exists():
        lost = lost_history(load_json(published)["rules"], rules, dt.date.today().isoformat())
        if lost:
            raise SystemExit("Changed without keeping the earlier terms (use tools/history.py): " + ", ".join(lost))


def main() -> None:
    networks = load_json(DB_DIR / "networks.json")
    currencies = load_json(DB_DIR / "currencies.json")
    markets = load_json(DB_DIR / "markets.json")
    issuers = load_json(DB_DIR / "issuers.json")
    sources = load_json(DB_DIR / "sources.json")
    taxes = load_json(DB_DIR / "taxes.json")

    revocations = load_json(DB_DIR / "revocations.json")
    published = DIST_DIR / "revocations.json"
    if published.exists():
        check_revocations_kept(load_json(published)["revocations"], revocations)

    # Before writing anything: afterwards the published terms would be gone.
    check_history_kept(DIST_DIR / "taxes.json", taxes)
    for card_file in (DB_DIR / "cards").glob("*.json"):
        check_history_kept(DIST_DIR / "currencies" / card_file.name, load_json(card_file)["rules"])

    files_index = {}

    meta_payload = {
        "schema_version": 1,
        "networks": networks,
        "currencies": currencies,
        "markets": markets,
        "issuers": issuers,
        "sources": sources,
    }
    sha, size = write_canonical(DIST_DIR / "metadata.json", meta_payload)
    files_index["metadata"] = {
        "path": "metadata.json",
        "sha256": sha,
        "bytes": size,
        "record_count": len(networks) + len(currencies) + len(markets) + len(issuers) + len(sources),
    }

    tax_payload = {
        "schema_version": 1,
        "rules": taxes,
    }
    sha, size = write_canonical(DIST_DIR / "taxes.json", tax_payload)
    files_index["taxes"] = {
        "path": "taxes.json",
        "sha256": sha,
        "bytes": size,
        "record_count": len(taxes),
    }

    sha, size = write_canonical(published, {"schema_version": 1, "revocations": revocations})
    files_index["revocations"] = {
        "path": "revocations.json",
        "sha256": sha,
        "bytes": size,
        "record_count": len(revocations),
    }

    ver_total = 0
    unavail_total = 0
    sanctioned_total = 0

    for card_file in sorted((DB_DIR / "cards").glob("*.json")):
        cur = card_file.stem
        shard = load_json(card_file)
        ver_total += len(shard["rules"])
        for ex in shard["excluded"]:
            if ex["status"] == "sanctioned":
                sanctioned_total += 1
            else:
                unavail_total += 1
        rel_path = f"currencies/{cur}.json"
        sha, size = write_canonical(DIST_DIR / rel_path, shard)
        files_index[f"currencies/{cur}"] = {
            "path": rel_path,
            "sha256": sha,
            "bytes": size,
            "record_count": len(shard["rules"]) + len(shard["excluded"]),
        }

    # Written by collect.py and validate_and_isolate.py; indexed here so the signature covers them too.
    for name, records in (("incidents", "incidents"), ("rates/latest", "feeds")):
        raw = (DIST_DIR / f"{name}.json").read_bytes()
        files_index[name] = {
            "path": f"{name}.json",
            "sha256": hashlib.sha256(raw).hexdigest(),
            "bytes": len(raw),
            "record_count": len(json.loads(raw)[records]),
        }

    manifest = {
        "schema_version": 1,
        "min_core_version": "0.5.3",
        "release_channel": "unreleased_local",
        "files": files_index,
        "totals": {
            "markets": len(markets),
            "currencies": len(currencies),
            "networks": len(networks),
            "verified": ver_total,
            "unavailable": unavail_total,
            "sanctioned": sanctioned_total,
            "total_entries": ver_total + unavail_total + sanctioned_total,
        },
    }
    path = DIST_DIR / "manifest.json"
    previous = load_json(path) if path.exists() else {}
    manifest = link_versions(manifest, previous, dt.datetime.now(dt.timezone.utc))
    if manifest is previous:
        print(f"No effective change: {manifest['catalog_version']} stays current.")
        return
    write_canonical(path, manifest)
    (DIST_DIR / "manifest.sig.json").unlink(missing_ok=True)  # it signed the previous manifest
    print(f"Built {manifest['catalog_version']} in dist/v1 ({len(files_index)} files + manifest.json) -> {ver_total} verified, {unavail_total} unavailable, {sanctioned_total} sanctioned.")


if __name__ == "__main__":
    main()
