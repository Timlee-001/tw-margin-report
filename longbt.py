"""
長期策略回測（2022～2026，一次性）

用 Yahoo Finance 日線（含還原權息）重跑「每日盤勢彙整 → 回測」頁面上的策略：
  ① 強勢漲停隔日沖：前 20 日漲 ≥ 門檻＋當天漲停 → 收盤買、隔天開盤賣（另算「開盤鎖漲停就抱、打開就賣」）
  ②③④ 爆量開口＋漲停＋市值 < 100 億 → 收盤買，三種出場
報酬用還原權息價格計算；漲停用還原後的漲幅（≈ 對參考價的漲幅）判斷；股價 ≥ 10 元用原始收盤價。
市值＝原始收盤價 × 目前發行張數（歷史股本取不到，只是估計）。
每筆扣手續費＋證交稅 0.585%；同一檔股票出場後才找下一次訊號。

用法：
  python longbt.py               # GitHub Actions：下載 Yahoo 日線後回測
  python longbt.py --local       # 本機測試：改用 data/margin 的歷史資料（不連網）
輸出：reports/longbt/result.json、summary.md、last_run.txt
"""
import csv, json, math, pathlib, sys, time, datetime as dt, statistics as st

ROOT = pathlib.Path(__file__).resolve().parent
OUT = ROOT / "reports" / "longbt"
COST = 0.585
START = "2021-10-01"     # 多抓幾個月給 20 日均線、前 20 日漲幅暖身；交易從 2022 年起算
TRADE_FROM = "20220101"
if "--local" in __import__("sys").argv: TRADE_FROM = "20260601"


def now_tw():
    return dt.datetime.utcnow() + dt.timedelta(hours=8)


def stock_list():
    """最新一天的 data/margin CSV：代號、市場、名稱、發行張數（只取 4 碼個股）"""
    f = sorted((ROOT / "data" / "margin").glob("*.csv"))[-1]
    out = {}
    for r in csv.DictReader(f.open(encoding="utf-8-sig")):
        c = r["代號"].strip()
        if len(c) == 4 and c.isdigit() and c[0] != "0":
            try:
                sh = float(r["發行張數"])
            except Exception:
                sh = None
            out[c] = dict(mkt=r["市場"], name=r["名稱"], sh=sh)
    return out


def load_yahoo(stocks):
    import yfinance as yf
    import pandas as pd
    data = {}
    codes = list(stocks)
    tick = {c: c + (".TW" if stocks[c]["mkt"] == "市" else ".TWO") for c in codes}
    end = (now_tw() + dt.timedelta(days=1)).strftime("%Y-%m-%d")
    for k in range(0, len(codes), 150):
        part = codes[k:k + 150]
        for attempt in range(3):
            try:
                df = yf.download([tick[c] for c in part], start=START, end=end, auto_adjust=False,
                                 group_by="ticker", threads=True, progress=False)
                break
            except Exception as e:
                print("download retry", k, e); time.sleep(10)
        else:
            continue
        for c in part:
            t = tick[c]
            try:
                d = df[t] if isinstance(df.columns, pd.MultiIndex) else df
            except KeyError:
                continue
            d = d.dropna(subset=["Open", "High", "Low", "Close", "Adj Close", "Volume"])
            d = d[(d["Volume"] > 0) & (d["Close"] > 0)]
            if len(d) < 60:
                continue
            f = (d["Adj Close"] / d["Close"]).values
            data[c] = dict(
                d=[x.strftime("%Y%m%d") for x in d.index],
                o=(d["Open"].values * f).tolist(), h=(d["High"].values * f).tolist(), l=(d["Low"].values * f).tolist(),
                c=d["Adj Close"].values.tolist(), raw=d["Close"].values.tolist(), v=(d["Volume"].values / 1000.0).tolist())
        print(f"downloaded {min(k + 150, len(codes))}/{len(codes)}  ok={len(data)}", flush=True)
        time.sleep(1)
    return data


def load_local():
    data = {}
    for p in sorted((ROOT / "data" / "margin").glob("*.csv")):
        for r in csv.DictReader(p.open(encoding="utf-8-sig")):
            c = r["代號"]
            try:
                C, O, H, L, V = (float(r[k]) for k in ("收盤", "開盤", "最高", "最低", "成交張數"))
            except Exception:
                continue
            if C <= 0 or V <= 0:
                continue
            x = data.setdefault(c, dict(d=[], o=[], h=[], l=[], c=[], raw=[], v=[]))
            x["d"].append(p.stem); x["o"].append(O); x["h"].append(H); x["l"].append(L)
            x["c"].append(C); x["raw"].append(C); x["v"].append(V)
    return data


