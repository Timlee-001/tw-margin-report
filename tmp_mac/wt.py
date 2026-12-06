# -*- coding: utf-8 -*-
"""
權證查詢小工具  (Tim製作)
-------------------------------------------------
執行後會自動打開瀏覽器：
  1. 個股權證：輸入股票代號，列出該股所有權證的即時報價
  2. 權證買賣超（盤中估計）：掃描全市場權證，推估每檔股票被權證「大買／大賣」的金額
  3. 均量比（盤中）：預估今天全日量是過去 5／10／20 日均量的幾倍，上漲、下跌各前 20 名，每 5 分鐘更新
只用 Python 內建功能，不需要另外安裝套件。
"""
import json, os, re, ssl, threading, time, webbrowser, datetime
import urllib.request, urllib.parse, urllib.error
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PORT = 8765
HERE = os.path.dirname(os.path.abspath(__file__))
UA = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
                    "(KHTML, like Gecko) Chrome/130 Safari/537.36",
      "Accept": "application/json, text/plain, */*",
      "Referer": "https://mis.twse.com.tw/stock/index.jsp"}

# ================= 連線 =================
def _make_ctx():
    try:
        import certifi
        ctx = ssl.create_default_context(cafile=certifi.where())
    except Exception:
        ctx = ssl.create_default_context()
    if hasattr(ssl, "VERIFY_X509_STRICT"):   # 新版 Python 對證交所憑證檢查太嚴格
        ctx.verify_flags &= ~ssl.VERIFY_X509_STRICT
    return ctx

_CTX = _make_ctx()
_LOOSE = False

def http_get(url, timeout=30):
    global _CTX, _LOOSE
    req = urllib.request.Request(url, headers=UA)
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=_CTX) as r:
            return r.read()
    except urllib.error.URLError as e:
        if isinstance(getattr(e, "reason", None), ssl.SSLError) and not _LOOSE:
            print("⚠️ 憑證檢查失敗，改用寬鬆模式連線（只讀取公開行情資料）")
            _CTX = ssl._create_unverified_context(); _LOOSE = True
            with urllib.request.urlopen(req, timeout=timeout, context=_CTX) as r:
                return r.read()
        raise

def get_json(url, timeout=60):
    raw = http_get(url, timeout)
    for enc in ("utf-8-sig", "utf-8", "cp950"):
        try:
            return json.loads(raw.decode(enc))
        except Exception:
            pass
    raise ValueError("無法解讀資料：" + url)

def fnum(s):
    try:
        v = float(str(s).replace(",", "").strip())
        return v if v == v else None
    except Exception:
        return None

def first_num(s):
    for p in str(s or "").split("_"):
        v = fnum(p)
        if v and v > 0:
            return v
    return None

def roc_date(s):
    d = re.sub(r"\D", "", str(s or ""))
    try:
        if len(d) == 7:
            return datetime.date(int(d[:3]) + 1911, int(d[3:5]), int(d[5:7]))
        if len(d) == 8:
            return datetime.date(int(d[:4]), int(d[4:6]), int(d[6:8]))
    except ValueError:
        pass
    return None

def side_of(name):
    return "售" if ("售" in name or "熊" in name) else "購"

# ================= 權證清單（每天下載一次） =================
LISTED_TYPES = ["0999", "0999P", "0999C", "0999B", "0999X", "0999Y"]
_LIST = {"date": None, "items": {}, "prev": ""}
_LOCK = threading.Lock()

def prev_trading_tables():
    """找最近一個有資料的上市權證收盤行情（今天收盤前會是前一交易日）"""
    d = datetime.date.today()
    for _ in range(10):
        D = d.strftime("%Y%m%d")
        j = get_json(f"https://www.twse.com.tw/rwd/zh/afterTrading/MI_INDEX?date={D}&type=0999&response=json")
        t = next((t for t in j.get("tables", []) if t.get("data") and "標的代號" in (t.get("fields") or [])), None)
        if j.get("stat") == "OK" and t:
            return D, t
        d -= datetime.timedelta(days=1)
        time.sleep(0.5)
    return None, None

