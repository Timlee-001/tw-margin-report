"""高殖利率（彙整頁「高殖利率」）：全部／穩健／穩健＋成長，各取前 30

資料：data/yield/YYYYMMDD.json（每週六由 yields.py 抓證交所、櫃買中心、公開資訊觀測站）
殖利率 y＝最近一個股利年度的現金股利 ÷ 收盤價；有發股票股利的，現金股利已換算成現在的股數（y0＝交易所原始值）
基本條件：收盤價 ≥ 10 元、最近 20 日平均成交量 ≥ 500 張（可融資個股）
穩健：配發率 ≤ 100% 且近四季有賺錢、最近 5 個股利年度都有配現金、市值 ≥ 50／100／300 億（頁面上切換，預設 100 億）
成長：近 3 個月營收合計、近四季 EPS 都比一年前高（一年前虧損、現在賺錢也算）
配發率＝殖利率 × 本益比（＝每股現金股利 ÷ 近四季 EPS）
"""
import json

import strong

DIR = strong.ROOT / "data" / "yield"
PMIN, VOL20, TOP = 10.0, 500, 30
CAPS = [50, 100, 300]     # 億
YMAX = 30.0               # 換算後還高於這個值：多半是面額變更等原因造成的失真


def shares(D):
    """{代號: 發行張數}"""
    import csv
    out = {}
    with open(strong.ROOT / "data" / "margin" / f"{D}.csv", encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            try:
                out[r["代號"]] = float(r["發行張數"])
            except (KeyError, ValueError):
                pass
    return out


def growth(x, sh):
    """(近 3 個月營收年增%, 近四季 EPS 年增%, 一年前虧損轉盈)"""
    r, r0 = x.get("rev"), x.get("rev0")
    rg = round((r / r0 - 1) * 100, 1) if r is not None and r0 and r0 > 0 else None
    e, e0 = x.get("eps"), x.get("eps0")
    if e is None:
        return rg, None, False
    if e0 is None:
        return rg, None, bool(x.get("had0"))
    k = x.get("free") or 1.0                # 一年前的 EPS 換算成現在的股數：股票股利
    if sh and x.get("sh0"):                 # 面額變更（股數一次變 2 倍以上，又不是配股造成）
        q = sh / x["sh0"] / k
        if q >= 1.9:
            k *= round(q)
    return rg, round((e / (e0 / k) - 1) * 100, 1), False


def compute(ad=None):
    files = sorted(DIR.glob("2*.json"))
    if not files:
        return None
    doc = json.loads(files[-1].read_text("utf-8"))
    ad = ad or strong.all_dates()
    D = max([d for d in ad if d <= doc["date"]] or [ad[-1]])
    i = ad.index(D)
    w20, w5 = ad[max(0, i - 19):i + 1], ad[max(0, i - 5)]
    today, d5, S = strong.day_rows(D), strong.day_rows(w5), shares(D)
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
        pe, sh = x.get("pe"), S.get(c)
        h = x.get("hist") or []
        yr = int(x["yr"]) if str(x.get("yr") or "").isdigit() else None
        hd = {a: b for a, b in h}
        last5 = [hd.get(yr - k) for k in range(5)] if yr else []
        rg, eg, turn = growth(x, sh)
        q = dict(code=c, name=r["name"], mkt=x.get("mkt"), close=r["close"], y=y, yr=x.get("yr"),
                 pe=pe, pb=x.get("pb"), vol20=round(v20),
                 b20=round((r["close"] / ma - 1) * 100, 2) if ma else None,
                 p5=round((r["close"] / p5["close"] - 1) * 100, 2) if p5 and p5["close"] else None,
                 cap=round(sh * r["close"] / 1e5, 1) if sh else None,        # 億：張 × 1000 股 × 元 ÷ 1e8
                 pay=round(y * pe) if pe else None,
                 y5=round(sum(last5) / 5, 2) if len(last5) == 5 and all(v is not None for v in last5) else None,
                 div5=bool(len(last5) == 5 and all(v and v > 0 for v in last5)),
                 rg=rg, eg=eg, turn=turn, build=x.get("ind") == "建材營造")
        if (x.get("free") or 1) > 1.0:
            q["y0"], q["free"] = x.get("y0"), round(x["free"], 2)
        q["bad"] = bool(x.get("pend") or y > YMAX)
        q["ok"] = bool(not q["bad"] and pe and y * pe <= 100 and q["div5"])
        q["gr"] = bool(q["ok"] and rg is not None and rg > 0 and (turn or (eg is not None and eg > 0)))
        rows.append(q)
    rows.sort(key=lambda r: -r["y"])
    has = any("hist" in x for x in doc["rows"])        # 舊格式資料沒有篩選欄位
    keep, n = {r["code"] for r in rows[:TOP]}, {"all": len(rows)}
    if has:
        for v in ("ok", "gr"):
            for cap in CAPS:
                g = [r for r in rows if r[v] and (r["cap"] or 0) >= cap]
                n[f"{v}{cap}"] = len(g)
                keep |= {r["code"] for r in g[:TOP]}
    revm = next((x["revm"] for x in doc["rows"] if x.get("revm")), None)
    return dict(date=doc["date"], pdate=D, rows=[r for r in rows if r["code"] in keep], n=len(rows), cnt=n,
                caps=CAPS, top=TOP, revm=revm, v=2 if has else 1)


if __name__ == "__main__":
    g = compute()
    print(g["date"], g["cnt"], len(g["rows"]))
    for lab, f in (("全部", lambda r: True), ("穩健100", lambda r: r["ok"] and (r["cap"] or 0) >= 100), ("成長100", lambda r: r["gr"] and (r["cap"] or 0) >= 100)):
        print("==", lab)
        for k, r in enumerate([r for r in g["rows"] if f(r)][:TOP], 1):
            print(k, r["code"], r["name"], r["y"], r.get("y0"), r.get("free"), "PE", r["pe"], "配發", r["pay"], "市值", r["cap"], "5年", r["y5"], r["div5"], "營", r["rg"], "EPS", r["eg"], r["turn"], "建" if r["build"] else "", "失真" if r["bad"] else "")
