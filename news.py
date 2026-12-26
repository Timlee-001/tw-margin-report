"""盤前新聞蒐集（歐美＋台灣股市）

時間範圍：上一個台股交易日 13:30（收盤）～ 當天 08:00（台北時間）
  例：週一 → 上週五 13:30～週一 08:00；遇連假就從最後一個交易日收盤開始算
來源：鉅亨網、Yahoo 奇摩股市、Google 新聞（中英文搜尋）、CNBC、MarketWatch、Investing.com
另附：主要指數／匯率／商品的最新行情（CNBC 報價，失敗再試 Yahoo Finance）
輸出：reports/news/YYYYMMDD/headlines.json、headlines.md、markets.json；
      reports/news/latest.json；reports/news/last_run.txt
分類與摘要由 Claude 排程讀取 headlines.md 後完成（寫回 digest.md）。

用法：python news.py [YYYYMMDD] [--force]
  --force：今天已有結果也重抓；指定日期時，即使不是交易日也照抓（測試用）
"""
import datetime as dt
import email.utils
import html
import json
import pathlib
import re
import sys
import time
import traceback
import urllib.parse
import xml.etree.ElementTree as ET

import requests

TZ = dt.timezone(dt.timedelta(hours=8))
ROOT = pathlib.Path(__file__).resolve().parent
OUT = ROOT / "reports" / "news"
UA = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
                    "(KHTML, like Gecko) Chrome/130.0 Safari/537.36",
      "Accept": "*/*", "Accept-Language": "zh-TW,zh;q=0.9,en;q=0.8"}


def gnews(q, lang="zh"):
    if lang == "zh":
        tail = "hl=zh-TW&gl=TW&ceid=TW:zh-Hant"
    else:
        tail = "hl=en-US&gl=US&ceid=US:en"
    return f"https://news.google.com/rss/search?q={urllib.parse.quote(q + ' when:3d')}&{tail}"


# (來源名稱, 預設區域, 網址)；區域只是提示，最後由 Claude 分類
RSS = [
    ("Yahoo股市-台股盤勢", "台股", "https://tw.stock.yahoo.com/rss?category=tw-market"),
    ("Yahoo股市-國際財經", "國際", "https://tw.stock.yahoo.com/rss?category=intl-markets"),
    ("Yahoo股市-產業", "台股", "https://tw.stock.yahoo.com/rss?category=news"),
    ("Google新聞-台股", "台股", gnews("台股")),
    ("Google新聞-加權指數", "台股", gnews("加權指數 OR 外資 OR 台指期")),
    ("Google新聞-台積電", "台股", gnews("台積電")),
    ("Google新聞-美股", "美股", gnews("美股")),
    ("Google新聞-歐股", "歐股", gnews("歐股")),
    ("Google新聞-聯準會", "總經", gnews("聯準會 OR Fed OR 美債殖利率")),
    ("Google新聞-申報轉讓", "內部人", gnews("申報轉讓 OR 持股轉讓 OR 董監轉讓")),
    ("Google新聞-大股東買賣", "內部人", gnews("大股東 增持 OR 董事長 買進 持股 OR 內部人 持股 OR 董監 加碼")),
    ("CNBC-Top News", "美股", "https://search.cnbc.com/rs/search/combinedcms/view.xml?partnerId=wrss01&id=100003114"),
    ("CNBC-Markets", "美股", "https://search.cnbc.com/rs/search/combinedcms/view.xml?partnerId=wrss01&id=20910258"),
    ("CNBC-Finance", "美股", "https://search.cnbc.com/rs/search/combinedcms/view.xml?partnerId=wrss01&id=10000664"),
    ("CNBC-Technology", "美股", "https://search.cnbc.com/rs/search/combinedcms/view.xml?partnerId=wrss01&id=19854910"),
    ("CNBC-Europe", "歐股", "https://search.cnbc.com/rs/search/combinedcms/view.xml?partnerId=wrss01&id=19794221"),
    ("MarketWatch-Top", "美股", "https://feeds.content.dowjones.io/public/rss/mw_topstories"),
    ("MarketWatch-Pulse", "美股", "https://feeds.content.dowjones.io/public/rss/mw_marketpulse"),
    ("Investing-Stock Market", "國際", "https://www.investing.com/rss/news_25.rss"),
    ("Investing-Economy", "總經", "https://www.investing.com/rss/news_14.rss"),
    ("Google News-US stocks", "美股", gnews("stock market Wall Street", "en")),
    ("Google News-Europe stocks", "歐股", gnews("European stocks STOXX", "en")),
    ("Google News-Fed", "總經", gnews("Federal Reserve Treasury yields", "en")),
    ("Google News-Taiwan stocks", "台股", gnews("Taiwan stocks TSMC", "en")),
]

