"""台股融資增減日報（上市＋上櫃）

條件：
  - 成交量前 100（個股，排除 ETF）
  - 篩選：融資佔股本（今日融資餘額 ÷ 發行張數）> 1%
  - 排序：融資增減幅（融資增減 ÷ 前日融資餘額），增幅前 20、減幅前 20
輸出：reports/YYYYMMDD/ 2 張融資 PNG + summary.md，並更新 reports/latest.json

每天另存全市場原始資料：data/margin/YYYYMMDD.csv

用法：python report.py [YYYYMMDD] [--force]
      python report.py --backfill 起日 迄日   （只補存 CSV）
"""
import datetime as dt
import html
import json
import pathlib
import re
import subprocess
import sys
import time
import traceback

import requests
from PIL import Image, ImageChops

TZ = dt.timezone(dt.timedelta(hours=8))
TOPN, TH, K = 100, 1.0, 20
PRICE_MAX = 500  # 收盤價需小於此值
MIN_VOL = 5000  # 當日成交張數需大於此值
ROOT = pathlib.Path(__file__).resolve().parent
OUT = ROOT / "reports"
UA = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
                    "(KHTML, like Gecko) Chrome/130.0 Safari/537.36",
      "Accept": "application/json, text/plain, */*"}
STOCK = re.compile(r"^[1-9]\d{3}$")


def num(s):
    try:
        return float(str(s).replace(",", "").strip())
    except ValueError:
        return float("nan")


def get(url):
    last = None
    for i in range(4):
        try:
            r = requests.get(url, headers=UA, timeout=40)
            r.raise_for_status()
            time.sleep(2)  # 避免太密集被擋
            return r.json()
        except Exception as e:  # noqa: BLE001
            last = e
            time.sleep(5 * (i + 1))
    raise RuntimeError(f"抓取失敗：{url}\n{last}")


def idx(fields, name):
    clean = [re.sub(r"<[^>]+>", "", f).strip() for f in fields]
    return clean.index(name)


def fetch(d):
    """回傳該交易日所有個股資料；資料尚未公布或非交易日回傳 None。"""
    D, DS, RD = d.strftime("%Y%m%d"), d.strftime("%Y/%m/%d"), f"{d.year - 1911}/{d:%m/%d}"

    j = get(f"https://www.twse.com.tw/rwd/zh/marginTrading/MI_MARGN?date={D}&selectType=ALL&response=json")
    if j.get("stat") != "OK" or j.get("date") != D:
        return None
    m = get(f"https://www.twse.com.tw/rwd/zh/afterTrading/MI_INDEX?date={D}&type=ALLBUT0999&response=json")
    if m.get("stat") != "OK":
        return None
    q = get(f"https://www.twse.com.tw/rwd/zh/fund/MI_QFIIS?date={D}&selectType=ALLBUT0999&response=json")
    o = get(f"https://www.tpex.org.tw/www/zh-tw/afterTrading/otc?date={DS}&type=EW&response=json")
    mj = get(f"https://www.tpex.org.tw/web/stock/margin_trading/margin_balance/margin_bal_result.php?l=zh-tw&d={RD}&o=json")
    if not o.get("tables") or o["tables"][0].get("date") != RD or not o["tables"][0].get("data"):
        return None
    if not mj.get("tables") or mj["tables"][0].get("date") != RD or not mj["tables"][0].get("data"):
        return None

    # 上市
    vt = next(t for t in m["tables"] if "證券代號" in t.get("fields", []) and "成交股數" in t.get("fields", []))
    F = lambda n: idx(vt["fields"], n)  # noqa: E731
    qdata = q.get("data") or q["tables"][0]["data"]
    shares = {r[0].strip(): num(r[3]) for r in qdata}
    mt = next(t for t in j["tables"] if "代號" in t.get("fields", []))
    mg = {r[0].strip(): (num(r[5]), num(r[6])) for r in mt["data"]}
    # 上櫃
    ot = o["tables"][0]
    G = lambda n: idx(ot["fields"], n)  # noqa: E731
    mo = mj["tables"][0]
    H = lambda n: idx(mo["fields"], n)  # noqa: E731
    om = {r[0].strip(): (num(r[H("前資餘額(張)")]), num(r[H("資餘額")])) for r in mo["data"]}

    rows = []

    def add(mkt, code, name, close, chg, sh, vol, amt, g):
        if not STOCK.match(code):
            return
        rows.append(dict(mkt=mkt, code=code, name=name, close=close.strip(), chg=chg.strip(),
                         lots=sh / 1000, vol=round(vol / 1000), amt=amt / 1e8,
                         p=g[0] if g else None, t=g[1] if g else None))

    for r in vt["data"]:
        c = r[0].strip()
        sign = re.sub(r"<[^>]+>", "", r[F("漲跌(+/-)")] or "").strip()
        add("市", c, r[1].strip(), r[F("收盤價")], sign + r[F("漲跌價差")], shares.get(c, 0),
            num(r[F("成交股數")]), num(r[F("成交金額")]), mg.get(c))
    for r in ot["data"]:
        c = r[0].strip()
        add("櫃", c, r[1].strip(), r[G("收盤")], r[G("漲跌")], num(r[G("發行股數")]),
            num(r[G("成交股數")]), num(r[G("成交金額(元)")]), om.get(c))
    return rows


