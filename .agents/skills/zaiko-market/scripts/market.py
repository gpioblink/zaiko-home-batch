"""確認済みの国内成約事例と在庫メモから相場一覧・明細を作る。Python 3.10+。"""
import argparse
import csv
from collections import defaultdict
from datetime import date
from pathlib import Path
from statistics import median
from urllib.parse import urlsplit


DETAIL = "在庫キー 品名 集計区分 落札日 落札額_円 出品者の状態区分 落札品の補足 落札URL 出典 金額の扱い".split()
FRONT = "売却の目安 品名 機種 区分 保管場所 金額区分 落札中央値_円 落札中央値がない場合の参考額_円 最低_円 最高_円 集計件数 短期動向 確認ポイント 参考額の前提 参考根拠URL 動画で見えた範囲 撮影品の動作".split()
BACK = "中古小売参考_円 小売または仕様URL 在庫キー 在庫ZIP内写真 元動画と時刻 JAN 調査日 集計条件".split()
REF = FRONT[7]


def require(ok, message):
    if not ok:
        raise ValueError(message)


def check_url(url):
    parsed = urlsplit(url)
    require(parsed.scheme in ("http", "https") and parsed.hostname and not parsed.username
            and not any(c.isspace() for c in url), "公開URLを確認: " + url)


def read(path, required):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        require(set(required) <= set(reader.fieldnames or []), f"{path}: 必須列 {required}")
        for row in reader:
            msg = f"{path}:{reader.line_num}"
            require(None not in row and None not in row.values(), msg + " 列数不一致")
            row = {k: v.strip() for k, v in row.items()}
            require(all(row[k] for k in required), msg + " 必須値なし")
            yield row


def write(path, fields, rows):
    def safe(value):
        if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
            return "'" + value
        return value

    with path.open("x", encoding="utf-8-sig", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(fields)
        for row in rows:
            writer.writerow(safe(row.get(k, "")) for k in fields)


def month_start(day, offset):
    year, m = divmod(day.year * 12 + day.month - 1 + offset, 12)
    return date(year, m + 1, 1)


def center(rows):
    return int(median(r["落札額_円"] for r in rows) + 0.5) if rows else ""


def build(items, sales, out, day):
    inventory = {}
    for item in read(items, ["在庫キー", "品名", "金額区分", "売却の目安"]):
        key = item["在庫キー"]
        require(key not in inventory, key + " 在庫キー重複")
        inventory[key] = item
    require(inventory, "対象品なし")
    groups = defaultdict(list)
    seen = set()
    start = month_start(day, -6)
    recent = month_start(day, -3)
    months = [month_start(day, i).isoformat()[:7] for i in range(-3, 0)]
    summary, detail = [], []
    for row in read(sales, [DETAIL[i] for i in (0, 2, 3, 4, 5, 7, 8)]):
        key, url = row["在庫キー"], row["落札URL"]
        require(key in inventory, key + " 対象外キー")
        check_url(url)
        identity = (key, url.split("#")[0].rstrip("/"))
        require(identity not in seen, key + " 同じ落札URLが重複")
        seen.add(identity)
        require(row["集計区分"] in ("集計", "過去参考", "条件違い"), key + " 集計区分不明")
        require(start <= date.fromisoformat(row["落札日"]) <= day, key + " 期間外")
        row["落札額_円"] = int(row["落札額_円"])
        require(row["落札額_円"] > 0, key + " 価格不正")
        if row["集計区分"] != "条件違い":
            require(row["出品者の状態区分"] not in ("新品", "未使用", "新品、未使用", "未開封"),
                    key + " 新品は条件違いに分類")
        else:
            require(row.get("落札品の補足"), key + " 条件差を明記")
        row["品名"] = inventory[key]["品名"]
        row["金額の扱い"] = row.get("金額の扱い") or "表示成約額。別送料加算・手数料控除なし"
        groups[key].append(row)

    examples = ["最新例", "次の例", "集計外例"]
    labels = ["落札日", "落札額_円", "出品者の状態区分", "補足", "URL"]
    for key, item in inventory.items():
        rows = sorted(groups[key], key=lambda r: r["落札日"], reverse=True)
        comparable = [r for r in rows if r["集計区分"] != "条件違い"]
        different = [r for r in rows if r["集計区分"] == "条件違い"]
        sample = [r for r in comparable if r["落札日"] >= recent.isoformat()]
        if len(sample) < 2:
            sample = comparable
        for r in comparable:
            r["集計区分"] = "集計" if r in sample else "過去参考"
        detail.extend(rows)
        result = {f: item.get(f, "") for f in FRONT + BACK}
        result["保管場所"] = result["保管場所"] or item.get("黒い棚の場所", "")
        result["調査日"] = day.isoformat()
        result["撮影品の動作"] = result["撮影品の動作"] or "未確認"
        result["集計件数"] = len(sample)
        result["落札中央値_円"] = center(sample)
        prices = [r["落札額_円"] for r in sample]
        result["最低_円"] = min(prices, default="")
        result["最高_円"] = max(prices, default="")
        if prices:
            require(not result[REF], key + " 参考額と成約額を混在させない")
            result["集計条件"] = f"{recent}以降の比較例が2件未満なら{start}まで拡張。別送料・手数料未調整。"
            if len(sample) == 1:
                result["集計条件"] += "単一例。"
            if min(prices) == 1:
                result["集計条件"] += "1円落札あり。送料に注意。"
        else:
            require(result[REF].isdigit() and int(result[REF]) > 0 and result["参考額の前提"],
                    key + " 参考額・前提が必要")
            check_url(result["参考根拠URL"])
            result["集計条件"] = "同等中古の成約不足。参考額の前提を参照。"
        pair = (sample[:2] + [None, None])[:2]
        for prefix, sale in zip(examples, pair + different[:1]):
            if sale:
                for label, field in zip(labels, DETAIL[3:8]):
                    result[prefix + "_" + label] = sale.get(field, "")
        periods = []
        for month in months:
            part = [r for r in comparable if r["落札日"].startswith(month)]
            result[month + "_件数"] = len(part)
            result[month + "_中央値_円"] = center(part)
            periods.append([r["落札額_円"] for r in part])
        prev, last = periods[-2:]
        result["短期動向"] = "比較不足"
        if min(len(prev), len(last)) >= 3:
            change = median(last) / median(prev) - 1
            result["短期動向"] = f"{months[-2]}→{months[-1]} {change:+.1%}（抽出例）"
        summary.append(result)

    summary.sort(key=lambda r: (-(r["落札中央値_円"] or 0), r["品名"]))
    fields = FRONT + [p + "_" + l for p in examples for l in labels]
    fields += [m + "_" + l for m in months for l in ("件数", "中央値_円")] + BACK
    out.mkdir(parents=True, exist_ok=False)
    write(out / "game-market.csv", fields, summary)
    write(out / "game-sales.csv", DETAIL, detail)
    print(f"一覧 {len(summary)}件、うち参考額 {sum(not r['集計件数'] for r in summary)}件、明細 {len(detail)}件")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("items", "sales", "out"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--date", type=date.fromisoformat, default=date.today())
    args = parser.parse_args()
    build(args.items, args.sales, args.out, args.date)