def load_warrant_list():
    today = datetime.date.today().isoformat()
    with _LOCK:
        if _LIST["date"] == today and _LIST["items"]:
            return _LIST["items"]
        cache = os.path.join(HERE, "權證清單快取.json")
        try:
            c = json.load(open(cache, encoding="utf-8"))
            if c.get("date") == today and c.get("items") and c.get("ver") == 2:
                _LIST.update(c); return _LIST["items"]
        except Exception:
            pass
        print("下載今天的權證清單中…（約 30–60 秒）", flush=True)
        items = {}
        # 1) 上市：前一交易日收盤行情（有標的代號、成交量）
        D, t0 = prev_trading_tables()
        if D:
            for typ in LISTED_TYPES:
                try:
                    if typ == "0999":
                        t = t0
                    else:
                        j = get_json(f"https://www.twse.com.tw/rwd/zh/afterTrading/MI_INDEX?date={D}&type={typ}&response=json")
                        t = next((t for t in j.get("tables", []) if t.get("data") and "標的代號" in (t.get("fields") or [])), None)
                        time.sleep(0.5)
                    if not t:
                        continue
                    F = t["fields"]
                    for r in t["data"]:
                        code = r[F.index("證券代號")].strip()
                        items[code] = {"code": code, "name": r[F.index("證券名稱")].strip(), "mkt": "tse",
                                       "und": r[F.index("標的代號")].strip(), "undName": r[F.index("標的名稱")].strip(),
                                       "cp": "售" if typ in ("0999P", "0999B", "0999Y") else "購",
                                       "pv": fnum(r[F.index("成交股數")]) or 0, "strike": None, "ratio": None, "exp": ""}
                except Exception as e:
                    print("  上市權證行情下載失敗：", typ, e)
            print(f"  上市權證（{D} 行情）：{len(items)} 檔", flush=True)
        # 2) 上市：履約價、行使比例、到期日
        try:
            for r in get_json("https://openapi.twse.com.tw/v1/opendata/t187ap37_L", 180):
                w = items.get(str(r.get("權證代號", "")).strip())
                if not w:
                    continue
                w["strike"] = fnum(r.get("最新履約價格(元)/履約指數"))
                ratio = fnum(r.get("最新標的履約配發數量(每仟單位權證)"))
                w["ratio"] = ratio / 1000 if ratio else None
                e = roc_date(r.get("最後交易日"))
                w["exp"] = e.isoformat() if e else ""
        except Exception as e:
            print("  上市權證基本資料下載失敗：", e)
        # 3) 上櫃：基本資料 + 最近一日成交量
        n0 = len(items)
        try:
            for r in get_json("https://www.tpex.org.tw/openapi/v1/tpex_warrant", 120):
                code = str(r.get("Code", "")).strip()
                if not code:
                    continue
                e = roc_date(r.get("ExpirationDate"))
                items[code] = {"code": code, "name": str(r.get("Name", "")).strip(), "mkt": "otc",
                               "und": str(r.get("UnderlyingCode", "")).strip(), "undName": "",
                               "cp": "售" if str(r.get("Call /Put", "")).strip().upper() == "P" else side_of(r.get("Name", "")),
                               "pv": 0, "strike": fnum(r.get("LatestStrikePrice")),
                               "ratio": fnum(r.get("LatestExercise Ratio")), "exp": e.isoformat() if e else ""}
            for r in get_json("https://www.tpex.org.tw/openapi/v1/tpex_warrant_daily_quts", 120):
                w = items.get(str(r.get("Code", "")).strip())
                if w:
                    w["pv"] = fnum(r.get("TradeVol.")) or 0
                    w["undName"] = str(r.get("UnderlyingStock", "")).strip()
        except Exception as e:
            print("  上櫃權證資料下載失敗：", e)
        print(f"  上櫃權證：{len(items) - n0} 檔", flush=True)
        if items:
            _LIST.update({"date": today, "items": items, "prev": D or "", "ver": 2})
            try:
                json.dump(_LIST, open(cache, "w", encoding="utf-8"), ensure_ascii=False)
            except Exception:
                pass
        return items

# ================= 即時報價 =================
def mis_quote(chs, batch=100):
    res = {}
    for i in range(0, len(chs), batch):
        part = "|".join(chs[i:i + batch])
        url = ("https://mis.twse.com.tw/stock/api/getStockInfo.jsp?json=1&delay=0&ex_ch="
               + urllib.parse.quote(part, safe="|_.") + "&_=" + str(int(time.time() * 1000)))
        for attempt in range(2):
            try:
                for q in get_json(url, 20).get("msgArray", []):
                    res[q.get("c", "")] = q
                break
            except Exception as e:
                if attempt:
                    print("報價讀取失敗：", e)
                time.sleep(1)
        time.sleep(0.25)
    return res

def price_of(q):
    z = fnum(q.get("z"))
    if z and z > 0:
        return z, True
    tz = fnum((q.get("trade") or {}).get("z"))
    if tz and tz > 0:
        return tz, True
    b, a = first_num(q.get("b")), first_num(q.get("a"))
    if b and a:
        return round((b + a) / 2, 3), False
    return (b or a or fnum(q.get("y"))), False

def stock_quotes(codes):
    qs = mis_quote([f"{m}_{c}.tw" for c in codes for m in ("tse", "otc")])
    return {c: q for c, q in qs.items() if c in codes}

# ================= 個股權證 =================
def query(code):
    code = code.strip().upper()
    sq = stock_quotes([code]).get(code)
    if not sq:
        return {"error": f"找不到股票 {code} 的報價"}
    s_price, _ = price_of(sq)
    s_name, y = sq.get("n", ""), fnum(sq.get("y"))
    items = load_warrant_list()
    today = datetime.date.today()
    ws = [w for w in items.values()
          if (w["und"] == code or (not w["und"] and s_name and w["undName"] == s_name))
          and (not w["exp"] or w["exp"] >= today.isoformat())]
    if not ws:
        return {"stock": {"code": code, "name": s_name, "price": s_price, "y": y}, "warrants": [],
                "note": f"權證清單共 {len(items)} 檔，但沒有找到以 {code} 為標的的權證"}
    qs = mis_quote([f"{w['mkt']}_{w['code']}.tw" for w in ws])
    out = []
    for w in ws:
        q = qs.get(w["code"], {})
        p, traded = price_of(q) if q else (None, False)
        bid, ask = first_num(q.get("b")), first_num(q.get("a"))
        days = (datetime.date.fromisoformat(w["exp"]) - today).days if w["exp"] else None
        mny = None
        if s_price and w["strike"]:
            mny = ((s_price - w["strike"]) if w["cp"] == "購" else (w["strike"] - s_price)) / s_price * 100
        lev = s_price * w["ratio"] / p if (s_price and w["ratio"] and p) else None
        spread = (ask - bid) / ask * 100 if (bid and ask) else None
        vol = fnum(q.get("v")) or 0
        out.append({**w, "price": p, "traded": traded, "yp": fnum(q.get("y")), "vol": vol,
                    "bid": bid, "ask": ask, "days": days, "mny": mny, "lev": lev, "spread": spread})
    return {"stock": {"code": code, "name": s_name, "price": s_price, "y": y},
            "warrants": out, "time": datetime.datetime.now().strftime("%H:%M:%S")}

