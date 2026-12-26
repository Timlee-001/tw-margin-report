"""強勢股篩選（每日盤勢彙整頁「強勢股」區段與回測共用）

條件（全部要符合）：
- 最近 10 個交易日平均成交量 ≥ 1,000 張、收盤 ≥ 10 元
- 月線（20 日均價）比 5 個交易日前高至少 0.5%（上彎）
- 季線（60 日均價）比 5 個交易日前高（上彎）
- 月線在季線之上（多頭排列）

依月線乖離分三組，各取前 20：
- near：−3% ～ +3%（回到月線附近），依離月線遠近排序（越貼近越前面）
- above：+3% ～ +10%（站上月線），依季線斜率排序
- far：+10% 以上（強勢遠離），依季線斜率排序
排序方式依 2026/08～11 回測（74 個交易日）選出：季線斜率排序在 above、far 兩組表現最好，
near 組各種排序差異很小，採最直覺的「離月線最近」。
"""
import csv
import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parent.parent
MARGIN = ROOT / "data" / "margin"
STOCK = re.compile(r"^[1-9]\d{3}$")
VOL10, PRICE_MIN, LOOK, SLOPE_MIN = 1000, 10.0, 5, 0.5
NEAR, FAR, TOP = 3.0, 10.0, 20
HOT_BIAS, HOT_MARGIN = 20.0, 5.0

_C = {}


def _f(x):
    try:
        v = float(str(x).replace(",", "").replace("+", ""))
        return v if v == v else None
    except (TypeError, ValueError):
        return None


def day_rows(D):
    """{代號: dict(name, mkt, close, diff, vol, mbal, mpct)}"""
    if D not in _C:
        out = {}
        p = MARGIN / f"{D}.csv"
        if p.exists():
            with open(p, encoding="utf-8-sig") as f:
                for r in csv.DictReader(f):
                    c = r.get("代號", "")
                    cl = _f(r.get("收盤"))
                    if STOCK.match(c) and cl:
                        out[c] = dict(name=r.get("名稱", ""), mkt=r.get("市場", ""), close=cl,
                                      diff=_f(r.get("漲跌")), vol=_f(r.get("成交張數")) or 0,
                                      hi=_f(r.get("最高")), lo=_f(r.get("最低")),
                                      mbal=_f(r.get("融資增減幅%")), mpct=_f(r.get("融資佔股本%")),
                                      sh=_f(r.get("發行張數")))
        _C[D] = out
    return _C[D]


def all_dates():
    return sorted(p.stem for p in MARGIN.glob("2*.csv"))


def _ma(code, dates):
    v = [day_rows(x)[code]["close"] for x in dates if code in day_rows(x)]
    return sum(v) / len(v) if len(v) == len(dates) else None


def _avgvol(code, dates):
    v = [day_rows(x)[code]["vol"] for x in dates if code in day_rows(x)]
    return sum(v) / len(v) if len(v) == len(dates) else None