# ---------- 爆量上漲股 ----------
SURGE_PCT, SURGE_VOL, SURGE_RATIO = 5.0, 1500, 1.5  # 成交門檻：2026/12/14 起 5,000 → 3,000 張，2026/12/24 起 1,500 張


def fetch_quotes(d):
    """某交易日上市＋上櫃個股的開高低收與成交量；非交易日回傳 None。"""
    D, DS, RD = d.strftime("%Y%m%d"), d.strftime("%Y/%m/%d"), f"{d.year - 1911}/{d:%m/%d}"
    m = get(f"https://www.twse.com.tw/rwd/zh/afterTrading/MI_INDEX?date={D}&type=ALLBUT0999&response=json")
    if m.get("stat") != "OK":
        return None
    o = get(f"https://www.tpex.org.tw/www/zh-tw/afterTrading/otc?date={DS}&type=EW&response=json")
    if not o.get("tables") or o["tables"][0].get("date") != RD or not o["tables"][0].get("data"):
        return None
    out = {}
    vt = next(t for t in m["tables"] if "證券代號" in t.get("fields", []) and "成交股數" in t.get("fields", []))
    F = lambda n: idx(vt["fields"], n)  # noqa: E731
    for r in vt["data"]:
        c = r[0].strip()
        if not STOCK.match(c):
            continue
        sign = re.sub(r"<[^>]+>", "", r[F("漲跌(+/-)")] or "").strip()
        diff = num(r[F("漲跌價差")]) * (-1 if sign == "-" else 1)
        out[c] = dict(mkt="市", name=r[1].strip(), open=num(r[F("開盤價")]), high=num(r[F("最高價")]),
                      low=num(r[F("最低價")]), close=num(r[F("收盤價")]), diff=diff,
                      vol=num(r[F("成交股數")]) / 1000, amt=num(r[F("成交金額")]) / 1e8)
    ot = o["tables"][0]
    G = lambda n: idx(ot["fields"], n)  # noqa: E731
    for r in ot["data"]:
        c = r[0].strip()
        if not STOCK.match(c):
            continue
        out[c] = dict(mkt="櫃", name=r[1].strip(), open=num(r[G("開盤")]), high=num(r[G("最高")]),
                      low=num(r[G("最低")]), close=num(r[G("收盤")]), diff=num(str(r[G("漲跌")]).replace(" ", "")),
                      vol=num(r[G("成交股數")]) / 1000, amt=num(r[G("成交金額(元)")]) / 1e8)
    return out


def prev_quotes(d, need=6):
    """往前找 need 個交易日的行情（不含 d），由近到遠。"""
    res, day = [], d
    for _ in range(20):
        day -= dt.timedelta(days=1)
        if day.weekday() >= 5:
            continue
        q = fetch_quotes(day)
        if q:
            res.append((day, q))
            if len(res) >= need:
                break
    return res


