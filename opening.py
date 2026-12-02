"""開盤漲跌分布（上市＋上櫃，前一交易日成交量前 30 名）

流程（由 Claude 排程約 08:50 觸發）：
  1. 08:55 前：用前一交易日的 data/margin/YYYYMMDD.csv（沒有就線上抓）選出成交張數前 30 的個股（不含 ETF）
  2. 等到 09:00 開盤，每 2 秒向證交所即時行情（mis.twse.com.tw）抓開盤價
  3. 30 檔都有開盤價（或漲跌停鎖住）就立刻畫圖；最晚 09:01:00 也一定出圖（沒成交的另外標註）
開盤漲跌幅 = （開盤價 − 昨收）÷ 昨收
分組：≥+4%｜+2～+4%｜+0.5～+2%｜−0.5～+0.5%｜−2～−0.5%｜−4～−2%｜≤−4%

輸出：reports/opening/YYYYMMDD/開盤漲跌分布_YYYYMMDD.png、result.json；
      reports/opening/latest.json；reports/opening/last_run.txt
last_run.txt：第 1 行執行時間；第 2 行「狀態 日期 說明」，狀態為 OK / HOLIDAY / ERROR。

用法：python opening.py [--force]
"""
import csv
import datetime as dt
import html
import json
import pathlib
import sys
import time
import traceback

import requests

import news
import report

TZ = dt.timezone(dt.timedelta(hours=8))
ROOT = pathlib.Path(__file__).resolve().parent
OUT = ROOT / "reports" / "opening"
DATA = ROOT / "data" / "margin"
TOPN = 30
DEADLINE = dt.time(9, 1, 0)   # 最晚這個時間一定出圖
UA = {"User-Agent": report.UA["User-Agent"], "Accept": "application/json, text/plain, */*",
      "Referer": "https://mis.twse.com.tw/stock/index.jsp"}

GROUPS = [  # (標籤, 判斷式, 顏色)
    ("+4% 以上", lambda p: p >= 4, "#b71c1c"),
    ("+2% ～ +4%", lambda p: 2 <= p < 4, "#e53935"),
    ("+0.5% ～ +2%", lambda p: 0.5 <= p < 2, "#ef9a9a"),
    ("−0.5% ～ +0.5%", lambda p: -0.5 < p < 0.5, "#9e9e9e"),
    ("−2% ～ −0.5%", lambda p: -2 < p <= -0.5, "#a5d6a7"),
    ("−4% ～ −2%", lambda p: -4 < p <= -2, "#43a047"),
    ("−4% 以下", lambda p: p <= -4, "#1b5e20"),
]


def now():
    return dt.datetime.now(TZ)


# ---------- 1. 選出前 30 ----------
def top30(prev):
    fn = DATA / f"{prev:%Y%m%d}.csv"
    rows = []
    if fn.exists():
        with fn.open(encoding="utf-8-sig") as f:
            for r in csv.DictReader(f):
                if report.STOCK.match(r["代號"]):
                    rows.append(dict(mkt=r["市場"], code=r["代號"], name=r["名稱"],
                                     vol=report.num(r["成交張數"]), close=report.num(r["收盤"])))
        src = f"data/margin/{fn.name}"
    else:
        q = report.fetch_quotes(prev) or {}
        rows = [dict(mkt=v["mkt"], code=c, name=v["name"], vol=v["vol"], close=v["close"]) for c, v in q.items()]
        src = "證交所／櫃買中心盤後資料"
    rows = [r for r in rows if r["vol"] == r["vol"]]
    rows.sort(key=lambda r: -r["vol"])
    for i, r in enumerate(rows[:TOPN], 1):
        r["rank"] = i
    return rows[:TOPN], src


# ---------- 2. 抓開盤價 ----------
def fnum(s):
    try:
        v = float(str(s).replace(",", ""))
        return v if v > 0 else None
    except (TypeError, ValueError):
        return None


