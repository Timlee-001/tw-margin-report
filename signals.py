"""訊號回測追蹤（每天跟著融資日報一起跑）

用 data/margin/*.csv 累積的全市場資料，每天重新回測 12 個訊號「隔天跑贏／跑輸大盤」的表現，
和 2026/11/29 的基準結論比較，標出開始不一樣的訊號，並列出今天出現這些訊號的股票。
隔天贏大盤 = 個股（今收→明收）漲跌幅 − 同日大盤（全部個股等權平均）漲跌幅。
"""
import csv
import html
import json
import pathlib
import statistics as st

ROOT = pathlib.Path(__file__).resolve().parent
DATA = ROOT / "data" / "margin"
BASE = ROOT / "data" / "signals_baseline.json"
MIN_VOL = 1000
RECENT = 10

# key, 名稱, 預期方向(+1 跑贏 / -1 跑輸), 是否為最穩定(★)
SIGNALS = [
    ("w1", "近5日跌>15%＋今天漲停", 1, False),
    ("w2", "今天大跌5~9.5%＋開低走高", 1, False),
    ("w3", "近5日跌>15%＋開低走高", 1, False),
    ("w4", "融資大減≤−5%＋開低走高", 1, True),
    ("w5", "今天漲停＋融資大減", 1, False),
    ("w6", "今天跳空開低≥3%", 1, True),
    ("l1", "近5日漲>15%＋融資增加", -1, True),
    ("l2", "近5日漲>15%＋今天量縮", -1, False),
    ("l3", "今天跌停（開盤沒跳空）", -1, False),
    ("l4", "近5日漲>15%＋今天又大漲", -1, False),
    ("l5", "今天開高走低", -1, False),
    ("l6", "連漲3天以上", -1, False),
]
# 2026/11/29 回測（11/05～11/26，16 天）的結論
DEFAULT_BASE = {"date": "2026-11-29", "period": "11/05～11/26（16 天）", "sig": {
    "w1": [4.70, 0.88, "6天*"], "w2": [3.94, 0.89, "6/8"], "w3": [3.55, 0.91, "7/10"], "w4": [2.78, 0.79, "12/15"],
    "w5": [2.73, 0.64, "5/9"], "w6": [1.89, 0.71, "13/16"], "l1": [-3.56, 0.83, "9/12"], "l2": [-3.51, 0.78, "8/10"],
    "l3": [-3.44, 0.88, "8/12"], "l4": [-3.19, 0.80, "6/9"], "l5": [-0.79, 0.60, "10/15"], "l6": [-0.66, 0.62, "8/14"]}}
# 跑贏組 [平均, 個股贏大盤比例, 贏大盤天數]；跑輸組 [平均, 個股輸大盤比例, 輸大盤天數]（做空角度）


