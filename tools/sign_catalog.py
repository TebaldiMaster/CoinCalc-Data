#!/usr/bin/env python3
"""Detached Ed25519 signing of dist/v1/manifest.json, and the reference client verification.

The signature covers the exact bytes of manifest.json, so clients never re-serialize JSON.
Keys and crypto come from the openssl CLI (3.0+).
"""

import argparse
import base64
import getpass
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DIST_DIR = ROOT / "dist" / "v1"
TRUSTED_KEYS = ROOT / "keys" / "trusted_keys.json"
SIG_NAME = "manifest.sig.json"
PASS_ENV = "COINCALC_SIGNING_PASSPHRASE"
SCHEMA_VERSION = 1
SPKI_PREFIX = bytes.fromhex("302a300506032b6570032100")  # DER header of an Ed25519 public key
VERSION_RE = re.compile(r"([0-9]{4})\.([0-9]{2})\.([0-9]{2})-r([0-9]+)", re.ASCII)
FILE_KEY_RE = re.compile(r"[a-z]+(/[A-Za-z]+)?", re.ASCII)


class Rejected(Exception):
    """str() starts with the reason: signature, incompatible, regressive, incomplete or tampered."""


def version_key(version: str) -> tuple:
    match = VERSION_RE.fullmatch(version)
    if not match:
        raise Rejected(f"incompatible: catalog_version {version!r}")
    return tuple(map(int, match.groups()))


def key_id(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()[:16]


def public_key(private_pem: Path) -> bytes:
    der = subprocess.run(
        ["openssl", "pkey", "-in", str(private_pem), "-passin", f"env:{PASS_ENV}", "-pubout", "-outform", "DER"],
        check=True, stdout=subprocess.PIPE,
    ).stdout
    if len(der) != 44 or not der.startswith(SPKI_PREFIX):
        raise SystemExit("not an Ed25519 key")
    return der[-32:]


def load_trusted(path: Path = TRUSTED_KEYS) -> dict[str, bytes]:
    trusted = {}
    for entry in json.loads(path.read_text(encoding="utf-8"))["keys"]:
        raw = base64.b64decode(entry["public_key"], validate=True)
        assert len(raw) == 32 and entry["key_id"] == key_id(raw), f"bad trusted key {entry['key_id']}"
        trusted[entry["key_id"]] = raw
    return trusted


def signature_ok(manifest: Path, signature: bytes, raw_key: bytes) -> bool:
    with tempfile.TemporaryDirectory() as tmp:
        pub, sig = Path(tmp, "pub.der"), Path(tmp, "sig")
        pub.write_bytes(SPKI_PREFIX + raw_key)
        sig.write_bytes(signature)
        return subprocess.run(
            ["openssl", "pkeyutl", "-verify", "-rawin", "-pubin", "-keyform", "DER", "-inkey", str(pub),
             "-sigfile", str(sig), "-in", str(manifest)],
            capture_output=True,
        ).returncode == 0


def check_files(dist: Path, manifest: dict) -> None:
    for name, meta in manifest["files"].items():
        # A fixed path shape keeps a manifest from pointing outside the package.
        if not FILE_KEY_RE.fullmatch(name) or meta["path"] != f"{name}.json":
            raise Rejected(f"tampered: path {meta['path']!r}")
        try:
            raw = (dist / meta["path"]).read_bytes()
        except FileNotFoundError:
            raise Rejected(f"incomplete: {meta['path']}") from None
        if len(raw) != meta["bytes"] or hashlib.sha256(raw).hexdigest() != meta["sha256"]:
            raise Rejected(f"tampered: {meta['path']}")


def verify(dist: Path, trusted: dict[str, bytes], core_version: str, installed: Path | None = None) -> dict:
    """Return the manifest, or raise Rejected. `installed` is the manifest.json already in use."""
    path = dist / "manifest.json"
    if not path.exists() or not (dist / SIG_NAME).exists():
        raise Rejected("incomplete: manifest or signature missing")
    try:
        signatures = {
            s["key_id"]: base64.b64decode(s["signature"], validate=True)
            for s in json.loads((dist / SIG_NAME).read_bytes())["signatures"]
        }
    except (ValueError, KeyError, TypeError):
        raise Rejected("signature: malformed file") from None
    if not any(kid in trusted and signature_ok(path, sig, trusted[kid]) for kid, sig in signatures.items()):
        raise Rejected("signature: no valid signature from a trusted key")

    manifest = json.loads(path.read_bytes())
    if manifest["schema_version"] != SCHEMA_VERSION:
        raise Rejected(f"incompatible: schema_version {manifest['schema_version']}")
    if [int(n) for n in manifest["min_core_version"].split(".")] > [int(n) for n in core_version.split(".")]:
        raise Rejected(f"incompatible: needs core {manifest['min_core_version']}")
    new = version_key(manifest["catalog_version"])
    if installed:
        old = version_key(json.loads(installed.read_bytes())["catalog_version"])
        # Same version with other bytes is a republished release, never allowed.
        if new < old or (new == old and path.read_bytes() != installed.read_bytes()):
            raise Rejected(f"regressive: {manifest['catalog_version']}")
    check_files(dist, manifest)
    return manifest


def sign(dist: Path, private_pems: list[Path], trusted: dict[str, bytes]) -> None:
    """Sign with every given key: two keys during a rotation."""
    path = dist / "manifest.json"
    check_files(dist, json.loads(path.read_bytes()))
    signatures = []
    for pem in private_pems:
        kid = key_id(public_key(pem))
        if kid not in trusted:
            raise SystemExit(f"key {kid} is not in keys/trusted_keys.json")
        sig = subprocess.run(
            ["openssl", "pkeyutl", "-sign", "-rawin", "-inkey", str(pem), "-passin", f"env:{PASS_ENV}", "-in", str(path)],
            check=True, stdout=subprocess.PIPE,
        ).stdout
        signatures.append({"algorithm": "ed25519", "key_id": kid, "signature": base64.b64encode(sig).decode()})
    (dist / SIG_NAME).write_text(json.dumps({"signatures": signatures}, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    for name, text in (("pubkey", "print the trusted_keys.json entry of a key"), ("sign", "validate and sign dist/v1")):
        sub.add_parser(name, help=text).add_argument("--key", type=Path, action="append", required=True)
    check = sub.add_parser("verify", help="apply the client rules to a package")
    check.add_argument("--dist", type=Path, default=DIST_DIR)
    check.add_argument("--core-version", default="0.5.3")
    check.add_argument("--installed", type=Path, help="manifest.json already in use")
    args = parser.parse_args()

    if args.command == "verify":
        try:
            manifest = verify(args.dist, load_trusted(), args.core_version, args.installed)
        except Rejected as error:
            sys.exit(f"REJECTED {error}")
        print(f"ACCEPTED {manifest['catalog_version']} ({len(manifest['files'])} files)")
        return

    if PASS_ENV not in os.environ:
        os.environ[PASS_ENV] = getpass.getpass("Signing key passphrase: ")
    if args.command == "pubkey":
        for pem in args.key:
            raw = public_key(pem)
            print(json.dumps({"key_id": key_id(raw), "public_key": base64.b64encode(raw).decode()}))
        return
    import validate_catalog
    validate_catalog.main()  # a signature never replaces content validation
    trusted = load_trusted()
    sign(DIST_DIR, args.key, trusted)
    print(f"SIGNED {verify(DIST_DIR, trusted, '0.5.3')['catalog_version']}")


if __name__ == "__main__":
    main()
