"""既存の箱の中身をラベル CSV に書き出す（読み取り専用）。"""

import argparse
import csv
import re
import sys
from collections import deque
from datetime import datetime
from pathlib import Path
from uuid import UUID

from batch import EXTERNAL, LABEL_FIELDS, PREFIX, api, existing


def targets(ref, recursive, single):
    owner = api("users/me")["id"]
    root = existing(ref, owner, {})
    if single:
        yield root
        return
    if root["description"]["resourceType"] not in ("Storage", "Space", "Location"):
        raise ValueError("物品自体の再印刷には --single を指定してください")
    queue = deque([root["id"]])
    seen = set(queue)
    while queue:
        parent = queue.popleft()
        for child in api("resources/graph?parentId=" + parent) or []:
            rid = str(UUID(child["id"]))
            if rid in seen:
                continue
            seen.add(rid)
            detail = existing("uuid:" + rid, owner, {})
            if (detail.get("position") or {}).get("parentId") != parent:
                raise ValueError("親が一致しません。再取得してください")
            if recursive and detail["description"]["resourceType"] in (
                "Location",
                "Space",
                "Storage",
            ):
                queue.append(rid)
            yield detail


def contents(ref, recursive=False, single=False):
    codes = set()
    labels = []
    for detail in targets(ref, recursive, single):
        rid = detail["id"]
        desc = detail["description"]
        kind = desc["resourceType"]
        barcode = detail.get("barcode") or {}
        code = barcode.get("code") or ""
        if (
            kind not in PREFIX
            or not re.fullmatch(r"[!-~]{1,24}", code)
            or code in codes
        ):
            print(
                f"対象外（コードなし・非対応・重複など） {desc['name']} {rid}",
                file=sys.stderr,
            )
            continue
        codes.add(code)
        date = (
            datetime.fromisoformat(barcode["registeredAt"].replace("Z", "+00:00"))
            .astimezone()
            .date()
        )
        labels.append([len(labels) + 1, rid, kind, desc["name"], code, date])
    return labels


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("parent", help="barcode:値 または uuid:値")
    group = parser.add_mutually_exclusive_group()
    group.add_argument(
        "--single", action="store_true", help="指定した物品や箱そのものを1枚だけ出力"
    )
    group.add_argument("--recursive", action="store_true", help="子の箱の中身も含める")
    args = parser.parse_args()
    if (
        not args.parent.startswith(EXTERNAL)
        or not args.parent.partition(":")[2].strip()
    ):
        parser.error("barcode:値 または uuid:値 を指定してください")
    labels = contents(args.parent, args.recursive, args.single)
    if not labels:
        raise ValueError("印刷できるラベルがありません")
    output = Path(datetime.now().strftime("%Y%m%d-%H%M%S-reprint-barcodes.csv"))
    with output.open("x", encoding="utf-8-sig", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(LABEL_FIELDS)
        writer.writerows(labels)
    print(f"{len(labels)} 枚 {output}")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, TypeError) as error:
        sys.exit(f"出力を停止しました。{error}")