# ================= 全市場權證買賣超（盤中估計） =================
class Scanner:
    """
    每一輪向證交所抓所有「活躍」權證的即時資料，和上一輪比較：
      成交量增加的部分，成交價 ≥ 上一輪賣價 → 算「買進」（投資人主動買）
                        成交價 ≤ 上一輪買價 → 算「賣出」（投資人主動賣）
                        介於中間 → 買賣各算一半
    金額 = 增加張數 × 1000 × 成交價，依標的股票加總。
    """
    def __init__(self):
        self.lock = threading.Lock()
        self.running = False
        self.reset()

    def reset(self):
        self.day = datetime.date.today().strftime("%Y%m%d")
        self.state = {}       # 權證代號 -> (累計張數, 買價, 賣價)
        self.agg = {}         # 標的代號 -> dict
        self.rounds = 0
        self.last_round = ""
        self.round_secs = 0
        self.uncounted = 0.0  # 開始掃描前已經成交、無法判斷方向的金額
        self.counted = 0.0
        self.tracked = 0
        self.msg = "尚未開始"
        self.started_at = None
        self.rot = 0

    def start(self):
        with self.lock:
            if self.running:
                return
            self.running = True
        threading.Thread(target=self.loop, daemon=True).start()

    def stop(self):
        self.running = False
        self.msg = "已暫停"

    def loop(self):
        try:
            self.msg = "下載權證清單中…"
            items = load_warrant_list()
        except Exception as e:
            self.msg = f"權證清單下載失敗：{e}"; self.running = False; return
        today = datetime.date.today().isoformat()
        alive = [w for w in items.values() if not w["exp"] or w["exp"] >= today]
        hot = [w for w in alive if w["pv"] > 0]
        cold = [w for w in alive if w["pv"] <= 0]
        self.started_at = self.started_at or datetime.datetime.now()
        while self.running:
            t0 = time.time()
            if datetime.date.today().strftime("%Y%m%d") != self.day:
                self.reset(); self.started_at = datetime.datetime.now()
            seen_today = [items[c] for c, s in self.state.items() if s[0] > 0 and c in items]
            batch = {w["code"]: w for w in hot + seen_today}
            if cold:  # 冷門權證每輪輪流抽查一部分
                n = 1500
                for w in cold[self.rot:self.rot + n]:
                    batch[w["code"]] = w
                self.rot = (self.rot + n) % max(1, len(cold))
            self.msg = f"第 {self.rounds + 1} 輪掃描中（{len(batch)} 檔權證）…"
            qs = mis_quote([f"{w['mkt']}_{c}.tw" for c, w in batch.items()])
            self.process(qs, items)
            self.rounds += 1
            self.round_secs = time.time() - t0
            self.last_round = datetime.datetime.now().strftime("%H:%M:%S")
            self.tracked = len(self.state)
            now = datetime.datetime.now().time()
            if now > datetime.time(13, 36):
                self.msg = "今天已收盤，數字不再變動"
            elif now < datetime.time(8, 59):
                self.msg = "等待開盤中（開盤前開著，就能完整記錄整天）"
            else:
                self.msg = "掃描中"
            wait = 30 - (time.time() - t0)
            while self.running and wait > 0:
                time.sleep(min(1, wait)); wait -= 1
            if now > datetime.time(13, 40) and self.rounds > 1:
                while self.running and datetime.datetime.now().time() > datetime.time(13, 40):
                    time.sleep(30)  # 收盤後就停住，等明天
                    if datetime.date.today().strftime("%Y%m%d") != self.day:
                        break

    def process(self, qs, items):
        pre_open = datetime.datetime.now().time() < datetime.time(9, 0, 30)
        with self.lock:
            for c, q in qs.items():
                if q.get("d") != self.day:
                    continue  # 還是昨天的資料（開盤前）
                v = fnum(q.get("v")) or 0
                b, a = first_num(q.get("b")), first_num(q.get("a"))
                prev = self.state.get(c)
                self.state[c] = (v, b, a)
                w = items.get(c) or {}
                und = w.get("und") or q.get("rch", "")
                if not und:
                    continue
                if prev is None:
                    if v > 0:
                        p, _ = price_of(q)
                        if pre_open:   # 剛開盤第一次看到：用目前買賣價判斷
                            self.add(und, q, w, v, p, b, a)
                        else:
                            self.uncounted += v * 1000 * (p or 0)
                    continue
                dv = v - prev[0]
                if dv <= 0:
                    continue
                p, _ = price_of(q)
                self.add(und, q, w, dv, p, prev[1], prev[2])

    def add(self, und, q, w, dv, p, pb, pa):
        if not p:
            return
        amt = dv * 1000 * p
        if pa and p >= pa - 1e-9:
            buy, sell = amt, 0.0
        elif pb and p <= pb + 1e-9:
            buy, sell = 0.0, amt
        elif pb and pa:
            mid = (pb + pa) / 2
            buy, sell = (amt, 0.0) if p > mid else (0.0, amt) if p < mid else (amt / 2, amt / 2)
        else:
            buy, sell = amt / 2, amt / 2
        cp = w.get("cp") or side_of(q.get("n", "") + q.get("nf", ""))
        g = self.agg.setdefault(und, {"und": und, "name": w.get("undName") or q.get("rn", ""),
                                      "cb": 0.0, "cs": 0.0, "pb": 0.0, "ps": 0.0})
        if cp == "購":
            g["cb"] += buy; g["cs"] += sell
        else:
            g["pb"] += buy; g["ps"] += sell
        self.counted += amt

    def result(self):
        with self.lock:
            rows = []
            for g in self.agg.values():
                cn, pn = g["cb"] - g["cs"], g["pb"] - g["ps"]
                rows.append({**g, "cn": cn, "pn": pn, "net": cn - pn, "tot": g["cb"] + g["cs"] + g["pb"] + g["ps"]})
        bull = sorted([r for r in rows if r["net"] > 0], key=lambda r: -r["net"])[:30]
        bear = sorted([r for r in rows if r["net"] < 0], key=lambda r: r["net"])[:30]
        codes = [r["und"] for r in bull + bear if re.fullmatch(r"[0-9]{4}[0-9A-Z]{0,2}", r["und"])]
        sq = stock_quotes(codes) if codes else {}
        for r in bull + bear:
            q = sq.get(r["und"])
            if q:
                p, _ = price_of(q); y = fnum(q.get("y"))
                r["price"], r["pct"] = p, ((p - y) / y * 100 if p and y else None)
                r["name"] = r["name"] or q.get("n", "")
        return {"bull": bull, "bear": bear, "rounds": self.rounds, "last": self.last_round,
                "secs": round(self.round_secs), "tracked": self.tracked, "msg": self.msg,
                "running": self.running, "counted": self.counted, "uncounted": self.uncounted,
                "started": self.started_at.strftime("%H:%M:%S") if self.started_at else ""}

