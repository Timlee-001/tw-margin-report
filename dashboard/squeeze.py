"""布林收斂後爆量突破（彙整頁「技術線型 → 收斂突破」）

盤整期：突破日前至少 10 個交易日，布林通道寬度（(上軌 − 下軌) ÷ 月線）每天都 ≤ 15%
        （另外算「盤整天數」＝突破前通道寬度連續 ≤ 15% 的天數，用來分辨長期或短期收斂）
突破日：漲幅 ≥ 4%、收盤站上前一天的上軌或收漲停（漲幅 ≥ 9.5%）、成交量 ≥ 前 20 日均量 3 倍且 ≥ 1,000 張
        連續好幾天都符合時，取第一天當突破日
追蹤：突破發生在最近 30 個交易日內（突破日算第 1 天）
分兩組：
  new  剛突破：第 1～5 天
  hold 突破後整理：第 6～30 天，且今天收盤在月線之上
股價未還原除權息；資料範圍為可融資個股。
今天的收盤資料還沒進來時，可傳入 live（盤中報價 {代號: [開, 高, 低, 現價, 累計張數]}）。
"""
import math

import strong

BW_MAX, PRE_DAYS, PCT_MIN, VOL_X, VOL_MIN, TRACK, NEW_DAYS, LIMIT = 15.0, 10, 4.0, 3.0, 1000, 30, 5, 9.5


def _bands(cl):
    """回傳每天的 (月線, 上軌, 寬度%)，前 19 天為 None"""
    out = [None] * len(cl)
    for k in range(19, len(cl)):
        w = cl[k - 19:k + 1]
        m = sum(w) / 20
        sd = math.sqrt(sum((x - m) ** 2 for x in w) / 20)
        out[k] = (m, m + 2 * sd, 4 * sd / m * 100 if m else None)
    return out


def groups(D, ad=None, live=None):
    ad = ad or strong.all_dates()
    past = [d for d in ad if d < D]
    if D in ad:
        dates, today = past[-89:] + [D], strong.day_rows(D)
    elif live:
        dates, today = past[-89:], None
    else:
        return None
    need = PRE_DAYS + 20 + TRACK
    rows_by_day = [strong.day_rows(d) for d in dates]
    base = rows_by_day[-1] if today is None else today
    codes = set(base) if today is not None else set(rows_by_day[-1]) & set(live)
    out = {"new": [], "hold": []}
    for c in codes:
        S = [r.get(c) for r in rows_by_day]
        if any(x is None for x in S):
            continue
        cl = [x["close"] for x in S]
        vo = [x["vol"] for x in S]
        name, mkt = S[-1]["name"], S[-1]["mkt"]
        if today is None:
            q = live[c]
            if not q or not q[3]:
                continue
            cl.append(q[3])
            vo.append(q[4])
        n = len(cl)
        if n < need:
            continue
        bd = _bands(cl)
        hit = None
        for k in range(n - TRACK, n):          # 由舊到新，取第一個符合的突破日
            if k - PRE_DAYS < 19:
                continue
            pre = [bd[j][2] for j in range(k - PRE_DAYS, k)]
            if any(w is None for w in pre) or max(pre) > BW_MAX:
                continue
            a20 = sum(vo[k - 20:k]) / 20
            pct = (cl[k] / cl[k - 1] - 1) * 100 if cl[k - 1] else 0
            above = cl[k] > bd[k - 1][1]
            if pct >= PCT_MIN and (above or pct >= LIMIT) and a20 > 0 and vo[k] >= VOL_X * a20 and vo[k] >= VOL_MIN:
                sq = 0
                j = k - 1
                while j >= 19 and bd[j] and bd[j][2] is not None and bd[j][2] <= BW_MAX:
                    sq += 1
                    j -= 1
                hit = (k, max(pre), vo[k] / a20, pct, sq, not above)
                break
        if not hit:
            continue
        k, bwmax, vx, bpct, sqd, lim = hit
        day_n = n - k                       # 突破日算第 1 天
        m20, up, bw = bd[-1]
        c0 = cl[-1]
        all_dates = dates + ([D] if today is None else [])
        row = dict(code=c, name=name, mkt=mkt, close=round(c0, 2),
                   pct=round((c0 / cl[-2] - 1) * 100, 2) if cl[-2] else None,
                   bdate=all_dates[k], day=day_n, sqd=sqd, lim=lim, bwmax=round(bwmax, 1), vx=round(vx, 1), bpct=round(bpct, 2),
                   bclose=round(cl[k], 2), since=round((c0 / cl[k] - 1) * 100, 2),
                   b20=round((c0 / m20 - 1) * 100, 2), bw=round(bw, 1), vol=round(vo[-1]))
        if day_n <= NEW_DAYS:
            out["new"].append(row)
        elif c0 > m20:
            out["hold"].append(row)
    out["new"].sort(key=lambda r: (r["day"], -r["vx"]))
    out["hold"].sort(key=lambda r: (r["day"], -r["vx"]))
    out["n"] = {k: len(out[k]) for k in ("new", "hold")}
    out["live"] = today is None
    return out


if __name__ == "__main__":
    import sys
    D = sys.argv[1] if len(sys.argv) > 1 else strong.all_dates()[-1]
    g = groups(D)
    for k in ("new", "hold"):
        print(k, [(x["name"], x["bdate"], x["day"], x["bwmax"], x["vx"], x["since"]) for x in g[k]])
