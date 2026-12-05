"""暫時用：探查第二輪（自營商避險、mis 權證批次）"""
import json, pathlib, time
import requests
OUT = pathlib.Path(__file__).parent / "out"; OUT.mkdir(exist_ok=True)
UA = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 Chrome/130 Safari/537.36",
      "Accept": "application/json, text/plain, */*", "Referer": "https://mis.twse.com.tw/stock/index.jsp"}
log = []
def P(*a):
    s = " ".join(str(x) for x in a); print(s, flush=True); log.append(s)
def show(name, url):
    try:
        r = requests.get(url, headers=UA, timeout=60); time.sleep(1)
        j = r.json(); P(f"\n## {name} {r.status_code}")
        P("keys", list(j.keys()))
        for k in ("fields", "stat", "date", "title"):
            if k in j: P(k, json.dumps(j[k], ensure_ascii=False)[:1500])
        if "data" in j: P("n", len(j["data"]), json.dumps(j["data"][:2], ensure_ascii=False)[:1500])
        for t in j.get("tables", []):
            P("TABLE", t.get("title"), json.dumps(t.get("fields"), ensure_ascii=False), "n", len(t.get("data", [])),
              json.dumps(t.get("data", [])[:2], ensure_ascii=False)[:1500])
    except Exception as e:
        P(name, "ERROR", e)
show("T86", "https://www.twse.com.tw/rwd/zh/fund/T86?date=20261204&selectType=ALLBUT0999&response=json")
show("TPEx insti", "https://www.tpex.org.tw/www/zh-tw/insti/dailyTrade?type=Daily&sect=EW&date=2026%2F12%2F04&response=json")
# mis 批次：上市權證 + 上櫃權證
j = requests.get("https://www.twse.com.tw/rwd/zh/afterTrading/MI_INDEX?date=20261204&type=0999&response=json", headers=UA, timeout=60).json()
rows = [t for t in j["tables"] if t.get("data")][0]["data"]
active = [r[1] for r in rows if r[3] not in ("0", "")][:300]
P("active listed warrants", len(active))
s = requests.Session(); s.get("https://mis.twse.com.tw/stock/index.jsp", headers=UA, timeout=10)
for n in (50, 100, 150):
    ex = "|".join(f"tse_{c}.tw" for c in active[:n])
    t0 = time.time()
    try:
        r = s.get("https://mis.twse.com.tw/stock/api/getStockInfo.jsp?json=1&delay=0&ex_ch=" + ex, headers=UA, timeout=20)
        arr = r.json().get("msgArray", [])
        P(f"batch {n}: status {r.status_code} got {len(arr)} in {time.time()-t0:.2f}s urlLen {len(ex)}")
        if n == 50: P(json.dumps(arr[:2], ensure_ascii=False)[:2500])
    except Exception as e:
        P("batch", n, "ERR", e)
    time.sleep(1)
o = requests.get("https://www.tpex.org.tw/openapi/v1/tpex_warrant_daily_quts", headers=UA, timeout=60).json()
oc = [x["Code"] for x in o if x.get("TradeVol.", "0") not in ("0", "")][:50]
r = s.get("https://mis.twse.com.tw/stock/api/getStockInfo.jsp?json=1&delay=0&ex_ch=" + "|".join(f"otc_{c}.tw" for c in oc), headers=UA, timeout=20)
arr = r.json().get("msgArray", []); P("otc batch 50 got", len(arr), json.dumps(arr[:1], ensure_ascii=False)[:1500])
# 速度：連續 20 次 100 檔
t0 = time.time(); ok = 0
for i in range(20):
    ex = "|".join(f"tse_{c}.tw" for c in active[(i*15) % 200:(i*15) % 200 + 100])
    try:
        r = s.get("https://mis.twse.com.tw/stock/api/getStockInfo.jsp?json=1&delay=0&ex_ch=" + ex, headers=UA, timeout=20)
        ok += len(r.json().get("msgArray", [])) > 0
    except Exception as e:
        P("burst err", e)
    time.sleep(0.3)
P(f"burst 20x100: ok {ok} in {time.time()-t0:.1f}s")
(OUT / "log2.txt").write_text("\n".join(log), encoding="utf-8")