def candidates(D, ad=None):
    """回傳 (符合基本量價條件的股票數, 全部符合強勢條件的列表)；歷史不足時回傳 (None, None)"""
    ad = ad or all_dates()
    if D not in ad:
        return None, None
    i = ad.index(D)
    if i < 60 + LOOK - 1:
        return None, None
    w20, w20p = ad[i - 19:i + 1], ad[i - 19 - LOOK:i + 1 - LOOK]
    w60, w60p = ad[i - 59:i + 1], ad[i - 59 - LOOK:i + 1 - LOOK]
    w10 = ad[i - 9:i + 1]
    pool, out = 0, []
    for c, r in day_rows(D).items():
        if r["close"] < PRICE_MIN:
            continue
        v10 = _avgvol(c, w10)
        if v10 is None or v10 < VOL10:
            continue
        pool += 1
        m20, m20p, m60, m60p = _ma(c, w20), _ma(c, w20p), _ma(c, w60), _ma(c, w60p)
        if None in (m20, m20p, m60, m60p) or not m20p or not m60p:
            continue
        s20, s60 = (m20 / m20p - 1) * 100, (m60 / m60p - 1) * 100
        if s20 < SLOPE_MIN or s60 <= 0 or m20 <= m60:
            continue
        b20, b60 = (r["close"] / m20 - 1) * 100, (r["close"] / m60 - 1) * 100
        if b20 < -NEAR:
            continue
        v5, v20 = _avgvol(c, ad[i - 4:i + 1]), _avgvol(c, w20)
        base = r["close"] - (r["diff"] or 0)
        tags = []
        if b20 >= HOT_BIAS:
            tags.append("過熱")
        if r["mbal"] is not None and r["mbal"] >= HOT_MARGIN:
            tags.append("融資大增")
        out.append(dict(code=c, name=r["name"], mkt=r["mkt"], close=r["close"],
                        pct=round(r["diff"] / base * 100, 2) if r["diff"] is not None and base else None,
                        vol10=round(v10), vr=round(v5 / v20, 2) if v20 else None,
                        b20=round(b20, 1), b60=round(b60, 1), s20=round(s20, 2), s60=round(s60, 2),
                        mbal=None if r["mbal"] is None else round(r["mbal"], 1),
                        mpct=None if r["mpct"] is None else round(r["mpct"], 2),
                        tags=tags, grp="near" if b20 < NEAR else "above" if b20 < FAR else "far"))
    return pool, out


def groups(D, ad=None, top=TOP):
    pool, xs = candidates(D, ad)
    if xs is None:
        return None
    g = {k: [x for x in xs if x["grp"] == k] for k in ("near", "above", "far")}
    g["near"].sort(key=lambda x: abs(x["b20"]))
    g["above"].sort(key=lambda x: -x["s60"])
    g["far"].sort(key=lambda x: -x["s60"])
    res = {k: v[:top] for k, v in g.items()}
    res["n"] = {k: len(v) for k, v in g.items()}
    res["pool"] = pool
    return res


MF_DIR = ROOT / "data" / "mainforce"
MF_MIN = 300
GRP_NAME = {"near": "月線附近", "above": "站上月線", "far": "強勢遠離"}


def mainforce(D, ad=None, top=TOP):
    """主力（前 15 大分點）買超、賣超排行：依 主力買賣超 ÷ 10 日均量 排序，買超或賣超 ≥ 300 張。
    回傳 {"d1": 買超近一日, "d5": 買超近五日, "n1", "n5": 買超檔數,
          "s1": 賣超近一日, "s5": 賣超近五日, "m1", "m5": 賣超檔數}；賣超的 net、ratio 是負數。沒有資料回傳 None"""
    p = MF_DIR / f"{D}.json"
    if not p.exists():
        return None
    ad = ad or all_dates()
    if D not in ad:
        return None
    mf = __import__("json").loads(p.read_text("utf-8"))
    i = ad.index(D)
    w10, w20 = ad[max(0, i - 9):i + 1], ad[max(0, i - 19):i + 1]
    _, cand = candidates(D, ad)
    grp = {x["code"]: x["grp"] for x in cand or []}
    rows = day_rows(D)
    out = {}
    for k, (bi, si) in (("d1", (0, 1)), ("d5", (2, 3))):
        lst = []
        for c, v in mf.items():
            r = rows.get(c)
            if not r or v[bi] is None or v[si] is None:
                continue
            net = v[bi] - v[si]
            if abs(net) < MF_MIN:
                continue
            v10 = _avgvol(c, w10)
            if not v10 or v10 < VOL10 or r["close"] < PRICE_MIN:
                continue
            m20 = _ma(c, w20) if len(w20) == 20 else None
            base = r["close"] - (r["diff"] or 0)
            lst.append(dict(code=c, name=r["name"], mkt=r["mkt"], close=r["close"],
                            pct=round(r["diff"] / base * 100, 2) if r["diff"] is not None and base else None,
                            net=net, buy=v[bi], sell=v[si], vol10=round(v10), ratio=round(net / v10 * 100, 1),
                            b20=round((r["close"] / m20 - 1) * 100, 1) if m20 else None,
                            mbal=None if r["mbal"] is None else round(r["mbal"], 1),
                            grp=GRP_NAME.get(grp.get(c))))
        buy = sorted((x for x in lst if x["net"] > 0), key=lambda x: -x["ratio"])
        sell = sorted((x for x in lst if x["net"] < 0), key=lambda x: x["ratio"])
        out[k], out["n" + k[1]] = buy[:top], len(buy)
        out["s" + k[1]], out["m" + k[1]] = sell[:top], len(sell)
    return out


