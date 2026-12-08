"""布林通道位置篩選（每日盤勢彙整頁「強勢股 → 布林位置」分頁）

對象：最近 60 個交易日內出現過「布林開口」、而且這一波還沒結束的股票。
- 布林通道：20 日均價 ± 2 個標準差
- 布林開口（波段起點）：最高價碰到上軌（不必收盤站上）、上軌往上、下軌往下、月線往上、20 日均量 ≥ 1,000 張、收盤 ≥ 10 元
- 回月線：最低價進入月線 +3% 以內（算第 1、2、3… 次；碰到上軌＝最高價碰到上軌之後，才算下一次）
- 這一波結束：收盤跌破月線 3% 後 5 個交易日內沒有收回月線；或回月線後 20 個交易日內都沒碰到上軌
  （跌破後 5 日內收回月線＝同一波繼續；跌破、還沒收回的期間不列入名單）
- 今天還要符合：20 日均量 ≥ 1,000 張、收盤 ≥ 10 元、月線 5 日跌幅不超過 0.5%（沒有明顯往下）

依今天收盤分四類：
- top：收盤站上上軌
- down：上軌 → 月線（回落中）：在月線 +3% 與上軌之間，最近一次碰到的是上軌
- up：月線 → 上軌（上漲中）：在月線 +3% 與上軌之間，最近一次碰到的是月線
- near：回到月線 ±3%
價格未還原除權息（資料來自每日融資報表的開高低收，範圍為可融資個股）。
"""
import math

import strong

VOL, PRICE_MIN, TOUCH, BRK, WIN, LOOKBACK, SLOPE_FLOOR = 1000, 10.0, 1.03, 0.97, 20, 60, -0.5
GRACE = 5   # 跌破月線 3% 後，幾個交易日內收回月線仍算同一波

_S = {}


def _series(ad):
    key = ad[-1] if ad else ""
    if key not in _S:
        S = {}
        for D in ad:
            for c, r in strong.day_rows(D).items():
                S.setdefault(c, []).append((D, r))
        _S.clear()
        _S[key] = S
    return _S[key]


_OHL = {}


def _load_ohl(ad):
    import csv
    for D in ad:
        if D in _OHL:
            continue
        out = {}
        p = strong.MARGIN / f"{D}.csv"
        if p.exists():
            with open(p, encoding="utf-8-sig") as f:
                for r in csv.DictReader(f):
                    c = r.get("代號", "")
                    h, lo = strong._f(r.get("最高")), strong._f(r.get("最低"))
                    if strong.STOCK.match(c) and h and lo:
                        out[c] = (h, lo)
        _OHL[D] = out


