"""每天收盤後存熱門股的 5 分 K（Yahoo Finance），給之後回測用：data/k5/YYYYMMDD.json.gz
內容 {"代號":"HHMM,開,高,低,收,量|…"}。股票＝最近 20 個交易日平均成交值前 300 名（4 碼個股）
＋最近 60 個交易日平均成交量大於 2000 張的個股＋交易檢討抓過的股票
＋「隔日沖大戶」「漲跌停打開」名單的股票（頁面「隔天表現」要用；flip_fill 每次會把名單隔天缺的補進已存的檔案）。
每次抓最近 7 天，前幾天漏掉的會自動補上。只有代號和股價。"""
import csv, datetime as dt, glob, gzip, json, os, re, sys, time
from concurrent.futures import ThreadPoolExecutor
import requests

TZ = dt.timezone(dt.timedelta(hours=8))
UA = {"User-Agent": "Mozilla/5.0"}
OUT, LOG = "data/k5", "reports/k5/daily_last_run.txt"


def vol2000():
    """最近 60 個交易日平均成交量大於 2000 張的個股"""
    vol = {}
    for f in sorted(glob.glob("data/margin/*.csv"))[-60:]:
        for r in csv.DictReader(open(f, encoding="utf-8-sig")):
            if re.fullmatch(r"[1-9]\d{3}", r["代號"]):
                try:
                    vol.setdefault(r["代號"], []).append(float(r["成交張數"].replace(",", "")))
                except ValueError:
                    pass
    return {c: sum(v) / len(v) for c, v in vol.items() if sum(v) / len(v) > 2000}


def codes():
    val = {}
    for f in sorted(glob.glob("data/margin/*.csv"))[-20:]:
        for r in csv.DictReader(open(f, encoding="utf-8-sig")):
            if re.fullmatch(r"[1-9]\d{3}", r["代號"]):
                try:
                    val.setdefault(r["代號"], []).append(float(r["成交值(億)"].replace(",", "")))
                except ValueError:
                    pass
    top = sorted(val, key=lambda c: -sum(val[c]) / 20)[:300]
    mine = {c for f in glob.glob("reports/k5/2*.json") for c in json.load(open(f, encoding="utf-8"))}
    return top + sorted((mine | set(vol2000())) - set(top))


def fetch(code, back=7):
    now = int(time.time())
    for suf in ("TW", "TWO"):
        for i in range(3):
            try:
                r = requests.get(f"https://query1.finance.yahoo.com/v8/finance/chart/{code}.{suf}", headers=UA, timeout=30,
                                 params={"interval": "5m", "period1": now - back * 86400, "period2": now})
                if r.status_code == 404:
                    break
                r.raise_for_status()
                res = r.json()["chart"]["result"][0]
                q, days = res["indicators"]["quote"][0], {}
                for k, t in enumerate(res.get("timestamp") or []):
                    v = [q[x][k] for x in ("open", "high", "low", "close")]
                    if None in v:
                        continue
                    d = dt.datetime.fromtimestamp(t, TZ)
                    days.setdefault(f"{d:%Y%m%d}", []).append(",".join([f"{d:%H%M}"] + [f"{round(x, 2):g}" for x in v] + [str(int(q["volume"][k] or 0))]))
                if days:
                    return {d: "|".join(x) for d, x in days.items()}
                break
            except Exception as e:
                print(code, suf, i, e)
                time.sleep(3 * (i + 1))
    return {}


def save(day, data):
    os.makedirs(OUT, exist_ok=True)
    with open(f"{OUT}/{day}.json.gz", "wb") as f, gzip.GzipFile(fileobj=f, mode="wb", mtime=0) as g:
        g.write(json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode())


def flip_need():
    """{交易日: 前一個交易日隔日沖大戶買進的股票}；只列最近幾天、頁面會用到的"""
    sys.path.insert(0, "dashboard")
    import flip      # dashboard/flip.py（不是根目錄抓資料的那支）
    import strong
    ad, out = strong.all_dates(), {}
    today = f"{dt.datetime.now(TZ):%Y%m%d}"
    for e in (flip.pack() or {}).get("ev", []):
        if e["d"] >= today:      # 今天才買的，明天再抓
            continue
        n = next((d for d in ad if d > e["d"]), today)
        out.setdefault(n, set()).add(e["code"])
    try:   # 漲跌停打開名單的股票也要（頁面「隔天表現」用）
        lo = json.load(open("data/lockopen.json", encoding="utf-8"))["days"]
        for D in sorted(lo)[-8:]:
            if D >= today:
                continue
            n = next((d for d in ad if d > D), today)
            out.setdefault(n, set()).update(x["code"] for k in ("up", "dn") for x in (lo[D].get(k) or {}).get("list", []))
    except Exception as e:
        print("漲跌停打開名單讀取失敗：", e)
    return out


def flip_fill(need):
    """已存的檔案裡缺的隔日沖股票補進去，其他股票不動"""
    miss = {}
    for d, cs in need.items():
        p = f"{OUT}/{d}.json.gz"
        if os.path.exists(p):
            have = json.loads(gzip.open(p).read())
            for c in cs - set(have):
                miss.setdefault(c, set()).add(d)
    if not miss:
        return 0
    L = sorted(miss)
    with ThreadPoolExecutor(4) as ex:
        got = dict(zip(L, ex.map(lambda c: fetch(c, 20), L)))
    n = 0
    for d in sorted({d for v in miss.values() for d in v}):
        add = {c: got[c][d] for c in L if d in miss[c] and d in got[c]}
        if add:
            save(d, json.loads(gzip.open(f"{OUT}/{d}.json.gz").read()) | add)
            n += len(add)
    print(f"隔日沖名單補 5 分 K：缺 {sum(map(len, miss.values()))} 筆，補到 {n} 筆")
    return n


def main():
    now = dt.datetime.now(TZ)
    today = f"{now:%Y%m%d}"
    need = {}
    try:      # 隔日沖這段失敗不影響原本的存檔
        need = flip_need()
        flip_fill(need)
    except Exception as e:
        print("隔日沖名單補 5 分 K 失敗：", e)
    if os.path.exists(f"{OUT}/{today}.json.gz"):
        print("今天已經存好")
        return
    L = codes()
    L += sorted(need.get(today, set()) - set(L))
    with ThreadPoolExecutor(4) as ex:
        got = dict(zip(L, ex.map(fetch, L)))
    new, few = [], []
    for day in sorted({d for g in got.values() for d in g}):
        if os.path.exists(f"{OUT}/{day}.json.gz") or (day == today and f"{now:%H%M}" < "1345"):
            continue
        data = {c: g[day] for c, g in got.items() if day in g}
        if len(data) < len(L) * 0.8:      # 抓不齊就先不存，下一次再補
            few.append(f"{day} 只有 {len(data)}／{len(L)} 檔")
            continue
        save(day, data)
        new.append(f"{day} {len(data)} 檔")
    ok = sum(1 for g in got.values() if g)
    st = "ERROR" if few or ok < len(L) * 0.8 else "OK"
    n = len(glob.glob(f"{OUT}/*.json.gz"))
    os.makedirs("reports/k5", exist_ok=True)
    with open(LOG, "w", encoding="utf-8") as f:
        f.write(f"{now:%F %T}\n{st} 新存：{'、'.join(new) or '沒有新的交易日'}{'；未存：' + '、'.join(few) if few else ''}；累積 {n} 天\n")
    print(open(LOG, encoding="utf-8").read())


if __name__ == "__main__":
    main()
