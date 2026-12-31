"""每日盤勢彙整頁的資料檔

把最近 5 個交易日的「爆量上漲股」「爆量下跌股」「融資增幅／減幅排行」「盤前新聞整理」，
以及最近 5 週的「集保大戶週報」整理成一個 data.json，
給 Claude 網頁（每日盤勢彙整）讀取。只讀 repository 裡已經存好的檔案，不連網。

用法：python dashboard/build.py [輸出路徑，預設 dashboard/data.json] [--watch 2330,3529,...]
      同一個資料夾會一起產生 kline.json（K 線），兩個檔都要發布到網頁
      --watch：使用者的自選股代號，保證收錄它們的 K 線資料
"""
import csv
import datetime as dt
import json
import os
import pathlib
import re
import sys
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import strong  # noqa: E402
import boll  # noqa: E402
import bsel  # noqa: E402
import squeeze  # noqa: E402
import themes  # noqa: E402
import highyield  # noqa: E402
import etf981  # noqa: E402
import abn as abnmod  # noqa: E402
import redpack  # noqa: E402
import flip  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parent.parent
REP = ROOT / "reports"
KEEP = 5
TZ = dt.timezone(dt.timedelta(hours=8))


def r1(x, n=2):
    try:
        x = float(x)
        return round(x, n) if x == x else None
    except (TypeError, ValueError):
        return None


