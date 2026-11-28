"""集保大戶週報（上市＋上櫃）

範圍：上市市值前 200、上櫃市值前 200（個股，不含 ETF／DR），扣除最近 5 個交易日日均量 < 3,000 張
大戶：400 張以上（集保股權分散表第 12～15 級）
排序：大戶增減張數 ÷ 集保總股數（張數÷股本），增加前 20、減少前 20
參考：張數 ÷ 5 日均量（相當幾天成交量）
另外：同一批前 20／後 20 改依本週融資增減幅排序（前 20 融資減最多在前；後 20 融資增最多在前）
輸出：reports/weekly/YYYYMMDD/ 4 張 PNG + summary.md + analysis.json；reports/weekly/latest.json；reports/weekly/last_run.txt

用法：python weekly.py [YYYYMMDD] [--force]
"""
import csv
import datetime as dt
import io
import json
import pathlib
import re
import sys
import time
import traceback

import requests

TZ = dt.timezone(dt.timedelta(hours=8))
TOP_MKT = 200       # 各市場市值前幾名
MIN_AVG_VOL = 3000  # 5 日均量門檻（張）
K = 20
ROOT = pathlib.Path(__file__).resolve().parent
OUT = ROOT / "reports" / "weekly"
SNAP = OUT / "holders"
UA = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
                    "(KHTML, like Gecko) Chrome/130.0 Safari/537.36",
      "Accept": "application/json, text/plain, */*"}
STOCK = re.compile(r"^[1-9]\d{3}$")
TDCC_URL = "https://www.tdcc.com.tw/portal/zh/smWeb/qryStock"
TDCC_OD = "https://opendata.tdcc.com.tw/getOD.ashx?id=1-5"


def num(s):
    try:
        return float(str(s).replace(",", "").strip())
    except ValueError:
        return float("nan")


def get(url, as_json=True):
    last = None
    for i in range(4):
        try:
            r = requests.get(url, headers=UA, timeout=60)
            r.raise_for_status()
            time.sleep(2)
            return r.json() if as_json else r
        except Exception as e:  # noqa: BLE001
            last = e
            time.sleep(5 * (i + 1))
    raise RuntimeError(f"抓取失敗：{url}\n{last}")


def idx(fields, name):
    clean = [re.sub(r"<[^>]+>", "", f).strip() for f in fields]
    return clean.index(name)


# ---------- 集保 ----------
class Tdcc:
    """集保戶股權分散表逐檔查詢（需要帶 SYNCHRONIZER_TOKEN）。"""

    def __init__(self):
        self.s = requests.Session()
        self.s.headers.update({"User-Agent": UA["User-Agent"]})
        self.token = None
        self.dates = []
        self._load()

    def _parse_token(self, text):
        m = re.search(r'name="SYNCHRONIZER_TOKEN"\s+value="([^"]+)"', text)
        if m:
            self.token = m.group(1)

    def _load(self):
        for i in range(4):
            try:
                r = self.s.get(TDCC_URL, timeout=60)
                r.raise_for_status()
                self._parse_token(r.text)
                sel = re.search(r'<select name="scaDate".*?</select>', r.text, re.S)
                self.dates = re.findall(r'<option value="(\d{8})"', sel.group(0)) if sel else []
                if self.token and self.dates:
                    return
            except Exception:  # noqa: BLE001
                pass
            time.sleep(5 * (i + 1))
        raise RuntimeError("無法開啟集保查詢頁面")

    def query(self, code, date):
        """回傳 [(級距, 人數, 股數)]；查無資料回傳 None。"""
        for i in range(4):
            try:
                data = {"SYNCHRONIZER_TOKEN": self.token, "SYNCHRONIZER_URI": "/portal/zh/smWeb/qryStock",
                        "method": "submit", "firDate": self.dates[0], "scaDate": date,
                        "sqlMethod": "StockNo", "stockNo": code, "stockName": ""}
                r = self.s.post(TDCC_URL, data=data, timeout=60)
                r.raise_for_status()
                self._parse_token(r.text)
                rows = []
                for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", r.text, re.S):
                    tds = [re.sub(r"<[^>]+>|&nbsp;|\s", "", t) for t in re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S)]
                    if len(tds) == 5 and tds[0].isdigit():
                        rows.append((int(tds[0]), tds[1], num(tds[2]), num(tds[3])))
                time.sleep(0.4)
                if rows:
                    return rows
                if "查無此資料" in r.text:
                    if i >= 1:
                        return None
                    self._load()  # token 失效時重新取得
                    continue
            except Exception:  # noqa: BLE001
                time.sleep(3 * (i + 1))
                try:
                    self._load()
                except Exception:  # noqa: BLE001
                    pass
        return None


