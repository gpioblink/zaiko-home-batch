"""example.csv を登録した後で、出力 CSV の全件を API から検証する。"""

import csv
import sys
from urllib.parse import quote
from urllib.request import urlopen

from batch import api

with open(sys.argv[1], encoding="utf-8-sig") as f:
    rows = list(csv.DictReader(f))
assert [r["key"] for r in rows] == ["room", "shelf", "box", "tool"]
parent = ""
for row in rows:
    rid = row["resourceId"]
    children = api("resources/graph?parentId=" + parent)
    assert rid in [c["id"] for c in children], children
    detail = api("resources/" + rid)
    assert detail["description"]["resourceType"] == row["type"]
    if parent:
        assert detail["position"]["parentId"] == parent
    hits = api("resources/search?name=" + quote(row["name"][:2]))
    assert rid in [hit["id"] for hit in hits if hit["name"] == row["name"]]
    assert api("resources/barcode?code=" + row["barcode"])["resourceId"] == rid
    print(row["name"], "OK")
    parent = rid
assert detail["amount"]["currentAmount"] == 3
assert detail["amount"]["unit"] == "本"
with urlopen(detail["description"]["image"]["imageContent"], timeout=15) as image:
    assert image.read(2) == b"\xff\xd8"
print("数量・画像 OK")
