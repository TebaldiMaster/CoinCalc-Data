#!/usr/bin/env python3
"""Tests for 05.10: versions change only with the data, and a release is all or nothing."""

import datetime as dt
import hashlib
import json
import os
import shutil
import ssl
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import build_catalog as bc  # noqa: E402
import collect  # noqa: E402
import publish_release as pr  # noqa: E402
import sign_catalog as sc  # noqa: E402

NOON = dt.datetime(2026, 12, 22, 12, tzinfo=dt.timezone.utc)


def manifest_of(**hashes) -> dict:
    return {"schema_version": 1, "files": {name: {"sha256": sha} for name, sha in hashes.items()}}


class VersionTest(unittest.TestCase):
    def test_next_version(self) -> None:
        today = NOON.date()
        self.assertEqual(bc.next_version(None, today), "2026.12.22-r1")
        self.assertEqual(bc.next_version("2026.12.21-r4", today), "2026.12.22-r1")
        self.assertEqual(bc.next_version("2026.12.22-r9", today), "2026.12.22-r10")
        self.assertEqual(bc.next_version("2027.01.01-r1", today), "2027.01.01-r2")  # clock went back

    def test_only_changed_files_get_the_new_version(self) -> None:
        first = bc.link_versions(manifest_of(a="1", b="1"), {}, NOON)
        same = bc.link_versions(manifest_of(a="1", b="1"), first, NOON + dt.timedelta(days=3))
        self.assertIs(same, first)
        second = bc.link_versions(manifest_of(a="1", b="2"), first, NOON)
        self.assertEqual(second["catalog_version"], "2026.12.22-r2")
        self.assertEqual({n: m["version"] for n, m in second["files"].items()}, {"a": "2026.12.22-r1", "b": "2026.12.22-r2"})
        removed = bc.link_versions(manifest_of(a="1"), second, NOON)
        self.assertEqual(removed["catalog_version"], "2026.12.22-r3")


class CollectTest(unittest.TestCase):
    def test_older_answer_does_not_replace_a_newer_rate(self) -> None:
        feed = {"category": "fx_rate_daily", "adapter": "bcb_dasfn_json", "url": "https://example.test/"}
        entry = {}
        for day, rate, expected in (
            ("2026-12-20", "5.11", "5.11"), ("2026-12-21", "5.22", "5.22"), ("2026-12-20", "5.11", "5.22"),
            ("2026-12-21", "5.23", "5.23"),  # same-day correction
            ("2999-01-01", "9.99", "9.99"), ("2026-12-22", "5.33", "5.33"),  # recovers from an impossible date
        ):
            body = json.dumps({"historicoTaxas": [{"taxaConversao": rate, "taxaData": day}]}).encode()
            answer = {"status": "ok", "http_status": 200, "body": body, "headers": {}}
            with mock.patch.object(collect, "http_get", return_value=answer), \
                    mock.patch.object(collect, "iso_now", return_value="2026-12-22T12:00:00Z"):
                entry = collect.run_feed(feed, entry)
            self.assertEqual(entry["last_good_payload"]["rate"], expected)
        self.assertEqual(entry["quote_date"], "2026-12-22")


class CertificateTest(unittest.TestCase):
    def test_a_feed_trusts_only_the_root_that_was_checked(self) -> None:
        feeds = json.loads((sc.ROOT / "db/collectors.json").read_text())["feeds"]
        files = {f["feed_id"]: f["ca_file"] for f in feeds if "ca_file" in f}
        self.assertEqual(files, {"of.br.caixa": "keys/icp-brasil-v10.crt"})
        der = ssl.PEM_cert_to_DER_cert((sc.ROOT / files["of.br.caixa"]).read_text())
        # ICP-Brasil v10, compared with https://acraiz.icpbrasil.gov.br/credenciadas/RAIZ/ICP-Brasilv10.crt
        self.assertEqual(hashlib.sha256(der).hexdigest(), "6e0bff069a26994c15de2c4888cc54af84882e5495b7fbf66be9ccffec7489f6")


