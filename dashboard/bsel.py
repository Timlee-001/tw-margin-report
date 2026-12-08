"""布林選股（每日盤勢彙整頁「布林選股」區段）

條件：
- 收盤價 10 ～ 150 元
- 最近 10 個交易日平均成交量 > 2,000 張
- 布林通道：20 日均價 ± 2 個標準差（收盤價，未還原除權息；資料範圍為可融資個股）

分三類（一檔股票可能同時在兩類，例如通道很窄時）：
- upper：靠近上軌，收盤相對上軌 −1% ～ +5%（＝收盤 ÷ 上軌 − 1）
- mid：靠近月線（中軌），收盤相對月線 −5% ～ +5%
- lower：靠近下軌，收盤相對下軌 −5% ～ +1%
"""
import math

import strong

PMIN, PMAX, VOL10 = 10.0, 150.0, 2000
UP_RANGE, MID_RANGE, LO_RANGE = (-1.0, 5.0), (-5.0, 5.0), (-5.0, 1.0)


def groups(D, ad=None):
    ad = ad or strong.all_dates()
    if D not in ad:
        return None
    i = ad.index(D)
    if i < 24:
        return None
    w20, w10, w20p = ad[i - 19:i + 1], ad[i - 9:i + 1], ad[i - 24:i - 4]
    today = strong.day_rows(D)
    out = {"upper": [], "mid": [], "lower": []}
    for code, r in today.items():
        c = r["close"]
        if not (PMIN <= c <= PMAX):
            continue
        v10 = [strong.day_rows(x).get(code) for x in w10]
        if any(x is None for x in v10):
            continue
        av10 = sum(x["vol"] for x in v10) / 10
        if av10 <= VOL10:
            continue
        cl = [strong.day_rows(x).get(code) for x in w20]
        if any(x is None for x in cl):
            continue
        cl = [x["close"] for x in cl]
        ma = sum(cl) / 20
        sd = math.sqrt(sum((x - ma) ** 2 for x in cl) / 20)
        up, dn = ma + 2 * sd, ma - 2 * sd
        if dn <= 0:
            continue
        mp = strong._ma(code, w20p)
        base = c - (r["diff"] or 0)
        row = dict(code=code, name=r["name"], mkt=r["mkt"], close=c,
                   pct=round(r["diff"] / base * 100, 2) if r["diff"] is not None and base else None,
                   dU=round((c / up - 1) * 100, 2), b20=round((c / ma - 1) * 100, 2), dL=round((c / dn - 1) * 100, 2),
                   bw=round((up - dn) / ma * 100, 1), s20=round((ma / mp - 1) * 100, 2) if mp else None,
                   vol10=round(av10), mbal=r.get("mbal"),
                   up=round(up, 2), ma=round(ma, 2), dn=round(dn, 2))
        hit = []
        if UP_RANGE[0] <= row["dU"] <= UP_RANGE[1]:
            hit.append("upper")
        if MID_RANGE[0] <= row["b20"] <= MID_RANGE[1]:
            hit.append("mid")
        if LO_RANGE[0] <= row["dL"] <= LO_RANGE[1]:
            hit.append("lower")
        for k in hit:
            x = dict(row)
            x["also"] = [h for h in hit if h != k]
            out[k].append(x)
    out["upper"].sort(key=lambda x: -x["dU"])
    out["mid"].sort(key=lambda x: abs(x["b20"]))
    out["lower"].sort(key=lambda x: x["dL"])
    out["n"] = {k: len(out[k]) for k in ("upper", "mid", "lower")}
    return out


if __name__ == "__main__":
    import sys
    D = sys.argv[1] if len(sys.argv) > 1 else strong.all_dates()[-1]
    g = groups(D)
    print(g["n"])
    for k in ("upper", "mid", "lower"):
        print(k, [(x["name"], x["close"], x["dU"], x["b20"], x["dL"]) for x in g[k][:6]])