def first(s):
    return fnum(str(s or "").split("_")[0])


def mis(sess, stocks):
    ex = [f"{'tse' if s['mkt'] == '市' else 'otc'}_{s['code']}.tw" for s in stocks] + ["tse_t00.tw", "otc_o00.tw"]
    url = ("https://mis.twse.com.tw/stock/api/getStockInfo.jsp?json=1&delay=0&ex_ch="
           + "|".join(ex) + f"&_={int(time.time() * 1000)}")
    r = sess.get(url, headers=UA, timeout=8)
    r.raise_for_status()
    return r.json().get("msgArray", [])


def poll(stocks, today):
    sess = requests.Session()
    try:
        sess.get("https://mis.twse.com.tw/stock/index.jsp", headers=UA, timeout=8)
    except Exception:  # noqa: BLE001
        pass
    D = today.strftime("%Y%m%d")
    open_at = dt.datetime.combine(today, dt.time(9, 0, 1), TZ)
    while now() < open_at:
        time.sleep(min(5, max(0.2, (open_at - now()).total_seconds())))
    deadline = dt.datetime.combine(today, DEADLINE, TZ)
    res, idx, errs = {}, {}, 0
    while True:
        try:
            for m in mis(sess, stocks):
                if m.get("d") != D:
                    continue  # 還是昨天的資料
                c, y = m.get("c"), fnum(m.get("y"))
                if c in ("t00", "o00"):
                    o = fnum(m.get("o")) or fnum(m.get("z"))
                    if o and y:
                        idx[c] = dict(o=o, y=y, pct=(o / y - 1) * 100)
                    continue
                o = fnum(m.get("o"))
                st = None
                if not o:  # 還沒成交：檢查是否漲跌停鎖住
                    u, w = fnum(m.get("u")), fnum(m.get("w"))
                    b, a = first(m.get("b")), first(m.get("a"))
                    if u and b and abs(b - u) < 1e-6 and not a:
                        o, st = u, "漲停鎖住"
                    elif w and a and abs(a - w) < 1e-6 and not b:
                        o, st = w, "跌停鎖住"
                if o and y:
                    res[c] = dict(open=o, y=y, pct=(o / y - 1) * 100, note=st, t=m.get("t"))
        except Exception as e:  # noqa: BLE001
            errs += 1
            print("mis 抓取失敗：", e, flush=True)
        done = all(s["code"] in res and not res[s["code"]]["note"] for s in stocks)
        if done or now() >= deadline:
            break
        time.sleep(2)
    return res, idx, errs


# ---------- 3. 畫圖 ----------
CSS = """body{margin:0;font-family:"Noto Sans CJK TC","Noto Sans TC",sans-serif;background:#f4f5f7;color:#222;width:760px}
header{padding:20px 24px;background:#263238;color:#fff} header h1{margin:0;font-size:28px}
header p{margin:6px 0 0;opacity:.85;font-size:15px}
.sum{display:flex;gap:10px;padding:14px 16px 4px}
.sum div{flex:1;background:#fff;border-radius:10px;padding:10px;text-align:center;font-size:14px;color:#555}
.sum b{display:block;font-size:30px}
.bars{background:#fff;margin:10px 16px;border-radius:10px;padding:10px 14px}
.br{display:flex;align-items:center;margin:5px 0;font-size:14px}
.br .l{width:120px;white-space:nowrap} .br .bar{height:20px;border-radius:4px;margin-right:8px}
.br .n{font-weight:700}
.g{background:#fff;margin:10px 16px;border-radius:10px;overflow:hidden}
.g h2{margin:0;padding:8px 14px;font-size:17px;color:#fff}
.chips{display:flex;flex-wrap:wrap;gap:8px;padding:10px 12px}
.chip{border:1px solid #ddd;border-radius:8px;padding:5px 9px;font-size:15px;line-height:1.35;min-width:150px}
.chip .p{float:right;font-weight:700;margin-left:10px;font-variant-numeric:tabular-nums}
.chip small{display:block;color:#888;font-size:12px}
.empty{color:#aaa;padding:10px 14px;font-size:14px}
.note{color:#888;font-size:12px;margin:10px 20px 0;line-height:1.6}
footer{color:#999;font-size:12px;padding:6px 20px 18px}"""