def prep(x):
    n = len(x["c"]); c = x["c"]; v = x["v"]
    ma = [None] * n; up = [None] * n; dn = [None] * n; av20 = [None] * n
    for i in range(19, n):
        w = c[i - 19:i + 1]; m = sum(w) / 20
        sd = math.sqrt(sum((y - m) ** 2 for y in w) / 20)
        ma[i], up[i], dn[i], av20[i] = m, m + 2 * sd, m - 2 * sd, sum(v[i - 19:i + 1]) / 20
    x.update(n=n, ma=ma, up=up, dn=dn, av20=av20)


def is_lim(x, i):
    return x["c"][i] / x["c"][i - 1] - 1 >= 0.095


# ---------- 出場規則（回傳 (報酬, 出場那天的 index)）----------
def ex_next_open(x, i):
    return (x["o"][i + 1] / x["c"][i] - 1, i + 1) if i + 1 < x["n"] else None


def ex_lock(x, i):
    """開盤鎖漲停（開盤、收盤都 ≥ 漲停）就續抱；第一個不是整天鎖住的日子用開盤價賣"""
    o, c = x["o"], x["c"]; E = c[i]; j = i + 1
    while j < x["n"]:
        if o[j] / c[j - 1] - 1 >= 0.095 and c[j] / c[j - 1] - 1 >= 0.095:
            j += 1; continue
        return (o[j] / E - 1, j)
    return None


def ex_tp_sl(x, i, tp, sl, maxd=30):
    o, h, l, c = x["o"], x["h"], x["l"], x["c"]; E = c[i]
    if i + maxd >= x["n"]:
        return None
    for j in range(i + 1, i + 1 + maxd):
        if o[j] <= E * (1 - sl): return (o[j] / E - 1, j)
        if o[j] >= E * (1 + tp): return (o[j] / E - 1, j)
        if l[j] <= E * (1 - sl): return (-sl, j)          # 同一天兩邊都碰到：保守算停損
        if h[j] >= E * (1 + tp): return (tp, j)
    return (c[i + maxd] / E - 1, i + maxd)


def ex_split(x, i, sl=0.03, half=0.10, tp=0.20, lock=0.07, maxd=30):
    """−3% 停損；+10% 先賣一半，剩下 +20% 賣、跌回 +7% 也賣"""
    o, h, l, c = x["o"], x["h"], x["l"], x["c"]; E = c[i]
    if i + maxd >= x["n"]:
        return None
    sold = False; got = 0.0; stop = E * (1 - sl)
    for j in range(i + 1, i + 1 + maxd):
        if o[j] <= stop:
            r = o[j] / E - 1; return ((got + .5 * r) if sold else r, j)
        if sold and o[j] >= E * (1 + tp): return (got + .5 * (o[j] / E - 1), j)
        if not sold and o[j] >= E * (1 + half):
            sold = True; got = .5 * (o[j] / E - 1); stop = E * (1 + lock)
            if o[j] >= E * (1 + tp): return (got + .5 * (o[j] / E - 1), j)
        if not sold and h[j] >= E * (1 + half):
            sold = True; got = .5 * half; stop = E * (1 + lock)
            if h[j] >= E * (1 + tp): return (got + .5 * tp, j)
            if c[j] <= stop: return (got + .5 * (stop / E - 1), j)
            continue
        if l[j] <= stop:
            r = stop / E - 1; return ((got + .5 * r) if sold else r, j)
        if sold and h[j] >= E * (1 + tp): return (got + .5 * tp, j)
    r = c[i + maxd] / E - 1
    return ((got + .5 * r) if sold else r, i + maxd)


# ---------- 訊號 ----------
def sig_strong(x, i, th):
    if i < 21 or x["av20"][i] is None: return False
    return (x["av20"][i] >= 1000 and x["raw"][i] >= 10 and is_lim(x, i)
            and x["c"][i - 1] / x["c"][i - 21] - 1 >= th)


def sig_boll(x, i, sh):
    if i < 21 or x["up"][i - 1] is None: return False
    c, v = x["c"], x["v"]
    if not (x["h"][i] >= x["up"][i] and x["up"][i] > x["up"][i - 1] and x["dn"][i] < x["dn"][i - 1]
            and x["ma"][i] > x["ma"][i - 1] and x["av20"][i] >= 1000 and x["raw"][i] >= 10
            and c[i] / c[i - 1] - 1 > 0.05 and v[i] >= 1.5 * sum(v[i - 5:i]) / 5 and is_lim(x, i)):
        return False
    return sh is not None and x["raw"][i] * sh / 1e5 < 100


def run(data, stocks, sig, ex):
    trades = []
    for code, x in data.items():
        i = 21; sh = stocks.get(code, {}).get("sh")
        while i < x["n"] - 1:
            if x["d"][i] < TRADE_FROM or not sig(x, i, sh):
                i += 1; continue
            r = ex(x, i)
            if r is None:
                break
            trades.append((x["d"][i], code, r[0] * 100 - COST, r[1] - i))
            i = r[1] + 1
    return trades