def surge(today, prev5):
    out = []
    for c, r in today.items():
        pv = [p[c]["vol"] for p in prev5 if c in p]
        if len(pv) < 5 or r["close"] != r["close"] or r["diff"] != r["diff"]:
            continue
        avg = sum(pv) / 5
        base = r["close"] - r["diff"]
        if avg <= 0 or base <= 0:
            continue
        pct = r["diff"] / base * 100
        if pct > SURGE_PCT and r["vol"] > SURGE_VOL and r["vol"] >= SURGE_RATIO * avg and r["close"] < PRICE_MAX:
            out.append(dict(r, code=c, pct=pct, avg=avg, ratio=r["vol"] / avg))
    return sorted(out, key=lambda x: -x["ratio"])


def rank(rows, key):
    top = sorted([r for r in rows if r[key] == r[key]], key=lambda r: -r[key])[:TOPN]
    out = []
    for i, r in enumerate(top, 1):
        r = dict(r, rk=i)
        if r["p"] and r["lots"] and r["t"] is not None:
            r["d"] = int(r["t"] - r["p"])
            r["mpct"] = r["t"] / r["lots"] * 100
            r["bal"] = r["d"] / r["p"] * 100
            out.append(r)
    pool = [r for r in out if r["mpct"] > TH and num(r["close"]) < PRICE_MAX and r["vol"] > MIN_VOL]
    inc = sorted([r for r in pool if r["d"] > 0], key=lambda r: -r["bal"])[:K]
    dec = sorted([r for r in pool if r["d"] < 0], key=lambda r: r["bal"])[:K]
    return pool, inc, dec


CSS = """body{margin:0;font-family:"Noto Sans CJK TC","Noto Sans TC",sans-serif;background:#f4f5f7;color:#222;width:760px}
header{padding:22px 24px;color:#fff} header h1{margin:0;font-size:28px} header p{margin:6px 0 0;opacity:.85;font-size:16px}
section{background:#fff;margin:14px;border-radius:12px;padding:12px 10px}
table{width:100%;border-collapse:collapse;font-size:16px}
th{background:#eef0f4;font-weight:500;font-size:13px;color:#555;padding:6px 3px;line-height:1.2}
td{text-align:right;padding:6px 4px;border-bottom:1px solid #eee;font-variant-numeric:tabular-nums}
td.i{text-align:center;color:#999;font-size:13px} td.nm{text-align:left;white-space:nowrap}
small{font-size:12px;opacity:.75} .tag{display:inline-block;font-size:11px;padding:0 4px;border-radius:4px;margin-left:4px;vertical-align:2px}
.市{background:#e8eefc;color:#3557b7}.櫃{background:#fdf0e1;color:#b4690e}
.note{color:#888;font-size:12px;margin:8px 4px 0} .empty{color:#888;text-align:center;padding:30px}
footer{color:#999;font-size:12px;padding:0 20px 18px}"""
UP, DN = "#d6312b", "#1a9447"


def col(v):
    f = num(v)
    return UP if f > 0 else DN if f < 0 else "#666"


