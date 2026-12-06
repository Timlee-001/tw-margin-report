"""除權息還原因子（給每日盤勢彙整頁的還原日 K 線用）

從證交所「除權除息計算結果表」(TWT49U) 與櫃買中心「除權除息計算結果表」(exDailyQ)
抓除權息前收盤價與參考價，存成 data/exdiv.json：
  {"代號": {"YYYYMMDD": 因子}}，因子＝除權息參考價 ÷ 除權息前收盤價（< 1）
還原方式：除權息日「之前」的價格乘上之後所有除權息因子的乘積（向前還原，最新價格不變）。
未處理：減資、面額變更、分割（這些較少見，價格仍會有缺口）。

用法：python exdiv.py [起始 YYYYMMDD]   （預設從 90 天前抓到今天，與既有資料合併）
"""
import datetime as dt
import json
import pathlib
import sys
import time

import requests

ROOT = pathlib.Path(__file__).resolve().parent
OUT = ROOT / "data" / "exdiv.json"
H = {"User-Agent": "Mozilla/5.0"}


def f(x):
    try:
        return float(str(x).replace(",", "").strip())
    except ValueError:
        return None


def roc(s):
    """'115年08月03日' 或 '115/08/03' → '20260803'"""
    s = s.replace("年", "/").replace("月", "/").replace("日", "").strip()
    y, m, d = s.split("/")
    return f"{int(y) + 1911:04d}{int(m):02d}{int(d):02d}"


def get_json(url):
    for i in range(3):
        try:
            r = requests.get(url, headers=H, timeout=30)
            r.raise_for_status()
            return r.json()
        except Exception:  # noqa: BLE001
            if i == 2:
                raise
            time.sleep(3)


def twse(a, b):
    j = get_json(f"https://www.twse.com.tw/rwd/zh/exRight/TWT49U?startDate={a:%Y%m%d}&endDate={b:%Y%m%d}&response=json")
    out = []
    for r in j.get("data") or []:
        out.append((r[1].strip(), roc(r[0]), f(r[3]), f(r[4])))
    return out


def tpex(a, b):
    j = get_json(f"https://www.tpex.org.tw/www/zh-tw/bulletin/exDailyQ?startDate={a:%Y/%m/%d}&endDate={b:%Y/%m/%d}&response=json")
    out = []
    for t in j.get("tables") or []:
        for r in t.get("data") or []:
            out.append((r[1].strip(), roc(r[0]), f(r[3]), f(r[4])))
    return out


def main():
    today = dt.date.today()
    start = dt.datetime.strptime(sys.argv[1], "%Y%m%d").date() if len(sys.argv) > 1 else today - dt.timedelta(days=90)
    data = json.loads(OUT.read_text("utf-8")) if OUT.exists() else {}
    n = 0
    a = start
    while a <= today:  # 分段抓，每段約 3 個月
        b = min(a + dt.timedelta(days=90), today)
        for fn in (twse, tpex):
            for code, d, pc, ref in fn(a, b):
                if pc and ref and 0 < ref < pc * 1.5:
                    data.setdefault(code, {})[d] = round(ref / pc, 6)
                    n += 1
            time.sleep(2)
        a = b + dt.timedelta(days=1)
    data = {k: dict(sorted(v.items())) for k, v in sorted(data.items())}
    OUT.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), "utf-8")
    print(f"除權息因子：本次 {n} 筆，共 {len(data)} 檔")


if __name__ == "__main__":
    main()
