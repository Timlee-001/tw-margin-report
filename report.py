"""台股融資增減日報（上市＋上櫃）

條件：
  - 成交值前 100、成交量前 100（個股，排除 ETF）
  - 篩選：融資佔股本（今日融資餘額 ÷ 發行張數）> 1%
  - 排序：融資增減幅（融資增減 ÷ 前日融資餘額），增幅前 20、減幅前 20
輸出：reports/YYYYMMDD/ 4 張 PNG + summary.md，並更新 reports/latest.json

用法：python report.py [YYYYMMDD] [--force]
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
    pool = [r for r in out if r["mpct"] > TH]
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
            f'<header style="background:{bg}"><h1>{title}</h1><p>{date_s}　上市＋上櫃｜融資佔股本 &gt; {TH:g}%</p></header>'
            f'<section>{body}<p class=note>篩選：融資佔股本（今日融資餘額 ÷ 發行張數）&gt; {TH:g}%，前{TOPN}名中符合 {pool_n} 檔，'
            f'本表列 {len(lst)} 檔。<br>排序：融資增減幅 = 融資增減 ÷ 前日融資餘額。市＝上市、櫃＝上櫃，融資單位：張。</p></section>'
            f'<footer>資料：臺灣證券交易所、證券櫃檯買賣中心｜僅供參考，非投資建議</footer>')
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


def build(d, rows):
    ds, date_s = d.strftime("%Y%m%d"), d.strftime("%Y/%m/%d")
    out = OUT / ds
    out.mkdir(parents=True, exist_ok=True)
    files, summary = [], [f"# 融資增減日報 {date_s}", ""]
    for n, (key, label) in enumerate([("amt", "成交值"), ("vol", "成交量")]):
        pool, inc, dec = rank(rows, key)
        for m, (lst, is_inc, word) in enumerate([(inc, True, "增幅"), (dec, False, "減幅")]):
            fn = out / f"{n * 2 + m + 1}_{label}前{TOPN}_融資{word}_{ds}.png"
            render(fn, f"{label}前{TOPN}｜融資{word} 前{K}", date_s, lst, key, is_inc, len(pool))
            files.append(str(fn.relative_to(ROOT)))
            summary.append(f"- {label}前{TOPN}・融資{word}（{len(lst)} 檔）：" + ("、".join(line(r) for r in lst[:5]) or "無"))
    (out / "summary.md").write_text("\n".join(summary) + "\n", encoding="utf-8")
    (OUT / "latest.json").write_text(json.dumps({"date": ds, "files": files, "summary": f"reports/{ds}/summary.md"},
                                                ensure_ascii=False, indent=2), encoding="utf-8")
    return files


def main():
    args = [a for a in sys.argv[1:] if a]
    force = "--force" in args
    args = [a for a in args if a != "--force"]
    OUT.mkdir(exist_ok=True)
    status = OUT / "last_run.txt"
    now = dt.datetime.now(TZ)
    try:
        if args:
            cands = [dt.datetime.strptime(args[0], "%Y%m%d").date()]
        else:
            start = now.date() if now.hour >= 21 else now.date() - dt.timedelta(days=1)
            cands = [start - dt.timedelta(days=i) for i in range(8)]
        for d in cands:
            if d.weekday() >= 5:
                continue
            if (OUT / d.strftime("%Y%m%d") / "summary.md").exists() and not force:
                msg = f"{d:%Y%m%d} 已經產生過，略過"
                break
            rows = fetch(d)
            if rows:
                files = build(d, rows)
                msg = f"OK {d:%Y%m%d}，共 {len(rows)} 檔個股，產生 {len(files)} 張圖"
                break
        else:
            msg = "找不到已公布的資料"
    except Exception:  # noqa: BLE001
        msg = "ERROR\n" + traceback.format_exc()
    status.write_text(f"{now:%Y-%m-%d %H:%M} 台北時間\n{msg}\n", encoding="utf-8")
    print(msg)
    if msg.startswith("ERROR"):
        sys.exit(1)


if __name__ == "__main__":
    main()
