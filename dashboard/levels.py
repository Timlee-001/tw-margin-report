"""大盤支撐與壓力：用加權指數日 K、60 分 K 找出多次測試的價位區間。
分數（sc，0～100）用歷史資料驗證後沒有預測力（2026-12-23），只留在程式裡，不顯示在頁面。
區間：日 K 轉折高低點（前後各 3 天）聚在一起的價位，上下寬度依最近 20 天波動調整。
測試：價格從外面碰到區間算 1 次，離開區間之前都算同一次；收盤穿過區間另一邊才算破。
calc() 只用到指定日為止的資料；verify() 用同一套算法驗證。"""
import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
LOOK, HLOOK, PK, HPK = 250, 300, 3, 5


def load():
    try:
        j = json.loads((ROOT / "data" / "taiex_k.json").read_text("utf-8"))
    except Exception:  # noqa: BLE001
        return [], []
    d = j["d"]
    off = {r[0]: r[4] for r in d}
    h = [list(r) for r in j["h"]]
    for i, r in enumerate(h):   # 每天最後一根收盤對齊證交所收盤
        if i + 1 == len(h) or h[i + 1][0][:8] != r[0][:8]:
            c = off.get(r[0][:8])
            if c and r[0][8:10] == "13":
                r[4], r[2], r[3] = c, max(r[2], c), min(r[3], c)
    if h and d and h[-1][0][:8] > d[-1][0] and h[-1][0][8:10] == "13":   # 下午證交所日 K 還沒公布：先用 60 分 K 合成
        t = [r for r in h if r[0][:8] == h[-1][0][:8]]
        d = d + [[t[0][0][:8], t[0][1], max(r[2] for r in t), min(r[3] for r in t), t[-1][4]]]
    return d, h


def pivots(b, k):
    out = []
    for i in range(k, len(b) - k):
        w = b[i - k:i + k + 1]
        if b[i][2] >= max(x[2] for x in w):
            out.append((i, b[i][2], "H"))
        if b[i][3] <= min(x[3] for x in w):
            out.append((i, b[i][3], "L"))
    return out


def atr_pct(b, n=20):
    s = b[-n - 1:]
    return sum((max(y[2], x[4]) - min(y[3], x[4])) / x[4] for x, y in zip(s, s[1:])) / (len(s) - 1)


def tests(b, lo, hi, atr, skip_last=False):
    """回傳測試清單 [{side:'S'|'R', i:開始索引, end, held:True/False/None, fake:bool, move:之後反向幅度}]"""
    ev, cur = [], None
    for i in range(1, len(b)):
        _, _o, h, l, c = b[i]
        pc = b[i - 1][4]
        if cur is None:
            if pc > hi and l <= hi:
                cur = dict(side="S", i=i, held=None, fake=False)
            elif pc < lo and h >= lo:
                cur = dict(side="R", i=i, held=None, fake=False)
            else:
                continue
        s = cur["side"]
        if s == "S":
            if c < lo:
                cur["held"] = False
            elif c > hi * (1 + atr * .5):
                cur["held"] = True
            if l < lo and c >= lo:
                cur["fake"] = True
        else:
            if c > hi:
                cur["held"] = False
            elif c < lo * (1 - atr * .5):
                cur["held"] = True
            if h > hi and c <= hi:
                cur["fake"] = True
        if cur["held"] is not None:
            cur["end"] = i
            ev.append(cur)
            cur = None
    if cur:
        cur["end"] = len(b) - 1
        ev.append(cur)
    for e in ev:
        w = b[e["i"]:e["i"] + 11]
        e["move"] = (max(x[2] for x in w) / hi - 1) if e["side"] == "S" else (1 - min(x[3] for x in w) / lo)
    return ev


def zones(b, h, w):
    """把轉折點聚成區間：先取密度最高的價位，再往下找，區間不重疊"""
    pv = [(p, 1.0) for _, p, _ in pivots(b, PK)] + [(p, .35) for _, p, _ in pivots(h, HPK)]
    out = []
    while pv:
        best = max(pv, key=lambda q: (sum(x for p, x in pv if abs(p / q[0] - 1) <= w), -q[0]))
        near = [(p, x) for p, x in pv if abs(p / best[0] - 1) <= w]
        s = sum(x for _, x in near)
        if s < 1:
            break
        c = sum(p * x for p, x in near) / s
        if all(abs(c / z - 1) > 2 * w for z in out):
            out.append(c)
        pv = [q for q in pv if abs(q[0] / best[0] - 1) > w]
    return out