def agg(rows):
    """400 張以上（第 12～15 級）人數、股數，以及合計股數。"""
    n = sh = tot = 0
    for lv, label, people, shares in rows:
        if 12 <= lv <= 15:
            n += people
            sh += shares
        if "合" in label:
            tot = shares
    return dict(n=int(n), sh=sh, tot=tot) if tot else None


def opendata_holders():
    """集保開放資料（最新一週、全部股票）：回傳 (日期, {代號: agg})；失敗回傳 (None, {})。"""
    try:
        r = get(TDCC_OD, as_json=False)
        text = r.content.decode("utf-8-sig", errors="replace")
        rd = csv.reader(io.StringIO(text))
        next(rd)
        tmp, date = {}, None
        for row in rd:
            if len(row) < 6:
                continue
            date = row[0].strip()
            code = row[1].strip()
            if not STOCK.match(code):
                continue
            lv = int(num(row[2]))
            label = "合計" if lv == 17 else str(lv)
            tmp.setdefault(code, []).append((lv, label, num(row[3]), num(row[4])))
        out = {c: a for c, rows in tmp.items() if (a := agg(rows))}
        return date, out
    except Exception:  # noqa: BLE001
        return None, {}


def load_snap(date):
    p = SNAP / f"{date}.json"
    return json.loads(p.read_text()) if p.exists() else {}


def save_snap(date, data):
    SNAP.mkdir(parents=True, exist_ok=True)
    old = load_snap(date)
    old.update(data)
    (SNAP / f"{date}.json").write_text(json.dumps(old, ensure_ascii=False, separators=(",", ":")))


# ---------- 行情、股本、融資 ----------
def fetch_quotes(d):
    """某交易日上市＋上櫃個股收盤、成交張數、發行張數；非交易日回傳 None。"""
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
        if STOCK.match(c):
            out[c] = dict(mkt="上市", name=r[1].strip(), close=num(r[F("收盤價")]), vol=num(r[F("成交股數")]) / 1000)
    ot = o["tables"][0]
    G = lambda n: idx(ot["fields"], n)  # noqa: E731
    for r in ot["data"]:
        c = r[0].strip()
        if STOCK.match(c):
            out[c] = dict(mkt="上櫃", name=r[1].strip(), close=num(r[G("收盤")]), vol=num(r[G("成交股數")]) / 1000,
                          lots=num(r[G("發行股數")]) / 1000)
    return out


def twse_shares(d):
    D = d.strftime("%Y%m%d")
    q = get(f"https://www.twse.com.tw/rwd/zh/fund/MI_QFIIS?date={D}&selectType=ALLBUT0999&response=json")
    data = q.get("data") or q["tables"][0]["data"]
    return {r[0].strip(): num(r[3]) / 1000 for r in data}