class FakeGitHub:
    """Just enough of `gh` to stop at any step."""

    def __init__(self, root: Path) -> None:
        self.root, self.releases, self.stop_at, self.corrupt = root, [], None, False

    def __call__(self, *args: str) -> str:
        if args[0] == "api" and args[1] != "-X":
            return json.dumps(self.releases)
        if args[0] == "api":
            self.releases = [r for r in self.releases if r["id"] != int(args[3].rsplit("/", 1)[1])]
            return ""
        step, tag = args[1], args[2]
        folder = self.root / tag
        if step == "create":
            assert not any(r["tag_name"] == tag for r in self.releases)
            self.releases.append({"id": len(self.releases) + 1, "tag_name": tag, "draft": True})
            shutil.rmtree(folder, ignore_errors=True)
            folder.mkdir()
            for path in [a for a in args if a.endswith(".json")]:
                self.fail(step)
                shutil.copy(path, folder)
                if self.corrupt:
                    (folder / Path(path).name).write_bytes(b"{}")
        elif step == "download":
            self.fail(step)
            shutil.copytree(folder, args[4])
        elif step == "edit":
            self.fail(step)
            next(r for r in self.releases if r["tag_name"] == tag)["draft"] = False
        return ""

    def fail(self, step: str) -> None:
        if self.stop_at == step:
            raise subprocess.CalledProcessError(1, "gh")

    def published(self) -> list:
        return [r["tag_name"] for r in self.releases if not r["draft"]]


class PublishTest(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dist = Path(tmp.name, "dist")
        (self.dist / "currencies").mkdir(parents=True)
        self.github = FakeGitHub(Path(tmp.name, "github"))
        self.github.root.mkdir()
        self.key = Path(tmp.name, "key.pem")
        for patch in (mock.patch.dict(os.environ, {sc.PASS_ENV: "test-only"}), mock.patch.object(pr, "gh", self.github)):
            patch.start()
            self.addCleanup(patch.stop)
        subprocess.run(["openssl", "genpkey", "-algorithm", "ed25519", "-out", str(self.key)], check=True, capture_output=True)
        raw = sc.public_key(self.key)
        self.trusted = {sc.key_id(raw): raw}
        self.release("2026.12.22-r1")

    def release(self, version: str, channel: str = "stable") -> None:
        raw = b'{"rules": []}\n'
        (self.dist / "currencies" / "BRL.json").write_bytes(raw)
        (self.dist / "manifest.json").write_text(json.dumps({
            "schema_version": 1, "min_core_version": "0.5.3", "catalog_version": version, "release_channel": channel,
            "files": {"currencies/BRL": {
                "path": "currencies/BRL.json", "version": version, "bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest(),
            }},
        }))
        sc.sign(self.dist, [self.key], self.trusted)

    def publish(self) -> bool:
        return pr.publish(self.dist, self.trusted)

    def test_publishes_once(self) -> None:
        self.assertTrue(self.publish())
        self.assertFalse(self.publish())
        self.assertEqual(self.github.published(), ["data-v2026.12.22-r1"])
        self.assertTrue((self.github.root / "data-v2026.12.22-r1" / "currencies-BRL.json").exists())

    def test_resumes_after_interruption_at_any_step(self) -> None:
        for number, step in enumerate(("create", "download", "edit"), 1):
            with self.subTest(step=step):
                self.release(f"2026.12.22-r{number}")
                self.github.stop_at = step
                with self.assertRaises(subprocess.CalledProcessError):
                    self.publish()
                self.assertEqual(len(self.github.published()), number - 1)
                self.github.stop_at = None
                self.assertTrue(self.publish())
                self.assertEqual(len(self.github.published()), number)
                self.assertEqual(len(self.github.releases), number)  # no draft left

    def test_never_publishes_a_corrupted_upload(self) -> None:
        self.github.corrupt = True
        with self.assertRaises(sc.Rejected):
            self.publish()
        self.assertEqual(self.github.published(), [])

    def test_refuses_unsigned_package(self) -> None:
        (self.dist / sc.SIG_NAME).unlink()
        with self.assertRaises(sc.Rejected):
            self.publish()
        self.assertEqual(self.github.releases, [])

    def test_refuses_older_version_and_inactive_channel(self) -> None:
        self.publish()
        self.release("2026.12.21-r99")
        with self.assertRaises(SystemExit):
            self.publish()
        self.release("2026.12.23-r1", channel="unreleased_local")
        with self.assertRaises(SystemExit):
            self.publish()
        self.assertEqual(len(self.github.releases), 1)


if __name__ == "__main__":
    unittest.main()
