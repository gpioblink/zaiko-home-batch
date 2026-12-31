"""CSV と画像から zaiko-home に新規登録する。"""

import argparse
import csv
import json
import os
import secrets
import string
import sys
from datetime import datetime
from graphlib import TopologicalSorter
from io import BytesIO
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from uuid import UUID

from PIL import Image, ImageOps

PREFIX = {"Location": "ZP", "Space": "ZP", "Storage": "ZB", "Item": "ZI"}
EXTERNAL = ("barcode:", "uuid:")
FIELDS = "key,type,name,parent,image,notes,amount,unit".split(",")


def jpeg(path):
    with Image.open(path) as image:
        image.thumbnail((2048, 2048))
        output = BytesIO()
        ImageOps.exif_transpose(image).convert("RGB").save(output, "JPEG", quality=90)
        return output.getvalue()


def load(path):
    rows = {}
    order = TopologicalSorter()
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream, strict=True)
        fields = reader.fieldnames or []
        if (
            not set(FIELDS[:3]) <= set(fields)
            or set(fields) - set(FIELDS)
            or len(set(fields)) != len(fields)
        ):
            raise ValueError(f"CSV ヘッダーを確認してください {FIELDS}")
        for raw in reader:
            if None in raw or None in raw.values():
                raise ValueError(f"{reader.line_num} 行目の列数が不正です")
            row = {k: raw.get(k, "").strip() for k in FIELDS}
            key, kind, parent = row["key"], row["type"], row["parent"]
            if not key or key in rows or not row["name"] or kind not in PREFIX:
                raise ValueError(
                    f"{reader.line_num} 行目の key / type / name が不正です"
                )
            if key.startswith(EXTERNAL):
                raise ValueError(f"{key}: barcode: と uuid: は既存の親の指定専用です")
            if parent and kind == "Location":
                raise ValueError(f"{key}: Location は親を持てません")
            if kind == "Item":
                row["amount"] = int(row["amount"] or 1)
                if not 0 <= row["amount"] <= 2147483647:
                    raise ValueError(f"{key}: 数量が範囲外です")
            elif row["amount"] or row["unit"]:
                raise ValueError(f"{key}: 数量・単位は Item 専用です")
            if row["image"]:
                image = (path.parent / row["image"]).resolve()
                if not image.is_relative_to(path.parent.resolve()):
                    raise ValueError(f"{key}: 画像は CSV のフォルダ内に置いてください")
                jpeg(image)
                row["image"] = image
            rows[key] = row

    if not rows:
        raise ValueError("CSV が空です")
    for row in rows.values():
        parent = row["parent"]
        key = row["key"]
        order.add(key)
        if not parent:
            continue
        if parent.startswith(EXTERNAL):
            scheme, _, value = parent.partition(":")
            if not value or value != value.strip():
                raise ValueError(f"{key}: 親の {scheme} の値を確認してください")
            if scheme == "uuid":
                try:
                    UUID(value)
                except ValueError as error:
                    raise ValueError(f"{key}: 親の UUID が不正です") from error
            continue
        order.add(key, parent)
        if parent not in rows or rows[parent]["type"] == "Item":
            raise ValueError(f"{row['key']}: 親 {parent} が不正です")
    return [rows[k] for k in order.static_order()]


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


http = build_opener(NoRedirect)


def check_url(url):
    parts = urlsplit(url)
    if not parts.hostname or not (
        parts.scheme == "https"
        or (
            parts.scheme == "http"
            and parts.hostname in {"localhost", "127.0.0.1", "::1"}
        )
    ):
        raise ValueError("ローカル以外では HTTPS が必要です")


def api(path, body=None):
    base = os.environ["ZAIKO_API"].rstrip("/")
    check_url(base)
    headers = {
        "Cookie": os.environ["ZAIKO_COOKIE"],
        "Origin": os.environ["ZAIKO_ORIGIN"],
        "Content-Type": "application/json",
    }
    data = None if body is None else json.dumps(body).encode()
    request = Request(base + "/v1/" + path, data, headers)
    with http.open(request, timeout=60) as response:
        return json.load(response)