def _state(rows):
    """rows: [(D, r, h, l)]，回傳最後一天的波段狀態或 None"""
    n = len(rows)
    if n < 25:
        return None
    c = [x[1]["close"] for x in rows]
    v = [x[1]["vol"] for x in rows]
    h = [x[2] for x in rows]
    lo = [x[3] for x in rows]
    ma, up, dn, av = [None] * n, [None] * n, [None] * n, [None] * n
    for i in range(19, n):
        w = c[i - 19:i + 1]
        m = sum(w) / 20
        sd = math.sqrt(sum((x - m) ** 2 for x in w) / 20)
        ma[i], up[i], dn[i], av[i] = m, m + 2 * sd, m - 2 * sd, sum(v[i - 19:i + 1]) / 20
    st = None
    i = 20
    while i < n:
        ev = (h[i] >= up[i] and up[i] > up[i - 1] and dn[i] < dn[i - 1] and ma[i] > ma[i - 1]
              and av[i] >= VOL and c[i] >= PRICE_MIN)
        if not ev:
            i += 1
            continue
        phase, k, tj, last_up, end, brk = "away", 0, None, i, None, None
        for j in range(i + 1, n):
            if brk is not None:                 # 跌破月線 3% 後的觀察期
                if c[j] >= ma[j]:               # 收回月線：同一波繼續
                    brk = None
                    phase, tj = "touch", j
                    if h[j] >= up[j]:
                        phase, last_up = "away", j
                    continue
                if j - brk >= GRACE:
                    end = brk
                    break
                continue
            if phase == "away":
                if lo[j] <= ma[j] * TOUCH:
                    k, tj, phase = k + 1, j, "touch"
                    if c[j] < ma[j] * BRK:
                        brk = j
                        continue
                elif c[j] < ma[j] * BRK:
                    brk = j
                    continue
                if h[j] >= up[j]:
                    last_up = j
            else:
                if h[j] >= up[j]:
                    phase, last_up = "away", j
                elif c[j] < ma[j] * BRK:
                    brk = j
                elif j - tj >= WIN:
                    end = j
                    break
        if end is None:
            if brk is not None:                 # 跌破後還在觀察期：繼續追蹤，但今天不列入
                return None
            st = dict(ev=i, phase=phase, k=k, tj=tj, last_up=last_up)
            break
        i = end + 1
    if not st or st["ev"] < n - LOOKBACK:
        return None
    z = n - 1
    s20 = (ma[z] / ma[z - 5] - 1) * 100 if ma[z - 5] else None
    if av[z] < VOL or c[z] < PRICE_MIN or s20 is None or s20 < SLOPE_FLOOR:
        return None
    b20 = (c[z] / ma[z] - 1) * 100
    if c[z] >= up[z]:
        grp = "top"
    elif abs(b20) <= 3:
        grp = "near"
    elif st["phase"] == "touch":
        grp = "up"
    else:
        grp = "down"
    r = rows[z][1]
    base = r["close"] - (r["diff"] or 0)
    return dict(grp=grp, k=st["k"], ev=rows[st["ev"]][0], td=rows[st["tj"]][0] if st["tj"] is not None else None,
                ud=rows[st["last_up"]][0], close=r["close"],
                pct=round(r["diff"] / base * 100, 2) if r["diff"] is not None and base else None,
                b20=round(b20, 2), toUp=round((up[z] / c[z] - 1) * 100, 2),
                bw=round((up[z] - dn[z]) / ma[z] * 100, 1), s20=round(s20, 2), vol20=round(av[z]))


def groups(D, ad=None, live=None):
    """live：盤中／收盤即時價 {代號: dict(name, mkt, close, diff, vol, h, l)}，當作 D 這一天接在歷史資料後面"""
    ad = ad or strong.all_dates()
    if live is not None:
        ad = [x for x in ad if x < D]
    elif D not in ad:
        return None
    else:
        ad = ad[:ad.index(D) + 1]
    if len(ad) < (79 if live is not None else 80):
        return None
    _load_ohl(ad)
    S = _series(ad)
    out = {"top": [], "down": [], "up": [], "near": []}
    for code, seq in S.items():
        rows = [(d, r) + _OHL[d][code] for d, r in seq if code in _OHL.get(d, {})]
        if live is not None:
            x = live.get(code)
            if not x or not rows or rows[-1][0] != ad[-1]:
                continue
            rows.append((D, x, x["h"], x["l"]))
            seq = seq + [(D, x)]
        if not rows or rows[-1][0] != D:
            continue
        s = _state(rows)
        if not s:
            continue
        r = seq[-1][1]
        s.update(code=code, name=r["name"], mkt=r["mkt"])
        out[s.pop("grp")].append(s)
    out["top"].sort(key=lambda x: -x["b20"])
    out["down"].sort(key=lambda x: x["b20"])
    out["up"].sort(key=lambda x: x["toUp"])
    out["near"].sort(key=lambda x: abs(x["b20"]))
    out["n"] = {k: len(out[k]) for k in ("top", "down", "up", "near")}
    return out


if __name__ == "__main__":
    import json
    import sys
    D = sys.argv[1] if len(sys.argv) > 1 else strong.all_dates()[-1]
    g = groups(D)
    print(json.dumps(g["n"], ensure_ascii=False))
    for k in ("top", "down", "up", "near"):
        print(k, [(x["name"], x["k"], x["b20"]) for x in g[k][:8]])
