"""盤前多空指數（-10 空 ～ +10 多）的數字部分
每個交易日早上跟著盤前新聞一起跑（news.yml），輸出 reports/news/YYYYMMDD/bullbear.json：
  us    昨晚美股：S&P 500、那斯達克、費半（費半加倍權重），VIX 偏高再扣分
  adr   台積電 ADR：漲跌幅，並換算折合台股價格
  tech  技術面：加權指數相對 5 日、20 日（月線）、60 日（季線）均線位置與近 5 日漲跌
  chip  籌碼面：外資（不含外資自營商）前一交易日與近 5 日現貨買賣超
「新聞」分數由早上整理新聞的 Claude 排程另外寫進 news_score.json，彙整頁再合併成總分。
用法：python bullbear.py [YYYYMMDD]
"""
import datetime as dt
import json
import pathlib
import sys
import time

import requests

TZ = dt.timezone(dt.timedelta(hours=8))
ROOT = pathlib.Path(__file__).resolve().parent
NEWS = ROOT / "reports" / "news"
UA = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
                    "(KHTML, like Gecko) Chrome/130.0 Safari/537.36",
      "Accept": "application/json, text/plain, */*"}


def clamp(x, lo=-10.0, hi=10.0):
    return max(lo, min(hi, x))


def num(s):
    try:
        return float(str(s).replace(",", "").strip())
    except ValueError:
        return None


def get(url):
    last = None
    for i in range(3):
        try:
            r = requests.get(url, headers=UA, timeout=30)
            r.raise_for_status()
            time.sleep(1.5)
            return r.json()
        except Exception as e:  # noqa: BLE001
            last = e
            time.sleep(4 * (i + 1))
    raise RuntimeError(f"抓取失敗：{url}：{last}")


def roc_date(s):
    """'115/12/10' → '20261210'"""
    y, m, d = s.strip().split("/")
    return f"{int(y) + 1911}{int(m):02d}{int(d):02d}"


TAIEX_FILE = ROOT / "data" / "taiex.json"


def taiex(D, months=4, include=False):
    """加權指數每日收盤（D 之前；include=True 含 D），最近約 months 個月，[(YYYYMMDD, close)] 由舊到新。
    抓到的資料同時併入 data/taiex.json（彙整頁「族群排名走勢」扣除大盤用）"""
    day = dt.datetime.strptime(D, "%Y%m%d").date()
    rows = {}
    for k in range(months):
        y, m = day.year, day.month - k
        while m <= 0:
            y, m = y - 1, m + 12
        j = get(f"https://www.twse.com.tw/rwd/zh/afterTrading/FMTQIK?date={y}{m:02d}01&response=json")
        for r in j.get("data") or []:
            try:
                d8 = roc_date(r[0])
            except Exception:  # noqa: BLE001
                continue
            c = num(r[4])
            if c and (d8 <= D if include else d8 < D):
                rows[d8] = c
    try:
        old = json.loads(TAIEX_FILE.read_text("utf-8"))
    except Exception:  # noqa: BLE001
        old = {}
    old.update(rows)
    TAIEX_FILE.write_text(json.dumps(dict(sorted(old.items())), ensure_ascii=False, indent=0), "utf-8")
    return sorted(rows.items())


def foreign(d8):
    """三大法人買賣超（億元）：{'foreign','trust','dealer'}"""
    j = get(f"https://www.twse.com.tw/rwd/zh/fund/BFI82U?type=day&dayDate={d8}&response=json")
    out = {"foreign": 0.0, "trust": 0.0, "dealer": 0.0}
    for r in j.get("data") or []:
        name, diff = r[0], num(r[3])
        if diff is None:
            continue
        if name.startswith("外資及陸資"):
            out["foreign"] += diff / 1e8
        elif name.startswith("投信"):
            out["trust"] += diff / 1e8
        elif name.startswith("自營商"):
            out["dealer"] += diff / 1e8
    return out if j.get("data") else None


def tsmc_close(D):
    """前一交易日 2330 收盤（從 data/margin CSV）"""
    files = sorted(p for p in (ROOT / "data" / "margin").glob("2*.csv") if p.stem < D)
    for p in reversed(files[-3:]):
        for line in p.read_text("utf-8-sig").splitlines():
            f = line.split(",")
            if len(f) > 7 and f[2] == "2330":
                c = num(f[7])
                if c:
                    return p.stem, c
    return None, None