SCANNER = Scanner()

# ================= 均量比（盤中） =================
STOCK_RE = re.compile(r"^[1-9]\d{3}$")
# 開盤後分鐘數 → 通常已完成全天量的比例（概略值）
VOL_CURVE = [(0, 0.0), (15, 0.15), (30, 0.25), (60, 0.35), (90, 0.43), (120, 0.50), (150, 0.56),
             (180, 0.62), (210, 0.70), (240, 0.80), (265, 0.90), (270, 1.0)]
VOL_EVERY = 300   # 每 5 分鐘重算一次

def vol_frac(m):
    for (m0, f0), (m1, f1) in zip(VOL_CURVE, VOL_CURVE[1:]):
        if m0 <= m <= m1:
            return f0 + (f1 - f0) * (m - m0) / (m1 - m0)
    return 1.0

def day_quotes(d):
    """某日上市＋上櫃個股 {代號: [成交張數, 收盤, 名稱, 市場]}；非交易日回傳 None"""
    D, DS, RD = d.strftime("%Y%m%d"), d.strftime("%Y/%m/%d"), f"{d.year - 1911}/{d:%m/%d}"
    m = get_json(f"https://www.twse.com.tw/rwd/zh/afterTrading/MI_INDEX?date={D}&type=ALLBUT0999&response=json")
    if m.get("stat") != "OK":
        return None
    time.sleep(1.5)
    o = get_json(f"https://www.tpex.org.tw/www/zh-tw/afterTrading/otc?date={DS}&type=EW&response=json")
    if not o.get("tables") or o["tables"][0].get("date") != RD or not o["tables"][0].get("data"):
        return None
    out = {}
    clean = lambda fs: [re.sub(r"<[^>]+>", "", f).strip() for f in fs]
    vt = next(t for t in m["tables"] if "證券代號" in clean(t.get("fields", [])) and "成交股數" in clean(t.get("fields", [])))
    F = clean(vt["fields"])
    for r in vt["data"]:
        c = r[0].strip()
        if STOCK_RE.match(c):
            out[c] = [(fnum(r[F.index("成交股數")]) or 0) / 1000, fnum(r[F.index("收盤價")]), r[1].strip(), "tse"]
    ot = o["tables"][0]
    G = clean(ot["fields"])
    for r in ot["data"]:
        c = r[0].strip()
        if STOCK_RE.match(c):
            out[c] = [(fnum(r[G.index("成交股數")]) or 0) / 1000, fnum(r[G.index("收盤")]), r[1].strip(), "otc"]
    return out

