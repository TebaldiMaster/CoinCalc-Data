#!/usr/bin/env python3
"""The first importer must not overwrite a catalog that was reviewed later."""

import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import import_from_0505 as importer


class TestImport(unittest.TestCase):
    def test_refuses_to_overwrite_the_catalog(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp)
            card = db / "cards" / "BRL.json"
            card.parent.mkdir()
            card.write_text("reviewed")
            with mock.patch.multiple(importer, DB_DIR=db, CARDS_DIR=card.parent):
                with self.assertRaises(SystemExit):
                    importer.main()
            self.assertEqual([p for p in db.rglob("*") if p.is_file()], [card])
            self.assertEqual(card.read_text(), "reviewed")


if __name__ == "__main__":
    unittest.main()