def margin(d):
    """{代號: (前日融資餘額, 當日融資餘額)}（張）；非交易日回傳 {}。"""
    D, RD = d.strftime("%Y%m%d"), f"{d.year - 1911}/{d:%m/%d}"
    out = {}
    j = get(f"https://www.twse.com.tw/rwd/zh/marginTrading/MI_MARGN?date={D}&selectType=ALL&response=json")
    if j.get("stat") == "OK":
        mt = next(t for t in j["tables"] if "代號" in t.get("fields", []))
        for r in mt["data"]:
            out[r[0].strip()] = (num(r[5]), num(r[6]))
    mj = get(f"https://www.tpex.org.tw/web/stock/margin_trading/margin_balance/margin_bal_result.php?l=zh-tw&d={RD}&o=json")
    if mj.get("tables") and mj["tables"][0].get("date") == RD:
        mo = mj["tables"][0]
        H = lambda n: idx(mo["fields"], n)  # noqa: E731
        for r in mo["data"]:
            out[r[0].strip()] = (num(r[H("前資餘額(張)")]), num(r[H("資餘額")]))
    return out


def last_trading_days(end, need=5):
    res, day = [], end
    for _ in range(20):
        if day.weekday() < 5:
            q = fetch_quotes(day)
            if q:
                res.append((day, q))
                if len(res) >= need:
                    break
        day -= dt.timedelta(days=1)
    return res


# ---------- 圖 ----------
def setup_font():
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib import font_manager as fm
    for f in ["/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
              "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc"]:
        if pathlib.Path(f).exists():
            fm.fontManager.addfont(f)
            plt.rcParams["font.family"] = fm.FontProperties(fname=f).get_name()
            break
    return plt


RED, GRN = "#d0021b", "#0a8a3a"  # 台股：紅漲綠跌


def sg(x, d=2):
    t = f"{x:,.{d}f}"
    if t in ("-0.00", "0.00"):
        return "0.00"
    return ("+" + t) if x > 0 else t


def sgi(x):
    return ("+" if x > 0 else "") + f"{int(x):,}"


def pxs(p):
    return f"{p:,.2f}".rstrip("0").rstrip(".")


def table_png(plt, fn, title, sub, cols, data, colors, widths):
    from PIL import Image, ImageChops
    nrow = len(data)
    fig_h = 1.35 + 0.42 * (nrow + 1)
    fig = plt.figure(figsize=(sum(widths), fig_h), dpi=180)
    fig.patch.set_facecolor("white")
    ax = fig.add_axes([0.01, 0.01, 0.98, 1 - 1.15 / fig_h])
    ax.axis("off")
    fig.text(0.02, 1 - 0.42 / fig_h, title, fontsize=17, weight="bold", va="center")
    fig.text(0.02, 1 - 0.85 / fig_h, sub, fontsize=10.5, color="#555", va="center")
    if data:
        tb = ax.table(cellText=data, colLabels=cols, loc="upper center", cellLoc="center",
                      colWidths=[w / sum(widths) for w in widths])
        tb.auto_set_font_size(False)
        tb.set_fontsize(11)
        tb.scale(1, 1.55)
        for (i, j), cell in tb.get_celld().items():
            cell.set_edgecolor("#dddddd")
            if i == 0:
                cell.set_facecolor("#2f3b52")
                cell.get_text().set_color("white")
                cell.get_text().set_weight("bold")
            else:
                cell.set_facecolor("#f6f7f9" if i % 2 == 0 else "white")
                col = colors[i - 1].get(j)
                if col:
                    cell.get_text().set_color(col)
                    cell.get_text().set_weight("bold")
    fig.savefig(fn, dpi=180, facecolor="white", bbox_inches="tight", pad_inches=0.25)
    plt.close(fig)
    im = Image.open(fn).convert("RGB")
    b = ImageChops.difference(im, Image.new("RGB", im.size, (255, 255, 255))).getbbox()
    if b:
        p = 40
        im.crop((max(b[0] - p, 0), max(b[1] - p, 0), min(b[2] + p, im.width), min(b[3] + p, im.height))).save(fn)


def holder_rows(lst):
    data, cl = [], []
    for i, r in enumerate(lst, 1):
        data.append([i, r["mkt"], r["code"], r["name"], pxs(r["close"]), f"{r['avg_vol']:,}",
                     sgi(r["dl"]), sg(r["ds"]) + "%", sg(r["dv"]) + " 天", f"{r['p1']:.2f}%",
                     f"{r['n1']} ({sgi(r['dn']) if r['dn'] else '0'})"])
        c = RED if r["ds"] > 0 else GRN
        cl.append({6: c, 7: c, 8: c})
    return data, cl