# 鉅亨網分類 API
CNYES = [
    ("鉅亨網-頭條", "國際", "headline"),
    ("鉅亨網-台股", "台股", "tw_stock"),
    ("鉅亨網-美股", "美股", "us_stock"),
    ("鉅亨網-國際股", "國際", "wd_stock"),
    ("鉅亨網-台灣總經", "台股", "tw_macro"),
    ("鉅亨網-國際總經", "總經", "wd_macro"),
]

# 行情快照（CNBC 代碼, Yahoo 代碼, 名稱）
MARKETS = [
    (".DJI", "^DJI", "道瓊工業"), (".SPX", "^GSPC", "S&P 500"), (".IXIC", "^IXIC", "那斯達克"),
    (".SOX", "^SOX", "費城半導體"), ("TSM", "TSM", "台積電 ADR"), (".VIX", "^VIX", "VIX 恐慌指數"),
    (".STOXX50E", "^STOXX50E", "歐洲 STOXX 50"), (".GDAXI", "^GDAXI", "德國 DAX"),
    (".FTSE", "^FTSE", "英國 FTSE 100"), (".FCHI", "^FCHI", "法國 CAC 40"),
    (".TWII", "^TWII", "台股加權指數"), (".N225", "^N225", "日經 225"),
    ("US10Y", "^TNX", "美 10 年期公債殖利率"), (".DXY", "DX-Y.NYB", "美元指數"), ("TWD=", "TWD=X", "美元/新台幣"),
    ("@CL.1", "CL=F", "WTI 原油"), ("@GC.1", "GC=F", "黃金"), ("BTC.CM=", "BTC-USD", "比特幣"),
]


def get(url, tries=3, **kw):
    last = None
    for i in range(tries):
        try:
            r = requests.get(url, headers=UA, timeout=30, **kw)
            r.raise_for_status()
            return r
        except Exception as e:  # noqa: BLE001
            last = e
            if i < tries - 1:
                time.sleep(3 * (i + 1))
    raise RuntimeError(f"{last}")


# ---------- 交易日 ----------
HOL_FILE = ROOT / "data" / "holidays.json"  # 備用休市日清單（證交所連不上或給錯年份時用）


def holidays_online(year):
    """向證交所要某一年的休市日（排除「開始交易」「最後交易」這類其實有交易的日子）。
    注意：證交所不看 queryYear，只看 date；所以用該年 1 月 1 日去問，並核對回傳的年份。
    失敗或年份不符回傳 None。"""
    try:
        r = get(f"https://www.twse.com.tw/rwd/zh/holidaySchedule/holidaySchedule?response=json&date={year}0101")
        js = r.json()
        m = re.search(r"(\d{2,4})\s*年", str(js.get("title", "")))
        if not m or int(m.group(1)) + (1911 if int(m.group(1)) < 1000 else 0) != year:
            return None
        out = set()
        for row in js.get("data", []):
            d, name = str(row[0]), " ".join(str(x) for x in row[1:])
            if "開始交易" in name or "最後交易" in name:
                continue
            m = re.match(r"(\d{2,4})[-/](\d{1,2})[-/](\d{1,2})", d)
            if not m:
                continue
            y = int(m.group(1))
            y = y + 1911 if y < 1000 else y
            if y == year:
                out.add(dt.date(y, int(m.group(2)), int(m.group(3))))
        return out or None
    except Exception:  # noqa: BLE001
        return None