def f(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def load(upto):
    files = sorted(p for p in DATA.glob("*.csv") if p.stem <= upto)
    return [p.stem for p in files], [{r["代號"]: r for r in csv.DictReader(p.open(encoding="utf-8-sig"))} for p in files]


def flags(D, i, c):
    """第 i 天個股 c 符合哪些訊號（需前 5 天資料）。"""
    r = D[i][c]
    C, O, V = f(r["收盤"]), f(r["開盤"]), f(r["成交張數"])
    prev = D[i - 1].get(c)
    P = f(prev["收盤"]) if prev else None
    if None in (C, O, V, P) or V < MIN_VOL or C <= 0 or P <= 0:
        return None
    pv = [f(D[i - k][c]["成交張數"]) if c in D[i - k] else None for k in range(1, 6)]
    if None in pv or sum(pv) <= 0:
        return None
    c5 = f(D[i - 5][c]["收盤"]) if c in D[i - 5] else None
    ret, vr = (C / P - 1) * 100, V / (sum(pv) / 5)
    r5 = (C / c5 - 1) * 100 if c5 else 0
    gap = (O / P - 1) * 100
    up = 0
    for k in range(5):
        a, b = D[i - k].get(c), D[i - k - 1].get(c)
        if a and b and f(a["收盤"]) and f(b["收盤"]) and f(a["收盤"]) > f(b["收盤"]):
            up += 1
        else:
            break
    bal = f(r["融資增減幅%"])
    lim_up, lim_dn = ret >= 9.5, ret <= -9.5
    big_dn = -9.5 < ret <= -5
    big_up = 5 < ret < 9.5
    olh = O < P and C > O
    s = set()
    if r5 < -15 and lim_up: s.add("w1")
    if big_dn and olh: s.add("w2")
    if r5 < -15 and olh: s.add("w3")
    if bal is not None and bal <= -5 and olh: s.add("w4")
    if lim_up and bal is not None and bal <= -5: s.add("w5")
    if gap <= -3: s.add("w6")
    if r5 > 15 and bal is not None and 0 < bal < 5: s.add("l1")
    if r5 > 15 and vr < 0.7: s.add("l2")
    if lim_dn and -3 < gap < 3: s.add("l3")
    if r5 > 15 and big_up: s.add("l4")
    if O > P and C < O: s.add("l5")
    if up >= 3: s.add("l6")
    return dict(s=s, name=r["名稱"], mkt=r["市場"], close=C, ret=ret, amt=f(r["成交值(億)"]) or 0, bal=bal, r5=r5)


def market(D, i):
    v = []
    for c, r in D[i].items():
        p = D[i - 1].get(c)
        a, b = (f(p["收盤"]) if p else None), f(r["收盤"])
        if a and b:
            v.append(b / a - 1)
    return st.mean(v) * 100 if v else 0.0


def stats(ev):
    """ev: [(day_index, excess)]"""
    if not ev:
        return None
    ex = [e for _, e in ev]
    byday = {}
    for i, e in ev:
        byday.setdefault(i, []).append(e)
    dm = [st.mean(v) for v in byday.values()]
    return dict(n=len(ex), mean=st.mean(ex), win=sum(e > 0 for e in ex) / len(ex),
                lose=sum(e < 0 for e in ex) / len(ex),
                days=len(dm), dwin=sum(m > 0 for m in dm), dlose=sum(m < 0 for m in dm))


def judge(direction, base_mean, cum, rec):
    """回傳 (狀態, 說明)。"""
    if not cum or cum["n"] < 5:
        return ("樣本不足", "")
    if (cum["mean"] > 0) != (direction > 0):
        return ("翻轉", "累積結果已和原本結論相反")
    if rec and rec["n"] >= 8:
        if (rec["mean"] > 0) != (direction > 0):
            return ("近期轉向", f"近{RECENT}日變成{'跑輸' if direction > 0 else '跑贏'}大盤")
        if abs(rec["mean"]) < abs(base_mean) / 3:
            return ("轉弱", "近期效果明顯變小")
    return ("一致", "")


def run(d, out, shot, css):
    ds = d.strftime("%Y%m%d")
    days, D = load(ds)
    if len(D) < 8 or days[-1] != ds:
        return [], ["", "## 訊號回測追蹤", "- 資料不足，今天未產生"], {}
    base = json.loads(BASE.read_text(encoding="utf-8")) if BASE.exists() else DEFAULT_BASE
    if not BASE.exists():
        BASE.write_text(json.dumps(DEFAULT_BASE, ensure_ascii=False, indent=1), encoding="utf-8")
    mk = [None] + [market(D, i) for i in range(1, len(D))]
    ev = {k: [] for k, *_ in SIGNALS}
    today_hits = {k: [] for k, *_ in SIGNALS}
    last = len(D) - 1
    for i in range(5, len(D)):
        for c in D[i]:
            fl = flags(D, i, c)
            if not fl or not fl["s"]:
                continue
            if i == last:
                for k in fl["s"]:
                    today_hits[k].append(dict(fl, code=c))
                continue
            n = D[i + 1].get(c)
            nc = f(n["收盤"]) if n else None
            if not nc:
                continue
            e = (nc / fl["close"] - 1) * 100 - mk[i + 1]
            for k in fl["s"]:
                ev[k].append((i, e))
    rec_from = last - RECENT + 1  # 結果日在最近 10 天內 = 訊號日 >= last-RECENT
    rows, changed = [], []
    for k, name, direction, star in SIGNALS:
        b = base["sig"][k]
        cum = stats(ev[k])
        rec = stats([(i, e) for i, e in ev[k] if i + 1 >= rec_from])
        tod = stats([(i, e) for i, e in ev[k] if i == last - 1])
        status, why = judge(direction, b[0], cum, rec)
        row = dict(key=k, name=name, dir=direction, star=star, base=b, cum=cum, rec=rec, today=tod,
                   status=status, why=why, hits=sorted(today_hits[k], key=lambda x: -x["amt"]))
        rows.append(row)
        if status in ("翻轉", "近期轉向", "轉弱"):
            changed.append(row)
    files = []
    fn = out / f"7_訊號回測追蹤_{ds}.png"
    render_track(fn, d, days, base, rows, shot, css)
    files.append(fn)
    fn = out / f"8_今日訊號股_{ds}.png"
    render_hits(fn, d, rows, shot, css)
    files.append(fn)

    pd = days[-2]
    summary = ["", f"## 訊號回測追蹤（累積 {days[5][4:]}～{pd[4:]} 的訊號）"]
    if changed:
        summary.append("- ⚠️ 開始和先前判斷不一樣：" + "；".join(f"{r['name']}【{r['status']}】{r['why']}" for r in changed))
    else:
        summary.append("- 12 個訊號都和先前判斷一致")
    for r in rows:
        c, t = r["cum"], r["today"]
        if c and r["dir"] > 0:
            cs = f"累積 {c['mean']:+.2f}%（{c['n']} 筆，個股贏大盤 {c['win']:.0%}，{c['dwin']}/{c['days']} 天贏大盤）"
        elif c:
            cs = f"累積 {c['mean']:+.2f}%（{c['n']} 筆，做空看：個股輸大盤 {c['lose']:.0%}，{c['dlose']}/{c['days']} 天輸大盤）"
        else:
            cs = "累積無資料"
        ts = f"；昨日訊號今天 {t['mean']:+.2f}%（{t['n']} 檔）" if t else ""
        summary.append(f"- {'★' if r['star'] else ''}{r['name']}：基準 {r['base'][0]:+.2f}%，{cs}{ts}〔{r['status']}〕")
    summary += ["", "## 今天出現訊號的股票（明天觀察）"]
    for r in rows:
        if r["hits"]:
            summary.append(f"- {r['name']}（{len(r['hits'])} 檔）：" + "、".join(f"{h['name']}({h['code']})" for h in r["hits"][:8]))
    analysis = {"signals": [{"key": r["key"], "name": r["name"], "direction": r["dir"], "star": r["star"],
                             "base_mean": r["base"][0], "cum": r["cum"], "recent": r["rec"], "today": r["today"],
                             "status": r["status"], "why": r["why"],
                             "hits": [{"code": h["code"], "name": h["name"], "ret": round(h["ret"], 2), "bal": h["bal"]} for h in r["hits"][:15]],
                             "hit_count": len(r["hits"])} for r in rows],
                "changed": [r["name"] for r in changed]}
    return [str(p.relative_to(ROOT)) for p in files], summary, analysis


UP, DN = "#b42318", "#17663a"
ST_COLOR = {"一致": ("#e7f0e9", "#17663a"), "轉弱": ("#fdf3dc", "#8a5a00"), "近期轉向": ("#fde4d6", "#a33a00"),
            "翻轉": ("#fbdada", "#a01818"), "樣本不足": ("#eeeeee", "#555555")}


def pct(v):
    return f"{v:+.2f}%" if v is not None else "—"


def colr(v):
    return UP if v and v > 0 else DN if v and v < 0 else "#666"


def render_track(path, d, days, base, rows, shot, css):
    trs = []
    for sec, want in (("隔天跑贏大盤的訊號（預期：贏）", 1), ("隔天跑輸大盤的訊號（做空觀察：看輸大盤的天數與比例）", -1)):
        trs.append(f'<tr><td colspan=7 style="text-align:left;background:#f7f7f7;font-weight:700;color:{UP if want > 0 else DN}">{sec}</td></tr>')
        for r in [x for x in rows if x["dir"] == want]:
            c, rc, t = r["cum"], r["rec"], r["today"]
            bg, fg = ST_COLOR[r["status"]]
            hl = ' style="background:#fff6f0"' if r["status"] not in ("一致", "樣本不足") else ""
            trs.append(
                f'<tr{hl}><td class=nm>{"★" if r["star"] else ""}{html.escape(r["name"])}</td>'
                f'<td style="color:{colr(r["base"][0])}">{pct(r["base"][0])}</td>'
                f'<td style="color:{colr(c["mean"] if c else None)}"><b>{pct(c["mean"] if c else None)}</b><br><small>{(c["dwin"] if r["dir"] > 0 else c["dlose"])}/{c["days"]}天{"贏" if r["dir"] > 0 else "輸"}・{(c["win"] if r["dir"] > 0 else c["lose"]):.0%}</small></td>' if c else
                f'<tr{hl}><td class=nm>{"★" if r["star"] else ""}{html.escape(r["name"])}</td><td>{pct(r["base"][0])}</td><td>—</td>')
            trs[-1] += (f'<td style="color:{colr(rc["mean"] if rc else None)}">{pct(rc["mean"] if rc else None)}<br><small>{rc["n"] if rc else 0} 筆</small></td>'
                        f'<td style="color:{colr(t["mean"] if t else None)}">{pct(t["mean"] if t else None)}<br><small>{t["n"] if t else 0} 檔</small></td>'
                        f'<td>{len(r["hits"])}</td>'
                        f'<td><span style="display:inline-block;padding:2px 6px;border-radius:4px;font-size:13px;background:{bg};color:{fg};font-weight:700">{r["status"]}</span>'
                        + (f'<br><small>{html.escape(r["why"])}</small>' if r["why"] else "") + '</td></tr>')
    changed = [r for r in rows if r["status"] in ("翻轉", "近期轉向", "轉弱")]
    alert = ("<p style='margin:0 4px 10px;padding:10px 12px;background:#fde4d6;border-radius:8px;color:#7a2a00;font-size:15px'>"
             "⚠ 和先前判斷不一樣：" + "、".join(html.escape(r["name"]) + "（" + r["status"] + "）" for r in changed) + "</p>") if changed else \
        "<p style='margin:0 4px 10px;padding:10px 12px;background:#e7f0e9;border-radius:8px;color:#17663a;font-size:15px'>12 個訊號都和先前判斷一致</p>"
    head = ["訊號", f"基準<br><small>{base['date'][5:]}</small>", "累積至今", f"近{RECENT}日", "昨日訊號<br>今天結果", "今天<br>出現", "狀態"]
    page = (f'<!doctype html><meta charset=utf-8><style>{css}</style>'
            f'<header style="background:#2d3a4f"><h1>訊號回測追蹤</h1>'
            f'<p>{d:%Y/%m/%d}　累積 {days[5][4:6]}/{days[5][6:]}～{days[-2][4:6]}/{days[-2][6:]} 的訊號｜數字＝隔天平均贏(+)／輸(−)大盤</p></header>'
            f'<section>{alert}<table><tr>{"".join(f"<th>{h}</th>" for h in head)}</tr>{"".join(trs)}</table>'
            f'<p class=note>隔天贏大盤＝個股今收→明收漲跌幅 − 全部個股等權平均。樣本：成交 &gt; {MIN_VOL:,} 張。'
            f'<br>累積至今小字：跑贏組＝贏大盤天數・個股贏大盤比例；跑輸組（做空）＝輸大盤天數・個股輸大盤比例。<br>狀態：一致＝方向同基準；轉弱＝近{RECENT}日效果不到基準 1/3；近期轉向＝近{RECENT}日方向相反；翻轉＝累積結果已相反。★＝原本最穩定。</p></section>'
            f'<footer>資料：臺灣證券交易所、證券櫃檯買賣中心｜僅供參考，非投資建議</footer>')
    shot(path, page)


def render_hits(path, d, rows, shot, css):
    blocks = []
    for want, title in ((1, "偏多訊號（過去隔天常跑贏大盤）"), (-1, "偏空訊號（做空觀察：過去隔天常跑輸大盤）")):
        items = []
        for r in [x for x in rows if x["dir"] == want]:
            hs = r["hits"][:8]
            names = "、".join(f'{html.escape(h["name"])}<small>({h["code"]} {h["ret"]:+.1f}%)</small>' for h in hs) or '<span style="color:#999">無</span>'
            more = f'<small> 等 {len(r["hits"])} 檔</small>' if len(r["hits"]) > 8 else ""
            bg, fg = ST_COLOR[r["status"]]
            tag = f' <span style="font-size:12px;padding:1px 5px;border-radius:4px;background:{bg};color:{fg}">{r["status"]}</span>' if r["status"] != "一致" else ""
            items.append(f'<div style="padding:8px 4px;border-bottom:1px solid #eee"><div style="font-weight:700;font-size:15px">'
                         f'{"★" if r["star"] else ""}{html.escape(r["name"])}{tag}</div>'
                         f'<div style="font-size:15px;line-height:1.6;margin-top:2px">{names}{more}</div></div>')
        blocks.append(f'<section><h2 style="margin:2px 4px 6px;font-size:18px;color:{UP if want > 0 else DN}">{title}</h2>{"".join(items)}</section>')
    page = (f'<!doctype html><meta charset=utf-8><style>{css}</style>'
            f'<header style="background:#4a3f6b"><h1>今日出現訊號的股票</h1>'
            f'<p>{d:%Y/%m/%d}　明天觀察用｜依成交值排序，每個訊號最多列 8 檔，括號內為今日漲跌</p></header>'
            f'{"".join(blocks)}<section><p class=note style="margin:0">標示「轉弱／近期轉向／翻轉」的訊號，近期已和先前判斷不同，參考價值較低。</p></section>'
            f'<footer>資料：臺灣證券交易所、證券櫃檯買賣中心｜僅供參考，非投資建議</footer>')
    shot(path, page)