def render(path, title, date_s, lst, kind, inc, pool_n):
    lab = "成交值<br>排名" if kind == "amt" else "成交量<br>排名"
    sz = "成交值<br>(億)" if kind == "amt" else "成交<br>張數"
    head = ["#", "個股", lab, sz, "融資<br>佔股本", "今日<br>融資餘額", "融資<br>增減", "融資<br>增減幅", "收盤<br>漲跌"]
    trs = []
    for i, r in enumerate(lst, 1):
        size = f"{r['amt']:.1f}" if kind == "amt" else f"{r['vol']:,}"
        d = r["d"]
        trs.append(
            f'<tr><td class=i>{i}</td><td class=nm>{html.escape(r["name"])}<span class="tag {r["mkt"]}">{r["mkt"]}</span>'
            f'<br><small>{r["code"]}</small></td><td>{r["rk"]}</td><td>{size}</td><td>{r["mpct"]:.2f}%</td>'
            f'<td>{int(r["t"]):,}</td><td style="color:{col(d)}">{d:+,}</td>'
            f'<td style="color:{col(d)}"><b>{r["bal"]:+.1f}%</b></td>'
            f'<td style="color:{col(r["chg"])}">{r["close"]}<br><small>{r["chg"]}</small></td></tr>')
    body = (f'<table><tr>{"".join(f"<th>{h}</th>" for h in head)}</tr>{"".join(trs)}</table>'
            if trs else '<p class=empty>今天沒有符合條件的股票</p>')
    bg = "#a8322d" if inc else "#1e6e44"
    page = (f'<!doctype html><meta charset=utf-8><style>{CSS}</style>'
            f'<header style="background:{bg}"><h1>{title}</h1><p>{date_s}　上市＋上櫃｜融資佔股本 &gt; {TH:g}%｜收盤 &lt; {PRICE_MAX} 元｜成交 &gt; {MIN_VOL:,} 張</p></header>'
            f'<section>{body}<p class=note>篩選：融資佔股本（今日融資餘額 ÷ 發行張數）&gt; {TH:g}%、收盤價 &lt; {PRICE_MAX} 元、當日成交 &gt; {MIN_VOL:,} 張，前{TOPN}名中符合 {pool_n} 檔，'
            f'本表列 {len(lst)} 檔。<br>排序：融資增減幅 = 融資增減 ÷ 前日融資餘額。市＝上市、櫃＝上櫃，融資單位：張。</p></section>'
            f'<footer>資料：臺灣證券交易所、證券櫃檯買賣中心｜僅供參考，非投資建議</footer>')
    shot(path, page)


def shot(path, page):
    tmp = path.with_suffix(".html")
    tmp.write_text(page, encoding="utf-8")
    raw = path.with_name("_raw.png")
    chrome = next(c for c in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser")
                  if subprocess.run(["which", c], capture_output=True).returncode == 0)
    subprocess.run([chrome, "--headless=new", "--no-sandbox", "--disable-gpu", "--hide-scrollbars",
                    "--force-device-scale-factor=2", "--window-size=760,2600", f"--screenshot={raw}",
                    tmp.as_uri()], check=True, capture_output=True)
    im = Image.open(raw).convert("RGB")
    bgc = Image.new("RGB", im.size, im.getpixel((im.width - 1, im.height - 1)))
    box = ImageChops.difference(im, bgc).getbbox()
    im.crop((0, 0, im.width, box[3] + 10)).save(path, optimize=True)
    raw.unlink()
    tmp.unlink()


def line(r):
    return f"{r['name']}({r['code']}) {r['bal']:+.1f}%"


def pc(x):
    return f"{x:+.2f}%" if x == x else "—"


TAGCSS = (".flag{display:inline-block;font-size:11px;padding:0 4px;border-radius:4px;margin:2px 3px 0 0;"
          "background:#f1f1f1;color:#555}.flag.hot{background:#fde8e7;color:#b3261e}.flag.cool{background:#e6f4ea;color:#1e6e44}")