class VolRatio:
    def __init__(self):
        self.lock = threading.Lock()
        self.res = None
        self.t = 0
        self.busy = False
        self.msg = "尚未開始"

    def history(self):
        """前 20 個交易日（不含今天）的成交量，存在快取檔，每天只補抓新的日期"""
        cache = os.path.join(HERE, "均量歷史快取.json")
        try:
            c = json.load(open(cache, encoding="utf-8"))
        except Exception:
            c = {"days": {}, "closed": []}
        days, closed = c.get("days", {}), set(c.get("closed", []))
        today = datetime.date.today()
        d, got, tries = today, [], 0
        while len(got) < 20 and tries < 45:
            d -= datetime.timedelta(days=1); tries += 1
            k = d.strftime("%Y%m%d")
            if d.weekday() >= 5 or k in closed:
                continue
            if k not in days:
                self.msg = f"下載歷史成交量 {d:%m/%d}…（第一次約 1～2 分鐘）"
                try:
                    q = day_quotes(d)
                except Exception as e:
                    print("歷史資料讀取失敗：", k, e); q = None
                    time.sleep(3)
                    continue
                time.sleep(1.5)
                if q is None:
                    if (today - d).days > 1:   # 確定是休市日才記下來
                        closed.add(k)
                    continue
                days[k] = q
            got.append(k)
        keep = set(got)
        c = {"days": {k: v for k, v in days.items() if k in keep}, "closed": sorted(closed)[-60:]}
        try:
            json.dump(c, open(cache, "w", encoding="utf-8"), ensure_ascii=False)
        except Exception:
            pass
        return [c["days"][k] for k in sorted(got, reverse=True)]   # 由近到遠

    def compute(self):
        hist = self.history()
        if len(hist) < 5:
            raise RuntimeError("歷史成交量不足")
        last = hist[0]
        avg = {}
        for c in last:
            r = {}
            for n in (5, 10, 20):
                v = [h[c][0] for h in hist[:n] if c in h]
                r[n] = sum(v) / len(v) if len(v) == min(n, len(hist)) else None
            avg[c] = r
        uni = [c for c, x in last.items() if (x[1] or 0) >= 10 and (avg[c][10] or 0) >= 1000]
        self.msg = f"讀取 {len(uni)} 檔即時報價…"
        qs = mis_quote([f"{last[c][3]}_{c}.tw" for c in uni])
        now = datetime.datetime.now()
        mins = max(0, min(270, (now.hour - 9) * 60 + now.minute))
        qd = max((q.get("d", "") for q in qs.values()), default="")
        if qd != now.strftime("%Y%m%d"):
            mins = 270          # 非交易時段：顯示最近一個交易日的收盤結果
        fr = vol_frac(mins) if mins > 0 else 0
        rows = []
        for c in uni:
            q = qs.get(c)
            if not q:
                continue
            p, _ = price_of(q)
            y, v = fnum(q.get("y")), fnum(q.get("v"))
            if not p or not y or not v or fr <= 0:
                continue
            est = v / fr
            r = dict(code=c, name=last[c][2], price=p, pct=round((p / y - 1) * 100, 2), vol=round(v), est=round(est))
            for n in (5, 10, 20):
                a = avg[c][n]
                r[f"a{n}"] = round(a) if a else None
                r[f"r{n}"] = round(est / a, 2) if a else None
            rows.append(r)
        qd_txt = f"{qd[4:6]}/{qd[6:]}" if len(qd) == 8 else "-"
        return dict(rows=rows, time=now.strftime("%H:%M:%S"), date=qd_txt, frac=round(fr, 3),
                    closed=mins >= 270, n=len(rows))

    def _run(self):
        try:
            r = self.compute()
            with self.lock:
                self.res, self.t = r, time.time()
            self.msg = "OK"
        except Exception as e:
            self.msg = f"更新失敗：{e}（5 分鐘後再試）"
            self.t = time.time()
        finally:
            self.busy = False

    def data(self):
        if not self.busy and time.time() - self.t >= VOL_EVERY:
            self.busy = True
            threading.Thread(target=self._run, daemon=True).start()
        with self.lock:
            r = dict(self.res or {})
        r.update(msg=self.msg, busy=self.busy, next=max(0, int(VOL_EVERY - (time.time() - self.t))) if self.t else 0)
        return r

VOLR = VolRatio()

# ================= 網頁 =================
STYLE = r"""<style>
body{font-family:-apple-system,"PingFang TC",sans-serif;margin:0;background:#f6f7f9;color:#1d1f23}
header{background:#1f3b57;color:#fff;padding:12px 20px;display:flex;gap:12px;align-items:center;flex-wrap:wrap}
header h1{font-size:18px;margin:0 8px 0 0} header a{color:#cfe3ff;font-size:14px;text-decoration:none;padding:4px 10px;border-radius:6px}
header a.on{background:#f0b429;color:#1d1f23;font-weight:600}
input,select,button{font-size:15px;padding:6px 8px;border-radius:6px;border:1px solid #c8ccd2}
button{background:#f0b429;border:none;font-weight:600;cursor:pointer}
.bar{padding:10px 20px;display:flex;gap:14px;flex-wrap:wrap;align-items:center;background:#fff;border-bottom:1px solid #e3e6ea;font-size:14px}
.bar label{display:flex;gap:4px;align-items:center}.bar input[type=number]{width:64px}
#info{padding:10px 20px;font-size:15px;line-height:1.6}
table{border-collapse:collapse;width:calc(100% - 40px);margin:0 20px 24px;background:#fff;font-size:14px}
th,td{padding:6px 8px;border-bottom:1px solid #eceef1;text-align:right;white-space:nowrap}
th{background:#eef1f5;position:sticky;top:0;cursor:pointer;user-select:none}
td.l,th.l{text-align:left}.up{color:#d3242c}.dn{color:#18884a}.dim{color:#9aa0a8}
.tag{display:inline-block;padding:0 6px;border-radius:4px;font-size:12px;color:#fff}.c{background:#d3242c}.p{background:#18884a}
h2{margin:14px 20px 6px;font-size:17px}
.note{margin:0 20px 20px;color:#6b7280;font-size:13px;line-height:1.7}
footer{text-align:center;color:#9aa0a8;font-size:12px;padding:10px}
a.stk{color:inherit;text-decoration:none;border-bottom:1px dotted #999}
</style>"""

