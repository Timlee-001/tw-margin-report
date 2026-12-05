"""月線乖離率校正（每週六 10:00 由 GitHub Actions 執行）

用 data/margin/ 裡全部歷史資料回測：股票池＝上市＋上櫃個股、最近 5 日均量 > 3,000 張、收盤 < 500 元。
依當天月線（20 日）乖離分組，看之後 5、10 個交易日的平均漲跌、下跌機率，以及扣掉同日股票池平均的「超額報酬」。
再依 5 日超額報酬給每一組一個評分，存到 data/bias_calib.json，給「每日盤勢彙整」頁面的偏多／偏空評分使用：
  5 日超額 ≥ +1% 且下跌機率 ≤ 40% → +2；5 日超額 ≥ +1% → +1；
  5 日超額 ≤ −2% → −2；5 日超額 ≤ −1% → −1；其他 0；樣本 < 100 筆的組一律 0。
股價未還原除權息。

用法：python dashboard/bias_calib.py
"""
import csv
import datetime as dt
import json
import pathlib
import re
import statistics as st
from collections import defaultdict

ROOT = pathlib.Path(__file__).resolve().parent.parent
SRC = ROOT / "data" / "margin"
OUT = ROOT / "data" / "bias_calib.json"
STOCK = re.compile(r"^[1-9]\d{3}$")
BUCKETS = [(None, -20), (-20, -15), (-15, -10), (-10, -5), (-5, 5), (5, 10), (10, 15), (15, 20), (20, 25), (25, None)]
H = (1, 5, 10)
MIN_N = 100
TZ = dt.timezone(dt.timedelta(hours=8))


def f(x):
    try:
        return float(str(x).replace(",", "").replace("+", ""))
    except (TypeError, ValueError):
        return None


def score(r):
    if r["n5"] < MIN_N:
        return 0
    if r["ex5"] >= 1 and r["down5"] <= 40:
        return 2
    if r["ex5"] >= 1:
        return 1
    if r["ex5"] <= -2:
        return -2
    if r["ex5"] <= -1:
        return -1
    return 0


def main():
    files = sorted(SRC.glob("2*.csv"))
    dates = [p.stem for p in files]
    data = []
    for p in files:
        m = {}
        with open(p, encoding="utf-8-sig") as fp:
            for r in csv.DictReader(fp):
                if STOCK.match(r.get("代號", "")):
                    c, v = f(r.get("收盤")), f(r.get("成交張數"))
                    if c and v is not None:
                        m[r["代號"]] = (c, v)
        data.append(m)
    rows = []
    for i in range(19, len(dates)):
        for c, (cl, _) in data[i].items():
            win = [data[j].get(c) for j in range(i - 19, i + 1)]
            if None in win:
                continue
            ma = sum(w[0] for w in win) / 20
            if cl >= 500 or sum(w[1] for w in win[-5:]) / 5 <= 3000:
                continue
            fw = {h: (data[i + h][c][0] / cl - 1) * 100 for h in H if i + h < len(dates) and c in data[i + h]}
            rows.append((dates[i], (cl - ma) / ma * 100, fw))
    base = defaultdict(list)
    for d, _, fw in rows:
        for h, r in fw.items():
            base[(d, h)].append(r)
    bm = {k: sum(v) / len(v) for k, v in base.items()}
    out = []
    for lo, hi in BUCKETS:
        sel = [(d, fw) for d, b, fw in rows if (lo is None or b >= lo) and (hi is None or b < hi)]
        rec = {"lo": lo, "hi": hi, "n": len(sel)}
        for h in H:
            rs = [fw[h] for _, fw in sel if h in fw]
            ex = [fw[h] - bm[(d, h)] for d, fw in sel if h in fw]
            rec[f"n{h}"] = len(rs)
            rec[f"r{h}"] = round(st.mean(rs), 2) if rs else None
            rec[f"ex{h}"] = round(st.mean(ex), 2) if ex else None
            rec[f"down{h}"] = round(sum(r < 0 for r in rs) / len(rs) * 100) if rs else None
        rec["score"] = score(rec) if rec["n5"] else 0
        out.append(rec)
    pool5 = [fw[5] for _, _, fw in rows if 5 in fw]
    res = {"updated": dt.datetime.now(TZ).strftime("%Y-%m-%d %H:%M"),
           "from": rows[0][0] if rows else "", "to": rows[-1][0] if rows else "",
           "days": len({d for d, _, _ in rows}), "samples": len(rows),
           "pool_r5": round(st.mean(pool5), 2) if pool5 else None, "buckets": out}
    old = json.loads(OUT.read_text(encoding="utf-8")) if OUT.exists() else {}
    hist = old.get("history", [])
    hist.append({"updated": res["updated"], "to": res["to"], "scores": [b["score"] for b in out]})
    res["history"] = hist[-26:]
    OUT.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"校正完成：{res['from']}～{res['to']}，{res['samples']} 筆；各組分數 " +
          "、".join(f"{b['lo']}~{b['hi']}:{b['score']:+d}" for b in out))


if __name__ == "__main__":
    main()
