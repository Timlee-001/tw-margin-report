"""
追漲停隔日沖回測（盤中碰到漲停就買，隔天開盤賣；打開時用各種停損價出場）

一、5 分鐘線（Yahoo，最近約 60 天）：分辨「先碰漲停還是先跌」，比較各停損價與分批停損
二、2022～2026 日線（Yahoo）：只看「不停損、隔天開盤賣」各年份是否一致

條件：漲停價 ≥ 10 元、前 20 日均量 ≥ 1,000 張；排除整天鎖死（買不到）、訊號日或隔天除權息。
成本：隔日賣 0.585%；當天停損（當沖稅減半）0.435%。
用法：python limitbt.py（下載＋計算）／python limitbt.py --calc（只用已存的 5 分鐘線重算）
輸出：reports/limitbt/（result.json、events.csv、last_run.txt）、data/limitbt/bars5m.json.gz
"""
import collections, csv, datetime as dt, gzip, json, pathlib, statistics as st, sys, time

ROOT = pathlib.Path(__file__).resolve().parent
OUT = ROOT / "reports" / "limitbt"
BARS = ROOT / "data" / "limitbt" / "bars5m.json.gz"
HOLD, DAY = 0.585, 0.435
STOPS = ["1tick", 1, 2, 3, 4, 5, 7]
LADDERS = {"L123": (1, 2, 3), "L135": (1, 3, 5), "L247": (2, 4, 7)}
EPS = 1e-6


def now_tw():
    return dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=8)


# ---------- 價格檔位（以「分」為單位，避免小數誤差） ----------
def tick(x):
    return 1 if x < 1000 else 5 if x < 5000 else 10 if x < 10000 else 50 if x < 50000 else 100 if x < 100000 else 500


def limit_up(ref):
    x = round(ref * 100) * 11 // 10
    return (x - x % tick(x)) / 100


def down1(p):
    x = round(p * 100)
    return (x - tick(x - 1)) / 100


def floor_tick(p):
    x = int(round(p * 100, 4))
    return (x - x % tick(x)) / 100


def stop_price(L, s):
    return down1(L) if s == "1tick" else floor_tick(L * (1 - s / 100))


# ---------- 事件（用 repo 內的未還原日線） ----------
def load_margin():
    files = sorted((ROOT / "data" / "margin").glob("*.csv"))
    S, info = collections.defaultdict(dict), {}
    for k, f in enumerate(files):
        for r in csv.DictReader(f.open(encoding="utf-8-sig")):
            c = r["代號"].strip()
            if not (len(c) == 4 and c.isdigit() and c[0] != "0"):
                continue
            info[c] = (r["市場"], r["名稱"])
            try:
                o, h, l, cl, v = [float(r[x]) for x in ("開盤", "最高", "最低", "收盤", "成交張數")]
            except ValueError:
                continue
            if cl <= 0 or v <= 0:
                continue
            try:
                ref = round(cl - float(r["漲跌"].replace(",", "")), 2)
            except ValueError:
                ref = None          # 除權息日
            S[c][k] = (o, h, l, cl, v, ref)
    return [f.stem for f in files], S, info


def find_events(days, S):
    ev = []
    for c, x in S.items():
        for k, (o, h, l, cl, v, ref) in x.items():
            if not ref or ref <= 0 or k + 1 not in x or x[k + 1][5] is None:
                continue
            L = limit_up(ref)
            if L < 10 or abs(h - L) > EPS:
                continue
            pv = [x[j][4] for j in range(k - 20, k) if j in x]
            if len(pv) < 18 or sum(pv) / 20 < 1000 or l >= L - EPS:
                continue
            ev.append(dict(d=days[k], c=c, L=L, o=o, l=l, cl=cl, no=x[k + 1][0],
                           nx=(x[k + 1][0] / L - 1) * 100, lock=cl >= L - EPS))
    return sorted(ev, key=lambda e: (e["d"], e["c"]))