def pct_s(p):
    return f"{p:+.2f}%"


def color(p):
    return "#d32f2f" if p > 0 else "#2e7d32" if p < 0 else "#555"


def render(path, today, prev, stocks, res, idx, t_done):
    groups = [[] for _ in GROUPS]
    missing = []
    for s in stocks:
        r = res.get(s["code"])
        if not r:
            missing.append(s)
            continue
        s.update(r)
        for i, (_, f, _) in enumerate(GROUPS):
            if f(round(r["pct"], 2)):
                groups[i].append(s)
                break
    up = sum(len(g) for g in groups[:3])
    flat = len(groups[3])
    down = sum(len(g) for g in groups[4:])
    mx = max([len(g) for g in groups] + [1])

    ix = []
    for c, nm in (("t00", "加權指數"), ("o00", "櫃買指數")):
        if c in idx:
            ix.append(f"{nm} {idx[c]['o']:,.2f}（{pct_s(idx[c]['pct'])}）")
    head = (f"<header><h1>開盤漲跌分布 {today:%Y/%m/%d}</h1>"
            f"<p>上市＋上櫃｜前一交易日（{prev:%m/%d}）成交量前 {len(stocks)} 名｜資料時間 {t_done}</p>"
            + (f"<p>{'　'.join(ix)}</p>" if ix else "") + "</header>")
    summ = (f"<div class=sum><div>開高（≥+0.5%）<b style='color:#d32f2f'>{up}</b></div>"
            f"<div>平盤附近<b style='color:#555'>{flat}</b></div>"
            f"<div>開低（≤−0.5%）<b style='color:#2e7d32'>{down}</b></div>"
            + (f"<div>尚未成交<b style='color:#999'>{len(missing)}</b></div>" if missing else "") + "</div>")
    bars = "".join(
        f"<div class=br><span class=l>{lab}</span>"
        f"<span class=bar style='width:{max(4, 480 * len(g) / mx) if g else 4}px;background:{col}'></span>"
        f"<span class=n>{len(g)} 檔</span></div>" for (lab, _, col), g in zip(GROUPS, groups))
    secs = ""
    for (lab, _, col), g in zip(GROUPS, groups):
        g.sort(key=lambda s: -s["pct"])
        chips = "".join(
            f"<div class=chip><span class=p style='color:{color(s['pct'])}'>{pct_s(s['pct'])}</span>"
            f"{html.escape(s['name'])} <span style='color:#888'>{s['code']}</span>"
            f"<small>開 {s['open']:g}／昨收 {s['y']:g}｜昨量第 {s['rank']} 名 {s['vol']:,.0f} 張"
            + (f"｜<b style='color:{color(s['pct'])}'>{s['note']}</b>" if s.get("note") else "")
            + "</small></div>" for s in g) or "<div class=empty>無</div>"
        fg = "#fff" if col not in ("#ef9a9a", "#a5d6a7", "#9e9e9e") else "#222"
        secs += f"<div class=g><h2 style='background:{col};color:{fg}'>{lab}（{len(g)} 檔）</h2><div class=chips>{chips}</div></div>"
    if missing:
        chips = "".join(f"<div class=chip>{html.escape(s['name'])} <span style='color:#888'>{s['code']}</span>"
                        f"<small>昨量第 {s['rank']} 名 {s['vol']:,.0f} 張</small></div>" for s in missing)
        secs += f"<div class=g><h2 style='background:#bdbdbd;color:#222'>出圖時尚未成交（{len(missing)} 檔）</h2><div class=chips>{chips}</div></div>"
    note = ("<p class=note>開盤漲跌幅 = （開盤價 − 昨收）÷ 昨收。分組邊界：+0.5%、+2%、+4% 歸入較高一組；"
            "−0.5%、−2%、−4% 歸入較低一組；介於 −0.5% 與 +0.5% 之間為平盤附近。<br>"
            "前 30 名為前一交易日上市＋上櫃個股成交張數排名（不含 ETF）。「漲停／跌停鎖住」表示開盤未成交、以漲跌停價計算。</p>")
    page = (f"<!doctype html><html><head><meta charset=utf-8><style>{CSS}</style></head><body>"
            f"{head}{summ}<div class=bars>{bars}</div>{secs}{note}"
            "<footer>資料：臺灣證券交易所基本市況報導（即時）、證交所／櫃買中心盤後資料｜僅供參考，非投資建議</footer></body></html>")
    report.shot(path, page)
    return groups, missing