def render_surge(path, date_s, lst):
    head = ["#", "個股", "收盤<br>漲幅", "成交<br>張數", "量比<br>(÷5日均)", "成交值<br>(億)",
            "融資<br>增減", "融資<br>增減幅", "融資<br>佔股本"]
    trs = []
    for i, r in enumerate(lst, 1):
        flags = "".join(f'<span class="flag {k}">{t}</span>' for k, t in r["flags"])
        d = r.get("d")
        md = (f'<td style="color:{col(d)}">{d:+,}</td><td style="color:{col(d)}">{r["bal"]:+.1f}%</td>'
              f'<td>{r["mpct"]:.2f}%</td>') if d is not None else "<td>—</td><td>—</td><td>—</td>"
        trs.append(
            f'<tr><td class=i>{i}</td><td class=nm>{html.escape(r["name"])}<span class="tag {r["mkt"]}">{r["mkt"]}</span>'
            f'<br><small>{r["code"]}</small><br>{flags}</td>'
            f'<td style="color:{UP}">{r["close"]:,.2f}<br><small>{r["pct"]:+.2f}%</small></td>'
            f'<td>{r["vol"]:,.0f}</td><td><b>{r["ratio"]:.2f}</b></td><td>{r["amt"]:.1f}</td>{md}</tr>')
    body = (f'<table><tr>{"".join(f"<th>{h}</th>" for h in head)}</tr>{"".join(trs)}</table>'
            if trs else '<p class=empty>今天沒有符合條件的股票</p>')
    page = (f'<!doctype html><meta charset=utf-8><style>{CSS}{TAGCSS}</style>'
            f'<header style="background:#8a3ffc"><h1>爆量上漲股（{len(lst)} 檔）</h1>'
            f'<p>{date_s}　上市＋上櫃｜漲幅 &gt; {SURGE_PCT:g}%、成交 &gt; {SURGE_VOL:,} 張、量 ≥ 5日均量 {SURGE_RATIO:g} 倍、收盤 &lt; {PRICE_MAX} 元</p></header>'
            f'<section>{body}<p class=note>量比 = 今日張數 ÷ 前 5 個交易日平均張數。融資欄為當日融資餘額變化。'
            f'<br>標記：連2日＝昨天也爆量上漲；融資增幅榜／減幅榜＝出現在今天融資報表（成交量前100）；'
            f'融資大增＝融資增幅 ≥ 5%；漲但融資減＝股價大漲但融資餘額減少。</p></section>'
            f'<footer>資料：臺灣證券交易所、證券櫃檯買賣中心｜僅供參考，非投資建議</footer>')
    shot(path, page)


def render_follow(path, date_s, prev_s, lst):
    head = ["#", "個股", "昨收", "開盤", "最高", "最低", "收盤", "收盤<br>vs開盤", "今日張數<br>(昨日)"]
    trs = []
    for i, r in enumerate(lst, 1):
        trs.append(
            f'<tr><td class=i>{i}</td><td class=nm>{html.escape(r["name"])}<span class="tag {r["mkt"]}">{r["mkt"]}</span>'
            f'<br><small>{r["code"]}</small><br><span class="flag {r["kind"][0]}">{r["kind"][1]}</span></td>'
            f'<td>{r["pclose"]:,.2f}</td>'
            + "".join(f'<td style="color:{col(r[k])}">{pc(r[k])}</td>' for k in ("o", "h", "l"))
            + f'<td style="color:{col(r["c"])}"><b>{pc(r["c"])}</b></td><td style="color:{col(r["co"])}">{pc(r["co"])}</td>'
            f'<td>{r["vol"]:,.0f}<br><small>({r["pvol"]:,.0f})</small></td></tr>')
    body = (f'<table><tr>{"".join(f"<th>{h}</th>" for h in head)}</tr>{"".join(trs)}</table>'
            if trs else '<p class=empty>昨天沒有爆量上漲股</p>')
    page = (f'<!doctype html><meta charset=utf-8><style>{CSS}{TAGCSS}</style>'
            f'<header style="background:#4a5568"><h1>昨日爆量股・今日表現</h1>'
            f'<p>{prev_s} 爆量上漲股 → {date_s} 走勢（漲跌都對昨收）</p></header>'
            f'<section>{body}<p class=note>用來觀察隔日沖：衝高回落、開高走低＝隔天有短線賣壓；續強＝買盤延續。</p></section>'
            f'<footer>資料：臺灣證券交易所、證券櫃檯買賣中心｜僅供參考，非投資建議</footer>')
    shot(path, page)


def follow_kind(r):
    c, h, co = r["c"], r["h"], r["co"]
    if c >= 9.5:
        return ("hot", "續強漲停")
    if c > 2:
        return ("hot", "續強")
    if h >= 2 and c <= 0:
        return ("cool", "衝高回落")
    if r["o"] > 0 and co < 0:
        return ("cool", "開高走低")
    if c <= -5:
        return ("cool", "重挫")
    return ("", "整理")


