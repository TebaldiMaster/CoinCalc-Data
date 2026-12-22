#!/usr/bin/env python3
"""Deterministic compiler: db/ -> dist/v1/ (canonical JSON + SHA-256 manifest)."""

import argparse
import hashlib
import json
from pathlib import Path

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


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--catalog-version", default="2026.12.21-r1")
    parser.add_argument("--timestamp", default="2026-12-21T00:00:00Z")
    args = parser.parse_args()

    networks = load_json(DB_DIR / "networks.json")
    currencies = load_json(DB_DIR / "currencies.json")
    markets = load_json(DB_DIR / "markets.json")
    issuers = load_json(DB_DIR / "issuers.json")
    sources = load_json(DB_DIR / "sources.json")
    taxes = load_json(DB_DIR / "taxes.json")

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
        "version": args.catalog_version,
        "sha256": sha,
        "bytes": size,
        "record_count": len(networks) + len(currencies) + len(markets) + len(issuers) + len(sources),
    }

    tax_payload = {
        "schema_version": 1,
        "tax_catalog_version": args.catalog_version,
        "rules": taxes,
    }
    sha, size = write_canonical(DIST_DIR / "taxes.json", tax_payload)
    files_index["taxes"] = {
        "path": "taxes.json",
        "version": args.catalog_version,
        "sha256": sha,
        "bytes": size,
        "record_count": len(taxes),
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
            "version": args.catalog_version,
            "sha256": sha,
            "bytes": size,
            "record_count": len(shard["rules"]) + len(shard["excluded"]),
        }

    # Written by collect.py and validate_and_isolate.py; indexed here so the signature covers them too.
    for name, records in (("incidents", "incidents"), ("rates/latest", "feeds")):
        raw = (DIST_DIR / f"{name}.json").read_bytes()
        files_index[name] = {
            "path": f"{name}.json",
            "version": args.catalog_version,
            "sha256": hashlib.sha256(raw).hexdigest(),
            "bytes": len(raw),
            "record_count": len(json.loads(raw)[records]),
        }

    manifest = {
        "schema_version": 1,
        "catalog_version": args.catalog_version,
        "min_core_version": "0.5.3",
        "release_channel": "unreleased_local",
        "generated_at": args.timestamp,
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
    write_canonical(DIST_DIR / "manifest.json", manifest)
    (DIST_DIR / "manifest.sig.json").unlink(missing_ok=True)  # it signed the previous manifest
    print(f"Built dist/v1 ({len(files_index)} files + manifest.json) -> {ver_total} verified, {unavail_total} unavailable, {sanctioned_total} sanctioned.")


if __name__ == "__main__":
    main()