def calc(D, H, day=None, cap=9):
    """day 當天（含）為止的支撐壓力。回傳 {date, close, atr, w, z:[...]}；z 依價位由高到低"""
    b = [r for r in D if day is None or r[0] <= day][-LOOK:]
    if len(b) < 60:
        return None
    last = b[-1][0]
    h = [r for r in H if r[0][:8] <= last][-HLOOK:]
    atr, close = atr_pct(b), b[-1][4]
    w = max(.004, min(.01, atr * .35))
    hp = [p for _, p, _ in pivots(h, HPK)]
    cl = [r[4] for r in b]
    ref = [("月線", sum(cl[-20:]) / 20), ("季線", sum(cl[-60:]) / 60)]
    for i in range(max(1, len(b) - 60), len(b)):   # 近 60 天還沒補的跳空缺口
        a, c = b[i - 1], b[i]
        if c[3] > a[2] * 1.003 and min(x[3] for x in b[i:]) > a[2]:
            ref.append(("跳空缺口", (a[2] + min(x[3] for x in b[i:])) / 2 if min(x[3] for x in b[i:]) / a[2] < 1.02 else a[2]))
        if c[2] < a[3] * .997 and max(x[2] for x in b[i:]) < a[3]:
            ref.append(("跳空缺口", a[3]))
    out = []
    for c in zones(b, h, w):
        lo, hi = c * (1 - w), c * (1 + w)
        side = "S" if close > hi else "R" if close < lo else "M"
        ev = [e for e in tests(b, lo, hi, atr)]
        me = side if side != "M" else ("S" if close >= c else "R")
        held = [e for e in ev if e["held"]]
        n1, n2 = sum(e["side"] == me for e in held), sum(e["side"] != me for e in held)
        brk = sum(e["held"] is False and e["side"] == me for e in ev)
        eff = max(0, n1 + .5 * n2 - .5 * brk)
        if not ev:
            continue
        mv = sum(e["move"] for e in held) / len(held) if held else 0
        age = len(b) - 1 - ev[-1]["i"]
        h60 = sum(abs(p / c - 1) <= w for p in hp)
        rf = sorted({n for n, p in ref if lo <= p <= hi} | ({"整數關卡"} if int(hi // 1000) > int(lo // 1000) else set()))
        parts = [round(40 * min(1, eff / 4)), round(20 * min(1, mv / (3 * atr))), round(15 * .5 ** (age / 40)),
                 15 if h60 >= 2 else 8 if h60 else 0, min(10, 5 * len(rf))]
        inside = sum(lo <= x[4] <= hi for x in b[-30:])
        out.append(dict(p=round(c), lo=round(lo), hi=round(hi), side=side, sc=sum(parts), parts=parts, held=n1, flip=n2,
                        brk=brk, fake=sum(e["fake"] for e in ev), n=len(ev), last=b[ev[-1]["i"]][0], ref=rf, h60=h60,
                        chop=inside >= 5, dist=round((c / close - 1) * 100, 1),
                        t=[[b[e["i"]][0], e["side"], 1 if e["held"] else 0 if e["held"] is False else -1] for e in ev]))
    out.sort(key=lambda z: -z["p"])
    return dict(date=last, close=close, atr=round(atr * 100, 2), w=round(w * 100, 2), z=out)


def pack(days, nd=135, nh=140):
    """給彙整頁：共用 K 線（日 K 附月線、季線；60 分 K）＋每一天盤前的支撐壓力（只用到前一個交易日收盤）"""
    D, H = load()
    if len(D) < 60:
        return None, {}
    c = [r[4] for r in D]
    ma = lambda i, n: round(sum(c[i - n + 1:i + 1]) / n) if i + 1 >= n else None  # noqa: E731
    k = dict(d=[[*D[i], ma(i, 20), ma(i, 60)] for i in range(max(0, len(D) - nd), len(D))], h=H[-nh:])
    lv = {}
    for d in days:
        prev = [x[0] for x in D if x[0] < d]   # 盤前看的是前一個交易日收盤後算好的結果，當天收盤後也不變
        r = calc(D, H, prev[-1]) if prev else None
        if r:
            up = [z for z in r["z"] if z["side"] == "R"][-4:]
            dn = [z for z in r["z"] if z["side"] == "S"][:4]
            r["z"] = up + [z for z in r["z"] if z["side"] == "M"] + dn
            for z in r["z"]:
                for x in ("parts", "sc", "h60", "n"):   # 分數驗證後沒有預測力，不放到頁面
                    z.pop(x, None)
            lv[d] = r
    return k, lv


def verify(D, H):
    """每天收盤先算好區間，看隔天「新的一波」碰到（前 3 天沒碰過）後，5 個交易日內收盤有沒有穿過去。
    回傳 [(日期, 側, 分數, 最近一次穿過後連續守住幾次, 有沒有守住)]"""
    rows = []
    for t in range(LOOK, len(D) - 5):
        for z in calc(D[:t + 1], H, D[t][0])["z"]:
            if z["side"] == "M":
                continue
            S = z["side"] == "S"
            hit = lambda x: x[3] <= z["hi"] if S else x[2] >= z["lo"]  # noqa: E731
            if not hit(D[t + 1]) or any(hit(x) for x in D[t - 2:t + 1]):
                continue
            k = 0
            for e in reversed(z["t"]):
                if e[2] == 1:
                    k += 1
                elif e[2] == 0:
                    break
            held = not any((x[4] < z["lo"] if S else x[4] > z["hi"]) for x in D[t + 1:t + 6])
            rows.append((D[t + 1][0], z["side"], z["sc"], k, held))
    return rows


if __name__ == "__main__":
    D, H = load()
    if "--verify" in sys.argv:
        R = verify(D, H)
        f = lambda x: f"{sum(r[4] for r in x)}/{len(x)}={sum(r[4] for r in x) / max(1, len(x)):.0%}"  # noqa: E731
        print(R[0][0], R[-1][0], "全部", f(R))
        print("分數", [(a, f([r for r in R if a <= r[2] < c])) for a, c in ((0, 40), (40, 70), (70, 101))])
        print("連續守住次數", [(k, f([r for r in R if min(r[3], 3) == k])) for k in range(4)])
    else:
        for z in calc(D, H)["z"]:
            print({k: v for k, v in z.items() if k != "t"})