def build(d, rows):
    ds, date_s = d.strftime("%Y%m%d"), d.strftime("%Y/%m/%d")
    out = OUT / ds
    out.mkdir(parents=True, exist_ok=True)
    files, summary = [], [f"# 融資增減日報 {date_s}", ""]
    margin_lists = {}
    for n, (key, label) in enumerate([("vol", "成交量")]):
        pool, inc, dec = rank(rows, key)
        margin_lists[key] = (inc, dec)
        for m, (lst, is_inc, word) in enumerate([(inc, True, "增幅"), (dec, False, "減幅")]):
            fn = out / f"{n * 2 + m + 1}_{label}前{TOPN}_融資{word}_{ds}.png"
            render(fn, f"{label}前{TOPN}｜融資{word} 前{K}", date_s, lst, key, is_inc, len(pool))
            files.append(str(fn.relative_to(ROOT)))
            summary.append(f"- {label}前{TOPN}・融資{word}（{len(lst)} 檔）：" + ("、".join(line(r) for r in lst[:5]) or "無"))

    # ---- 爆量上漲股＋交叉分析 ----
    analysis = {"date": ds}
    today = fetch_quotes(d)
    prev = prev_quotes(d, 6)
    if today and len(prev) >= 6:
        pq = [q for _, q in prev]
        s_today = surge(today, pq[:5])
        s_prev = surge(pq[0], pq[1:6])
        prev_codes = {r["code"] for r in s_prev}
        byc = {r["code"]: r for r in rows}
        inc_codes = {r["code"] for k in margin_lists for r in margin_lists[k][0]}
        dec_codes = {r["code"] for k in margin_lists for r in margin_lists[k][1]}
        for r in s_today:
            m = byc.get(r["code"])
            if m and m["p"] and m["t"] is not None and m["lots"]:
                r["d"] = int(m["t"] - m["p"])
                r["bal"] = r["d"] / m["p"] * 100
                r["mpct"] = m["t"] / m["lots"] * 100
            fl = []
            if r["code"] in prev_codes:
                fl.append(("hot", "連2日"))
            if r["code"] in inc_codes:
                fl.append(("hot", "融資增幅榜"))
            if r["code"] in dec_codes:
                fl.append(("cool", "融資減幅榜"))
            if r.get("bal") is not None and r["bal"] >= 5:
                fl.append(("hot", "融資大增"))
            if r.get("d") is not None and r["d"] < 0:
                fl.append(("cool", "漲但融資減"))
            r["flags"] = fl
        fol = []
        for r in s_prev:
            t = today.get(r["code"])
            if not t or t["close"] != t["close"]:
                continue
            p = r["close"]
            f = dict(code=r["code"], name=r["name"], mkt=r["mkt"], pclose=p, vol=t["vol"], pvol=r["vol"],
                     o=(t["open"] / p - 1) * 100, h=(t["high"] / p - 1) * 100, l=(t["low"] / p - 1) * 100,
                     c=(t["close"] / p - 1) * 100, co=(t["close"] / t["open"] - 1) * 100)
            f["kind"] = follow_kind(f)
            fol.append(f)
        fol.sort(key=lambda x: -x["c"])
        prev_s = prev[0][0].strftime("%Y/%m/%d")
        fn = out / f"3_爆量上漲股_{ds}.png"
        render_surge(fn, date_s, s_today)
        files.append(str(fn.relative_to(ROOT)))
        fn = out / f"4_昨日爆量股今日表現_{ds}.png"
        render_follow(fn, date_s, prev_s, fol)
        files.append(str(fn.relative_to(ROOT)))

        summary += ["", f"## 爆量上漲股（{len(s_today)} 檔）"]
        for r in s_today:
            ms = f"融資 {r['d']:+,} 張（{r['bal']:+.1f}%，佔股本 {r['mpct']:.2f}%）" if r.get("d") is not None else "無融資資料"
            tags = "、".join(t for _, t in r["flags"])
            summary.append(f"- {r['name']}({r['code']}) 漲 {r['pct']:+.2f}%，{r['vol']:,.0f} 張，量比 {r['ratio']:.2f}，{ms}"
                           + (f"〔{tags}〕" if tags else ""))
        if fol:
            avg_c = sum(x["c"] for x in fol) / len(fol)
            avg_h = sum(x["h"] for x in fol) / len(fol)
            summary += ["", f"## 昨日（{prev_s}）爆量股今日表現（{len(fol)} 檔）",
                        f"- 平均：盤中最高 {avg_h:+.2f}%、收盤 {avg_c:+.2f}%；收紅 {sum(x['c'] > 0 for x in fol)} 檔、收黑 {sum(x['c'] < 0 for x in fol)} 檔"]
            for x in fol:
                summary.append(f"- {x['name']}({x['code']}) 開 {pc(x['o'])}、高 {pc(x['h'])}、收 {pc(x['c'])}〔{x['kind'][1]}〕")
        analysis.update(
            surge=[{k: r.get(k) for k in ("code", "name", "mkt", "close", "pct", "vol", "avg", "ratio", "amt", "d", "bal", "mpct")}
                   | {"flags": [t for _, t in r["flags"]]} for r in s_today],
            followup=[{k: x[k] for k in ("code", "name", "mkt", "pclose", "o", "h", "l", "c", "co", "vol", "pvol")}
                      | {"kind": x["kind"][1]} for x in fol],
            prev_date=prev[0][0].strftime("%Y%m%d"))
    else:
        summary += ["", "## 爆量上漲股", "- 前幾日行情資料不足，今天未產生"]

    # ---- 訊號回測追蹤 ----
    try:
        import signals
        sfiles, slines, sana = signals.run(d, out, shot, CSS)
        files += sfiles
        summary += slines
        if sana:
            analysis["signals"] = sana
    except Exception:  # noqa: BLE001
        summary += ["", "## 訊號回測追蹤", "- 產生失敗：" + traceback.format_exc().strip().splitlines()[-1]]

    analysis["margin"] = {k: {"inc": [{"code": r["code"], "name": r["name"], "bal": r["bal"], "d": r["d"], "mpct": r["mpct"]} for r in v[0]],
                              "dec": [{"code": r["code"], "name": r["name"], "bal": r["bal"], "d": r["d"], "mpct": r["mpct"]} for r in v[1]]}
                          for k, v in margin_lists.items()}
    (out / "analysis.json").write_text(json.dumps(analysis, ensure_ascii=False, indent=1), encoding="utf-8")
    (out / "summary.md").write_text("\n".join(summary) + "\n", encoding="utf-8")
    (OUT / "latest.json").write_text(json.dumps({"date": ds, "files": files, "summary": f"reports/{ds}/summary.md",
                                                 "analysis": f"reports/{ds}/analysis.json"},
                                                ensure_ascii=False, indent=2), encoding="utf-8")
    return files