# ---- 強勢漲停（隔日沖觀察名單）----
# 條件：前 20 日漲幅 ≥ 20%（漲停前一天收盤 ÷ 21 個交易日前收盤）、當天漲停（漲幅 ≥ 9.5%）、
#       20 日均量 ≥ 1,000 張、收盤 ≥ 10 元。依前 20 日漲幅排序。
# 回測（2022～2026，見彙整頁「回測」）：漲停當天收盤買、隔天開盤賣，每筆期望值為正；股價未還原除權息。
LU_TH, LU_VOL = 20.0, 1000


def limitup(D, ad=None, live=None):
    """D 在 data/margin 裡 → 用正式收盤資料；否則用 live（盤中 kq：{代號: [開, 高, 低, 現價, 量]}）。
    回傳 {"list": [...], "n": 檔數, "src": "close"|"live"}；歷史不足回傳 None"""
    ad = ad or all_dates()
    if D in ad:
        i = ad.index(D); hist = ad[:i]
        today = {c: (r["close"], r["vol"], r["name"], r["mkt"], r["diff"]) for c, r in day_rows(D).items()}
        src = "close"
    elif live:
        hist = [x for x in ad if x < D]
        last = day_rows(hist[-1]) if hist else {}
        today = {}
        for c, q in live.items():
            try:
                cl, v = float(q[3]), float(q[4])
            except (TypeError, ValueError, IndexError):
                continue
            if c in last and cl:
                today[c] = (cl, v, last[c]["name"], last[c]["mkt"], None)
        src = "live"
    else:
        return None
    if len(hist) < 21:
        return None
    prev, base20 = day_rows(hist[-1]), day_rows(hist[-21])
    w19, w5 = hist[-19:], hist[-5:]
    out = []
    for c, (cl, v, name, mkt, diff) in today.items():
        if not STOCK.match(c) or cl < PRICE_MIN or c not in prev or c not in base20:
            continue
        pc = (cl - diff) if diff is not None else prev[c]["close"]
        if not pc or cl / pc - 1 < 0.095:
            continue
        r20 = (prev[c]["close"] / base20[c]["close"] - 1) * 100
        if r20 < LU_TH:
            continue
        vs = [day_rows(x)[c]["vol"] for x in w19 if c in day_rows(x)]
        if len(vs) < 19 or (sum(vs) + v) / 20 < LU_VOL:
            continue
        v5 = [day_rows(x)[c]["vol"] for x in w5 if c in day_rows(x)]
        sh = next((day_rows(x)[c].get("sh") for x in [D] + hist[::-1][:5] if c in day_rows(x) and day_rows(x)[c].get("sh")), None)
        out.append(dict(code=c, name=name, mkt=mkt, close=cl, pct=round((cl / pc - 1) * 100, 2),
                        r20=round(r20, 1), vol=round(v), vr=round(v / (sum(v5) / len(v5)), 2) if v5 and sum(v5) else None,
                        cap=round(cl * sh / 1e5, 1) if sh else None,
                        mpct=None if prev[c]["mpct"] is None else round(prev[c]["mpct"], 2)))
    out.sort(key=lambda x: -x["r20"])
    return {"list": out, "n": len(out), "src": src}