def margin_rows(lst):
    data, cl = [], []
    for i, r in enumerate(lst, 1):
        hc = RED if r["ds"] > 0 else GRN
        if r["wp"] is None:
            data.append([i, r["code"], r["name"], pxs(r["close"]), sgi(r["dl"]), sg(r["ds"]) + "%",
                         sg(r["dv"]) + " 天", "—", "—", "—", "不可融資"])
            cl.append({4: hc, 5: hc, 6: hc})
            continue
        mc = RED if r["wp"] > 0 else GRN
        data.append([i, r["code"], r["name"], pxs(r["close"]), sgi(r["dl"]), sg(r["ds"]) + "%",
                     sg(r["dv"]) + " 天", sgi(r["wd"]), sg(r["wp"]) + "%",
                     (sg(r["fp"]) + "%") if r["fp"] is not None else "—", f"{r['cap']:.2f}%"])
        cl.append({4: hc, 5: hc, 6: hc, 7: mc, 8: mc})
    return data, cl


# ---------- 主流程 ----------
def build(d1, force=False):
    D1 = d1
    day1 = dt.datetime.strptime(D1, "%Y%m%d").date()
    outdir = OUT / D1
    if outdir.exists() and not force:
        return "SKIP", "已經產生過，略過"

    td = Tdcc()
    if D1 not in td.dates:
        return "NOT_READY", f"集保尚未公布 {D1} 的資料（最新 {td.dates[0] if td.dates else '無'}）"
    D0 = td.dates[td.dates.index(D1) + 1]
    day0 = dt.datetime.strptime(D0, "%Y%m%d").date()

    # 5 個交易日行情（以集保資料日為最後一天）
    days = last_trading_days(day1, 5)
    if len(days) < 5 or days[0][0] != day1:
        return "ERROR", f"{D1} 行情資料不足（取得 {len(days)} 天）"
    q1 = days[0][1]
    tw_sh = twse_shares(day1)

    # 市值前 200（上市、上櫃各自）
    cand = {"上市": [], "上櫃": []}
    for c, r in q1.items():
        lots = tw_sh.get(c) if r["mkt"] == "上市" else r.get("lots")
        if lots and lots == lots and r["close"] == r["close"] and r["close"] > 0:
            cand[r["mkt"]].append((lots * r["close"], c))
    universe = []
    for mkt in cand:
        universe += [c for _, c in sorted(cand[mkt], reverse=True)[:TOP_MKT]]
    avg_vol = {c: sum(q[c]["vol"] for _, q in days if c in q) / 5 for c in universe}
    pool = [c for c in universe if avg_vol[c] >= MIN_AVG_VOL]

    # 集保：本週優先用開放資料（全部股票），上週用存檔，不足再逐檔查
    od_date, od = opendata_holders()
    cur = od if od_date == D1 else {}
    if cur:
        save_snap(D1, cur)
    prev = load_snap(D0)
    H1, H0 = {}, {}
    for c in pool:
        a1 = cur.get(c)
        if a1 is None:
            rows = td.query(c, D1)
            a1 = agg(rows) if rows else None
        a0 = prev.get(c)
        if a0 is None:
            rows = td.query(c, D0)
            a0 = agg(rows) if rows else None
        if a1 and a0:
            H1[c], H0[c] = a1, a0
    save_snap(D1, H1)
    save_snap(D0, H0)
    if len(H1) < len(pool) * 0.8:
        return "ERROR", f"集保資料取得不完整（{len(H1)}/{len(pool)} 檔）"

    # 融資：本週（集保資料日）與上週
    m1, m0 = margin(day1), margin(day0)

    rows = []
    for c in pool:
        if c not in H1:
            continue
        a1, a0 = H1[c], H0[c]
        q = q1[c]
        dl = (a1["sh"] - a0["sh"]) / 1000
        r = dict(mkt=q["mkt"], code=c, name=q["name"], close=q["close"], avg_vol=round(avg_vol[c]),
                 p0=a0["sh"] / a0["tot"] * 100, p1=a1["sh"] / a1["tot"] * 100,
                 dl=round(dl), ds=(a1["sh"] - a0["sh"]) / a1["tot"] * 100, dv=dl / avg_vol[c],
                 n1=a1["n"], dn=a1["n"] - a0["n"],
                 tot_chg=(a1["tot"] - a0["tot"]) / a0["tot"] * 100)
        mg1, mg0 = m1.get(c), m0.get(c)
        if mg1 and mg0 and mg0[1] > 0:
            pre, bal = mg1
            r.update(bal=int(bal), wd=int(bal - mg0[1]), wp=(bal - mg0[1]) / mg0[1] * 100,
                     fp=(bal - pre) / pre * 100 if pre else None,
                     cap=bal / (a1["tot"] / 1000) * 100)
        else:
            r.update(bal=None, wd=None, wp=None, fp=None, cap=None)
        rows.append(r)

    rows.sort(key=lambda r: -r["ds"])
    top, bot = rows[:K], rows[-K:][::-1]
    top_m = sorted(top, key=lambda r: (r["wp"] is None, r["wp"] if r["wp"] is not None else 0))
    bot_m = sorted(bot, key=lambda r: (r["wp"] is None, -(r["wp"] if r["wp"] is not None else 0)))

    # 圖
    outdir.mkdir(parents=True, exist_ok=True)
    plt = setup_font()
    n_tw = sum(r["mkt"] == "上市" for r in rows)
    n_ot = len(rows) - n_tw
    rng = f"{days[-1][0]:%m/%d}–{days[0][0]:%m/%d}"
    d0s, d1s = f"{day0:%m/%d}", f"{day1:%m/%d}"
    SUB = (f"集保 {d0s}→{d1s}｜上市、上櫃市值各前{TOP_MKT}，扣除 {rng} 日均量 < {MIN_AVG_VOL:,} 張｜"
           f"共 {len(rows)} 檔（上市 {n_tw}、上櫃 {n_ot}）")
    cols1 = ["#", "市場", "代號", "名稱", "收盤價", "5日均量", "大戶增減張數", "張數÷股本", "張數÷日均量",
             "本週大戶持股%", "大戶人數(增減)"]
    w1 = [0.45, 0.65, 0.7, 1.35, 0.85, 0.95, 1.2, 1.1, 1.2, 1.3, 1.3]
    cols2 = ["#", "代號", "名稱", "收盤價", "大戶增減張數", "張數÷股本", "張數÷日均量", "本週融資增減",
             "本週融資增減幅", "週五增減幅", "融資佔股本"]
    w2 = [0.45, 0.7, 1.35, 0.85, 1.2, 1.1, 1.2, 1.2, 1.3, 1.1, 1.1]
    SUB2 = (f"融資 {d0s}→{d1s}｜大戶 = 400張以上；張數÷股本 = 大戶增減股數÷集保總股數；"
            f"張數÷日均量 = 相當幾天成交量")
    files = [outdir / f"1_大戶增加前20_{D1}.png", outdir / f"2_大戶減少前20_{D1}.png",
             outdir / f"3_大戶增加_依融資減幅_{D1}.png", outdir / f"4_大戶減少_依融資增幅_{D1}.png"]
    d, c = holder_rows(top)
    table_png(plt, files[0], f"400張以上大戶　增加前20名（依 張數÷股本）{d1s}", SUB, cols1, d, c, w1)
    d, c = holder_rows(bot)
    table_png(plt, files[1], f"400張以上大戶　減少前20名（依 張數÷股本）{d1s}", SUB, cols1, d, c, w1)
    d, c = margin_rows(top_m)
    table_png(plt, files[2], f"大戶增加前20　依本週融資減幅排序（偏多觀察）{d1s}", SUB2, cols2, d, c, w2)
    d, c = margin_rows(bot_m)
    table_png(plt, files[3], f"大戶減少前20　依本週融資增幅排序（偏空觀察）{d1s}", SUB2, cols2, d, c, w2)

    # 摘要與分析資料
    def line(r):
        m = ("不可融資" if r["wp"] is None else
             f"本週融資 {sgi(r['wd'])} 張（{sg(r['wp'])}%），週五 {sg(r['fp']) + '%' if r['fp'] is not None else '—'}，"
             f"融資佔股本 {r['cap']:.2f}%")
        note = f"；集保總股數變動 {sg(r['tot_chg'])}%（可能增資／減資）" if abs(r["tot_chg"]) >= 0.5 else ""
        return (f"- {r['name']}({r['code']}) {r['mkt']} 收 {pxs(r['close'])}：大戶 {sgi(r['dl'])} 張，"
                f"張數÷股本 {sg(r['ds'])}%，相當 {sg(r['dv'])} 天成交量，大戶 {r['n1']} 人（{sgi(r['dn'])}）；{m}{note}")

    long_ = [r for r in top_m if r["wp"] is not None and r["wp"] < 0]
    short_ = [r for r in bot_m if r["wp"] is not None and r["wp"] > 0]
    md = [f"# 集保大戶週報 {day1:%Y/%m/%d}", "",
          f"比較 {day0:%Y/%m/%d} → {day1:%Y/%m/%d}；{SUB}", "",
          "## 大戶增加前20（張數÷股本）", *[line(r) for r in top], "",
          "## 大戶減少前20（張數÷股本）", *[line(r) for r in bot], "",
          f"## 大戶增加、本週融資減少（偏多觀察，{len(long_)} 檔，融資減幅大到小）", *[line(r) for r in long_], "",
          f"## 大戶減少、本週融資增加（偏空觀察，{len(short_)} 檔，融資增幅大到小）", *[line(r) for r in short_], ""]
    (outdir / "summary.md").write_text("\n".join(md))
    (outdir / "analysis.json").write_text(json.dumps(
        dict(date=D1, prev_date=D0, days=[f"{x:%Y%m%d}" for x, _ in days], universe=len(rows),
             top=top, bottom=bot, top_by_margin=top_m, bottom_by_margin=bot_m,
             long_watch=[r["code"] for r in long_], short_watch=[r["code"] for r in short_]),
        ensure_ascii=False, indent=1))
    rel = lambda p: str(p.relative_to(ROOT))  # noqa: E731
    (OUT / "latest.json").write_text(json.dumps(
        dict(date=D1, prev_date=D0, files=[rel(f) for f in files], summary=rel(outdir / "summary.md"),
             analysis=rel(outdir / "analysis.json")), ensure_ascii=False, indent=2))
    return "OK", f"完成，共 {len(rows)} 檔"


def main():
    """last_run.txt：第 1 行執行時間；第 2 行「狀態 日期 說明」，狀態為 OK / NOT_READY / SKIP / ERROR。"""
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    force = "--force" in sys.argv
    OUT.mkdir(parents=True, exist_ok=True)
    now = dt.datetime.now(TZ)
    try:
        if args:
            D1 = args[0]
        else:
            td = Tdcc()
            D1 = td.dates[0]
            # 集保最新資料若是 6 天以前，代表本週資料尚未公布
            age = (now.date() - dt.datetime.strptime(D1, "%Y%m%d").date()).days
            if age > 6:
                st, msg = "NOT_READY", f"集保本週資料尚未公布（最新 {D1}）"
                raise SystemExit
        st, msg = build(D1, force)
        line = f"{st} {D1} {msg}"
    except SystemExit:
        line = f"{st} {D1} {msg}"
    except Exception:  # noqa: BLE001
        line = "ERROR - " + traceback.format_exc()[-1500:]
    (OUT / "last_run.txt").write_text(f"{now:%Y-%m-%d %H:%M:%S} 台北時間\n{line}\n")
    print(line)


if __name__ == "__main__":
    main()
