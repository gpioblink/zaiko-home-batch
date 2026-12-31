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
            "a,Item,A,uuid:invalid,",
            "a,Item,A,barcode:,",
            "barcode:123,Storage,A,,",
            "uuid:1,Storage,A,,",
            "a,Location,A,barcode:ABC,",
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

    def test_mixed_parents(self):
        rid = "12345678-1234-4321-8123-123456789abc"
        self.path.write_text(
            "key,type,name,parent\n"
            "1,Item,工具,2\n"
            "2,Storage,小箱,barcode:A+B&1\n"
            f"3,Item,ペンチ,uuid:{rid}\n"
            "4,Item,ねじ,barcode:A+B&1\n",
            encoding="utf-8",
        )
        rows = batch.load(self.path)
        detail = {
            "id": rid,
            "owner": {"userId": "me"},
            "description": {"resourceType": "Storage", "name": "工具箱"},
        }
        created = [str(batch.UUID(int=i)) for i in range(1, 5)]
        output = self.path.with_name("labels.csv")
        with (
            patch(
                "batch.api",
                side_effect=[{"id": "me"}, {"resourceId": rid}, detail, *created],
            ) as api,
            patch("batch.new_code", return_value="ZI1234567"),
        ):
            batch.register(rows, output)
        calls = api.call_args_list
        self.assertEqual(calls[1].args, ("resources/barcode?code=A%2BB%261",))
        self.assertEqual(calls[2].args, ("resources/" + rid,))
        with output.open(encoding="utf-8-sig") as stream:
            labels = list(csv.DictReader(stream))
        ids = {row["key"]: row["resourceId"] for row in labels}
        self.assertEqual(set(ids), set("1234"))
        parents = {
            row["key"]: call.args[1]["position"]["parentId"]
            for row, call in zip(labels, calls[3:])
        }
        self.assertEqual(parents, {"1": ids["2"], "2": rid, "3": rid, "4": rid})

    def test_invalid_existing_parent_prevents_all_writes(self):
        rid = "12345678-1234-4321-8123-123456789abc"
        self.path.write_text(
            "key,type,name,parent\n1,Storage,A,\n2,Item,B,barcode:X\n",
            encoding="utf-8",
        )
        output = self.path.with_name("labels.csv")
        for owner, kind in [("other", "Storage"), ("me", "Item")]:
            detail = {
                "id": rid,
                "owner": {"userId": owner},
                "description": {"resourceType": kind, "name": "B"},
            }
            with patch(
                "batch.api", side_effect=[{"id": "me"}, {"resourceId": rid}, detail]
            ) as api:
                with self.assertRaises(ValueError):
                    batch.register(batch.load(self.path), output)
                self.assertTrue(all(len(call.args) == 1 for call in api.call_args_list))
                self.assertFalse(output.exists())