def upload(path):
    ticket = api("images/upload-request", {})
    url = ticket["presignedUrl"]
    check_url(url)
    # 署名付き URL にログイン Cookie は送らない。
    request = Request(url, jpeg(path), {"Content-Type": "image/jpeg"}, method="PUT")
    with http.open(request, timeout=90):
        pass
    return api("images/upload-complete", {"imageKey": ticket["imageKey"]})["imageKey"]


def new_code(kind):
    for _ in range(10):
        code = PREFIX[kind] + "".join(
            secrets.choice(string.ascii_uppercase + string.digits) for _ in range(7)
        )
        try:
            api("resources/barcode?code=" + code)
        except HTTPError as error:
            if error.code == 404:
                return code
            raise
    raise ValueError("空きバーコードを確認できませんでした")


def resolve_parents(rows, owner):
    ids = {}
    details = {}
    for row in rows:
        ref = row["parent"]
        if not ref.startswith(EXTERNAL) or ref in ids:
            continue
        scheme, _, value = ref.partition(":")
        try:
            if scheme == "barcode":
                match = api("resources/barcode?" + urlencode({"code": value}))
                value = match["resourceId"]
            rid = str(UUID(value))
            if rid not in details:
                details[rid] = api("resources/" + rid)
        except HTTPError as error:
            raise ValueError(
                f"{row['key']}: 親 {ref} を確認できません (HTTP {error.code})"
            ) from error
        detail = details[rid]
        if detail["id"] != rid or (detail.get("owner") or {}).get("userId") != owner:
            raise ValueError(f"{ref}: 自分が所有する親を指定してください")
        desc = detail["description"]
        if desc["resourceType"] not in ("Location", "Space", "Storage"):
            raise ValueError(f"{ref}: {desc['name']} は親にできません")
        print(f"既存の親 {ref} → {desc['name']} ({desc['resourceType']}, {rid})")
        ids[ref] = rid
    return ids


def register(rows, output):
    owner = api("users/me")["id"]
    ids = resolve_parents(rows, owner)
    with output.open("x", encoding="utf-8-sig", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(
            ["key", "resourceId", "type", "name", "barcode", "registrationDate"]
        )
        for row in rows:
            key, kind = row["key"], row["type"]
            code = new_code(kind)
            print(f"登録中 {key} {code}", flush=True)
            description = dict(resourceType=kind, name=row["name"], notes=row["notes"])
            if row["image"]:
                description.update(
                    imageType="jpg-key", imageContent=upload(row["image"])
                )
            payload = dict(
                description=description,
                owner=dict(userId=owner),
                barcode=dict(codeType="QR", code=code),
            )
            if row["parent"]:
                payload["position"] = dict(parentId=ids[row["parent"]])
            if kind == "Item":
                payload["amount"] = dict(
                    currentAmount=row["amount"], unit=row["unit"] or "個"
                )
            ids[key] = str(UUID(api("resources", payload)))
            writer.writerow(
                [key, ids[key], kind, row["name"], code, datetime.now().date()]
            )
            stream.flush()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("csv", type=Path)
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="登録せず順序を確認。既存の親を指定した場合は API で照合します",
    )
    args = parser.parse_args()
    rows = load(args.csv)
    if args.dry_run:
        if any(row["parent"].startswith(EXTERNAL) for row in rows):
            resolve_parents(rows, api("users/me")["id"])
        print("登録順", *(row["key"] for row in rows))
        return
    output = Path(datetime.now().strftime("%Y%m%d-%H%M%S-barcodes.csv"))
    print(output, flush=True)
    register(rows, output)
    print(f"{len(rows)} 件登録しました")


if __name__ == "__main__":
    try:
        main()
    except HTTPError as error:
        sys.exit(
            f"HTTP {error.code} で停止しました。登録済みの行は出力 CSV を確認してください。"
        )
    except (
        OSError,
        ValueError,
        KeyError,
        csv.Error,
        TypeError,
        Image.DecompressionBombError,
    ) as error:
        sys.exit(f"停止しました。登録済みの行は出力 CSV を確認してください。{error}")
