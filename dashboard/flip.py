"""隔日沖大戶（籌碼 → 隔日沖大戶）：把 data/flip.json（根目錄 flip.py 每晚更新）整理給頁面用

只列買超占當天成交量 ≥ 1% 的（台積電這類大型股，買超上億元也不到 1%，對股價影響小），
而且波動率 ≥ 4%（中華電約 2.3%，太穩、不適合隔日沖）；當天漲停的不看波動率。
頁面用每一筆買進後幾天的買賣張數，算「到所選日期為止」賣掉多少。
nx（隔天表現）＝每個買進日的下一個交易日，這些股票 10:30 前最低、10:30、整天最高、收盤的漲跌%。
"""
import gzip
import json
import pathlib

import strong

DATA = pathlib.Path(__file__).resolve().parent.parent / "data"
MIN_SHARE, LU = 1.0, 9.5
VOLA, VOLA_N = 4.0, 20     # 波動率門檻：最近 20 日平均（最高 − 最低）÷ 前一日收盤 ≥ 4%；當天漲停的不受限制


def vola(c, D, ad):
    """最近 VOLA_N 個交易日的平均每日高低價差%；不到 10 天資料回傳 None（新上市，不排除）"""
    i, v = ad.index(D), []
    for d in ad[max(0, i - VOLA_N + 1):i + 1]:
        r = strong.day_rows(d).get(c)
        if r and r["hi"] and r["lo"] and r["diff"] is not None and r["close"] - r["diff"] > 0:
            v.append((r["hi"] - r["lo"]) / (r["close"] - r["diff"]) * 100)
    return sum(v) / len(v) if len(v) >= 10 else None


def bars(k5, c):
    """5 分 K：[(HHMM, 開, 高, 低, 收), …]；時間是那根 K 的開始時間"""
    return [(x[0], *map(float, x[1:5])) for x in (b.split(",") for b in k5.get(c, "").split("|") if b)]


def next_day(D, codes, ad, series=False):
    """買進日 D 的下一個交易日，每檔的漲跌%（和 D 收盤比；除權息用參考價）。還沒有收盤行情回傳 None"""
    N = next((d for d in ad if d > D), None)
    if not N:
        return None
    p, R, out = DATA / "k5" / f"{N}.json.gz", strong.day_rows(N), {}
    k5 = json.loads(gzip.decompress(p.read_bytes())) if p.exists() else None
    for c in sorted(codes):
        r = R.get(c)
        ref = r["close"] - r["diff"] if r and r["diff"] is not None else 0
        if ref <= 0:
            continue
        pc = lambda x: None if x is None else round((x / ref - 1) * 100, 2)  # noqa: E731
        o = dict(hi=pc(r["hi"]), c=pc(r["close"]), hp=r["hi"], cp=r["close"])
        am = [b for b in bars(k5 or {}, c) if b[0] < "1030"]    # 10:25 那根的收盤＝10:30 的價格
        if am:
            lo = min(am, key=lambda b: b[3])
            hb = max(am, key=lambda b: b[2])
            o |= dict(lo=pc(lo[3]), lp=lo[3], lt=lo[0], t=pc(am[-1][4]), tp=am[-1][4],
                      h10=pc(hb[2]), h10p=hb[2], h10t=hb[0])
        if series and k5:   # 走勢圖用：整天每根 5 分 K [時間, 高%, 低%, 收%]，加上開盤%
            bs = bars(k5, c)
            if bs:
                o["op"] = pc(bs[0][1])
                o["s"] = [[b[0], pc(b[2]), pc(b[3]), pc(b[4])] for b in bs]
        out[c] = o
    return dict(n=N, k5=int(k5 is not None), r=out)


def pack():
    p = DATA / "flip.json"
    if not p.exists():
        return None
    J = json.loads(p.read_text("utf-8"))
    B = json.loads((DATA / "flip_brokers.json").read_text("utf-8"))
    rows = {d: strong.day_rows(d) for d in J["days"]}
    ev, ad = [], strong.all_dates()
    for e in J["ev"]:
        r, f = rows[e["d"]].get(e["code"]), e.get("f") or {}
        if not r or not r["vol"] or e["d"] not in f:
            continue
        net = f[e["d"]][0] - f[e["d"]][1]
        sh = net / r["vol"] * 100
        if net <= 0 or sh < MIN_SHARE:
            continue
        base = r["close"] - (r["diff"] or 0)
        pct = round(r["diff"] / base * 100, 2) if r["diff"] is not None and base else None
        lu = pct is not None and pct >= LU
        va = vola(e["code"], e["d"], ad)
        if not lu and va is not None and va < VOLA:
            continue
        ev.append(dict(d=e["d"], code=e["code"], name=r["name"], br=e["br"], close=r["close"], pct=pct,
                       lu=int(lu), va=None if va is None else round(va, 1), net=net, sh=round(sh, 1), amt=round(e["amt"] / 1e5, 2),
                       f=[[d, f[d][0] - f[d][1]] for d in sorted(f) if d > e["d"]]))
    nx = {d: x for d in J["days"] if (x := next_day(d, {e["code"] for e in ev if e["d"] == d}, ad, series=True))}
    return dict(days=sorted(J["days"], reverse=True), upto=J.get("upto"), ev=ev, nx=nx,
                bk={k: B[k] for k in ("made", "from", "to", "add", "drop")} | {"list": [{k: v for k, v in b.items() if k not in "ab"} for b in B["list"]]})
