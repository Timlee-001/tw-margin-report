"""權證籌碼日報（盤後，上市＋上櫃）

想回答：今天市場透過權證，大買（偏多）或大賣（偏空）了哪些股票？

公開資料沒有「投資人持有多少權證」，所以用兩個數字一起看：
  1. 自營商（避險）買賣超：投資人買認購 → 發行券商買股票避險；投資人買認售 → 券商賣股票避險。
     避險買超大 ≈ 偏多、避險賣超大 ≈ 偏空。（股價大漲大跌時券商也會調整避險，數字會被放大）
  2. 每檔股票所有權證的成交金額，分「認購（含牛證）」與「認售（含熊證）」加總。

輸出：reports/warrant/YYYYMMDD/ 2 張圖、summary.md、analysis.json；reports/warrant/latest.json；
      reports/warrant/last_run.txt（第 1 行執行時間；第 2 行「狀態 日期 說明」：OK / HOLIDAY / NOT_READY / ERROR）
      data/warrant/YYYYMMDD.csv（每檔股票的權證成交與避險資料，Excel 可開）

用法：python warrant.py [YYYYMMDD] [--force]
"""
import csv
import datetime as dt
import html
import json
import pathlib
import re
import sys
import traceback

import news
import report
from report import get, num, STOCK

TZ = dt.timezone(dt.timedelta(hours=8))
ROOT = pathlib.Path(__file__).resolve().parent
OUT = ROOT / "reports" / "warrant"
DATA = ROOT / "data" / "warrant"
K = 20               # 每張表列幾檔
MIN_WAMT = 1.0       # 偏多／偏空榜：當天該股權證總成交金額至少 100 萬元（百萬元）
BIG_MOVE = 3.0       # 漲跌幅 ≥ 3% 時提醒：避險數字可能被股價波動放大

LISTED_TYPES = [("0999", 1), ("0999P", -1), ("0999C", 1), ("0999B", -1), ("0999X", 1), ("0999Y", -1)]
OTC_APIS = ["tpex_warrant_daily_quts", "tpex_warrant_wcb_daily_quts", "tpex_warrant_wxy_daily_quts"]


def now():
    return dt.datetime.now(TZ)


class NotReady(Exception):
    pass


# ---------- 抓資料 ----------
def fetch_warrants(d):
    """回傳 [(權證代號, 標的代號, 方向 1=認購/牛 -1=認售/熊, 成交金額元)]"""
    D, RD = d.strftime("%Y%m%d"), f"{d.year - 1911}{d:%m%d}"
    rows = []
    for typ, side in LISTED_TYPES:
        j = get(f"https://www.twse.com.tw/rwd/zh/afterTrading/MI_INDEX?date={D}&type={typ}&response=json")
        if j.get("stat") != "OK" or j.get("date") != D:
            if typ == "0999":
                raise NotReady("上市權證行情尚未公布")
            continue
        t = next((t for t in j.get("tables", []) if "標的代號" in (t.get("fields") or [])), None)
        if not t:
            continue
        F = t["fields"]
        ic, ia, iu = F.index("證券代號"), F.index("成交金額"), F.index("標的代號")
        for r in t.get("data", []):
            rows.append((r[ic].strip(), r[iu].strip(), side, num(r[ia])))
    n_listed = len(rows)
    for api in OTC_APIS:
        data = get(f"https://www.tpex.org.tw/openapi/v1/{api}")
        if not isinstance(data, list):
            continue
        data = [x for x in data if x.get("Code")]
        if api == OTC_APIS[0] and (not data or data[0].get("Date") != RD):
            raise NotReady("上櫃權證行情尚未公布")
        for x in data:
            if x.get("Date") != RD:
                continue
            name = x.get("Name", "")
            side = -1 if ("售" in name or "熊" in name) else 1
            rows.append((x["Code"].strip(), str(x.get("UnderlyingStockCode", "")).strip(), side,
                         num(x.get("TradeValue", 0))))
    print(f"權證：上市 {n_listed} 檔、上櫃 {len(rows) - n_listed} 檔", flush=True)
    return rows