# ---------- 5 分鐘線 ----------
def fetch_5m(ev, info):
    import yfinance as yf
    import pandas as pd
    cut = (now_tw() - dt.timedelta(days=95)).strftime("%Y%m%d")
    need = collections.defaultdict(set)
    for e in ev:
        if e["d"] >= cut:
            need[e["c"]].add(e["d"])
    codes, bars = sorted(need), {}
    for k in range(0, len(codes), 40):
        part = codes[k:k + 40]
        tk = {c: c + (".TW" if info[c][0] == "市" else ".TWO") for c in part}
        df = None
        for _ in range(3):
            try:
                df = yf.download(list(tk.values()), period="60d", interval="5m", auto_adjust=False,
                                 group_by="ticker", threads=True, progress=False)
                if len(df):
                    break
            except Exception as ex:
                print("retry", k, ex)
            time.sleep(8)
        if df is None or not len(df):
            continue
        idx = df.index.tz_localize("UTC") if df.index.tz is None else df.index
        df.index = idx.tz_convert("Asia/Taipei")
        for c in part:
            try:
                d = df[tk[c]].dropna(subset=["Open", "High", "Low", "Close"])
            except KeyError:
                continue
            for t, o, h, l, cl in zip(d.index, d["Open"], d["High"], d["Low"], d["Close"]):
                day = t.strftime("%Y%m%d")
                if day in need[c]:
                    bars.setdefault(f"{day}_{c}", []).append(
                        [t.strftime("%H:%M")] + [round(float(z), 2) for z in (o, h, l, cl)])
        print(f"5m {min(k + 40, len(codes))}/{len(codes)} events={len(bars)}", flush=True)
        time.sleep(1)
    BARS.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(BARS, "wt") as f:
        json.dump(bars, f)
    return bars


def path(e, b):
    """找第一根碰到漲停的 K 棒；回傳 None 表示 5 分鐘線看不到碰漲停"""
    L = e["L"]
    t = next((i for i, x in enumerate(b) if x[2] >= L - EPS), None)
    if t is None:
        return None
    first = b[t]
    at_open = first[1] >= L - EPS                       # 這根一開始就在漲停 → 最低價一定在之後
    lo_sure = first[3] if at_open else first[4]         # 確定在碰漲停之後的最低
    return dict(t=first[0], first_sure=lo_sure, first_low=first[3], rest=b[t + 1:])


def stop_ret(e, p, s, mode, slip=0):
    """回傳（報酬%，是否停損）。mode：opt 碰漲停那根只看確定在之後的價；pes 那根最低價也算在之後"""
    hold = e["nx"] - HOLD
    if s is None:
        return hold, False
    L, sp = e["L"], stop_price(e["L"], s)
    fill = None
    if (p["first_sure"] if mode == "opt" else p["first_low"]) <= sp + EPS:
        fill = sp
    else:
        for _, o, h, l, c in p["rest"]:
            if l <= sp + EPS:
                fill = min(sp, o)                       # 開在停損價下面 → 用那個更差的價
                break
        else:
            if e["cl"] <= sp + EPS:                     # 13:30 收盤集合競價
                fill = e["cl"]
    if fill is None:
        return hold, False
    for _ in range(slip):
        fill = down1(fill)
    return (fill / L - 1) * 100 - DAY, True


def opened(e, p):
    """碰漲停之後確定曾低於漲停價"""
    return p["first_sure"] < e["L"] - EPS or any(x[3] < e["L"] - EPS for x in p["rest"]) or not e["lock"]


def stat(x, trig=None):
    if not x:
        return dict(n=0)
    w = [a for a in x if a > 0]; z = [a for a in x if a <= 0]
    r = dict(n=len(x), ev=round(st.mean(x), 2), med=round(st.median(x), 2), win=round(100 * len(w) / len(x), 1),
             aw=round(st.mean(w), 2) if w else None, al=round(st.mean(z), 2) if z else None, worst=round(min(x), 1))
    if trig is not None:
        r["trig"] = round(100 * sum(trig) / len(trig), 1)
    return r


def table(E):
    out = {}
    for mode in ("opt", "pes"):
        for slip in (0, 2):
            row = {}
            for s in [None] + STOPS:
                R = [stop_ret(e, p, s, mode, slip) for e, p in E]
                row[str(s)] = stat([r[0] for r in R], [r[1] for r in R])
            for k, lv in LADDERS.items():
                row[k] = stat([st.mean(stop_ret(e, p, s, mode, slip)[0] for s in lv) for e, p in E])
            out[f"{mode}_slip{slip}"] = row
    return out


# ---------- 2022～2026 日線 ----------
def fetch_daily(info):
    import yfinance as yf
    codes, data = sorted(info), {}
    for k in range(0, len(codes), 150):
        part = codes[k:k + 150]
        tk = {c: c + (".TW" if info[c][0] == "市" else ".TWO") for c in part}
        df = None
        for _ in range(3):
            try:
                df = yf.download(list(tk.values()), start="2021-11-01", auto_adjust=False, group_by="ticker",
                                 threads=True, progress=False)
                if len(df):
                    break
            except Exception as ex:
                print("retry", k, ex)
            time.sleep(10)
        if df is None or not len(df):
            continue
        for c in part:
            try:
                d = df[tk[c]].dropna(subset=["Open", "High", "Low", "Close", "Adj Close"])
            except KeyError:
                continue
            d = d[(d["Volume"] > 0) & (d["Close"] > 0)]
            data[c] = [(t.strftime("%Y%m%d"), round(float(o), 2), round(float(h), 2), round(float(l), 2),
                        round(float(cl), 2), float(v) / 1000, float(a) / float(cl))
                       for t, o, h, l, cl, v, a in zip(d.index, d["Open"], d["High"], d["Low"], d["Close"], d["Volume"], d["Adj Close"])]
        print(f"daily {min(k + 150, len(codes))}/{len(codes)}", flush=True)
        time.sleep(1)
    return data


