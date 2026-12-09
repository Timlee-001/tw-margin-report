"""00981A（主動統一台股增長）持股（彙整頁「我的觀察／選股 → 00981A 持股」）

資料：data/etf/00981A/YYYYMMDD.json（etf981.py 每個交易日晚上抓統一投信公布的持股）
與前一份比較：新增、刪除、加碼／減碼張數
"""
import json

import strong

DIR = strong.ROOT / "data" / "etf" / "00981A"


def compute(ad=None):
    files = sorted(DIR.glob("2*.json"))
    if not files:
        return None
    cur = json.loads(files[-1].read_text("utf-8"))
    prev = json.loads(files[-2].read_text("utf-8")) if len(files) > 1 else None
    pm = {r["code"]: r for r in (prev or {}).get("stocks", [])}
    ad = ad or strong.all_dates()
    D = max([d for d in ad if d <= cur["date"]] or [ad[-1]])
    i = ad.index(D)
    today = strong.day_rows(D)
    w20 = ad[max(0, i - 19):i + 1]
    rows = []
    for k, r in enumerate(cur["stocks"], 1):
        c = r["code"]
        p = pm.get(c)
        lots = round((r["shares"] or 0) / 1000)
        d = None if prev is None else (lots - round((p["shares"] or 0) / 1000) if p else lots)
        t = today.get(c)
        ma = strong._ma(c, w20) if t else None
        base = t["close"] - (t["diff"] or 0) if t else None
        rows.append(dict(rank=k, code=c, name=r["name"], w=r["w"], lots=lots, dl=d,
                         dw=None if prev is None else round((r["w"] or 0) - ((p or {}).get("w") or 0), 2),
                         new=prev is not None and p is None,
                         close=t["close"] if t else None,
                         pct=round(t["diff"] / base * 100, 2) if t and t["diff"] is not None and base else None,
                         b20=round((t["close"] / ma - 1) * 100, 2) if t and ma else None))
    removed = []
    if prev:
        cm = {r["code"] for r in cur["stocks"]}
        removed = [dict(code=c, name=p["name"], lots=round((p["shares"] or 0) / 1000), w=p["w"])
                   for c, p in pm.items() if c not in cm]
    return dict(date=cur["date"], prev=(prev or {}).get("date"), stock_w=cur.get("stock_w"),
                other=cur.get("other") or [], rows=rows, removed=removed)


if __name__ == "__main__":
    g = compute()
    print(g["date"], g["prev"], len(g["rows"]), g["rows"][:3])