def summarize(trades):
    if not trades:
        return dict(n=0)
    x = [t[2] for t in trades]
    yr, mon, day = {}, {}, {}
    for d, _, r, _ in trades:
        yr.setdefault(d[:4], []).append(r); mon.setdefault(d[:6], []).append(r); day.setdefault(d, []).append(r)
    mx = cur = 0
    for _, _, r, _ in sorted(trades):
        cur = cur + 1 if r < 0 else 0; mx = max(mx, cur)
    tot = sum(x)
    top5 = sum(sorted((sum(v) for v in day.values()), reverse=True)[:5])
    w = [r for r in x if r > 0]; L = [r for r in x if r <= 0]
    return dict(
        n=len(x), win=round(len(w) / len(x) * 100, 1), ev=round(st.mean(x), 2), median=round(st.median(x), 2),
        avg_win=round(st.mean(w), 2) if w else None, avg_loss=round(st.mean(L), 2) if L else None,
        hold=round(st.mean(t[3] for t in trades), 1), max_lose_streak=mx,
        months_pos=sum(st.mean(v) > 0 for v in mon.values()), months=len(mon),
        top5_share=round(top5 / tot * 100) if tot > 0 else None,
        by_year={y: dict(n=len(v), ev=round(st.mean(v), 2), win=round(sum(r > 0 for r in v) / len(v) * 100))
                 for y, v in sorted(yr.items())},
        first=min(t[0] for t in trades), last=max(t[0] for t in trades))


def main():
    local = "--local" in sys.argv
    OUT.mkdir(parents=True, exist_ok=True)
    t0 = now_tw()
    try:
        stocks = stock_list()
        data = load_local() if local else load_yahoo(stocks)
        for x in data.values():
            prep(x)
        days = sorted({d for x in data.values() for d in x["d"]})
        res = dict(updated=t0.strftime("%Y-%m-%d %H:%M"), source="local data/margin" if local else "Yahoo Finance 日線（還原權息）",
                   stocks=len(data), from_=days[0], to=days[-1], trade_from=TRADE_FROM, cost=COST, strategies={}, thresholds=[])
        S = res["strategies"]
        S["s1"] = summarize(run(data, stocks, lambda x, i, sh: sig_strong(x, i, 0.20), ex_next_open))
        S["s1_lock"] = summarize(run(data, stocks, lambda x, i, sh: sig_strong(x, i, 0.20), ex_lock))
        S["s2"] = summarize(run(data, stocks, sig_boll, ex_split))
        S["s3"] = summarize(run(data, stocks, sig_boll, lambda x, i: ex_tp_sl(x, i, 0.15, 0.05)))
        S["s4"] = summarize(run(data, stocks, sig_boll, lambda x, i: ex_tp_sl(x, i, 0.07, 0.03)))
        for th in range(10, 55, 5):
            s = summarize(run(data, stocks, lambda x, i, sh, th=th: sig_strong(x, i, th / 100), ex_next_open))
            res["thresholds"].append(dict(th=th, n=s.get("n"), ev=s.get("ev"), win=s.get("win")))
        (OUT / "result.json").write_text(json.dumps(res, ensure_ascii=False, indent=1, default=lambda o: o.item() if hasattr(o, "item") else str(o)), encoding="utf-8")
        lines = [f"# 長期策略回測 {res['updated']}", f"資料：{res['source']}，{res['stocks']} 檔，{res['from_']}～{res['to']}（交易從 {TRADE_FROM}）", ""]
        for k, s in S.items():
            lines.append(f"- {k}: n={s.get('n')} 勝率{s.get('win')}% 期望{s.get('ev')}% 中位{s.get('median')}% 連虧{s.get('max_lose_streak')} 正月{s.get('months_pos')}/{s.get('months')} 最賺5天占{s.get('top5_share')}%")
            for y, b in (s.get("by_year") or {}).items():
                lines.append(f"    {y}: n={b['n']} 期望{b['ev']}% 勝率{b['win']}%")
        lines.append("")
        lines += [f"- 門檻 ≥{t['th']}%: n={t['n']} 期望{t['ev']}% 勝率{t['win']}%" for t in res["thresholds"]]
        (OUT / "summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
        status = "OK"
        print("\n".join(lines))
    except Exception as e:
        import traceback; traceback.print_exc()
        status = f"ERROR {type(e).__name__}: {e}"
    (OUT / "last_run.txt").write_text(f"{now_tw().strftime('%Y-%m-%d %H:%M')}\n{status}\n", encoding="utf-8")


if __name__ == "__main__":
    main()