def quotes(D):
    """data/margin/D.csv → {代號: (收盤, 漲跌幅%, 成交張數, 市場)}"""
    p = ROOT / "data" / "margin" / f"{D}.csv"
    out = {}
    if not p.exists():
        return out
    with open(p, encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            try:
                c, chg = float(r["收盤"]), float(str(r["漲跌"]).replace("+", "") or 0)
                out[r["代號"]] = (c, round(chg / (c - chg) * 100, 2) if c - chg else None,
                                  int(float(r["成交張數"] or 0)), r["市場"])
            except (ValueError, KeyError, ZeroDivisionError):
                pass
    return out


SURGE_PCT, SURGE_VOL, SURGE_RATIO, PRICE_MAX = 5.0, 1500, 1.5, 500  # 與 report.py 爆量上漲股相同條件
FALL_VOL = 3000  # 爆量下跌股的成交門檻（張），和上漲股分開設定
STOCK = re.compile(r"^[1-9]\d{3}$")


def csv_rows(D):
    p = ROOT / "data" / "margin" / f"{D}.csv"
    out = {}
    if not p.exists():
        return out
    with open(p, encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            if STOCK.match(r.get("代號", "")):
                out[r["代號"]] = r
    return out


def fnum(x):
    try:
        v = float(str(x).replace(",", "").replace("+", ""))
        return v if v == v else None
    except (TypeError, ValueError):
        return None


def rises(D):
    """爆量上漲股（下午版）：晚上的融資日報還沒產生時，先用 data/margin 的收盤行情算（條件與 report.py 相同）"""
    return falls(D, up=True)


def falls(D, up=False):
    """爆量下跌股：跌幅 > 5%、成交 > 3,000 張、成交量 ≥ 前 5 個交易日均量 1.5 倍、收盤 < 500 元（由 data/margin 的 CSV 計算）"""
    all_d = sorted(p.stem for p in (ROOT / "data" / "margin").glob("2*.csv"))
    if D not in all_d:
        return None
    prev = all_d[:all_d.index(D)][-5:]
    if len(prev) < 5:
        return None
    today, pv = csv_rows(D), [csv_rows(x) for x in prev]
    out = []
    for c, r in today.items():
        close, diff, vol = fnum(r.get("收盤")), fnum(r.get("漲跌")), fnum(r.get("成交張數"))
        vs = [fnum(x[c]["成交張數"]) for x in pv if c in x]
        if close is None or diff is None or not vol or len(vs) < 5 or None in vs:
            continue
        avg, base = sum(vs) / 5, close - diff
        if avg <= 0 or base <= 0:
            continue
        pct = diff / base * 100
        if (pct > SURGE_PCT if up else pct < -SURGE_PCT) and vol > (SURGE_VOL if up else FALL_VOL) and vol >= SURGE_RATIO * avg and close < PRICE_MAX:
            mb = fnum(r.get("融資增減幅%"))
            fl = []
            if mb is not None and mb >= 5:
                fl.append("跌但融資大增")
            elif mb is not None and mb > 0:
                fl.append("跌但融資增")
            if mb is not None and mb <= -5:
                fl.append("融資大減")
            out.append(dict(code=c, name=r["名稱"], mkt=r.get("市場", ""), close=close, pct=round(pct, 2),
                            vol=round(vol), ratio=round(vol / avg, 1), amt=r1(r.get("成交值(億)")),
                            md=int(fnum(r.get("融資增減"))) if fnum(r.get("融資增減")) is not None else None, mbal=r1(mb, 1), mpct=r1(fnum(r.get("融資佔股本%"))),
                            flags=fl))
    return sorted(out, key=lambda x: -x["ratio"])


_HL = {}


def hl(D):
    """某日全市場 {代號: (最高, 最低, 收盤)}"""
    if D not in _HL:
        out = {}
        for c, r in csv_rows(D).items():
            h, l, cl = fnum(r.get("最高")), fnum(r.get("最低")), fnum(r.get("收盤"))
            if cl:
                out[c] = (h or cl, l or cl, cl)
        _HL[D] = out
    return _HL[D]


def position(code, D, n, all_d):
    """位階：今天收盤在最近 n 個交易日（含今天）最高～最低區間的位置，0%＝區間最低、100%＝區間最高"""
    if D not in all_d:
        return None
    win = all_d[max(0, all_d.index(D) - n + 1):all_d.index(D) + 1]
    pts = [hl(x)[code] for x in win if code in hl(x)]
    if len(win) < n or len(pts) < n * 0.9:
        return None  # 歷史資料不足
    hi, lo, cl = max(p[0] for p in pts), min(p[1] for p in pts), hl(D)[code][2]
    return round((cl - lo) / (hi - lo) * 100) if hi > lo else 50


def bias(code, D, n, all_d):
    """乖離率：(收盤 − n 日均價) ÷ n 日均價 × 100；n＝20 為月線乖離"""
    if D not in all_d:
        return None
    win = all_d[max(0, all_d.index(D) - n + 1):all_d.index(D) + 1]
    cl = [hl(x)[code][2] for x in win if code in hl(x)]
    if len(win) < n or len(cl) < n:
        return None
    ma = sum(cl) / n
    return round((hl(D)[code][2] - ma) / ma * 100, 1) if ma else None


BIAS_VOL, BIAS_PRICE, BIAS_TOP = 3000, 500, 20


def bias_rank(D, all_d):
    """月線乖離排行：最近 5 日（含當天）平均成交 > 3,000 張、收盤 < 500 元的個股，正乖離、負乖離各前 20"""
    if D not in all_d or all_d.index(D) < 19:
        return None, None
    i = all_d.index(D)
    last5 = [csv_rows(x) for x in all_d[i - 4:i + 1]]
    rows = []
    for c, r in csv_rows(D).items():
        close, diff = fnum(r.get("收盤")), fnum(r.get("漲跌"))
        vs = [fnum(x[c]["成交張數"]) for x in last5 if c in x]
        if not close or close >= BIAS_PRICE or len(vs) < 5 or None in vs or sum(vs) / 5 <= BIAS_VOL:
            continue
        b = bias(c, D, 20, all_d)
        if b is None:
            continue
        base = close - (diff or 0)
        rows.append(dict(code=c, name=r["名稱"], mkt=r.get("市場", ""), close=close,
                         pct=round((diff or 0) / base * 100, 2) if base else None,
                         vol5=round(sum(vs) / 5), b20=b, b60=bias(c, D, 60, all_d),
                         mbal=r1(fnum(r.get("融資增減幅%")), 1), mpct=r1(fnum(r.get("融資佔股本%")))))
    pos_ = sorted([x for x in rows if x["b20"] > 0], key=lambda x: -x["b20"])[:BIAS_TOP]
    neg_ = sorted([x for x in rows if x["b20"] < 0], key=lambda x: x["b20"])[:BIAS_TOP]
    return pos_, neg_


def lim_trust(D, all_d):
    """多空分區用：漲停／跌停（漲跌幅 ≥ 9.5%）、投信買賣超前 20（買賣超張數 ÷ 5 日均量）。
    股票池同回測：5 日均量 ≥ 1,000 張、收盤 10～500 元"""
    if D not in all_d or all_d.index(D) < 19:
        return None, None
    i = all_d.index(D)
    last5 = [csv_rows(x) for x in all_d[i - 4:i + 1]]
    tp = ROOT / "data" / "trust" / f"{D}.json"
    tr = json.loads(tp.read_text("utf-8")) if tp.exists() else None
    up, dn, tl = [], [], []
    for c, r in csv_rows(D).items():
        close, diff = fnum(r.get("收盤")), fnum(r.get("漲跌"))
        vs = [fnum(x[c]["成交張數"]) for x in last5 if c in x]
        if not close or not (10 <= close < 500) or len(vs) < 5 or None in vs or sum(vs) / 5 < 1000:
            continue
        base = close - (diff or 0)
        pct = round((diff or 0) / base * 100, 2) if base else None
        x = dict(code=c, name=r["名稱"], close=close, pct=pct, vol5=round(sum(vs) / 5),
                 b20=bias(c, D, 20, all_d), mbal=r1(fnum(r.get("融資增減幅%")), 1))
        if pct is not None and pct >= 9.5:
            up.append(x)
        elif pct is not None and pct <= -9.5:
            dn.append(x)
        if tr and isinstance(tr.get(c), (int, float)) and tr[c]:
            tl.append(dict(x, net=round(tr[c]), ratio=round(tr[c] / x["vol5"] * 100, 1)))
    lim = dict(up=sorted(up, key=lambda x: -x["pct"]), dn=sorted(dn, key=lambda x: x["pct"]))
    trust = None if tr is None else dict(buy=sorted((x for x in tl if x["net"] > 0), key=lambda x: -x["ratio"])[:20],
                                         sell=sorted((x for x in tl if x["net"] < 0), key=lambda x: x["ratio"])[:20])
    return lim, trust


def accum(D, all_d, W=8):
    """主力吸籌墊高：最近 8 個交易日主力至少 6 天買超、累計 ≥ 這段成交量 5%；
    8 天漲幅 0～8%（最後一天前）、後 4 天低點不破前 4 天低點、前 7 天單日漲跌 ≤ 4%、收盤在月線上、每天量 ≥ 300 張"""
    MF = ROOT / "data" / "mainforce"
    mfd = sorted(p.stem for p in MF.glob("2*.json") if p.stem <= D)
    if D not in all_d or not mfd or mfd[-1] != D:
        return None
    win = [d for d in all_d if d in set(mfd)][-W:]
    if len(win) < W or all_d.index(D) < 19:
        return None
    mf = {d: json.loads((MF / f"{d}.json").read_text("utf-8")) for d in win}
    rows = {d: csv_rows(d) for d in win}
    i = all_d.index(D)
    c20 = [csv_rows(x) for x in all_d[i - 19:i + 1]]
    out = []
    for c, r in rows[D].items():
        try:
            rs = [rows[d][c] for d in win]
            nets = [mf[d][c][0] - mf[d][c][1] for d in win]
        except (KeyError, TypeError, IndexError):
            continue
        cl, lo, v, df = ([fnum(x.get(k)) for x in rs] for k in ("收盤", "最低", "成交張數", "漲跌"))
        if None in cl + lo + v or min(v) < 300:
            continue
        df = [x or 0 for x in df]
        pos, cum = sum(n > 0 for n in nets), sum(nets)
        if pos < 6 or cum < 0.05 * sum(v):
            continue
        pc = [df[k] / (cl[k] - df[k]) * 100 if cl[k] - df[k] else 0 for k in range(W)]
        if max(abs(x) for x in pc[:-1]) > 4 or min(lo[W // 2:]) < min(lo[:W // 2]):
            continue
        ch = (cl[-2] / cl[0] - 1) * 100
        m20 = [fnum(x[c]["收盤"]) for x in c20 if c in x and fnum(x[c].get("收盤"))]
        if not 0 <= ch <= 8 or len(m20) < 20 or cl[-1] < sum(m20) / 20:
            continue
        out.append(dict(code=c, name=r["名稱"], close=cl[-1], pct=round(pc[-1], 2), days=pos, net=round(cum),
                        ratio=round(cum / sum(v) * 100, 1), ch8=round(ch, 1), b20=bias(c, D, 20, all_d),
                        nets=[round(n) for n in nets], from_=win[0]))
    out.sort(key=lambda x: -x["ratio"])
    return dict(frm=win[0], list=out[:30])


K_DAYS, K_MIN_VOL = 60, 1000


_PU = ROOT / "data" / "punish.json"
PUNISH = {}
for _p in (json.loads(_PU.read_text("utf-8")) if _PU.exists() else []):
    PUNISH.setdefault(_p["code"], []).append(_p)
_EX = ROOT / "data" / "exdiv.json"
EXDIV = json.loads(_EX.read_text("utf-8")) if _EX.exists() else {}


def kline(codes, all_d, live=None):
    """近 60 日 K 線＋10/20/60/120 日均線＋布林通道（20 日、±2 標準差）。
    收錄：任何榜上的股票，以及最近 5 日均量 > 1,000 張的個股。
    live：盤中均量比的結果（reports/intraday/latest.json）；當天收盤資料還沒進來時，
    用其中的 kq 加上今天的盤中 K 棒，並標示更新時間。"""
    full = {}
    for D in all_d:
        for c, r in csv_rows(D).items():
            o, h, l, cl, v = (fnum(r.get(k)) for k in ("開盤", "最高", "最低", "收盤", "成交張數"))
            if cl:
                x = full.setdefault(c, {"name": r["名稱"], "rows": {}, "mg": {}})
                x["m"] = r.get("市場", "") or x.get("m", "")
                x["rows"][D] = (o or cl, h or cl, l or cl, cl, v or 0)
                mg = fnum(r.get("融資增減"))
                if mg is not None and r.get("融資餘額") not in (None, ""):
                    x["mg"][D] = round(mg)
    live_d = None
    if live and live.get("kq") and live.get("date") and live["date"] > all_d[-1] and not live.get("test"):
        live_d = live["date"]
        for c, (o, h, l, cl, v) in live["kq"].items():
            if c in full:
                full[c]["rows"][live_d] = (o, h, l, cl, v)
        all_d = all_d + [live_d]
    last = all_d[-K_DAYS:]
    want = set(codes)
    for c, x in full.items():
        vs = [x["rows"][d][4] for d in all_d[-5:] if d in x["rows"]]
        if len(vs) == 5 and sum(vs) / 5 > K_MIN_VOL:
            want.add(c)
    # 主力買賣超（前 15 大分點：近 1 日買超合計 − 賣超合計），2026/12/4 起每天累積
    mf = {}
    for d in last:
        p = ROOT / "data" / "mainforce" / f"{d}.json"
        if p.exists():
            try:
                mf[d] = json.loads(p.read_text("utf-8"))
            except ValueError:
                pass
    out = {}
    for c in want:
        x = full.get(c)
        if not x:
            continue
        seq = [(d, x["rows"][d]) for d in all_d if d in x["rows"]]
        # 還原日 K：除權息日之前的價格乘上其後所有除權息因子（最新價格不變，成交量不調整）
        fx = EXDIV.get(c) or {}
        if fx:
            adj, mult = [], 1.0
            for d, r in reversed(seq):
                adj.append((d, tuple(round(p * mult, 2) for p in r[:4]) + (r[4],)))
                if d in fx:
                    mult *= fx[d]
            seq = adj[::-1]
        idx = {d: i for i, (d, _) in enumerate(seq)}
        closes = [r[3] for _, r in seq]

        def ma(i, n):
            return round(sum(closes[i - n + 1:i + 1]) / n, 2) if i + 1 >= n else None

        rows = []
        for d in last:
            if d not in idx:
                continue
            i = idx[d]
            o, h, l, cl, v = seq[i][1]
            m20 = ma(i, 20)
            if m20 is not None:
                w = closes[i - 19:i + 1]
                sd = (sum((y - m20) ** 2 for y in w) / 20) ** 0.5
                bu, bl = round(m20 + 2 * sd, 2), round(m20 - 2 * sd, 2)
            else:
                bu = bl = None
            rows.append([d[4:], o, h, l, cl, round(v), ma(i, 10), m20, ma(i, 60), ma(i, 120), bu, bl])
        if rows:
            out[c] = {"n": x["name"], "k": rows, "m": x.get("m", "")}
            if live_d and live_d in idx:
                out[c]["live"] = "收盤（暫定）" if live.get("label") == "收盤" else f"盤中 {live.get('time', '')}"
            # 處置期間（標在 K 線上）：[起始索引, 結束索引, 處置措施]
            ds = [d for d in last if d in idx]
            dp = []
            for p in PUNISH.get(c, []):
                ii = [k for k, d in enumerate(ds) if p["start"] <= d <= p["end"]]
                if ii:
                    dp.append([ii[0], ii[-1], p.get("measure", ""), p["start"], p["end"]])
            if dp:
                out[c]["dp"] = dp
            # 副圖：融資增減（張）、主力買賣超（張），與 k 逐日對齊；沒有資料為 null
            mgs = [x.get("mg", {}).get(d) for d in ds]
            if any(v is not None for v in mgs):
                out[c]["mg"] = mgs
            mfs = [(mf[d][c][0] - mf[d][c][1]) if d in mf and c in mf[d] else None for d in ds]
            if any(v is not None for v in mfs):
                out[c]["mf"] = mfs
    return out


def parse_digest(text):
    """digest.md → {range, sections:[{title, groups:[{title, items:[str]}]}]}"""
    rng, secs = "", []
    for line in text.splitlines():
        s = line.strip()
        if not s or s.startswith("# "):
            continue
        if s.startswith("時間範圍"):
            rng = s
        elif s.startswith("## "):
            secs.append({"title": s[3:].strip(), "groups": [{"title": "", "items": []}]})
        elif s.startswith("### ") and secs:
            secs[-1]["groups"].append({"title": s[4:].strip(), "items": []})
        elif secs and (s.startswith(("- ", "* ")) or re.match(r"^\d+[.、]\s*", s)):
            secs[-1]["groups"][-1]["items"].append(re.sub(r"^(?:[-*]|\d+[.、])\s*", "", s))
        elif secs and s not in ("---",):
            secs[-1]["groups"][-1]["items"].append(s)
    for sec in secs:
        sec["groups"] = [g for g in sec["groups"] if g["items"] or g["title"]]
    return {"range": rng, "sections": secs}


def margin_n(D, N, all_d):
    """近 N 日融資增減幅前 20（條件同每日融資報表：當天成交量前 100、融資佔股本 > 1%、收盤 < 500、成交 > 5,000 張）。
    N 日增減＝當天融資餘額 − N 日前（區間第一天的前日）融資餘額；增減幅＝增減 ÷ 區間前融資餘額。
    回傳 (inc, dec)，漲跌% 為 N 日漲跌幅。資料不足 N 天回傳 (None, None)。"""
    if D not in all_d or all_d.index(D) < N - 1:
        return None, None
    win = all_d[all_d.index(D) - N + 1: all_d.index(D) + 1]
    today, first = csv_rows(D), csv_rows(win[0])
    if not today or not first:
        return None, None
    rows = []
    for c, r in today.items():
        cl, vol, lots, bal = fnum(r.get("收盤")), fnum(r.get("成交張數")), fnum(r.get("發行張數")), fnum(r.get("融資餘額"))
        f0 = first.get(c) or {}
        p0, c0, ch0 = fnum(f0.get("前日融資餘額")), fnum(f0.get("收盤")), fnum(f0.get("漲跌"))
        if None in (cl, vol) :
            continue
        rows.append((c, r, cl, vol, lots, bal, p0, (c0 - ch0) if c0 is not None and ch0 is not None else None))
    top = sorted(rows, key=lambda x: -x[3])[:100]
    pool = []
    for c, r, cl, vol, lots, bal, p0, base in top:
        if not (lots and bal is not None and p0):
            continue
        mpct = bal / lots * 100
        if mpct > 1.0 and cl < 500 and vol > 5000:
            d = int(bal - p0)
            pool.append(dict(code=c, name=r["名稱"], mkt=r.get("市場", ""), close=cl,
                             pct=round((cl / base - 1) * 100, 2) if base else None, vol=round(vol),
                             mbal=round(d / p0 * 100, 1), md=d, mpct=round(mpct, 2)))
    inc = sorted([x for x in pool if x["md"] > 0], key=lambda x: -x["mbal"])[:20]
    dec = sorted([x for x in pool if x["md"] < 0], key=lambda x: x["mbal"])[:20]
    return inc, dec


def vol5(D, all_d):
    """{代號: 5 日均量（張）}：D（含）以前最近 5 個有收盤資料的交易日平均；不滿 5 天的股票不列。"""
    ds = [x for x in all_d if x <= D][-5:]
    tot = {}
    for x in ds:
        for c, r in csv_rows(x).items():
            v = fnum(r.get("成交張數"))
            if v is not None:
                tot.setdefault(c, []).append(v)
    return {c: round(sum(v) / 5, 1) for c, v in tot.items() if len(v) == 5}


def disp_after(D, all_d, notice_codes=()):
    """處置結束後 1～5 個交易日的股票（出關後觀察）。
    day＝出關後第幾個交易日；after＝處置最後一天收盤到今天的漲跌%；during＝處置前一天到處置最後一天的漲跌%。"""
    pf = ROOT / "data" / "punish.json"
    if not pf.exists() or D not in all_d:
        return None
    P = json.loads(pf.read_text(encoding="utf-8"))
    i = all_d.index(D)
    now = {p["code"] for p in P if p.get("start", "") <= D <= p.get("end", "")}
    last = {}
    for p in P:
        e = p.get("end", "")
        if not e or e >= D or p["code"] in now:
            continue
        k = sum(1 for x in all_d[max(0, i - 10):i + 1] if e < x <= D)
        if 1 <= k <= 5 and (p["code"] not in last or last[p["code"]]["end"] < e):
            last[p["code"]] = dict(p, day=k)
    today = csv_rows(D)
    out = []
    for c, p in last.items():
        r = today.get(c) or {}
        cl, diff, vol = fnum(r.get("收盤")), fnum(r.get("漲跌")), fnum(r.get("成交張數"))
        ed = max((x for x in all_d if x <= p["end"]), default=None)
        st = [x for x in all_d if x < p.get("start", "")]
        ce = fnum((csv_rows(ed).get(c) or {}).get("收盤")) if ed else None
        cp = fnum((csv_rows(st[-1]).get(c) or {}).get("收盤")) if st else None
        out.append(dict(code=c, name=p.get("name") or r.get("名稱", ""), mkt=p.get("mkt", ""), start=p.get("start"), end=p["end"],
                        measure=p.get("measure", ""), cond=p.get("cond", ""), day=p["day"], close=cl,
                        pct=round(diff / (cl - diff) * 100, 2) if cl and diff is not None and cl != diff else None,
                        vol=round(vol) if vol else None,
                        after=round((cl / ce - 1) * 100, 2) if cl and ce else None,
                        during=round((ce / cp - 1) * 100, 2) if ce and cp else None,
                        renote=c in notice_codes))
    return sorted(out, key=lambda x: (x["day"], x["code"]))


def day(D):
    out = {"date": D, "surge": None, "fall": None, "inc": None, "dec": None, "news": None, "warrant": None}
    wp = REP / "warrant" / D / "analysis.json"
    if wp.exists():
        out["warrant"] = json.loads(wp.read_text(encoding="utf-8"))
    a = REP / D / "analysis.json"
    if a.exists():
        j = json.loads(a.read_text(encoding="utf-8"))
        q = quotes(D)
        out["surge"] = [dict(code=s["code"], name=s["name"], mkt=s.get("mkt", ""), close=r1(s.get("close")),
                             pct=r1(s.get("pct")), vol=round(s.get("vol") or 0), ratio=r1(s.get("ratio"), 1),
                             amt=r1(s.get("amt")), md=s.get("d"), mbal=r1(s.get("bal"), 1), mpct=r1(s.get("mpct")),
                             flags=s.get("flags", [])) for s in j.get("surge", [])]
        # 舊的 analysis.json 用舊門檻（5,000、3,000 張）算的：用收盤 CSV 補上新門檻才符合的股票
        have = {x["code"] for x in out["surge"]}
        extra = [x for x in (rises(D) or []) if x["code"] not in have]
        if extra:
            for x in extra:
                fl = []
                if x.get("mbal") is not None and x["mbal"] >= 5:
                    fl.append("融資大增")
                if x.get("md") is not None and x["md"] < 0:
                    fl.append("漲但融資減")
                x["flags"] = fl
            out["surge"] = sorted(out["surge"] + extra, key=lambda x: -(x.get("ratio") or 0))
        vol = (j.get("margin") or {}).get("vol") or {}
        for k in ("inc", "dec"):
            rows = []
            for s in vol.get(k, []):
                c = q.get(s["code"], (None, None, None, ""))
                rows.append(dict(code=s["code"], name=s["name"], mkt=c[3], close=c[0], pct=c[1], vol=c[2],
                                 mbal=r1(s.get("bal"), 1), md=s.get("d"), mpct=r1(s.get("mpct"))))
            out[k] = rows
    elif (ROOT / "data" / "margin" / f"{D}.csv").exists():
        # 下午：只有收盤行情、還沒有融資資料
        out["surge"] = rises(D)
        out["partial"] = True
    if out["surge"] is not None:
        out["fall"] = falls(D)
    n = REP / "news" / D / "digest.md"
    if n.exists():
        out["news"] = parse_digest(n.read_text(encoding="utf-8"))
        # 內部人持股轉讓申報：取這天之前最近一個出表日（早上新聞時已公布的那一份）
        ins = sorted(p for p in (ROOT / "data" / "insider").glob("2*.json") if p.stem < D)
        if ins:
            out["news"]["insider"] = {"date": ins[-1].stem, "rows": json.loads(ins[-1].read_text(encoding="utf-8"))}
    out["bb"] = bullbear(D)
    return out


BB_W = {"us": 0.25, "adr": 0.20, "tech": 0.20, "chip": 0.20, "news": 0.15}
BB_NAME = {"us": "昨晚美股", "adr": "台積電 ADR", "tech": "技術面", "chip": "籌碼面", "news": "新聞"}


FUT_W = {"TX": 1, "MTX": .25, "TMF": .05}   # 折合大台：小台 4 口、微台 20 口＝大台 1 口


def night_fut(J, D):
    """D 早上看到的：D 的夜盤（前一交易日 15:00～D 05:00）、近 10 個夜盤外資淨買賣、前一交易日日盤後外資未平倉"""
    def eq(v):
        return round(sum((v[k][0] - v[k][1]) * w for k, w in FUT_W.items())) if all(k in v for k in FUT_W) else None
    n, dd = J["n"], J["d"]
    v = n.get(D)
    if not v or eq(v) is None:
        return None
    ds = [x for x in sorted(dd) if x < D and all(k in dd[x] for k in FUT_W)][-2:]
    prev = [x for x in sorted(set(n) | set(dd)) if x < D]
    out = dict(px=v.get("px"), v={k: v[k] for k in FUT_W}, eq=eq(v), frm=prev[-1] if prev else None,
               hist=[[x, eq(n[x]), (n[x].get("px") or {}).get("pct")] for x in sorted(n) if x <= D and eq(n[x]) is not None][-10:])
    try:   # 前面幾天的日盤走勢（當天不放）：前一天收盤、開盤、收盤、5 分線（沒有就用 60 分 K）
        tk = json.loads((ROOT / "data" / "taiex_k.json").read_text("utf-8"))
        dk, pre = {r[0]: r for r in tk["d"]}, {}
        for p, q in zip(tk["d"], tk["d"][1:]):
            pre[q[0]] = p[4]
        hh = {}
        for r in tk["h"]:
            hh.setdefault(r[0][:8], []).append([min(270, (int(r[0][8:10]) - 8) * 60), r[4]])
        for h in out["hist"]:
            r = dk.get(h[0])
            if h[0] < D and r and h[0] in pre:
                ln = (tk.get("m") or {}).get(h[0]) or hh.get(h[0]) or []
                h.append(dict(pc=pre[h[0]], o=r[1], c=r[4], l=[[0, r[1]]] + [x for x in ln if 0 < x[0] < 270] + [[270, r[4]]]))
    except Exception as e:  # noqa: BLE001
        print("日盤走勢讀取失敗：", e)
    if ds and ds[-1] == out["frm"]:
        a = dd[ds[-1]]
        out["oi"] = dict(d=ds[-1], v={k: a[k] for k in FUT_W}, eq=round(sum(a[k] * w for k, w in FUT_W.items())))
        if len(ds) == 2:
            b = dd[ds[0]]
            out["oi"]["chg"] = {k: a[k] - b[k] for k in FUT_W}
            out["oi"]["ceq"] = round(sum((a[k] - b[k]) * w for k, w in FUT_W.items()))
    return out


def bullbear(D):
    """盤前多空指數：reports/news/D/bullbear.json（數字部分）＋ news_score.json（新聞，Claude 排程判讀）"""
    base = REP / "news" / D
    try:
        bb = json.loads((base / "bullbear.json").read_text("utf-8"))
    except Exception:  # noqa: BLE001
        bb = {}
    try:
        ns = json.loads((base / "news_score.json").read_text("utf-8"))
        bb["news"] = {"score": max(-10.0, min(10.0, float(ns["score"]))), "text": str(ns.get("reason", ""))[:200]}
    except Exception:  # noqa: BLE001
        pass
    comps = [dict(key=k, name=BB_NAME[k], w=w, score=bb[k]["score"], text=bb[k].get("text", ""))
             for k, w in BB_W.items() if isinstance(bb.get(k), dict) and bb[k].get("score") is not None]
    if not comps:
        return None
    tw = sum(c["w"] for c in comps)
    total = sum(c["score"] * c["w"] for c in comps) / tw
    return {"score": round(total, 1), "comps": comps, "missing": [BB_NAME[k] for k in BB_W if k not in {c["key"] for c in comps}],
            "made": bb.get("made")}


def week(path):
    j = json.loads(path.read_text(encoding="utf-8"))
    lw, sw = set(j.get("long_watch", [])), set(j.get("short_watch", []))

    def row(r):
        return dict(code=r["code"], name=r["name"], mkt=r.get("mkt", ""), close=r1(r.get("close")),
                    dl=r.get("dl"), ds=r1(r.get("ds")), dv=r1(r.get("dv")), p1=r1(r.get("p1"), 1),
                    n1=r.get("n1"), dn=r.get("dn"), tot=r1(r.get("tot_chg")),
                    wd=r.get("wd"), wp=r1(r.get("wp"), 1), cap=r1(r.get("cap")),
                    watch="偏多" if r["code"] in lw else "偏空" if r["code"] in sw else "")
    return {"date": j.get("date", path.parent.name), "prev": j.get("prev_date", ""),
            "universe": j.get("universe"), "top": [row(r) for r in j.get("top", [])],
            "bottom": [row(r) for r in j.get("bottom", [])]}


_VR_CACHE = {}


def _vr_lists(j, all_d):
    """第 j 個交易日收盤時的均量比榜單：{(N, 'up'|'dn'): set(代號)}（與盤中同樣的範圍與前 30 名）"""
    if j in _VR_CACHE:
        return _VR_CACHE[j]
    D = all_d[j]
    rows = strong.day_rows(D)
    w10 = all_d[max(0, j - 10):j]
    out = {}
    cand = []
    for c, r in rows.items():
        if r["close"] - (r["diff"] or 0) < strong.PRICE_MIN or (strong._avgvol(c, w10) or 0) < strong.VOL10:
            continue
        if not r["diff"]:
            continue
        cand.append((c, r))
    for n in (1, 5, 10, 20):
        w = all_d[max(0, j - n):j]
        sc = []
        for c, r in cand:
            a = strong._avgvol(c, w)
            if a:
                sc.append((r["vol"] / a, c, "up" if r["diff"] > 0 else "dn"))
        for side in ("up", "dn"):
            out[(n, side)] = {c for _, c, sd in sorted([x for x in sc if x[2] == side], reverse=True)[:30]}
    _VR_CACHE[j] = out
    return out


_ABN_CACHE = {}


def _abn_sets(j, all_d):
    """第 j 個交易日收盤時的盤中異動名單（用收盤資料重算）：{'up': set, 'dn': set}"""
    if j not in _ABN_CACHE:
        ad = all_d[:j]
        last = strong.day_rows(ad[-1])
        uni = {c: dict(name=r["name"], mkt=r["mkt"]) for c, r in last.items()
               if r["close"] >= strong.PRICE_MIN and (strong._avgvol(c, ad[-10:]) or 0) >= strong.VOL10}
        q = {c: dict(z=r["close"], y=r["close"] - (r["diff"] or 0), v=r["vol"])
             for c, r in strong.day_rows(all_d[j]).items()}
        a = abnmod.abnormal(ad, uni, q, 1.0)
        _ABN_CACHE[j] = {k: {r["code"] for r in a[k]} for k in ("up", "dn")}
    return _ABN_CACHE[j]


def abn_streak(intra, all_d):
    """盤中異動每檔加 st：今天算第 1 天，往前每個交易日收盤時也在同一邊名單就 +1"""
    D = intra["date"]
    past = [i for i, x in enumerate(all_d) if x < D]
    for side in ("up", "dn"):
        for r in (intra.get("abn") or {}).get(side) or []:
            k = 1
            for j in reversed(past[-15:]):
                if j < 12 or r["code"] not in _abn_sets(j, all_d)[side]:
                    break
                k += 1
            r["st"] = k


def vol_streak(intra, all_d):
    """盤中均量比每檔加上「連續上榜天數」s5／s10／s20：
    今天在榜上算第 1 天，往前每個交易日收盤時也在同一榜（同均量基準、同漲跌方向、前 30 名）就 +1"""
    D = intra["date"]
    past = [i for i, x in enumerate(all_d) if x < D]
    for r in intra.get("vol") or []:
        side = "up" if (r.get("pct") or 0) > 0 else "dn"
        for n in (1, 5, 10, 20):
            k = 1
            for j in reversed(past[-25:]):
                if r["code"] in _vr_lists(j, all_d)[(n, side)]:
                    k += 1
                else:
                    break
            r[f"s{n}"] = k


def main():
    args = sys.argv[1:]
    watch = set()
    if "--watch" in args:
        i = args.index("--watch")
        if i + 1 < len(args):
            watch = {c.strip().upper() for c in args[i + 1].split(",") if c.strip()}
        args = args[:i] + args[i + 2:]
    dest = pathlib.Path(args[0]) if args else ROOT / "dashboard" / "data.json"
    dates = set()
    for p in REP.glob("2*/analysis.json"):
        dates.add(p.parent.name)
    for p in (REP / "news").glob("2*/digest.md"):
        dates.add(p.parent.name)
    if (ROOT / "data" / "margin" / f"{dt.datetime.now(TZ):%Y%m%d}.csv").exists():
        dates.add(dt.datetime.now(TZ).strftime("%Y%m%d"))
    today = dt.datetime.now(TZ).strftime("%Y%m%d")
    lp = REP / "boll_live" / "latest.json"
    live = json.loads(lp.read_text(encoding="utf-8")) if lp.exists() else None
    if live and live.get("date") == today:
        dates.add(today)
    # 盤中均量比＋權證熱度（INTRA_TEST=1 時改讀 test.json，測試用）
    ip = REP / "intraday" / ("test.json" if os.environ.get("INTRA_TEST") else "latest.json")
    intra = json.loads(ip.read_text(encoding="utf-8")) if ip.exists() else None
    if intra and os.environ.get("INTRA_TEST"):
        intra["test"] = True
    if intra and intra.get("date") == today:
        dates.add(today)
    dates = sorted(d for d in dates if re.fullmatch(r"\d{8}", d) and d <= today)[-KEEP:]
    days = [day(D) for D in reversed(dates)]
    # 連續爆量下跌：前一個交易日也在榜上
    all_d = sorted(p.stem for p in (ROOT / "data" / "margin").glob("2*.csv"))
    # 月線（20 日）、季線（60 日）乖離率
    for d in days:
        if d.get("inc") is not None:
            for N in (3, 5):
                d[f"inc{N}"], d[f"dec{N}"] = margin_n(d["date"], N, all_d)
        for k in ("surge", "fall", "inc", "dec", "inc3", "dec3", "inc5", "dec5"):
            for x in d.get(k) or []:
                x["b60"] = bias(x["code"], d["date"], 60, all_d)
                x["b20"] = bias(x["code"], d["date"], 20, all_d)
        d["bpos"], d["bneg"] = bias_rank(d["date"], all_d) if d.get("surge") is not None else (None, None)
        d["lim"], d["trust"] = lim_trust(d["date"], all_d) if d.get("surge") is not None else (None, None)
        d["strong"] = strong.groups(d["date"]) if d.get("surge") is not None else None
        if d["strong"] is not None:
            d["strong"]["mf"] = strong.mainforce(d["date"])
            d["strong"]["acc"] = accum(d["date"], all_d)
        d["boll"] = boll.groups(d["date"]) if d["date"] in all_d else None
        if d["boll"] is not None:
            d["boll"]["asof"] = {"date": d["date"], "label": "正式收盤資料"}
        elif live and live.get("date") == d["date"]:
            d["boll"] = live["groups"]
        d["bsel"] = bsel.groups(d["date"], all_d) if d["date"] in all_d else None
        try:
            d["themes"] = themes.compute(d["date"], all_d) if d["date"] in all_d else None
        except Exception as e:  # noqa: BLE001
            print("族群熱度計算失敗：", e)
            d["themes"] = None
        d["intra"] = intra if intra and intra.get("date") == d["date"] else None
        try:
            if d["date"] in all_d:
                d["lu"] = strong.limitup(d["date"], all_d)
            elif d["intra"] and d["intra"].get("kq"):
                d["lu"] = strong.limitup(d["date"], all_d, live=d["intra"]["kq"])
                if d["lu"]:
                    d["lu"]["asof"] = d["intra"].get("time")
            else:
                d["lu"] = None
        except Exception as e:  # noqa: BLE001
            print("強勢漲停計算失敗：", e)
            d["lu"] = None
        try:
            if d["date"] in all_d:
                d["sq"] = squeeze.groups(d["date"], all_d)
            elif d["intra"] and d["intra"].get("kq"):
                d["sq"] = squeeze.groups(d["date"], all_d, live=d["intra"]["kq"])
                if d["sq"]:
                    d["sq"]["asof"] = d["intra"].get("time")
            else:
                d["sq"] = None
        except Exception as e:  # noqa: BLE001
            print("收斂突破計算失敗：", e)
            d["sq"] = None
        if d["intra"]:
            try:
                vol_streak(d["intra"], all_d)
                abn_streak(d["intra"], all_d)
            except Exception as e:  # noqa: BLE001
                print("均量比連續上榜計算失敗：", e)
        dp = ROOT / "data" / "disposal" / f"{d['date']}.json"
        d["disp"] = json.loads(dp.read_text(encoding="utf-8")) if dp.exists() else None
        # 盤中高低價快照（只放自選／模擬交易用到的股票）：{代號: [[HHMM, 高, 低, 現價], ...]}
        hp = ROOT / "data" / "intraday" / "hl" / f"{d['date']}.json"
        if hp.exists() and watch:
            try:
                hl = json.loads(hp.read_text("utf-8"))
                snap = {}
                for t in sorted(hl):
                    for c in watch:
                        v = hl[t].get(c)
                        if v:
                            snap.setdefault(c, []).append([t] + v)
                d["snap"] = snap
            except ValueError:
                pass
        if d["disp"] is not None:
            try:
                d["disp"]["after"] = disp_after(d["date"], all_d, {x["code"] for x in d["disp"].get("notice") or [] if x.get("today")})
            except Exception as e:  # noqa: BLE001
                print("處置後清單計算失敗：", e)
        # 處置四張表加上 5 日均量：網頁只列 1,000 張以上（資料照留，其他表格的處置／注意標籤還要用）
        try:
            v5 = vol5(d["date"], all_d)
            for x in [y for k in ("disposing", "notice", "after") for y in (d["disp"] or {}).get(k) or []] + ((d["intra"] or {}).get("disp") or []):
                x["v5"] = v5.get(x["code"])
        except Exception as e:  # noqa: BLE001
            print("處置股 5 日均量計算失敗：", e)
    for d in days:
        if d["fall"] and d["date"] in all_d and all_d.index(d["date"]) > 0:
            pf = {x["code"] for x in (falls(all_d[all_d.index(d["date"]) - 1]) or [])}
            for x in d["fall"]:
                if x["code"] in pf:
                    x["flags"].insert(0, "連2日")
    wk = [week(p) for p in sorted((REP / "weekly").glob("2*/analysis.json"), key=lambda p: p.parent.name)[-KEEP:][::-1]]
    # 集保大戶：以週報日（或之前最近一個交易日）的收盤計算月線、季線乖離
    for w in wk:
        wd = w["date"].replace("-", "")
        prior = [x for x in all_d if x <= wd]
        if not prior:
            continue
        for x in w["top"] + w["bottom"]:
            x["b20"] = bias(x["code"], prior[-1], 20, all_d)
            x["b60"] = bias(x["code"], prior[-1], 60, all_d)
    # 乖離排行：加上最近一次集保週資料的大戶（400 張以上）增減
    snaps = sorted(p.stem for p in (REP / "weekly" / "holders").glob("2*.json"))
    hcache = {}

    def snap(k):
        if k not in hcache:
            hcache[k] = json.loads((REP / "weekly" / "holders" / f"{k}.json").read_text(encoding="utf-8"))
        return hcache[k]
    for d in days:
        prior = [k for k in snaps if k <= d["date"]]
        if len(prior) < 2:
            continue
        h1, h0 = snap(prior[-1]), snap(prior[-2])
        sg = d.get("strong") or {}
        for x in [y for k in ("bpos", "bneg") for y in d.get(k) or []] + [y for k in ("near", "above", "far") for y in sg.get(k) or []]:
            if True:
                a1, a0 = h1.get(x["code"]), h0.get(x["code"])
                if a1 and a0 and a1.get("tot"):
                    x["hdl"] = round((a1["sh"] - a0["sh"]) / 1000)
                    x["hds"] = round((a1["sh"] - a0["sh"]) / a1["tot"] * 100, 2)
                    x["hwk"] = prior[-1]
    codes = set()
    try:
        hy = highyield.compute(all_d)
    except Exception as e:  # noqa: BLE001
        print("高殖利率計算失敗：", e)
        hy = None
    if hy:
        codes |= {r["code"] for r in hy["rows"]}
    try:
        e981 = etf981.compute(all_d)
    except Exception as e:  # noqa: BLE001
        print("00981A 持股計算失敗：", e)
        e981 = None
    if e981:
        codes |= {r["code"] for r in e981["rows"]}
    for d in days:
        for k in ("surge", "fall", "inc", "dec", "inc3", "dec3", "inc5", "dec5", "bpos", "bneg"):
            codes |= {x["code"] for x in d.get(k) or []}
        for k in ("near", "above", "far"):
            codes |= {x["code"] for x in (d.get("strong") or {}).get(k) or []}
        for k in ("d1", "d5", "s1", "s5"):
            codes |= {x["code"] for x in ((d.get("strong") or {}).get("mf") or {}).get(k) or []}
        codes |= {x["code"] for x in (d.get("intra") or {}).get("vol") or []}
        codes |= {x["code"] for x in (d.get("intra") or {}).get("disp") or []}
        for k in ("up", "dn"):
            codes |= {x["code"] for x in ((d.get("intra") or {}).get("abn") or {}).get(k) or []}
        for k in ("disposing", "notice"):
            codes |= {x["code"] for x in (d.get("disp") or {}).get(k) or []}
        for k in ("call", "put"):
            codes |= {x["code"] for x in ((d.get("intra") or {}).get("warrant") or {}).get(k) or []}
        for k in ("top", "down", "up", "near"):
            codes |= {x["code"] for x in (d.get("boll") or {}).get(k) or []}
        for k in ("upper", "mid", "lower"):
            codes |= {x["code"] for x in (d.get("bsel") or {}).get(k) or []}
        for k in ("new", "hold"):
            codes |= {x["code"] for x in (d.get("sq") or {}).get(k) or []}
        if d.get("themes") and d is next((x for x in days if x.get("themes")), None):   # 最近一個有族群資料的日子（早上或休市日 days[0] 還沒有）
            hot = {n for r in d["themes"]["rank"].values() for n in r["hot"] + r["cold"]}
            codes |= {m["code"] for t in d["themes"]["themes"] if t["name"] in hot for m in t["members"]}
            codes |= {c for t in (themes.load() or {}).get("themes", []) for c in t["codes"]}   # 族群組成：全部成員可點開 K 線
            try:   # CB 關鍵時間點清單裡的股票可點開 K 線
                import cbkey
                _ck = cbkey.compute(all_d[-1], all_d) or {}
                codes |= {r["code"] for k in ("up", "rec", "jump") for r in _ck.get(k, [])}
            except Exception:  # noqa: BLE001
                pass
        for k in ("bull", "bear", "hot_call", "hot_put"):
            codes |= {x["code"] for x in (d.get("warrant") or {}).get(k, [])}
    for w in wk:
        codes |= {x["code"] for x in w["top"] + w["bottom"]}
    rp = None
    try:   # 主力紅包（籌碼 → 主力買超 → 主力紅包）
        _rj = redpack.load()
        if _rj:
            rp = redpack.pack(_rj, _rj["since"], _rj.get("made"))
            rp["dn"] = redpack.pack(_rj.get("dn"), _rj["since"], _rj.get("made"))   # 跌停版
            for d in days:
                d["rp"], d["rpd"] = redpack.day(_rj, d["date"]), redpack.day(_rj.get("dn"), d["date"])
            codes |= {e["code"] for g in (rp, rp["dn"] or {}) for e in g.get("hist", [])}
    except Exception as e:  # noqa: BLE001
        print("主力紅包計算失敗：", e)
    try:   # 漲跌停打開（技術線型 → 漲跌停打開）
        _lo = json.loads((ROOT / "data" / "lockopen.json").read_text("utf-8"))["days"]
        for d in days:
            d["lko"] = _lo.get(d["date"])
            codes |= {x["code"] for k in ("up", "dn") for x in (d["lko"] or {}).get(k, {}).get("list", [])}
    except Exception as e:  # noqa: BLE001
        print("漲跌停打開讀取失敗：", e)
    lonx = {}
    try:   # 漲跌停打開的隔天表現（和隔日沖大戶的「隔天表現」同樣算法）
        _ad = strong.all_dates()
        for D in sorted(_lo)[-8:]:
            L = {k: [dict(code=x["code"], name=x["name"], mkt=x.get("mkt"), n=x["n"], k=x["k"], close=x["close"])
                     for x in (_lo[D].get(k) or {}).get("list", [])] for k in ("up", "dn")}
            cs = {x["code"] for k in L for x in L[k]}
            nx = flip.next_day(D, cs, _ad, series=True) if cs else None
            if nx:
                lonx[D] = dict(nx=nx, **L)
                codes |= cs
    except Exception as e:  # noqa: BLE001
        print("漲跌停打開隔天表現計算失敗：", e)
    fp = None
    try:   # 隔日沖大戶（籌碼 → 隔日沖大戶）
        fp = flip.pack()
        codes |= {e["code"] for e in (fp or {}).get("ev", [])}
    except Exception as e:  # noqa: BLE001
        print("隔日沖大戶計算失敗：", e)
    kd = kline(codes | watch, all_d, intra)
    cp = ROOT / "data" / "bias_calib.json"
    calib = json.loads(cp.read_text(encoding="utf-8")) if cp.exists() else None
    if calib:
        calib.pop("history", None)
    try:
        import cbkey
        cbk = cbkey.compute(all_d[-1], all_d) if all_d else None
    except Exception as e:  # noqa: BLE001
        print("CB 關鍵時間點計算失敗：", e)
        cbk = None
    try:
        th_hist = themes.history(all_d[-1], all_d) if all_d else None
    except Exception as e:  # noqa: BLE001
        print("族群排名走勢計算失敗：", e)
        th_hist = None
    tw = None
    try:   # 大盤支撐與壓力（盤前 → 多空指數下方）
        import levels
        tw, lv = levels.pack([d["date"] for d in days])
        for d in days:
            d["lv"] = lv.get(d["date"])
    except Exception as e:  # noqa: BLE001
        print("大盤支撐壓力計算失敗：", e)
    try:   # 台指夜盤與外資期貨口數（盤前 → 多空指數下方）
        fj = json.loads((ROOT / "data" / "fut.json").read_text("utf-8"))
        for d in days:
            d["fut"] = night_fut(fj, d["date"])
    except Exception as e:  # noqa: BLE001
        print("台指夜盤計算失敗：", e)
    data = {"tw": tw, "updated": dt.datetime.now(TZ).strftime("%Y-%m-%d %H:%M"), "days": days, "weeks": wk, "calib": calib, "yield": hy, "etf981": e981, "thhist": th_hist, "cbkey": cbk, "redpack": rp, "flip": fp, "lonx": lonx, "kfields": ["日期", "開", "高", "低", "收", "量", "MA10", "MA20", "MA60", "MA120", "布林上", "布林下"]}
    # K 線另存 kline.json（網頁點到股票才載入）；data.json 只留名稱、市場，和自選股、持有中股票的完整 K 線
    full = watch | {"2330"}
    data["kline"] = {c: (v if c in full else {"n": v["n"], "m": v.get("m", "")}) for c, v in kd.items()}
    dest.parent.mkdir(parents=True, exist_ok=True)
    # 瀏覽器的 JSON.parse 不接受 NaN／Infinity（例如某檔沒有前日收盤時漲跌% 會是 NaN）：一律換成 null
    def clean(v):
        if isinstance(v, float) and (v != v or v in (float("inf"), float("-inf"))):
            return None
        if isinstance(v, dict):
            return {k: clean(x) for k, x in v.items()}
        if isinstance(v, list):
            return [clean(x) for x in v]
        return v
    kf = dest.parent / "kline.json"
    kf.write_text(json.dumps(clean({"updated": data["updated"], "kline": kd}), ensure_ascii=False, separators=(",", ":"), allow_nan=False), encoding="utf-8")
    dest.write_text(json.dumps(clean(data), ensure_ascii=False, separators=(",", ":"), allow_nan=False), encoding="utf-8")
    print(f"寫入 {dest}：" + "、".join(
        f"{d['date']}({'融' if d['inc'] is not None else '-'}{'新' if d['news'] else '-'}跌{len(d['fall'] or [])})" for d in days) + "；集保週報：" + "、".join(w["date"] for w in wk))


if __name__ == "__main__":
    main()
