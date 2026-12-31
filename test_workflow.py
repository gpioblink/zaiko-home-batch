import csv
import io
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from uuid import UUID

import batch
import reprint


class WorkflowTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.out = Path(directory.name) / "test-barcodes.csv"
        self.source = self.out.with_name("input.csv")
        self.source.write_text(
            "key,type,name,parent\nt,Item,工具,b\nb,Storage,箱,\n", encoding="utf-8"
        )
        self.rows = batch.load(self.source)
        self.items = {}
        self.count = 0
        self.lost = True
        self.start_patch("batch.api")
        self.start_patch("reprint.api")

    def start_patch(self, name):
        ctx = patch(name, self.api)
        ctx.start()
        self.addCleanup(ctx.stop)

    def api(self, path, body=None):
        if path == "users/me":
            return {"id": "user"}
        if path == "resources":
            self.count += 1
            rid = str(UUID(int=self.count))
            self.items[rid] = dict(body, id=rid)
            body["barcode"]["registeredAt"] = "2026-01-01T00:00:00Z"
            if self.lost:
                self.lost = False
                raise ConnectionResetError()
            return rid
        if path.startswith("resources/barcode?code="):
            for rid, detail in self.items.items():
                if detail["barcode"]["code"] == path.split("=")[1]:
                    return {"resourceId": rid}
            raise HTTPError(path, 404, "missing", {}, None)
        if path.startswith("resources/graph?parentId="):
            return [
                {"id": rid}
                for rid, d in self.items.items()
                if d.get("position", {}).get("parentId") == path.split("=")[1]
            ]
        return self.items[path.split("/")[1]]

    def interrupt(self):
        with self.assertRaises(ConnectionResetError):
            batch.register(self.rows, self.out)

    def test_recover_parent_then_rebuild_lost_csv(self):
        self.interrupt()
        batch.register(self.rows, self.out, resume=True)
        before = self.out.read_bytes()
        self.out.unlink()
        batch.register(self.rows, self.out, resume=True)
        self.assertEqual(before, self.out.read_bytes())
        with self.out.open(encoding="utf-8-sig") as stream:
            box, tool = csv.DictReader(stream)
        self.assertEqual(self.count, 2)
        self.assertEqual(
            self.items[tool["resourceId"]]["position"]["parentId"], box["resourceId"]
        )
        self.assertEqual(
            reprint.contents("barcode:" + box["barcode"])[0][4], tool["barcode"]
        )
        self.assertEqual(
            reprint.contents("uuid:" + box["resourceId"], single=True)[0][4],
            box["barcode"],
        )
        self.assertEqual(self.count, 2)

    def test_missing_requires_confirmation(self):
        self.interrupt()
        self.items.clear()
        with self.assertRaisesRegex(ValueError, "retry-missing"):
            batch.register(self.rows, self.out, resume=True)
        self.assertEqual(self.count, 1)
        batch.register(self.rows, self.out, resume=True, retry_missing=True)
        self.assertEqual(len(self.items), 2)

    def test_mismatch_never_retries(self):
        self.interrupt()
        self.rows[0]["name"] = "別の箱"
        with self.assertRaises(ValueError):
            batch.register(self.rows, self.out, resume=True)
        self.rows[0]["name"] = "箱"
        next(iter(self.items.values()))["description"]["name"] = "別の箱"
        with self.assertRaises(ValueError):
            batch.register(self.rows, self.out, resume=True, retry_missing=True)
        self.assertEqual(self.count, 1)

    def test_preview_ancestors(self):
        self.lost = False
        self.rows[1]["type"] = "Storage"
        batch.register(self.rows, self.out)
        child = list(self.items)[1]
        buf = io.StringIO()
        with redirect_stdout(buf):
            batch.preview(
                [
                    {
                        "key": "x",
                        "type": "Item",
                        "name": "新工具",
                        "parent": "uuid:" + child,
                    }
                ]
            )
        tree = buf.getvalue().split("ルート\n")[1].splitlines()
        self.assertIn("└── [既存] 箱", tree[0])
        self.assertIn("    └── [既存] 工具", tree[1])
        self.assertIn("        └── [新規] 新工具", tree[2])
        self.assertEqual(self.count, 2)
