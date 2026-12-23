import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import collect
import review_changes

FEED = {"feed_id": "watch.x", "category": "issuer_tariff_weekly", "adapter": "tariff_source_watch", "url": "https://example.test/a"}


def page(text: str) -> bytes:
    return f"<html><script>var a='9%'</script><p>{text}</p></html>".encode()


class ReviewChangesTest(unittest.TestCase):
    def read(self, body: bytes, entry: dict) -> dict:
        self.sent = None

        def get(_url, previous, ca_file=None):
            self.sent = previous
            return {"status": "ok", "http_status": 200, "body": body, "headers": {}}

        with mock.patch.object(collect, "http_get", get), mock.patch.object(collect, "resolve_url", lambda url: url):
            return collect.run_feed(FEED, entry)

    def test_only_a_percentage_change_waits_for_review(self):
        entry = self.read(page("Fee 3,5 % &amp; %2 token=1"), {"etag": "old"})
        self.assertEqual(self.sent, {})  # state saved before this check has no facts to compare
        self.assertEqual((entry["content_facts"], "changed_at" in entry), (["%2", "3,5%"], False))
        entry = self.read(page("Fee %2 and 3,5% token=2"), entry)
        self.assertNotIn("changed_at", entry)
        entry = self.read(page("Fee 4% and %2"), entry)
        since = entry["changed_at"]
        entry = self.read(page("Fee 4% and %2"), entry)
        self.assertEqual((entry["changed_at"], entry["last_status"]), (since, "ok"))  # not forgotten in the next read
        self.assertNotIn("changed_at", self.read(page("Fee 3,5% and %2"), entry))  # the page went back

    def test_rotating_offers_do_not_hide_the_tariff(self):
        with mock.patch.dict(FEED, watch_only=["3%"]):
            entry = self.read(page("Fee 3%. Today 20% off"), {})
            entry = self.read(page("Fee 3%. Today 50% off"), entry)
            self.assertNotIn("changed_at", entry)
            self.assertIn("changed_at", self.read(page("Fee 4%. Today 50% off"), entry))

    def test_page_without_percentages_and_pdf(self):
        # Without a percentage, a new text is not a change of tariff. A percentage that appears is.
        self.assertEqual(*(collect.content_facts("tariff_source_watch", page(t)) for t in ("USD 5.10", "USD 5.20")))
        entry = self.read(page("no fee"), {})
        self.assertNotIn("changed_at", self.read(page("still no fee"), entry))
        self.assertIn("changed_at", self.read(page("fee 3%"), entry))
        self.assertNotEqual(*(collect.content_facts("tariff_source_watch", b"%PDF-1 5% " + t) for t in (b"a", b"b")))

    def test_listing_and_confirmation(self):
        rule = json.loads((ROOT / "db/cards/BRL.json").read_text())["rules"][0]
        feed_id = "watch." + rule["source_ids"][0]
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            shutil.copytree(ROOT / "db", root / "db")
            (root / "state").mkdir()
            state = root / "state/collector_status.json"
            state.write_text(json.dumps({"feeds": {feed_id: {
                "content_facts": ["4%"], "reviewed_facts": ["3.5%"], "changed_at": "2026-12-22T00:00:00Z"}}}))
            item, = review_changes.pending(root)
            self.assertEqual((item["removed"], item["added"]), (["3.5%"], ["4%"]))
            self.assertIn(rule["rule_id"], item["rules"])
            self.assertTrue(item["url"])
            with mock.patch("builtins.print"):
                for args, code in (([], 1), (["--done", feed_id], 0), ([], 0)):
                    with mock.patch.object(sys, "argv", ["x", "--root", folder, *args]):
                        self.assertEqual(review_changes.main(), code)


if __name__ == "__main__":
    unittest.main()
