"""暫時用：探查權證相關資料來源，結果寫到 explore/out/"""
import json, pathlib, re, time, traceback
import requests
OUT = pathlib.Path(__file__).parent / "out"; OUT.mkdir(exist_ok=True)
UA = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 Chrome/130 Safari/537.36",
      "Accept": "application/json, text/plain, */*"}
log = []
def P(*a):
    s = " ".join(str(x) for x in a); print(s, flush=True); log.append(s)
def get(url, **kw):
    r = requests.get(url, headers=UA, timeout=60, **kw); time.sleep(1); return r
def sample(name, url):
    try:
        r = get(url)
        P(f"\n## {name} {url} -> {r.status_code} {len(r.content)}B")
        try:
            j = r.json()
        except Exception:
            P(r.text[:1500]); return None
        if isinstance(j, list):
            P("rows", len(j)); 
            if j: P(json.dumps(j[:3], ensure_ascii=False, indent=0))
        elif isinstance(j, dict):
            P("keys", list(j.keys())[:30])
            for k in ("fields", "fields9", "title", "stat", "date"):
                if k in j: P(k, json.dumps(j[k], ensure_ascii=False)[:800])
            for k, v in j.items():
                if isinstance(v, list) and v and isinstance(v[0], (list, dict)):
                    P(k, "len", len(v), json.dumps(v[:2], ensure_ascii=False)[:1500])
            if "tables" in j:
                for t in j["tables"]:
                    P("TABLE", t.get("title"), json.dumps(t.get("fields"), ensure_ascii=False), "n", len(t.get("data", [])),
                      json.dumps(t.get("data", [])[:2], ensure_ascii=False)[:800])
        return j
    except Exception as e:
        P(f"\n## {name} {url} ERROR {e}")
for sw, base in (("https://openapi.twse.com.tw/v1/swagger.json", "https://openapi.twse.com.tw/v1"),
                 ("https://www.tpex.org.tw/openapi/swagger.json", "https://www.tpex.org.tw/openapi/v1")):
    try:
        s = get(sw).json()
        for p, v in s.get("paths", {}).items():
            g = v.get("get", {}); t = (g.get("summary") or "") + " " + (g.get("description") or "")
            if "權證" in t or "warrant" in p.lower():
                P("ENDPOINT", base + p, "|", t.strip())
                sample(t.strip()[:30], base + p)
    except Exception as e:
        P("swagger fail", sw, e)
D = "20261204"
for typ in ("0999", "0999P", "0999C", "0999B", "0999X", "0999Y"):
    sample("MI_INDEX " + typ, f"https://www.twse.com.tw/rwd/zh/afterTrading/MI_INDEX?date={D}&type={typ}&response=json")
sample("TPEx warrant daily", "https://www.tpex.org.tw/www/zh-tw/afterTrading/otc?date=2026%2F12%2F04&type=EW&response=json")
for u in ("https://warrants.twse.com.tw/", "https://www.tpex.org.tw/zh-tw/derivative/warrant/announce.html"):
    try:
        r = get(u); P("\n## HTML", u, r.status_code, len(r.text))
        (OUT / (re.sub(r"\W+", "_", u)[:60] + ".html")).write_text(r.text, encoding="utf-8")
        P("links:", sorted(set(re.findall(r'(?:href|src|url)\s*[=:]\s*["\']([^"\']+)', r.text)))[:200])
    except Exception as e:
        P("html fail", u, e)
# mis 測試
try:
    s = requests.Session(); s.get("https://mis.twse.com.tw/stock/index.jsp", headers=UA, timeout=10)
    r = s.get("https://mis.twse.com.tw/stock/api/getStockInfo.jsp?json=1&delay=0&ex_ch=tse_2330.tw", headers=UA, timeout=10)
    P("\n## mis", json.dumps(r.json().get("msgArray", [])[:1], ensure_ascii=False)[:1500])
except Exception as e:
    P("mis fail", e)
(OUT / "log.txt").write_text("\n".join(log), encoding="utf-8")