def holidays_backup(year):
    """倉庫裡的備用清單 data/holidays.json；沒有這一年就回傳 None。"""
    try:
        js = json.loads(HOL_FILE.read_text("utf-8"))
        days = js.get(str(year))
        if not days:
            return None
        return {dt.date.fromisoformat(x) for x in days}
    except Exception:  # noqa: BLE001
        return None


def holidays(year):
    """證交所休市日：先問證交所，失敗或年份不符就用備用清單。兩者都沒有回傳 None。"""
    h = holidays_online(year)
    if h is None:
        h = holidays_backup(year)
    return h


_HOL = {}


def is_trading(d):
    if d.weekday() >= 5:
        return False
    if d.year not in _HOL:
        _HOL[d.year] = holidays(d.year)
    h = _HOL[d.year]
    return True if h is None else d not in h


def prev_trading(d):
    p = d - dt.timedelta(days=1)
    for _ in range(20):
        if is_trading(p):
            return p
        p -= dt.timedelta(days=1)
    return d - dt.timedelta(days=1)


# ---------- 抓新聞 ----------
TAG = re.compile(r"<[^>]+>")


def clean(s, n=None):
    s = html.unescape(TAG.sub(" ", s or ""))
    s = re.sub(r"\s+", " ", s).strip()
    return s[:n] + "…" if n and len(s) > n else s


def parse_time(s):
    if not s:
        return None
    s = s.strip()
    try:
        t = email.utils.parsedate_to_datetime(s)
    except Exception:  # noqa: BLE001
        try:
            t = dt.datetime.fromisoformat(s.replace("Z", "+00:00"))
        except Exception:  # noqa: BLE001
            return None
    if t.tzinfo is None:
        t = t.replace(tzinfo=dt.timezone.utc)
    return t.astimezone(TZ)


def local(el):
    return el.tag.split("}")[-1]


def fetch_rss(name, region, url):
    root = ET.fromstring(get(url).content)
    items = []
    for it in root.iter():
        if local(it) not in ("item", "entry"):
            continue
        f = {}
        for c in it:
            k = local(c)
            if k == "link" and c.get("href"):
                f.setdefault("link", c.get("href"))
            elif k == "source":
                f["source"] = clean(c.text)
            elif c.text:
                f.setdefault(k, c.text)
        t = parse_time(f.get("pubDate") or f.get("published") or f.get("updated") or f.get("date"))
        title = clean(f.get("title"))
        if not title or not t:
            continue
        src = name
        if name.startswith("Google") and f.get("source"):
            src = f"{name}／{f['source']}"
            title = re.sub(r"\s+-\s+[^-]{1,40}$", "", title)
        summ = clean(f.get("description") or f.get("summary"), 160)
        if name.startswith("Google"):
            summ = ""  # Google 新聞的描述只是標題重複
        items.append({"time": t, "source": src, "region": region, "title": title,
                      "summary": summ, "link": (f.get("link") or "").strip()})
    return items


def fetch_cnyes(name, region, cat, start, end):
    items = []
    for page in range(1, 8):
        url = (f"https://api.cnyes.com/media/api/v1/newslist/category/{cat}?limit=100&page={page}"
               f"&startAt={int(start.timestamp())}&endAt={int(end.timestamp())}")
        js = get(url).json()
        block = js.get("items", {})
        for a in block.get("data", []):
            t = dt.datetime.fromtimestamp(a["publishAt"], TZ)
            items.append({"time": t, "source": name, "region": region, "title": clean(a.get("title")),
                          "summary": clean(a.get("summary"), 160),
                          "link": f"https://news.cnyes.com/news/id/{a.get('newsId')}"})
        if page >= int(block.get("last_page") or 1):
            break
    return items


def norm(title):
    return re.sub(r"[\W_]+", "", title.lower())[:28]