# ---------- 全市場原始資料存檔 ----------
DATA = ROOT / "data" / "margin"
CSV_HEAD = ["日期", "市場", "代號", "名稱", "開盤", "最高", "最低", "收盤", "漲跌", "成交張數", "成交值(億)",
            "發行張數", "前日融資餘額", "融資餘額", "融資增減", "融資增減幅%", "融資佔股本%"]


def archive(d, rows, quotes=None):
    """把當天上市＋上櫃全部個股的行情與融資存成 data/margin/YYYYMMDD.csv（Excel 可直接開）。"""
    import csv
    DATA.mkdir(parents=True, exist_ok=True)
    if quotes is None:
        try:
            quotes = fetch_quotes(d) or {}
        except Exception:  # noqa: BLE001
            quotes = {}
    fn = DATA / f"{d:%Y%m%d}.csv"
    with fn.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(CSV_HEAD)
        for r in sorted(rows, key=lambda x: x["code"]):
            q = quotes.get(r["code"], {})
            p, t, lots = r["p"], r["t"], r["lots"]
            dd = int(t - p) if p is not None and t is not None else ""
            bal = round(dd / p * 100, 2) if dd != "" and p else ""
            mp = round(t / lots * 100, 3) if t is not None and lots else ""
            fmt = lambda v: "" if v is None or v != v else v  # noqa: E731
            w.writerow([f"{d:%Y-%m-%d}", r["mkt"], r["code"], r["name"],
                        fmt(q.get("open")), fmt(q.get("high")), fmt(q.get("low")), fmt(num(r["close"])),
                        r["chg"], r["vol"], round(r["amt"], 4), round(lots), fmt(p), fmt(t), dd, bal, mp])
    return fn


