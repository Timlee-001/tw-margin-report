"""隔日沖大戶（籌碼 → 隔日沖大戶）：把 data/flip.json（根目錄 flip.py 每晚更新）整理給頁面用

只列買超占當天成交量 ≥ 1% 的（台積電這類大型股，買超上億元也不到 1%，對股價影響小）。
頁面用每一筆買進後幾天的買賣張數，算「到所選日期為止」賣掉多少。
"""
import json
import pathlib

import strong

DATA = pathlib.Path(__file__).resolve().parent.parent / "data"
MIN_SHARE, LU = 1.0, 9.5


def pack():
    p = DATA / "flip.json"
    if not p.exists():
        return None
    J = json.loads(p.read_text("utf-8"))
    B = json.loads((DATA / "flip_brokers.json").read_text("utf-8"))
    rows = {d: strong.day_rows(d) for d in J["days"]}
    ev = []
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
        ev.append(dict(d=e["d"], code=e["code"], name=r["name"], br=e["br"], close=r["close"], pct=pct,
                       lu=int(pct is not None and pct >= LU), net=net, sh=round(sh, 1), amt=round(e["amt"] / 1e5, 2),
                       f=[[d, f[d][0] - f[d][1]] for d in sorted(f) if d > e["d"]]))
    return dict(days=sorted(J["days"], reverse=True), upto=J.get("upto"), ev=ev,
                bk={k: B[k] for k in ("made", "from", "to", "add", "drop")} | {"list": [{k: v for k, v in b.items() if k not in "ab"} for b in B["list"]]})
