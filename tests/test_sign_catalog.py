#!/usr/bin/env python3
"""Tests for 05.09: a client accepts a signed package and rejects every bad one."""

import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import sign_catalog as sc  # noqa: E402


class SignCatalogTest(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = mock.patch.dict(os.environ, {sc.PASS_ENV: "test-only"})
        env.start()
        self.addCleanup(env.stop)
        self.tmp = Path(tmp.name)
        self.dist = self.tmp / "dist"
        (self.dist / "currencies").mkdir(parents=True)
        self.key, self.other = self.new_key("a"), self.new_key("b")
        self.trusted = self.trust(self.key)
        self.release()

    def new_key(self, name: str) -> Path:
        pem = self.tmp / f"{name}.pem"
        subprocess.run(
            ["openssl", "genpkey", "-algorithm", "ed25519", "-aes-256-cbc", "-pass", f"env:{sc.PASS_ENV}", "-out", str(pem)],
            check=True, capture_output=True,
        )
        return pem

    def trust(self, *pems: Path) -> dict:
        return {sc.key_id(raw): raw for raw in map(sc.public_key, pems)}

    def release(self, version: str = "2026.12.21-r9", keys: list | None = None, **changes) -> None:
        raw = b'{"rules": []}\n'
        (self.dist / "currencies" / "BRL.json").write_bytes(raw)
        manifest = {
            "schema_version": 1, "min_core_version": "0.5.3", "catalog_version": version,
            "files": {"currencies/BRL": {
                "path": "currencies/BRL.json", "bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest(),
            }},
        } | changes
        (self.dist / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
        keys = keys or [self.key]
        sc.sign(self.dist, keys, self.trust(*keys))

    def verify(self, installed: Path | None = None, core: str = "0.5.3") -> dict:
        return sc.verify(self.dist, self.trusted, core, installed)

    def rejects(self, reason: str, **kwargs) -> None:
        with self.assertRaisesRegex(sc.Rejected, f"^{reason}"):
            self.verify(**kwargs)

    def test_accepts_signed_package(self) -> None:
        self.assertEqual(self.verify()["catalog_version"], "2026.12.21-r9")
        self.assertEqual(self.verify(core="0.10.0")["schema_version"], 1)

    def test_rejects_changed_manifest(self) -> None:
        path = self.dist / "manifest.json"
        path.write_bytes(path.read_bytes() + b" ")
        self.rejects("signature")

    def test_rejects_untrusted_key_even_under_a_trusted_id(self) -> None:
        self.release(keys=[self.other])
        self.rejects("signature")
        sig_path = self.dist / sc.SIG_NAME
        doc = json.loads(sig_path.read_text())
        doc["signatures"][0]["key_id"] = next(iter(self.trusted))
        sig_path.write_text(json.dumps(doc))
        self.rejects("signature")

    def test_rejects_malformed_or_missing_signature(self) -> None:
        for text in ("[]", "{", '{"signatures": [{"key_id": "x", "signature": "%"}]}', '{"signatures": []}'):
            (self.dist / sc.SIG_NAME).write_text(text)
            self.rejects("signature")
        (self.dist / sc.SIG_NAME).unlink()
        self.rejects("incomplete")

    def test_rotation_accepts_either_key(self) -> None:
        self.release(keys=[self.other, self.key])
        self.verify()
        self.trusted = self.trust(self.other)
        self.verify()

    def test_rejects_bad_files(self) -> None:
        shard = self.dist / "currencies" / "BRL.json"
        shard.write_bytes(shard.read_bytes().replace(b"[]", b"{}"))  # same size
        self.rejects("tampered")
        shard.unlink()
        self.rejects("incomplete")

    def test_rejects_path_outside_package(self) -> None:
        for name, path in (("currencies/BRL", "../a.pem"), ("../a", "../a.json")):
            with self.assertRaisesRegex(sc.Rejected, "^tampered: path"):
                sc.check_files(self.dist, {"files": {name: {"path": path}}})

    def test_rejects_incompatible(self) -> None:
        self.release(schema_version=2)
        self.rejects("incompatible")
        self.release(min_core_version="0.6.0")
        self.rejects("incompatible")

    def test_rejects_regression(self) -> None:
        installed = self.tmp / "installed.json"
        installed.write_bytes((self.dist / "manifest.json").read_bytes())
        self.verify(installed=installed)  # same release again
        self.release("2026.12.21-r10")
        self.verify(installed=installed)
        self.release("2026.12.21-r8")
        self.rejects("regressive", installed=installed)
        self.release("2026.12.21-r9", totals={})
        self.rejects("regressive", installed=installed)

    def test_sign_refuses_untrusted_key(self) -> None:
        with self.assertRaises(SystemExit):
            sc.sign(self.dist, [self.other], self.trusted)


if __name__ == "__main__":
    unittest.main()