PAGE = r"""<!DOCTYPE html><html lang="zh-Hant"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>個股權證</title>""" + STYLE + r"""</head><body>
<header><h1>權證工具</h1><a class="on" href="/">個股權證</a><a href="/scan">權證買賣超（盤中）</a><a href="/vol">均量比（盤中）</a>
<input id="code" placeholder="股票代號，例如 2330" size="16" autofocus>
<button onclick="load()">查詢</button>
<label style="font-size:14px"><input type="checkbox" id="auto"> 每 15 秒自動更新</label>
<span id="status" style="font-size:13px;opacity:.8"></span></header>
<div class="bar">
<label>類型 <select id="f_cp"><option value="">全部</option><option>購</option><option>售</option></select></label>
<label>剩餘天數 ≥ <input type="number" id="f_days" value="30"></label>
<label>價內外 <input type="number" id="f_mlo" value="-20"> % ~ <input type="number" id="f_mhi" value="10"> %</label>
<label>價差 ≤ <input type="number" id="f_spr" value="5"> %</label>
<label><input type="checkbox" id="f_quote" checked> 只看有掛買賣價</label>
<label><input type="checkbox" id="f_vol"> 只看今天有成交</label>
</div>
<div id="info">輸入股票代號後按「查詢」或 Enter。</div>
<table id="tb"></table>
<footer>Tim製作 ・ 資料：證交所 / 櫃買中心 ・ 僅供參考</footer>
<script>
let DATA=null, sortKey="vol", sortDir=-1, timer=null;
const cols=[["code","代號","l"],["name","名稱","l"],["cp","類型","l"],["price","成交價"],["chg","漲跌%"],["vol","成交量"],
["bid","買價"],["ask","賣價"],["spread","價差%"],["strike","履約價"],["mny","價內外%"],["days","剩餘天"],["lev","槓桿(概略)"],["ratio","行使比例"],["exp","到期日"]];
const $=id=>document.getElementById(id);
$("code").addEventListener("keydown",e=>{if(e.key==="Enter")load()});
document.querySelectorAll(".bar input,.bar select").forEach(el=>el.addEventListener("input",render));
$("auto").addEventListener("change",()=>{clearInterval(timer);if($("auto").checked)timer=setInterval(()=>load(true),15000)});
const qc=new URLSearchParams(location.search).get("code"); if(qc){$("code").value=qc;setTimeout(load,50)}
async function load(silent){
  const c=$("code").value.trim(); if(!c)return;
  if(!silent){$("info").textContent="讀取中…（第一次要下載權證清單，請等 30–60 秒）";$("tb").innerHTML="";}
  $("status").textContent="更新中…";
  try{const r=await fetch("/api?code="+encodeURIComponent(c)); DATA=await r.json();}
  catch(e){$("info").textContent="連線失敗："+e;return}
  $("status").textContent=DATA.time?("更新時間 "+DATA.time):""; render();
}
const f=(v,d=2)=>v==null||isNaN(v)?'<span class="dim">-</span>':Number(v).toFixed(d);
function render(){
  if(!DATA)return; if(DATA.error){$("info").textContent=DATA.error;$("tb").innerHTML="";return}
  const s=DATA.stock, chg=s.price&&s.y?(s.price-s.y)/s.y*100:null;
  let ws=DATA.warrants.map(w=>({...w,chg:w.price&&w.yp?(w.price-w.yp)/w.yp*100:null}));
  const cp=$("f_cp").value, dmin=+$("f_days").value, mlo=+$("f_mlo").value, mhi=+$("f_mhi").value, spr=+$("f_spr").value;
  ws=ws.filter(w=>(!cp||w.cp===cp)&&(w.days==null||w.days>=dmin)&&(w.mny==null||(w.mny>=mlo&&w.mny<=mhi))
    &&(!$("f_quote").checked||(w.bid&&w.ask))&&(w.spread==null||w.spread<=spr)&&(!$("f_vol").checked||w.vol>0));
  ws.sort((a,b)=>{let x=a[sortKey],y=b[sortKey];if(x==null)return 1;if(y==null)return -1;return (x>y?1:x<y?-1:0)*sortDir});
  $("info").innerHTML=`<b>${s.code} ${s.name}</b>　股價 <b class="${chg>0?'up':chg<0?'dn':''}">${f(s.price)}</b>（${chg==null?'-':(chg>0?'+':'')+chg.toFixed(2)+'%'}）
  共 ${DATA.warrants.length} 檔權證，符合條件 <b>${ws.length}</b> 檔　<span class="dim">${DATA.note||'點欄位標題可排序；價內外：正數=價內、負數=價外'}</span>`;
  let h="<tr>"+cols.map(([k,t,c])=>`<th class="${c||''}" onclick="srt('${k}')">${t}${sortKey===k?(sortDir>0?' ▲':' ▼'):''}</th>`).join("")+"</tr>";
  for(const w of ws){
    const cc=w.chg>0?'up':w.chg<0?'dn':'';
    h+=`<tr><td class="l">${w.code}</td><td class="l">${w.name}</td><td class="l"><span class="tag ${w.cp==='購'?'c':'p'}">${w.cp}</span></td>
    <td class="${cc}">${f(w.price)}${w.traded?'':'<span class="dim">*</span>'}</td><td class="${cc}">${f(w.chg)}</td><td>${w.vol||'<span class="dim">0</span>'}</td>
    <td>${f(w.bid)}</td><td>${f(w.ask)}</td><td>${f(w.spread,1)}</td><td>${f(w.strike)}</td>
    <td class="${w.mny>0?'up':'dn'}">${f(w.mny,1)}</td><td>${w.days??'-'}</td><td>${f(w.lev,1)}</td><td>${f(w.ratio,4)}</td><td>${w.exp||'-'}</td></tr>`;
  }
  $("tb").innerHTML=h;
}
function srt(k){if(sortKey===k)sortDir=-sortDir;else{sortKey=k;sortDir=-1}render()}
</script></body></html>"""

