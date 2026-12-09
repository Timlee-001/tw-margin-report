"""00981A（主動統一台股增長）每日持股：抓統一投信 ezmoney 基金頁內嵌的投資組合資料，存檔給彙整頁「選股 → 00981A 持股」用。

由 Claude 排程在交易日晚上寫入 etf_trigger/run.txt 觸發（也可手動執行）。
寫入：data/etf/00981A/YYYYMMDD.json（YYYYMMDD＝資料日期），保留最近 40 份
狀態：reports/etf/last_run.txt（第 2 行 OK／SAME／ERROR）
"""
import datetime as dt
import html
import json
import pathlib
import re
import sys
import traceback

import requests

ROOT = pathlib.Path(__file__).resolve().parent
TZ = dt.timezone(dt.timedelta(hours=8))
OUT = ROOT / "reports" / "etf"
DATA = ROOT / "data" / "etf" / "00981A"
URL = "https://www.ezmoney.com.tw/ETF/Fund/Info?fundCode=49YTW"
UA = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
                    "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"}


def holdings():
    t = requests.get(URL, headers=UA, timeout=60).text
    best = None
    for m in re.finditer(r'data-content="([^"]*)"', t):
        raw = html.unescape(html.unescape(m.group(1)))
        if "DetailCode" not in raw:
            continue
        try:
            j = json.loads(raw)
        except Exception:  # noqa: BLE001
            continue
        found = []

        def walk(x):
            if isinstance(x, dict):
                if "DetailCode" in x and "NavRate" in x:
                    found.append(x)
                for v in x.values():
                    walk(v)
            elif isinstance(x, list):
                for v in x:
                    walk(v)
        walk(j)
        if found and (best is None or len(found) > len(best)):
            best = found
    if not best:
        raise RuntimeError("頁面裡找不到持股資料（網站可能改版）")
    rows, other = [], []
    for x in best:
        c = str(x.get("DetailCode") or "").strip()
        item = dict(code=c, name=str(x.get("DetailName") or "").strip(), shares=x.get("Share"),
                    amt=x.get("Amount"), w=x.get("NavRate"), kind=x.get("AssetCode"))
        (rows if x.get("AssetCode") == "ST" and re.match(r"^\d{4}[A-Z]?$", c) else other).append(item)
    et = max((str(x.get("EditTime") or "") for x in best), default="")
    return rows, other, et


def main():
    now = dt.datetime.now(TZ)
    OUT.mkdir(parents=True, exist_ok=True)
    DATA.mkdir(parents=True, exist_ok=True)
    msg = "ERROR"
    try:
        rows, other, et = holdings()
        d = et[:10].replace("-", "") if et else now.strftime("%Y%m%d")
        rows.sort(key=lambda r: -(r["w"] or 0))
        doc = dict(date=d, edit=et, fetched=now.strftime("%Y-%m-%d %H:%M"), stocks=rows, other=other,
                   stock_w=round(sum(r["w"] or 0 for r in rows), 2))
        prev = sorted(p for p in DATA.glob("2*.json") if p.stem < d)
        fn = DATA / f"{d}.json"
        same = False
        if prev:
            pj = json.loads(prev[-1].read_text("utf-8"))
            same = {r["code"]: r["shares"] for r in pj["stocks"]} == {r["code"]: r["shares"] for r in rows}
        fn.write_text(json.dumps(doc, ensure_ascii=False), "utf-8")
        for old in sorted(DATA.glob("2*.json"))[:-40]:
            old.unlink()
        msg = f"OK {d} 股票 {len(rows)} 檔、股票權重 {doc['stock_w']}%" + ("（持股與前一份相同）" if same else "")
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        msg = "ERROR " + traceback.format_exc().strip().splitlines()[-1][:200]
    (OUT / "last_run.txt").write_text(f"{now:%Y-%m-%d %H:%M:%S} 台北時間\n{msg}\n", encoding="utf-8")
    print(msg)


if __name__ == "__main__":
    sys.exit(main())
