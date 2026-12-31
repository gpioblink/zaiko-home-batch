import csv
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import batch


class BatchTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "input.csv"

    def test_invalid_input(self):
        for data in [
            "a,Item,A,missing,",
            "a,Space,A,b,\nb,Storage,B,a,",
            "a,Item,A,,\nb,Item,B,a,",
            "a,Item,A,,\na,Storage,B,,",
            "a,Location,A,b,\nb,Location,B,,",
            "a,Unknown,A,,",
            "a,Item,A,,../outside.jpg",
            "a,Item,A,,missing.jpg",
        ]:
            with self.subTest(data=data):
                self.path.write_text(
                    "key,type,name,parent,image\n" + data, encoding="utf-8-sig"
                )
                with self.assertRaises((ValueError, OSError)):
                    batch.load(self.path)

    def test_partial_failure(self):
        rows = batch.load(Path("example.csv"))
        rid = "11111111-1111-4111-8111-111111111111"
        with (
            patch("batch.api", side_effect=[{"id": rid}, rid, OSError()]) as api,
            patch("batch.new_code", return_value="ZP1234567"),
        ):
            with self.assertRaises(OSError):
                batch.register(rows, self.path)
            self.assertEqual(api.call_args.args[1]["position"]["parentId"], rid)
        with self.path.open(encoding="utf-8-sig") as stream:
            self.assertEqual([r["key"] for r in csv.DictReader(stream)], ["room"])