def fetch_hedge(d):
    """回傳 {股票代號: 自營商避險買賣超張數}"""
    D, DS = d.strftime("%Y%m%d"), d.strftime("%Y/%m/%d")
    out = {}
    j = get(f"https://www.twse.com.tw/rwd/zh/fund/T86?date={D}&selectType=ALLBUT0999&response=json")
    if j.get("stat") != "OK" or j.get("date") != D:
        raise NotReady("上市三大法人資料尚未公布")
    F = j["fields"]
    ih = F.index("自營商買賣超股數(避險)")
    for r in j["data"]:
        out[r[0].strip()] = num(r[ih]) / 1000
    o = get(f"https://www.tpex.org.tw/www/zh-tw/insti/dailyTrade?type=Daily&sect=EW&date={DS}&response=json")
    t = (o.get("tables") or [{}])[0]
    if o.get("date") != D or not t.get("data"):
        raise NotReady("上櫃三大法人資料尚未公布")
    # 欄位依序：外資(不含自營)3、外資自營3、外資合計3、投信3、自營商(自行買賣)3、自營商(避險)3、自營商合計3、合計
    for r in t["data"]:
        out[r[0].strip()] = num(r[19]) / 1000
    return out


# ---------- 計算 ----------
def build(d):
    ws = fetch_warrants(d)
    hedge = fetch_hedge(d)
    q = report.fetch_quotes(d)
    if not q:
        raise NotReady("個股行情尚未公布")
    agg = {}
    for code, und, side, amt in ws:
        if not STOCK.match(und) or und not in q:
            continue
        a = agg.setdefault(und, dict(call=0.0, put=0.0, nc=0, np=0))
        if amt > 0:
            if side > 0:
                a["call"] += amt; a["nc"] += 1
            else:
                a["put"] += amt; a["np"] += 1
    rows = []
    for c in set(agg) | {c for c in hedge if c in q and STOCK.match(c)}:
        s = q.get(c)
        if not s or not (s["close"] == s["close"]):
            continue
        a = agg.get(c, dict(call=0.0, put=0.0, nc=0, np=0))
        h = hedge.get(c, 0.0)
        h = 0.0 if h != h else h
        prev = s["close"] - s["diff"] if s["diff"] == s["diff"] else float("nan")
        rows.append(dict(code=c, name=s["name"], mkt=s["mkt"], close=s["close"],
                         pct=(s["diff"] / prev * 100) if prev and prev == prev else float("nan"),
                         vol=s["vol"], call=a["call"] / 1e6, put=a["put"] / 1e6, nc=a["nc"], np=a["np"],
                         hl=h, ha=h * s["close"] / 1000,
                         hv=(h / s["vol"] * 100) if s["vol"] else float("nan")))
    return rows


# ---------- 畫圖 ----------
CSS = """body{margin:0;font-family:"Noto Sans CJK TC","Noto Sans TC",sans-serif;background:#f4f5f7;color:#222;width:760px}
header{padding:18px 22px;background:#263238;color:#fff} header h1{margin:0;font-size:26px}
header p{margin:6px 0 0;opacity:.85;font-size:14px}
h2{margin:14px 14px 6px;font-size:19px;padding:7px 12px;border-radius:8px;color:#fff}
table{border-collapse:collapse;margin:0 14px;width:732px;background:#fff;font-size:14px}
th{background:#eceff1;font-weight:600;padding:5px 4px;font-size:12.5px;color:#455a64}
td{padding:5px 4px;border-bottom:1px solid #eee;text-align:right;font-variant-numeric:tabular-nums}
td.l{text-align:left} td.n{color:#999;width:22px;text-align:center}
.up{color:#d32f2f}.dn{color:#2e7d32}.mu{color:#999}
.tag{display:inline-block;font-size:11px;padding:0 4px;border-radius:4px;margin-left:3px;background:#fff3e0;color:#e65100}
.bar{display:inline-block;height:9px;border-radius:2px;vertical-align:middle}
.note{color:#777;font-size:12px;margin:10px 16px 0;line-height:1.65}
footer{color:#999;font-size:12px;padding:6px 16px 18px}"""