def comp_us(mk):
    g = {m["symbol"]: m for m in mk}
    ch = {k: (g.get(k) or {}).get("chg_pct") for k in (".SPX", ".IXIC", ".SOX", ".VIX")}
    if ch[".SPX"] is None and ch[".SOX"] is None:
        return None
    parts = [(ch[".SPX"], 1), (ch[".IXIC"], 1), (ch[".SOX"], 2)]
    w = sum(b for a, b in parts if a is not None)
    m = sum(a * b for a, b in parts if a is not None) / w
    s = clamp(m / 0.3)
    vix = (g.get(".VIX") or {}).get("price")
    note = ""
    if vix is not None:
        if vix >= 30:
            s, note = clamp(s - 2), "，VIX ≥ 30 恐慌偏高（−2）"
        elif vix >= 25:
            s, note = clamp(s - 1), "，VIX ≥ 25 偏高（−1）"
    f = lambda v: "—" if v is None else f"{v:+.2f}%"
    return {"score": round(s, 1),
            "text": f"S&P 500 {f(ch['.SPX'])}、那斯達克 {f(ch['.IXIC'])}、費半 {f(ch['.SOX'])}"
                    + (f"、VIX {vix:.1f}" if vix is not None else "") + note}


def comp_adr(mk, D):
    g = {m["symbol"]: m for m in mk}
    t = g.get("TSM") or {}
    c, px = t.get("chg_pct"), t.get("price")
    if c is None:
        return None
    s = clamp(c / 0.4)
    fx = (g.get("TWD=") or g.get("USDTWD") or {}).get("price")
    if not fx:
        for m in mk:
            if "新台幣" in (m.get("name") or ""):
                fx = m.get("price")
    txt = f"台積電 ADR {px:.2f} 美元（{c:+.2f}%）"
    d0, tw = tsmc_close(D)
    if px and fx and tw:
        imp = px * fx / 5
        txt += f"，折合台股約 {imp:,.0f} 元，較台積電前一日收盤 {tw:,.0f} 元溢價 {(imp / tw - 1) * 100:+.1f}%"
    return {"score": round(s, 1), "text": txt}


def comp_tech(tx):
    if len(tx) < 60:
        return None
    cl = [c for _, c in tx]
    c = cl[-1]
    ma = lambda n: sum(cl[-n:]) / n
    m5, m20, m60 = ma(5), ma(20), ma(60)
    ch5 = (c / cl[-6] - 1) * 100
    s = (2 if c >= m5 else -2) + (3 if c >= m20 else -3) + (3 if c >= m60 else -3) + clamp(ch5 / 1.5, -2, 2)
    pos = lambda m, n: f"{'站上' if c >= m else '跌破'}{n}"
    return {"score": round(clamp(s), 1), "date": tx[-1][0], "close": c,
            "text": f"加權 {c:,.0f}（{tx[-1][0][4:6]}/{tx[-1][0][6:]}），{pos(m5, '5日線')}、{pos(m20, '月線')}、{pos(m60, '季線')}，近 5 日 {ch5:+.2f}%"}


def comp_chip(dates):
    rows = []
    for d8 in dates[-5:]:
        try:
            f = foreign(d8)
        except Exception:  # noqa: BLE001
            f = None
        if f:
            rows.append((d8, f))
    if not rows:
        return None
    n1 = rows[-1][1]["foreign"]
    n5 = sum(f["foreign"] for _, f in rows)
    t1 = rows[-1][1]["trust"]
    s = 0.6 * clamp(n1 / 50) + 0.4 * clamp(n5 / 150)
    d = rows[-1][0]
    return {"score": round(clamp(s), 1),
            "text": f"外資 {d[4:6]}/{d[6:]} {n1:+,.0f} 億、近 {len(rows)} 日 {n5:+,.0f} 億；投信 {t1:+,.0f} 億"}


def main():
    if "--taiex" in sys.argv:   # 只更新 data/taiex.json（收盤後跑，含今天）
        D = dt.datetime.now(TZ).strftime("%Y%m%d")
        r = taiex(D, months=6, include=True)
        print(f"加權指數 {len(r)} 天，最新 {r[-1] if r else None}")
        return
    D = sys.argv[1] if len(sys.argv) > 1 else dt.datetime.now(TZ).strftime("%Y%m%d")
    out_dir = NEWS / D
    out_dir.mkdir(parents=True, exist_ok=True)
    try:
        mk = json.loads((out_dir / "markets.json").read_text("utf-8"))
    except Exception:  # noqa: BLE001
        mk = []
    res, errs = {"date": D, "made": dt.datetime.now(TZ).strftime("%Y-%m-%d %H:%M")}, []
    for k, fn in (("us", lambda: comp_us(mk)), ("adr", lambda: comp_adr(mk, D))):
        try:
            res[k] = fn()
        except Exception as e:  # noqa: BLE001
            errs.append(f"{k}: {e}")
    try:
        tx = taiex(D)
        res["tech"] = comp_tech(tx)
        res["chip"] = comp_chip([d for d, _ in tx])
    except Exception as e:  # noqa: BLE001
        errs.append(f"twse: {e}")
    if errs:
        res["errors"] = errs
    (out_dir / "bullbear.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), "utf-8")
    print(json.dumps(res, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