# ---------- 主程式 ----------
def main():
    force = "--force" in sys.argv
    OUT.mkdir(parents=True, exist_ok=True)
    status = OUT / "last_run.txt"
    start = now()
    today = start.date()
    D = f"{today:%Y%m%d}"
    msg = "ERROR 未知錯誤"
    try:
        day_dir = OUT / D
        if not news.is_trading(today):
            msg = f"HOLIDAY {D} 今天台股休市"
        elif (day_dir / "result.json").exists() and not force:
            msg = f"OK {D} 已經產生過"
        else:
            prev = news.prev_trading(today)
            stocks, src = top30(prev)
            if len(stocks) < TOPN:
                raise RuntimeError(f"前一交易日 {prev} 資料不足，只有 {len(stocks)} 檔")
            print(f"{now():%H:%M:%S} 前 30 名已選好（{src}）：" + "、".join(s["name"] for s in stocks), flush=True)
            res, idx, errs = poll(stocks, today)
            if not res:
                raise RuntimeError(f"抓不到今天的開盤價（mis.twse 失敗 {errs} 次）")
            t_done = now()
            day_dir.mkdir(parents=True, exist_ok=True)
            png = day_dir / f"開盤漲跌分布_{D}.png"
            groups, missing = render(png, today, prev, stocks, res, idx, f"{t_done:%H:%M:%S}")
            out = dict(date=D, prev=f"{prev:%Y%m%d}", source=src, data_time=f"{t_done:%H:%M:%S}",
                       index={k: round(v["pct"], 2) for k, v in idx.items()},
                       groups=[dict(label=lab, stocks=[dict(code=s["code"], name=s["name"], mkt=s["mkt"],
                                                            pct=round(s["pct"], 2), open=s["open"], y=s["y"],
                                                            note=s.get("note")) for s in g])
                               for (lab, _, _), g in zip(GROUPS, groups)],
                       missing=[dict(code=s["code"], name=s["name"]) for s in missing])
            (day_dir / "result.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
            (OUT / "latest.json").write_text(json.dumps(dict(date=D, files=[str(png.relative_to(ROOT))],
                                                             result=str((day_dir / "result.json").relative_to(ROOT))),
                                                        ensure_ascii=False, indent=1), encoding="utf-8")
            up = sum(len(g) for g in groups[:3])
            down = sum(len(g) for g in groups[4:])
            msg = (f"OK {D} 資料時間 {t_done:%H:%M:%S}：開高 {up}、平盤 {len(groups[3])}、開低 {down}"
                   + (f"、未成交 {len(missing)}" if missing else ""))
    except Exception:  # noqa: BLE001
        msg = f"ERROR {D}\n" + traceback.format_exc()
    status.write_text(f"{now():%Y-%m-%d %H:%M:%S} 台北時間\n{msg}\n", encoding="utf-8")
    print(msg)
    if msg.startswith("ERROR"):
        sys.exit(1)


if __name__ == "__main__":
    main()