SCAN_PAGE = r"""<!DOCTYPE html><html lang="zh-Hant"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>權證買賣超（盤中）</title>""" + STYLE + r"""</head><body>
<header><h1>權證工具</h1><a href="/">個股權證</a><a class="on" href="/scan">權證買賣超（盤中）</a><a href="/vol">均量比（盤中）</a>
<button id="btn" onclick="toggle()">開始掃描</button><span id="status" style="font-size:13px;opacity:.85"></span></header>
<div id="info">按「開始掃描」後，每 30 秒左右掃一次全市場權證。<b>建議開盤前（9:00 前）就開始</b>，才能記錄整天的買賣。</div>
<h2 class="up">偏多：權證資金淨流入前 30 名</h2><table id="bull"></table>
<h2 class="dn">偏空：權證資金淨流出前 30 名</h2><table id="bear"></table>
<p class="note">怎麼算的：每一輪比較每檔權證的成交量，新增的成交如果成交在「賣價」，算投資人主動買進；成交在「買價」，算主動賣出。<br>
<b>淨多金額</b>＝（認購買進−認購賣出）−（認售買進−認售賣出）。買認購、賣認售都算偏多；買認售、賣認購都算偏空。單位：萬元。<br>
這是推估：兩輪之間如果有多筆成交，只能用最後一筆的價格判斷；開始掃描之前的成交無法判斷方向，不會算進來。點股票名稱可以看它的所有權證。</p>
<footer>Tim製作 ・ 資料：證交所即時行情 ・ 僅供參考，非投資建議</footer>
<script>
const $=id=>document.getElementById(id); let R=null;
const w=v=>v==null||isNaN(v)?'<span class="dim">-</span>':Math.round(v/1e4).toLocaleString();
const sg=v=>v==null||isNaN(v)?'<span class="dim">-</span>':`<span class="${v>0?'up':v<0?'dn':''}">${v>0?'+':''}${Math.round(v/1e4).toLocaleString()}</span>`;
function table(rows){
  let h=`<tr><th></th><th class="l">股票</th><th>股價</th><th>漲跌%</th><th>淨多金額</th><th>認購 買進</th><th>認購 賣出</th><th>認購 淨額</th><th>認售 買進</th><th>認售 賣出</th><th>認售 淨額</th><th>權證總成交</th></tr>`;
  rows.forEach((r,i)=>{h+=`<tr><td class="dim">${i+1}</td><td class="l"><a class="stk" href="/?code=${r.und}" target="_blank"><b>${r.name||''}</b></a> <span class="dim">${r.und}</span></td>
  <td>${r.price?r.price:'-'}</td><td class="${r.pct>0?'up':r.pct<0?'dn':''}">${r.pct==null?'-':(r.pct>0?'+':'')+r.pct.toFixed(2)}</td>
  <td><b>${sg(r.net)}</b></td><td>${w(r.cb)}</td><td>${w(r.cs)}</td><td>${sg(r.cn)}</td><td>${w(r.pb)}</td><td>${w(r.ps)}</td><td>${sg(r.pn)}</td><td>${w(r.tot)}</td></tr>`});
  if(!rows.length)h+=`<tr><td colspan=12 class="dim" style="text-align:center">還沒有資料</td></tr>`;
  return h;
}
async function refresh(){
  try{R=await (await fetch("/scan/data")).json();}catch(e){$("status").textContent="連線失敗";return}
  $("btn").textContent=R.running?"暫停掃描":"開始掃描";
  $("status").textContent=`${R.msg}｜已掃 ${R.rounds} 輪（每輪約 ${R.secs} 秒）｜最後更新 ${R.last||'-'}｜追蹤 ${R.tracked} 檔權證`;
  $("info").innerHTML=`開始時間 ${R.started||'-'}　已計入權證成交 <b>${Math.round(R.counted/1e8*100)/100} 億</b>`+
    (R.uncounted>0?`　<span class="dim">（開始前已成交、未計入：${Math.round(R.uncounted/1e8*100)/100} 億）</span>`:'');
  $("bull").innerHTML=table(R.bull); $("bear").innerHTML=table(R.bear);
}
async function toggle(){await fetch(R&&R.running?"/scan/stop":"/scan/start"); setTimeout(refresh,300)}
refresh(); setInterval(refresh,10000);
</script></body></html>"""