def backfill(start, end):
    """補存 start～end（含）之間每個交易日的全市場資料，只存 CSV，不產生圖。"""
    d, done, skip = start, [], []
    while d <= end:
        fn = DATA / f"{d:%Y%m%d}.csv"
        partial = fn.exists() and "融資餘額" in fn.read_text("utf-8-sig")[:300] and not any(
            line.split(",")[13].strip() for line in fn.read_text("utf-8-sig").splitlines()[1:] if line.count(",") >= 16)
        if d.weekday() < 5 and (not fn.exists() or partial):   # 下午先存的行情檔（沒有融資）也要補
            rows = fetch(d)
            if rows:
                archive(d, rows)
                done.append(f"{d:%m%d}")
            else:
                skip.append(f"{d:%m%d}")
        d += dt.timedelta(days=1)
    return f"OK 補存 {len(done)} 天：{'、'.join(done) or '無'}；休市或無資料：{'、'.join(skip) or '無'}"


def main():
    """last_run.txt 格式：第 1 行執行時間；第 2 行「狀態 日期 說明」，狀態為
    OK / HOLIDAY（休市）/ NOT_READY（有開盤但融資資料未公布）/ SKIP / NONE / ERROR。"""
    args = [a for a in sys.argv[1:] if a]
    force = "--force" in args
    today_mode = "--today" in args
    args = [a for a in args if not a.startswith("--")]
    OUT.mkdir(exist_ok=True)
    status = OUT / "last_run.txt"
    now = dt.datetime.now(TZ)
    msg = "NONE - 找不到已公布的資料"
    try:
        if "--backfill" in sys.argv:
            a, b = (dt.datetime.strptime(x, "%Y%m%d").date() for x in args[:2])
            msg = backfill(a, b)
            print(msg)
            return
        if today_mode:
            d = now.date()
            import news  # 共用證交所休市日判斷（放這裡避免影響其他引用 report 的程式）
            if d.weekday() >= 5 or not news.is_trading(d):
                msg = f"HOLIDAY {d:%Y%m%d} 台股休市"
            elif not fetch_quotes(d):
                msg = f"HOLIDAY {d:%Y%m%d} 今天沒有開盤"
            elif (OUT / f"{d:%Y%m%d}" / "summary.md").exists() and not force:
                msg = f"OK {d:%Y%m%d} 已經產生過"
            else:
                rows = fetch(d)
                if rows:
                    archive(d, rows)
                    files = build(d, rows)
                    msg = f"OK {d:%Y%m%d} 共 {len(rows)} 檔個股，產生 {len(files)} 張圖"
                else:
                    msg = f"NOT_READY {d:%Y%m%d} 有開盤，但融資資料尚未公布"
        else:
            if args:
                cands = [dt.datetime.strptime(args[0], "%Y%m%d").date()]
            else:
                start = now.date() if now.hour >= 21 else now.date() - dt.timedelta(days=1)
                cands = [start - dt.timedelta(days=i) for i in range(8)]
            for d in cands:
                if d.weekday() >= 5:
                    continue
                if (OUT / d.strftime("%Y%m%d") / "summary.md").exists() and not force:
                    msg = f"SKIP {d:%Y%m%d} 已經產生過，略過"
                    break
                rows = fetch(d)
                if rows:
                    archive(d, rows)
                    files = build(d, rows)
                    msg = f"OK {d:%Y%m%d} 共 {len(rows)} 檔個股，產生 {len(files)} 張圖"
                    break
    except Exception:  # noqa: BLE001
        msg = f"ERROR {now:%Y%m%d}\n" + traceback.format_exc()
    status.write_text(f"{now:%Y-%m-%d %H:%M:%S} 台北時間\n{msg}\n", encoding="utf-8")
    print(msg)
    if msg.startswith("ERROR"):
        sys.exit(1)


if __name__ == "__main__":
    main()
