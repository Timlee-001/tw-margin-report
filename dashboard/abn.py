"""盤中異動（彙整頁「盤中 → 盤中異動」；intraday.py 盤中呼叫，build.py 用收盤資料算連續上榜）

條件（三項都要符合）：
  1. 波動倍數＝|今日漲跌%| ÷ 前 10 日平均真實波幅（ATR%）≥ 2
  2. 上漲：現價突破前 5 日最高價；下跌：現價跌破前 5 日最低價（同時突破前 10 日的標 b10）
  3. 均量比＝預估全日量 ÷ 前 5 日均量 ≥ 1.5
範圍：10 日均量 ≥ 1,000 張、昨收 ≥ 10 元（由呼叫端給 uni）
"""
import strong

ABN_X, ABN_VR, ABN_TOP = 2.0, 1.5, 30


def tr_stats(c, days):
    """前 N 天的平均真實波幅%（ATR%）與最高、最低價。days 由舊到新，第一天只拿來當前一天收盤"""
    S = [strong.day_rows(d).get(c) for d in days]
    if any(x is None for x in S):
        return None
    trs = []
    for a, b in zip(S, S[1:]):
        pc = a["close"]
        h, lo = b.get("hi") or b["close"], b.get("lo") or b["close"]
        trs.append(max(h - lo, abs(h - pc), abs(lo - pc)) / pc * 100 if pc else 0)
    hs = [x.get("hi") or x["close"] for x in S[1:]]
    ls = [x.get("lo") or x["close"] for x in S[1:]]
    return trs, hs, ls


def abnormal(ad, uni, q, fr):
    """盤中異動：波動倍數（今日漲跌 ÷ 前 10 日 ATR%）≥ 2、突破前 5 日高（或跌破前 5 日低）、均量比（÷5 日均量）≥ 1.5"""
    days = ad[-11:]
    w5 = ad[-5:]
    up, dn = [], []
    for c, info in uni.items():
        x = q.get(c)
        if not x or not x["z"] or not x["y"] or not x["v"] or fr <= 0:
            continue
        st = tr_stats(c, days)
        if not st:
            continue
        trs, hs, ls = st
        a10, a5 = sum(trs) / len(trs), sum(trs[-5:]) / 5
        if not a10:
            continue
        pct = (x["z"] / x["y"] - 1) * 100
        x10, x5 = abs(pct) / a10, (abs(pct) / a5 if a5 else None)
        av5 = strong._avgvol(c, w5)
        vr = (x["v"] / fr) / av5 if av5 else None
        if x10 < ABN_X or not vr or vr < ABN_VR:
            continue
        r = dict(code=c, name=info["name"], mkt=info["mkt"], close=round(x["z"], 2), pct=round(pct, 2),
                 x10=round(x10, 2), x5=round(x5, 2) if x5 else None, atr=round(a10, 2), vr=round(vr, 2),
                 vol=round(x["v"]), lim=abs(pct) >= 9.5)
        if pct > 0 and x["z"] > max(hs[-5:]):
            r["b10"] = x["z"] > max(hs)
            up.append(r)
        elif pct < 0 and x["z"] < min(ls[-5:]):
            r["b10"] = x["z"] < min(ls)
            dn.append(r)
    key = lambda r: -r["x10"]  # noqa: E731
    return {"up": sorted(up, key=key)[:ABN_TOP], "dn": sorted(dn, key=key)[:ABN_TOP]}


