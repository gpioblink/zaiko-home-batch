"""CSV と画像から zaiko-home に新規登録する。"""

import argparse
import csv
import hashlib
import json
import os
import secrets
import sqlite3
import string
import sys
from collections import defaultdict
from contextlib import closing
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
FIELDS = ["key", "type", "name", "parent", "image", "notes", "amount", "unit"]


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


def existing(ref, owner, cache):
    scheme, _, value = ref.partition(":")
    if scheme == "barcode":
        value = api("resources/barcode?" + urlencode({"code": value}))["resourceId"]
    elif scheme != "uuid":
        raise ValueError("barcode:値 または uuid:値 を指定してください")
    rid = str(UUID(value))
    if rid not in cache:
        cache[rid] = api("resources/" + rid)
    detail = cache[rid]
    if detail["id"] != rid or (detail.get("owner") or {}).get("userId") != owner:
        raise ValueError(f"{ref}: 自分が所有するリソースを指定してください")
    return detail


def resolve_parents(rows, owner, details=None):
    ids = {}
    if details is None:
        details = {}
    for row in rows:
        ref = row["parent"]
        if not ref.startswith(EXTERNAL) or ref in ids:
            continue
        try:
            detail = existing(ref, owner, details)
        except HTTPError as error:
            raise ValueError(
                f"{row['key']}: 親 {ref} を確認できません (HTTP {error.code})"
            ) from error
        desc = detail["description"]
        if desc["resourceType"] not in ("Location", "Space", "Storage"):
            raise ValueError(f"{ref}: {desc['name']} は親にできません")
        rid = detail["id"]
        print(f"既存の親 {ref} → {desc['name']} ({desc['resourceType']}, {rid})")
        ids[ref] = rid
    return ids


def preview(rows):
    children = defaultdict(list)
    labels = {}
    ids = {}
    if any(row["parent"].startswith(EXTERNAL) for row in rows):
        owner = api("users/me")["id"]
        details = {}
        ids = resolve_parents(rows, owner, details)
        for rid in ids.values():
            path = set()
            while rid:
                if rid in path:
                    raise ValueError("既存の親が循環しています")
                path.add(rid)
                node = ("existing", rid)
                if node in labels:
                    break
                detail = existing("uuid:" + rid, owner, details)
                desc = detail["description"]
                labels[node] = f"[既存] {desc['name']} ({rid})"
                rid = (detail.get("position") or {}).get("parentId")
                children[("existing", rid) if rid else None].append(node)
    for row in rows:
        key, ref = row["key"], row["parent"]
        parent = ("existing", ids[ref]) if ref in ids else ref or None
        children[parent].append(key)
        labels[key] = f"[新規] {row['name']} ({row['type']}, key={key})"

    print("ルート")
    stack = [(None, "", "")]
    while stack:
        node, indent, branch = stack.pop()
        if node is not None:
            print(indent + branch + " ".join(labels[node].splitlines()))
            indent += "    " if branch == "└── " else "│   "
        for i, child in enumerate(reversed(children[node])):
            stack.append((child, indent, "├── " if i else "└── "))
    print("登録順", *(row["key"] for row in rows))


LABEL_FIELDS = ["key", "resourceId", "type", "name", "barcode", "registrationDate"]


def fingerprint(rows, owner, ids):
    # Include the target and image contents, never the session cookie.
    digest = hashlib.sha256(
        json.dumps(
            [os.environ.get("ZAIKO_API", "").rstrip("/"), owner, ids, rows],
            sort_keys=True,
            default=str,
        ).encode()
    )
    for row in rows:
        if row["image"]:
            digest.update(hashlib.sha256(row["image"].read_bytes()).digest())
    return digest.hexdigest()


def recover(row, code, owner, parent, retry_missing):
    try:
        match = api("resources/barcode?" + urlencode({"code": code}))
    except HTTPError as error:
        if error.code != 404:
            raise
        if retry_missing:
            return None
        raise ValueError(
            f"{row['key']}: 送信済みの {code} が見つかりません。しばらく待って再開し、"
            "未登録を確認した場合だけ --retry-missing を付けてください。"
        ) from error
    rid = str(UUID(match["resourceId"]))
    detail = api("resources/" + rid)
    desc = detail["description"]
    if (
        detail["id"] != rid
        or (detail.get("owner") or {}).get("userId") != owner
        or (detail.get("barcode") or {}).get("code") != code
        or desc["name"] != row["name"]
        or desc["resourceType"] != row["type"]
        or ((detail.get("position") or {}).get("parentId") or None) != parent
    ):
        raise ValueError(f"{code} の登録内容が一致しません。再送せず停止しました")
    return rid


def resource_payload(row, owner, parent, code):
    kind = row["type"]
    description = {"resourceType": kind, "name": row["name"], "notes": row["notes"]}
    if row["image"]:
        description.update(imageType="jpg-key", imageContent=upload(row["image"]))
    payload = {
        "description": description,
        "owner": {"userId": owner},
        "barcode": {"codeType": "QR", "code": code},
    }
    if parent:
        payload["position"] = {"parentId": parent}
    if kind == "Item":
        payload["amount"] = {
            "currentAmount": row["amount"],
            "unit": row["unit"] or "個",
        }
    return payload