def dedupe(items):
    items.sort(key=lambda x: x["time"])
    seen, out = {}, []
    for it in items:
        k = norm(it["title"])
        if not k:
            continue
        if k in seen:
            seen[k]["also"].add(it["source"].split("／")[0])
            continue
        it["also"] = set()
        seen[k] = it
        out.append(it)
    return out


# ---------- 行情 ----------
def pnum(x):
    try:
        return float(str(x).replace(",", "").replace("%", "").strip())
    except ValueError:
        return None


def cnbc_quotes():
    syms = "|".join(m[0] for m in MARKETS)
    url = ("https://quote.cnbc.com/quote-html-webservice/restQuote/symbolType/symbol?symbols="
           + urllib.parse.quote(syms) + "&requestMethod=itv&noform=1&partnerId=2&fund=1&exthrs=1&output=json")
    js = get(url, tries=2).json()
    q = js.get("FormattedQuoteResult", {}).get("FormattedQuote", [])
    q = q if isinstance(q, list) else [q]
    out = {}
    for x in q:
        last, pct = pnum(x.get("last")), pnum(x.get("change_pct"))
        if last is None:
            continue
        t = x.get("last_time") or x.get("last_timedate") or ""
        m = re.match(r"\d{4}-(\d{2})-(\d{2})", t)
        t = f"{m.group(1)}/{m.group(2)}（當地）" if m else t
        out[x.get("symbol")] = {"price": last, "chg_pct": pct, "as_of": t}
    return out


def yahoo_quote(sym):
    r = get(f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(sym)}?range=10d&interval=1d",
            tries=1)
    res = r.json()["chart"]["result"][0]
    meta = res.get("meta", {})
    pts = [c for c in res["indicators"]["quote"][0]["close"] if c is not None]
    price = meta.get("regularMarketPrice") or pts[-1]
    prev = pts[-2] if len(pts) >= 2 else meta.get("chartPreviousClose")
    return {"price": round(price, 4), "chg_pct": round((price / prev - 1) * 100, 2) if prev else None,
            "as_of": dt.datetime.fromtimestamp(meta.get("regularMarketTime", 0), TZ).strftime("%m/%d %H:%M")}


def markets():
    try:
        cq = cnbc_quotes()
    except Exception:  # noqa: BLE001
        cq = {}
    yahoo_ok = True
    out = []
    for c, y, label in MARKETS:
        row = {"symbol": c, "name": label}
        if c in cq:
            row.update(cq[c], source="CNBC")
        elif yahoo_ok:
            try:
                row.update(yahoo_quote(y), source="Yahoo")
            except Exception as e:  # noqa: BLE001
                row["error"] = str(e)[:120]
                yahoo_ok = False  # Yahoo 擋住就不再逐一嘗試，避免拖慢
        else:
            row["error"] = "取得失敗"
        out.append(row)
    return out