def daily_years(data):
    yr, skip = collections.defaultdict(list), collections.Counter()
    for c, x in data.items():
        for i in range(21, len(x) - 1):
            d, o, h, l, cl, v, f = x[i]
            if d < "20220101" or h / x[i - 1][4] < 1.085:
                continue
            if abs(f / x[i - 1][6] - 1) > 5e-4 or abs(x[i + 1][6] / f - 1) > 5e-4:
                skip["除權息"] += 1; continue
            L = limit_up(x[i - 1][4])
            if abs(h - L) > 0.011:
                skip["不等於漲停價"] += 1; continue
            if L < 10 or sum(y[5] for y in x[i - 20:i]) / 20 < 1000 or l >= L - 0.011:
                continue
            yr[d[:4]].append(((x[i + 1][1] / L - 1) * 100 - HOLD, cl >= L - 0.011))
    out = {}
    for y in sorted(yr) + ["全部"]:
        E = yr[y] if y in yr else [a for v in yr.values() for a in v]
        out[y] = dict(all=stat([a for a, _ in E]), lock=stat([a for a, k in E if k]), open=stat([a for a, k in E if not k]))
    return out, dict(skip)


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    status = "OK"
    try:
        days, S, info = load_margin()
        ev = find_events(days, S)
        calc = "--calc" in sys.argv
        bars = json.load(gzip.open(BARS, "rt")) if calc else fetch_5m(ev, info)
        E, miss = [], collections.Counter()
        first = min(k[:8] for k in bars) if bars else "99999999"
        for e in ev:
            if e["d"] < first:
                continue
            b = bars.get(f"{e['d']}_{e['c']}")
            if not b:
                miss["沒有5分鐘線"] += 1; continue
            p = path(e, b)
            if p is None:
                miss["5分鐘線沒碰到漲停"] += 1; continue
            E.append((e, p))
        op = [(e, p) for e, p in E if opened(e, p)]
        relock = [(e, p) for e, p in op if e["lock"]]
        rest = [x for x in E if x not in op] if len(E) < 5000 else []
        old = json.loads((OUT / "result.json").read_text()) if calc and (OUT / "result.json").exists() else {}
        res = dict(updated=now_tw().strftime("%Y-%m-%d %H:%M"), first=min((e["d"] for e, _ in E), default=None),
                   last=max((e["d"] for e, _ in E), default=None), n=len(E), missing=dict(miss),
                   groups=dict(never_open=len(rest), relock=len(relock), open_end=len(op) - len(relock)),
                   all=table(E), opened=table(op), never_open=stat([e["nx"] - HOLD for e, _ in rest]),
                   relock=table(relock), open_end=table([x for x in op if not x[0]["lock"]]))
        bym = collections.defaultdict(list)
        for x in E:
            bym[x[0]["d"][:6]].append(x)
        res["by_month"] = {m: {k: (v["n"], v["ev"]) for k, v in table(X)["opt_slip0"].items()} for m, X in sorted(bym.items())}
        with (OUT / "events.csv").open("w", newline="", encoding="utf-8-sig") as f:
            w = csv.writer(f); w.writerow(["日期", "代號", "名稱", "漲停價", "首次碰漲停", "曾打開", "收盤鎖住", "隔日開盤", "不停損%"] + [f"停損{s}%" for s in STOPS])
            for e, p in E:
                w.writerow([e["d"], e["c"], info[e["c"]][1], e["L"], p["t"], int(opened(e, p)), int(e["lock"]), e["no"], round(e["nx"] - HOLD, 2)]
                           + [round(stop_ret(e, p, s, "opt")[0], 2) for s in STOPS])
        if calc:
            res["daily"], res["daily_skip"] = old.get("daily"), old.get("daily_skip")
        else:
            res["daily"], res["daily_skip"] = daily_years(fetch_daily(info))
        (OUT / "result.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    except Exception as ex:
        import traceback; traceback.print_exc()
        status = f"ERROR {type(ex).__name__}: {ex}"
    (OUT / "last_run.txt").write_text(f"{now_tw():%Y-%m-%d %H:%M}\n{status}\n", encoding="utf-8")
    print(status)


if __name__ == "__main__":
    main()