def f1(x, d=1, sign=False):
    if x != x:
        return "—"
    return (f"{x:+,.{d}f}" if sign else f"{x:,.{d}f}")


def cls(x):
    return "up" if x == x and x > 0 else "dn" if x == x and x < 0 else ""


def tags(r, side):
    t = []
    if side > 0 and r["call"] > r["put"] * 2 and r["call"] >= 1:
        t.append("認購為主")
    if side < 0 and r["put"] > r["call"] and r["put"] >= 1:
        t.append("認售為主")
    if r["pct"] == r["pct"] and abs(r["pct"]) >= BIG_MOVE and (r["pct"] > 0) == (side > 0):
        t.append("大漲" if r["pct"] > 0 else "大跌")
    return "".join(f"<span class=tag>{x}</span>" for x in t)


def hedge_table(rows, side):
    mx = max([abs(r["ha"]) for r in rows] + [1e-9])
    h = ("<table><tr><th></th><th class=l style='text-align:left'>股票</th><th>收盤</th><th>漲跌%</th>"
         "<th>避險買賣超<br>張</th><th>金額<br>百萬</th><th>佔成交量</th><th>認購成交<br>百萬</th><th>認售成交<br>百萬</th></tr>")
    for i, r in enumerate(rows, 1):
        col = "#e57373" if side > 0 else "#81c784"
        h += (f"<tr><td class=n>{i}</td><td class=l><b>{html.escape(r['name'])}</b> <span class=mu>{r['code']}</span>{tags(r, side)}"
              f"<br><span class=bar style='width:{max(3, 150 * abs(r['ha']) / mx):.0f}px;background:{col}'></span></td>"
              f"<td>{r['close']:g}</td><td class={cls(r['pct'])}>{f1(r['pct'], 2, True)}</td>"
              f"<td class={cls(r['hl'])}>{f1(r['hl'], 0, True)}</td><td class={cls(r['ha'])}><b>{f1(r['ha'], 1, True)}</b></td>"
              f"<td>{f1(r['hv'], 1)}%</td><td>{f1(r['call'])}</td><td>{f1(r['put'])}</td></tr>")
    if not rows:
        h += "<tr><td colspan=9 class=mu style='text-align:center'>無</td></tr>"
    return h + "</table>"


def hot_table(rows, key):
    h = ("<table><tr><th></th><th style='text-align:left'>股票</th><th>收盤</th><th>漲跌%</th>"
         "<th>認購成交<br>百萬</th><th>認售成交<br>百萬</th><th>購÷售</th><th>有成交檔數<br>購／售</th><th>避險買賣超<br>百萬</th></tr>")
    for i, r in enumerate(rows, 1):
        ratio = r["call"] / r["put"] if r["put"] > 0 else float("inf")
        rs = "∞" if ratio == float("inf") else f"{ratio:.1f}"
        bold = lambda k, v: f"<b>{v}</b>" if k == key else v  # noqa: E731
        h += (f"<tr><td class=n>{i}</td><td class=l><b>{html.escape(r['name'])}</b> <span class=mu>{r['code']}</span></td>"
              f"<td>{r['close']:g}</td><td class={cls(r['pct'])}>{f1(r['pct'], 2, True)}</td>"
              f"<td>{bold('call', f1(r['call']))}</td><td>{bold('put', f1(r['put']))}</td><td>{rs}</td>"
              f"<td>{r['nc']}／{r['np']}</td><td class={cls(r['ha'])}>{f1(r['ha'], 1, True)}</td></tr>")
    return h + "</table>"


