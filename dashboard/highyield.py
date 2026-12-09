"""高殖利率前 30（彙整頁「高殖利率」）

資料：data/yield/YYYYMMDD.json（每週六由 yields.py 抓證交所、櫃買中心的個股殖利率、本益比、股價淨值比）
殖利率＝最近一個股利年度的現金股利 ÷ 收盤價（交易所公布值）
篩選：收盤價 ≥ 10 元、最近 20 日平均成交量 ≥ 500 張（可融資個股），依殖利率排前 30
"""
import json

import strong

DIR = strong.ROOT / "data" / "yield"
PMIN, VOL20, TOP = 10.0, 500, 30


def compute(ad=None):
    files = sorted(DIR.glob("2*.json"))
    if not files:
        return None
    doc = json.loads(files[-1].read_text("utf-8"))
    ad = ad or strong.all_dates()
    D = max([d for d in ad if d <= doc["date"]] or [ad[-1]])
    i = ad.index(D)
    w20, w5 = ad[max(0, i - 19):i + 1], ad[max(0, i - 5)]
    today, d5 = strong.day_rows(D), strong.day_rows(w5)
    rows = []
    for x in doc["rows"]:
        c, y = x["code"], x.get("y")
        r = today.get(c)
        if not r or not y or y <= 0 or r["close"] < PMIN:
            continue
        v20 = strong._avgvol(c, w20)
        if not v20 or v20 < VOL20:
            continue
        ma = strong._ma(c, w20)
        p5 = d5.get(c)
        rows.append(dict(code=c, name=r["name"], mkt=x.get("mkt"), close=r["close"], y=y, yr=x.get("yr"),
                         pe=x.get("pe"), pb=x.get("pb"), vol20=round(v20),
                         b20=round((r["close"] / ma - 1) * 100, 2) if ma else None,
                         p5=round((r["close"] / p5["close"] - 1) * 100, 2) if p5 and p5["close"] else None))
    rows.sort(key=lambda r: -r["y"])
    return dict(date=doc["date"], pdate=D, rows=rows[:TOP], n=len(rows))


if __name__ == "__main__":
    g = compute()
    print(g["date"], g["n"])
    for r in g["rows"]:
        print(r["name"], r["y"], r["pe"], r["pb"], r["vol20"])