VOL_PAGE = r"""<!DOCTYPE html><html lang="zh-Hant"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>均量比（盤中）</title>""" + STYLE + r"""
<style>.seg{display:inline-flex;gap:4px;margin:12px 20px 0}.seg button{padding:6px 14px;border-radius:999px;border:1px solid #cbd5d0;background:#fff;cursor:pointer;font-size:14px}
.seg button.on{background:#3F5F63;color:#fff;border-color:#3F5F63}th{cursor:pointer}</style></head><body>
<header><h1>權證工具</h1><a href="/">個股權證</a><a href="/scan">權證買賣超（盤中）</a><a class="on" href="/vol">均量比（盤中）</a>
<span id="status" style="font-size:13px;opacity:.85"></span></header>
<div class="seg" id="seg"><button data-n="5" class="on">五日均量</button><button data-n="10">十日均量</button><button data-n="20">二十日均量</button></div>
<div id="info" style="margin:10px 20px 0;font-size:14px"></div>
<h2 class="up">上漲：均量比前 20 名</h2><table id="up"></table>
<h2 class="dn">下跌：均量比前 20 名</h2><table id="dn"></table>
<p class="note"><b>預估全日量</b>＝目前累計成交量 ÷ 這個時間點通常已完成全天量的比例（台股開盤、收盤量大，中午量小）。<b>均量比</b>＝預估全日量 ÷ 前 N 個交易日平均成交量（不含今天）。
範圍：10 日均量 ≥ 1,000 張、昨收 ≥ 10 元的個股。現價高於昨收列「上漲」，低於昨收列「下跌」，平盤不列。開盤時段每 5 分鐘自動更新，不用重新整理；9:15 以前推估誤差較大，僅供參考。
第一次打開會先下載前 20 個交易日的成交量（約 1～2 分鐘），之後每天只補新的一天。點欄位名稱可以排序，點股票名稱可以看它的權證。</p>
<footer>Tim製作 ・ 資料：證交所、櫃買中心 ・ 僅供參考，非投資建議</footer>
<script>
const $=id=>document.getElementById(id); let R=null, N=5, sk=null, sd=-1;
const n0=v=>v==null?'<span class="dim">-</span>':Math.round(v).toLocaleString();
const x2=v=>v==null?'<span class="dim">-</span>':v.toFixed(2)+'×';
function table(side){
  if(!R||!R.rows)return '<tr><td class="dim" style="text-align:center">資料準備中…</td></tr>';
  const k=sk||('r'+N);
  let rows=R.rows.filter(r=>side==='up'?r.pct>0:r.pct<0).filter(r=>r['r'+N]!=null).sort((a,b)=>b['r'+N]-a['r'+N]).slice(0,20);
  if(sk)rows.sort((a,b)=>((a[k]??-1e18)-(b[k]??-1e18))*-sd);
  const o=[5,10,20].filter(n=>n!==N);
  let h=`<tr><th></th><th class="l">股票</th><th onclick="srt('price')">現價</th><th onclick="srt('pct')">漲跌%</th><th onclick="srt('vol')">累計量</th><th onclick="srt('est')">預估全日量</th><th onclick="srt('a${N}')">${N}日均量</th><th onclick="srt('r${N}')">均量比(${N}日)</th>${o.map(n=>`<th onclick="srt('r${n}')">${n}日均量比</th>`).join('')}</tr>`;
  rows.forEach((r,i)=>{h+=`<tr><td class="dim">${i+1}</td><td class="l"><a class="stk" href="/?code=${r.code}" target="_blank"><b>${r.name}</b></a> <span class="dim">${r.code}</span></td>
  <td>${r.price}</td><td class="${r.pct>0?'up':'dn'}">${r.pct>0?'+':''}${r.pct.toFixed(2)}</td><td>${n0(r.vol)}</td><td>${n0(r.est)}</td><td>${n0(r['a'+N])}</td><td><b>${x2(r['r'+N])}</b></td>${o.map(n=>`<td>${x2(r['r'+n])}</td>`).join('')}</tr>`});
  if(!rows.length)h+=`<tr><td colspan=10 class="dim" style="text-align:center">沒有符合的股票</td></tr>`;
  return h;
}
function srt(k){if(sk===k)sd=-sd;else{sk=k;sd=-1}render()}
function render(){$("up").innerHTML=table('up');$("dn").innerHTML=table('dn')}
async function refresh(){
  try{R=await (await fetch("/vol/data")).json();}catch(e){$("status").textContent="連線失敗";return}
  $("status").textContent=R.busy?R.msg:(R.msg==='OK'?`最後更新 ${R.time||'-'}｜下次更新約 ${Math.ceil((R.next||0)/60)} 分鐘後`:R.msg);
  $("info").innerHTML=R.rows?(R.closed?`<b>${R.date} 收盤結果</b>（非交易時段）`:`<b>${R.date} 盤中</b>・估計已完成全天量約 ${Math.round(R.frac*100)}%`)+`・共 ${R.n} 檔`:'';
  render();
}
$("seg").onclick=e=>{const b=e.target.closest('button');if(!b)return;N=+b.dataset.n;sk=null;document.querySelectorAll('#seg button').forEach(x=>x.classList.toggle('on',x===b));render()};
refresh(); setInterval(refresh,30000);
</script></body></html>"""

class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass
    def _send(self, body, ctype):
        b = body.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", ctype + "; charset=utf-8")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)
    def _json(self, obj):
        self._send(json.dumps(obj, ensure_ascii=False), "application/json")
    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        try:
            if u.path == "/api":
                self._json(query(urllib.parse.parse_qs(u.query).get("code", [""])[0]))
            elif u.path == "/scan":
                self._send(SCAN_PAGE, "text/html")
            elif u.path == "/scan/data":
                self._json(SCANNER.result())
            elif u.path == "/scan/start":
                SCANNER.start(); self._json({"ok": True})
            elif u.path == "/scan/stop":
                SCANNER.stop(); self._json({"ok": True})
            elif u.path == "/vol":
                self._send(VOL_PAGE, "text/html")
            elif u.path == "/vol/data":
                self._json(VOLR.data())
            else:
                self._send(PAGE, "text/html")
        except Exception as e:
            self._json({"error": f"發生錯誤：{e}"})

def main():
    try:
        srv = ThreadingHTTPServer(("127.0.0.1", PORT), H)
    except OSError:
        print("工具好像已經開著了，直接打開瀏覽器。")
        webbrowser.open(f"http://127.0.0.1:{PORT}")
        return
    print(f"權證工具已啟動：http://127.0.0.1:{PORT}")
    print("要關閉的話，關掉這個視窗即可。")
    threading.Thread(target=load_warrant_list, daemon=True).start()
    now = datetime.datetime.now()
    if now.weekday() < 5 and datetime.time(8, 30) <= now.time() <= datetime.time(13, 30):
        SCANNER.start()   # 盤中開啟就自動開始掃描
        print("盤中時段：已自動開始掃描全市場權證")
    webbrowser.open(f"http://127.0.0.1:{PORT}")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass

if __name__ == "__main__":
    main()