def page(title, sub, body, note):
    return (f"<!doctype html><html><head><meta charset=utf-8><style>{CSS}</style></head><body>"
            f"<header><h1>{title}</h1><p>{sub}</p></header>{body}<p class=note>{note}</p>"
            "<footer>資料：臺灣證券交易所、證券櫃檯買賣中心（盤後）｜Tim製作｜僅供參考，非投資建議</footer></body></html>")


# ---------- 主程式 ----------
def run(d, force):
    D = d.strftime("%Y%m%d")
    day = OUT / D
    if (day / "analysis.json").exists() and not force:
        return f"OK {D} 已經產生過"
    rows = build(d)
    tot_c = sum(r["call"] for r in rows)
    tot_p = sum(r["put"] for r in rows)
    pool = [r for r in rows if r["call"] + r["put"] >= MIN_WAMT]
    bull = sorted([r for r in pool if r["ha"] > 0], key=lambda r: -r["ha"])[:K]
    bear = sorted([r for r in pool if r["ha"] < 0], key=lambda r: r["ha"])[:K]
    hot_c = sorted([r for r in rows if r["call"] > 0], key=lambda r: -r["call"])[:K]
    hot_p = sorted([r for r in rows if r["put"] > 0], key=lambda r: -r["put"])[:K]

    day.mkdir(parents=True, exist_ok=True)
    DATA.mkdir(parents=True, exist_ok=True)
    sub = (f"上市＋上櫃個股｜全市場權證成交：認購 {tot_c / 100:,.1f} 億、認售 {tot_p / 100:,.1f} 億")
    n1 = ("避險買賣超＝自營商（避險）買賣超，金額＝張數×收盤價。投資人買認購、賣認售時，發行券商會買股票避險（買超）；"
          "投資人買認售、賣認購時，券商會賣股票（賣超）。股價大漲大跌時券商也會調整避險，數字會被放大（漲跌 ≥3% 標「大漲／大跌」）。<br>"
          f"只列當天權證總成交 ≥ {MIN_WAMT:g} 百萬元的股票。佔成交量＝避險買賣超張數÷當天股票成交張數。"
          "「認購為主」＝認購成交金額 > 認售 2 倍；「認售為主」＝認售成交金額 > 認購。")
    b1 = (f"<h2 style='background:#c62828'>偏多：避險買超前 {len(bull)} 名</h2>{hedge_table(bull, 1)}"
          f"<h2 style='background:#2e7d32'>偏空：避險賣超前 {len(bear)} 名</h2>{hedge_table(bear, -1)}")
    p1 = day / f"權證籌碼_偏多偏空_{D}.png"
    report.shot(p1, page(f"權證籌碼 偏多／偏空 {d:%Y/%m/%d}", sub, b1, n1))
    n2 = ("把同一檔股票的所有權證加總：認購含牛證、認售含熊證；金額單位百萬元。"
          "成交金額只代表熱度，不分買賣方向；方向請搭配右邊的避險買賣超（正＝偏多、負＝偏空）。")
    b2 = (f"<h2 style='background:#ad1457'>認購權證成交金額前 {len(hot_c)} 名</h2>{hot_table(hot_c, 'call')}"
          f"<h2 style='background:#00695c'>認售權證成交金額前 {len(hot_p)} 名</h2>{hot_table(hot_p, 'put')}")
    p2 = day / f"權證籌碼_成交熱度_{D}.png"
    report.shot(p2, page(f"權證成交熱度 {d:%Y/%m/%d}", sub, b2, n2))

    keep = lambda r: dict(code=r["code"], name=r["name"], close=r["close"], pct=round(r["pct"], 2),  # noqa: E731
                          hedge_lots=round(r["hl"]), hedge_m=round(r["ha"], 1), hedge_vol_pct=round(r["hv"], 1),
                          call_m=round(r["call"], 1), put_m=round(r["put"], 1), n_call=r["nc"], n_put=r["np"],
                          tags=re.findall(r">([^<]+)</span>", tags(r, 1 if r["ha"] > 0 else -1)))
    ana = dict(date=D, total_call_m=round(tot_c, 1), total_put_m=round(tot_p, 1),
               bull=[keep(r) for r in bull], bear=[keep(r) for r in bear],
               hot_call=[keep(r) for r in hot_c], hot_put=[keep(r) for r in hot_p])
    (day / "analysis.json").write_text(json.dumps(ana, ensure_ascii=False, indent=1), encoding="utf-8")
    L = [f"# 權證籌碼日報 {d:%Y/%m/%d}", "", sub, ""]
    for title, lst in (("偏多（避險買超）", bull), ("偏空（避險賣超）", bear)):
        L.append(f"## {title}")
        L += [f"{i}. {r['name']}({r['code']}) 避險 {r['hl']:+,.0f} 張／{r['ha']:+,.1f} 百萬，漲跌 {f1(r['pct'], 2, True)}%，"
              f"認購 {r['call']:.1f}／認售 {r['put']:.1f} 百萬" for i, r in enumerate(lst, 1)]
        L.append("")
    for title, lst in (("認購成交熱門", hot_c), ("認售成交熱門", hot_p)):
        L.append(f"## {title}")
        L += [f"{i}. {r['name']}({r['code']}) 認購 {r['call']:.1f}／認售 {r['put']:.1f} 百萬，避險 {r['ha']:+,.1f} 百萬，"
              f"漲跌 {f1(r['pct'], 2, True)}%" for i, r in enumerate(lst, 1)]
        L.append("")
    (day / "summary.md").write_text("\n".join(L), encoding="utf-8")
    with open(DATA / f"{D}.csv", "w", encoding="utf-8-sig", newline="") as fp:
        w = csv.writer(fp)
        w.writerow(["日期", "市場", "代號", "名稱", "收盤", "漲跌%", "成交張數", "認購成交(百萬)", "認售成交(百萬)",
                    "認購有成交檔數", "認售有成交檔數", "自營商避險買賣超(張)", "避險金額(百萬)", "避險佔成交量%"])
        for r in sorted(rows, key=lambda r: -(r["call"] + r["put"])):
            w.writerow([f"{d:%Y-%m-%d}", r["mkt"], r["code"], r["name"], r["close"], f1(r["pct"], 2), round(r["vol"]),
                        round(r["call"], 2), round(r["put"], 2), r["nc"], r["np"], round(r["hl"]), round(r["ha"], 2),
                        f1(r["hv"], 2)])
    (OUT / "latest.json").write_text(json.dumps(dict(
        date=D, files=[str(p.relative_to(ROOT)) for p in (p1, p2)],
        summary=str((day / "summary.md").relative_to(ROOT)), analysis=str((day / "analysis.json").relative_to(ROOT))),
        ensure_ascii=False, indent=1), encoding="utf-8")
    return f"OK {D} 偏多 {len(bull)} 檔、偏空 {len(bear)} 檔；認購 {tot_c / 100:.1f} 億、認售 {tot_p / 100:.1f} 億"


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    force = "--force" in sys.argv
    OUT.mkdir(parents=True, exist_ok=True)
    d = dt.datetime.strptime(args[0], "%Y%m%d").date() if args else now().date()
    D = f"{d:%Y%m%d}"
    try:
        if not news.is_trading(d):
            msg = f"HOLIDAY {D} 台股休市"
        else:
            msg = run(d, force)
    except NotReady as e:
        msg = f"NOT_READY {D} {e}"
    except Exception:  # noqa: BLE001
        msg = f"ERROR {D}\n" + traceback.format_exc()
    (OUT / "last_run.txt").write_text(f"{now():%Y-%m-%d %H:%M:%S} 台北時間\n{msg}\n", encoding="utf-8")
    print(msg)
    if msg.startswith("ERROR"):
        sys.exit(1)


if __name__ == "__main__":
    main()