def register(rows, output, *, resume=False, retry_missing=False):
    created = 0
    owner = api("users/me")["id"]
    ids = resolve_parents(rows, owner)
    signature = fingerprint(rows, owner, ids)
    journal = output.with_suffix(".sqlite3")
    if resume:
        if output.is_symlink():
            raise ValueError("再開先にシンボリックリンクは指定できません")
        if not journal.is_file():
            raise ValueError(f"再開用ファイルがありません {journal}")
    else:
        if output.exists():
            raise FileExistsError(output)
        journal.touch(mode=0o600, exist_ok=False)
    with closing(sqlite3.connect(journal, timeout=0)) as db:
        # Keep the lock across commits so two processes cannot resume the same run.
        db.execute("PRAGMA locking_mode=EXCLUSIVE")
        db.execute("BEGIN EXCLUSIVE")
        if not resume:
            db.execute("CREATE TABLE run (signature TEXT)")
            db.execute("INSERT INTO run VALUES (?)", (signature,))
            db.execute(
                "CREATE TABLE progress (key TEXT PRIMARY KEY, code TEXT, day TEXT, rid TEXT)"
            )
            db.commit()
        elif db.execute("SELECT signature FROM run").fetchone() != (signature,):
            raise ValueError(
                "入力内容・画像・接続先・ユーザー・既存の親が前回と一致しません"
            )
        # Rebuild even if the CSV was lost or its last write was interrupted.
        with output.open(
            "w" if resume else "x", encoding="utf-8-sig", newline=""
        ) as stream:
            writer = csv.writer(stream)
            writer.writerow(LABEL_FIELDS)
            for row in rows:
                key, kind = row["key"], row["type"]
                parent = ids[row["parent"]] if row["parent"] else None
                saved = db.execute(
                    "SELECT code, day, rid FROM progress WHERE key=?", (key,)
                ).fetchone()
                if saved:
                    code, day, rid = saved
                    if not rid:
                        rid = recover(row, code, owner, parent, retry_missing)
                else:
                    code, day, rid = (
                        new_code(kind),
                        datetime.now().date().isoformat(),
                        None,
                    )
                if not rid:
                    print(f"登録中 {key} {code}", flush=True)
                    payload = resource_payload(row, owner, parent, code)
                    if not saved:
                        # Persist the lookup code before the request can reach the server.
                        db.execute(
                            "INSERT INTO progress VALUES (?,?,?,NULL)", (key, code, day)
                        )
                        db.commit()
                    rid = str(UUID(api("resources", payload)))
                    created += 1
                else:
                    print(f"登録済み {key} {code}")
                if not saved or not saved[2]:
                    db.execute("UPDATE progress SET rid=? WHERE key=?", (rid, key))
                    db.commit()
                ids[key] = rid
                writer.writerow([key, rid, kind, row["name"], code, day])
                stream.flush()
    return created


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("csv", type=Path)
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="登録せず階層と順序を確認。既存の親を指定した場合は API で照合します",
    )
    parser.add_argument(
        "--resume",
        type=Path,
        metavar="CSV",
        help="前回の出力 CSV を指定して続きから登録",
    )
    parser.add_argument(
        "--retry-missing",
        action="store_true",
        help="再開時に所在不明の未確定行を再送する",
    )
    args = parser.parse_args()
    if args.retry_missing and not args.resume:
        parser.error("--retry-missing は --resume 専用です")
    if args.dry_run and args.resume:
        parser.error("--dry-run と --resume は併用できません")
    if args.resume and (
        not args.resume.name.endswith("-barcodes.csv")
        or args.resume.resolve() == args.csv.resolve()
    ):
        parser.error("--resume には前回の出力 *-barcodes.csv を指定してください")
    rows = load(args.csv)
    if args.dry_run:
        preview(rows)
        return
    output = args.resume or Path(datetime.now().strftime("%Y%m%d-%H%M%S-barcodes.csv"))
    print(output, flush=True)
    try:
        created = register(
            rows, output, resume=bool(args.resume), retry_missing=args.retry_missing
        )
    except (Exception, KeyboardInterrupt) as error:
        if (
            not isinstance(error, FileExistsError)
            and output.with_suffix(".sqlite3").exists()
        ):
            print(
                f"続きから登録するには元の入力 CSV に --resume {output} を指定してください。",
                file=sys.stderr,
            )
        if isinstance(error, KeyboardInterrupt):
            sys.exit("中断しました")
        raise
    print(
        f"完了 {len(rows)} 件（今回の新規登録 {created} 件、登録済み {len(rows) - created} 件）"
    )


if __name__ == "__main__":
    try:
        main()
    except HTTPError as error:
        sys.exit(
            f"HTTP {error.code} で停止しました。登録済みの行は出力 CSV を確認してください。"
        )
    except (
        sqlite3.Error,
        OSError,
        ValueError,
        KeyError,
        csv.Error,
        TypeError,
        Image.DecompressionBombError,
    ) as error:
        sys.exit(f"停止しました。登録済みの行は出力 CSV を確認してください。{error}")