# ---------- 主程式 ----------
def build(d, start, end):
    items, stats = [], []
    for name, region, url in RSS:
        try:
            got = fetch_rss(name, region, url)
            keep = [x for x in got if start <= x["time"] <= end]
            items += keep
            stats.append((name, len(got), len(keep), ""))
        except Exception as e:  # noqa: BLE001
            stats.append((name, 0, 0, str(e)[:100]))
    for name, region, cat in CNYES:
        try:
            got = fetch_cnyes(name, region, cat, start, end)
            keep = [x for x in got if start <= x["time"] <= end]
            items += keep
            stats.append((name, len(got), len(keep), ""))
        except Exception as e:  # noqa: BLE001
            stats.append((name, 0, 0, str(e)[:100]))

    news = dedupe(items)
    mk = markets()

    day = OUT / f"{d:%Y%m%d}"
    day.mkdir(parents=True, exist_ok=True)
    js = [{"time": x["time"].strftime("%Y-%m-%d %H:%M"), "source": x["source"], "also": sorted(x["also"]),
           "region": x["region"], "title": x["title"], "summary": x["summary"], "link": x["link"]}
          for x in news]
    (day / "headlines.json").write_text(json.dumps(js, ensure_ascii=False, indent=1), "utf-8")
    (day / "markets.json").write_text(json.dumps(mk, ensure_ascii=False, indent=1), "utf-8")

    rng = f"{start:%m/%d(%a) %H:%M} ～ {end:%m/%d(%a) %H:%M}"
    lines = [f"# 盤前新聞原始清單 {d:%Y/%m/%d}", "", f"時間範圍（台北）：{rng}", f"共 {len(js)} 則（已去除重複標題）", "",
             "## 行情快照", "", "| 項目 | 最新 | 漲跌% | 資料時間 |", "|---|---:|---:|---|"]
    for m in mk:
        if "error" in m:
            lines.append(f"| {m['name']} | 取得失敗 | | |")
        else:
            c = "" if m.get("chg_pct") is None else f"{m['chg_pct']:+.2f}%"
            lines.append(f"| {m['name']} | {m['price']:,} | {c} | {m['as_of']} |")
    lines += ["", "## 來源統計（抓到 / 範圍內 / 錯誤）", ""]
    lines += [f"- {n}：{a} / {b}{'　錯誤：' + e if e else ''}" for n, a, b, e in stats]
    for region in ["內部人", "台股", "美股", "歐股", "總經", "國際"]:
        sub = [x for x in js if x["region"] == region]
        lines += ["", f"## 來源分區：{region}（{len(sub)} 則）", ""]
        for x in sub:
            also = f"（另見：{'、'.join(x['also'])}）" if x["also"] else ""
            s = f" — {x['summary']}" if x["summary"] and x["summary"] != x["title"] else ""
            lines.append(f"- [{x['time'][5:]}] {x['title']}｜{x['source']}{also}{s}")
    (day / "headlines.md").write_text("\n".join(lines) + "\n", "utf-8")

    ok_src = sum(1 for s in stats if not s[3])
    latest = {"date": f"{d:%Y%m%d}", "start": start.isoformat(), "end": end.isoformat(),
              "count": len(js), "sources_ok": ok_src, "sources_total": len(stats),
              "files": {"headlines_md": f"reports/news/{d:%Y%m%d}/headlines.md",
                        "headlines_json": f"reports/news/{d:%Y%m%d}/headlines.json",
                        "markets": f"reports/news/{d:%Y%m%d}/markets.json",
                        "digest": f"reports/news/{d:%Y%m%d}/digest.md"}}
    (OUT / "latest.json").write_text(json.dumps(latest, ensure_ascii=False, indent=1), "utf-8")
    return len(js), ok_src, len(stats), rng


def main():
    """last_run.txt：第 1 行執行時間；第 2 行「狀態 日期 說明」，狀態為 OK / HOLIDAY / SKIP / ERROR。"""
    OUT.mkdir(parents=True, exist_ok=True)
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    force = "--force" in sys.argv
    now = dt.datetime.now(TZ)
    status = OUT / "last_run.txt"
    try:
        d = dt.datetime.strptime(args[0], "%Y%m%d").date() if args else now.date()
        if not is_trading(d) and not (force and args):
            msg = f"HOLIDAY {d:%Y%m%d} 今天台股休市，不整理新聞"
        elif (OUT / f"{d:%Y%m%d}" / "headlines.md").exists() and not force:
            msg = f"SKIP {d:%Y%m%d} 已有結果"
        else:
            p = prev_trading(d)
            start = dt.datetime.combine(p, dt.time(13, 30), TZ)
            end = min(dt.datetime.combine(d, dt.time(8, 0), TZ), now)
            n, ok, tot, rng = build(d, start, end)
            if n == 0:
                msg = f"ERROR {d:%Y%m%d} 範圍內沒有抓到任何新聞（來源成功 {ok}/{tot}）"
            else:
                msg = f"OK {d:%Y%m%d} {n} 則；來源成功 {ok}/{tot}；範圍 {rng}"
    except Exception:  # noqa: BLE001
        msg = "ERROR " + traceback.format_exc()[-1500:]
    status.write_text(f"{dt.datetime.now(TZ):%Y-%m-%d %H:%M:%S}\n{msg}\n", "utf-8")
    print(msg)


if __name__ == "__main__":
    main()
