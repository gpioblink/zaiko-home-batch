"""Pack one inventory CSV and its referenced images without contacting the API."""
import argparse
import csv
import re
import sys
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parents[4]))
import batch


def check_jan(row):
    note = row["notes"]
    markers = list(re.finditer(r"JAN\s*[:：]", note, re.I))
    if not markers:
        return
    match = re.fullmatch(r"JAN:([0-9]{8}|[0-9]{13})", note[markers[0].start():])
    if match:
        digits = match[1][::-1]
        if sum(int(d) * (1 if i % 2 == 0 else 3)
               for i, d in enumerate(digits)) % 10 == 0:
            return
    raise ValueError(f"{row['key']}: JAN の表記・位置・チェック桁を確認してください")


def pack(src, dest):
    rows = batch.load(src)
    with src.open(encoding="utf-8-sig", newline="") as stream:
        names = {r["key"].strip(): (r.get("image") or "").strip()
                 for r in csv.DictReader(stream)}
    files = {src.name: src}
    for row in rows:
        check_jan(row)
        if row["image"]:
            path = row["image"]
            name = Path(names[row["key"]])
            if name.is_absolute() or ".." in name.parts or "\\" in str(name):
                raise ValueError(f"{row['key']}: CSV 配下の相対パスを指定してください")
            files[name.as_posix()] = path
    with ZipFile(dest, "x", ZIP_DEFLATED) as archive:
        for name, path in files.items():
            archive.write(path, name)
    print(f"{len(rows)} 件、写真 {len(files) - 1} 枚")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("csv", type=Path)
    parser.add_argument("zip", type=Path)
    args = parser.parse_args()
    pack(args.csv, args.zip)
