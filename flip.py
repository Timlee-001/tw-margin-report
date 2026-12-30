"""隔日沖大戶：隔日沖分點（名單在 data/flip_brokers.json）每天大買哪些股票，以及之後賣掉多少（籌碼 → 隔日沖大戶）

資料來源：富邦證券網站公開頁面（MoneyDJ 系統）
  券商進出排行 /z/zg/zgb/zgb0.djhtm?a=券商&b=分點&c=B&e=日期&f=日期   單一分點當天買超、賣超各前 50 名（金額，仟元）
  單一分點明細 /z/zc/zco/zco0/zco0.djhtm?A=股票&BHID=券商&b=分點…      單一分點、單一股票每天的買賣張數
  個股主力進出 /z/zc/zco/zco.djhtm?a=股票&e=日期&f=日期                 單一股票當天買超、賣超前 15 名分點（重算名單用）

「大買」＝單一股票買超 ≥ 1,000 萬元，而且當天賣出金額 ≤ 買進的三成
「倒貨」＝之後淨賣出 ≥ 買超的七成

用法
  python flip.py          每日更新（只在網站資料已是今天時執行；漏掉的日子會自動補）
  python flip.py --any    不檢查日期（補資料、測試用）
  python flip.py --rank   重算分點名單（每月一次，約 70～90 分鐘）
  python flip.py --rank --test   只用最近 15 個交易日試算，寫到 reports/flip/rank_test.json，不動名單
輸出
  data/flip.json          {"made","days":[買進日…],"done":{買進日:[抓過的分點]},"ev":[{d,code,br,amt,f:{日期:[買張,賣張]}}…]}  留最近 7 個交易日
  data/flip_brokers.json  分點名單與過去倒貨率
  reports/flip/last_run.txt、reports/flip/rank_run.txt   第 1 行時間、第 2 行狀態（OK／SKIP／STALE／ERROR）
"""
import collections
import csv
import datetime as dt
import json
import pathlib
import re
import sys
import time
import traceback

import requests

ROOT = pathlib.Path(__file__).resolve().parent
OUT, LIST, REP = ROOT / "data" / "flip.json", ROOT / "data" / "flip_brokers.json", ROOT / "reports" / "flip"
MG = ROOT / "data" / "margin"
# MoneyDJ 系統的券商網站（內容相同）；目前這個不能用時自動換下一個
HOSTS = ["https://fubon-ebrokerdj.fbs.com.tw", "https://jdata.yuanta.com.tw", "https://kgieworld.moneydj.com",
         "https://concords.moneydj.com", "https://newjust.masterlink.com.tw", "https://stock.capital.com.tw"]
_HI = [0]
H = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120 Safari/537.36"}
TZ = dt.timezone(dt.timedelta(hours=8))
AMT, SELL, DUMP = 10000, 0.3, 0.7     # 仟元、賣÷買、倒貨比例
T90 = 0.9                             # 「賣超過 9 成」的門檻（非漲停日大買，最多看 10 天）
KEEP, TRACK = 7, 3                    # 留幾個買進日、每天更新最近幾個買進日的賣出進度
WIN, BROAD = 60, 60                   # 重算名單：看幾個交易日；當天漲停超過幾檔就不列入（全面大漲）
R_N, R_D1, R_D3 = 14, 45, 65          # 入選：漲停日大買 ≥ 14 次、隔天倒貨 ≥ 45%、3 天內 ≥ 65%
STOCK = re.compile(r"[1-9]\d{3}")
N1 = r"[^>]*>\s*(-?[\d,]+)\s*</td>\s*"
RE_ZG = re.compile(r"(?:GenLink2stk\('(?:AS)?([^']+)'|Link2Stk\('([^']+)'\))(?:(?!</td>).)*</td>\s*<td" + N1 + "<td" + N1 + "<td", re.S | re.I)
RE_ZD = re.compile(r"資料日期[：:]\s*(\d{8})")
RE_Z0 = re.compile(r"(\d{4})/(\d\d)/(\d\d)\s+([\d,]+)\s+([\d,]+)\s+[\d,]+\s+-?[\d,]+")
RE_ZC = re.compile(r"zco0\.djhtm\?a=\d+&b=(\w+)&BHID=(\w+)\"[^>]*>([^<]+)</a></td>\s*<td" + N1 + "<td" + N1 + "<td" + N1 + r"<td[^>]*>\s*([\d.]+)%", re.I)
S = requests.Session()


def iv(x):
    return int(x.replace(",", ""))


def q(D):
    return f"{D[:4]}-{int(D[4:6])}-{int(D[6:])}"


def get(path):
    for k in range(3 + len(HOSTS)):
        try:
            r = S.get(HOSTS[_HI[0]] + path, headers=H, timeout=15)
            if r.status_code == 200:
                time.sleep(0.5)
                return r.content.decode("big5", "ignore")
            if r.status_code in (403, 404, 410) and _HI[0] < len(HOSTS) - 1:   # 這個網站不能用了：換下一個
                print("換網站：", HOSTS[_HI[0]], r.status_code, flush=True)
                _HI[0] += 1
                continue
        except requests.RequestException:
            pass
        time.sleep(3 * (k % 3 + 1))
    return None


def branch_day(b, D):
    """分點 b 在 D 當天 {代號: (買仟元, 賣仟元)}；頁面不是那一天或抓不到回傳 None"""
    t = get(f"/z/zg/zgb/zgb0.djhtm?a={b['a']}&b={b['b']}&c=B&e={q(D)}&f={q(D)}")
    if t is None or "資料日期" not in t:
        return None
    out = {}
    for m in RE_ZG.finditer(t):
        c = m.group(1) or m.group(2)
        if STOCK.fullmatch(c):
            out[c] = (iv(m.group(3)), iv(m.group(4)))
    return out


def pair(b, code, D0, D1):
    """分點 b 對股票 code 在 D0～D1 每天 {日期: [買張, 賣張]}"""
    t = get(f"/z/zc/zco/zco0/zco0.djhtm?A={code}&BHID={b['a']}&b={b['b']}&C=1&D={q(D0)}&E={q(D1)}&ver=V3")
    if t is None:
        return None
    t = re.sub(r"<[^>]+>", " ", t)
    return {"".join(m.group(1, 2, 3)): [iv(m.group(4)), iv(m.group(5))] for m in RE_Z0.finditer(t)}


def big(o):
    return {c: B - Z for c, (B, Z) in o.items() if B - Z >= AMT and Z <= SELL * B}


def status(line, name="last_run.txt"):
    REP.mkdir(parents=True, exist_ok=True)
    (REP / name).write_text(f"{dt.datetime.now(TZ):%Y-%m-%d %H:%M:%S}\n{line}\n", "utf-8")
    print(line, flush=True)


def dates():
    return sorted(p.stem for p in MG.glob("2*.csv"))


def daily(force):
    B = json.loads(LIST.read_text("utf-8"))["list"]
    J = json.loads(OUT.read_text("utf-8")) if OUT.exists() else {"days": [], "ev": []}
    today = dt.datetime.now(TZ).strftime("%Y%m%d")
    m = RE_ZD.search(get("/z/zg/zgb/zgb0.djhtm?a=9200&b=9268") or "")
    if not m:
        raise RuntimeError("讀不到網站的資料日期")
    T = m.group(1)
    if T != today and not force:
        return status(f"STALE 網站資料日期 {T}，不是今天 {today}（休市或尚未更新）")
    names = {b["name"] for b in B}
    done = J.setdefault("done", {})          # {買進日: [已經抓過的分點]}；名單新增分點或某天沒抓到時，會自動補抓
    if J.get("upto") == T and names <= set(done.get(T, [])) and not force:
        return status(f"SKIP {T} 已經抓過")
    ds = sorted({d for d in dates() if d <= T} | {T})[-KEEP:]
    J["ev"] = [e for e in J["ev"] if e["d"] in ds]
    J["done"] = done = {d: v for d, v in done.items() if d in ds}
    byname = {b["name"]: b for b in B}
    for D in ds:
        got, bad, ok = [], 0, []
        for b in B:
            if b["name"] in done.get(D, []):
                continue
            o = branch_day(b, D)
            if o is None:
                bad += 1
                continue
            ok.append(b["name"])
            got += [dict(d=D, code=c, br=b["name"], amt=n, f={}) for c, n in big(o).items()]
        if D == T and (bad > 3 or not (got or done.get(D))):
            raise RuntimeError(f"{D} 有 {bad} 個分點抓不到、{len(got)} 筆大買")
        if not ok:
            continue
        done[D] = done.get(D, []) + ok
        J["ev"] += got
        print(f"{D} 新抓 {len(ok)} 個分點、大買 {len(got)} 筆", flush=True)
    J["days"] = sorted(done)
    # 賣出進度：最近 TRACK 個買進日，加上這次才補進來的日子
    need = [e for e in J["ev"] if (e["d"] in ds[-TRACK:] or not e["f"]) and e["br"] in byname]
    cache, fail = {}, 0
    for e in need:
        k = (e["br"], e["code"])
        if k not in cache:
            cache[k] = pair(byname[e["br"]], e["code"], ds[0], T)
        if not cache[k] or e["d"] not in cache[k]:
            fail += 1
            continue
        i = ds.index(e["d"])
        e["f"] = {d: cache[k].get(d, [0, 0]) for d in ds[i:i + TRACK]}
    J["upto"], J["made"] = T, dt.datetime.now(TZ).strftime("%Y-%m-%d %H:%M")
    if fail > 0.3 * max(1, len(need)):
        raise RuntimeError(f"賣出進度有 {fail}/{len(need)} 筆抓不到")
    OUT.write_text(json.dumps(J, ensure_ascii=False, separators=(",", ":")), "utf-8")
    # 歷史另存（給之後回測用）：data/flip_hist/買進日.json，保留全部
    HIST = ROOT / "data" / "flip_hist"
    HIST.mkdir(exist_ok=True)
    for d in J["days"]:
        (HIST / f"{d}.json").write_text(json.dumps([e for e in J["ev"] if e["d"] == d], ensure_ascii=False, separators=(",", ":")), "utf-8")
    status(f"OK {T} 大買 {sum(e['d'] == T for e in J['ev'])} 筆，追蹤 {len(need)} 筆" + (f"（{fail} 筆沒有明細）" if fail else ""))


# ---------- 每月重算名單 ----------
def fl(x):
    try:
        return float(str(x).replace(",", ""))
    except ValueError:
        return None


def limitups(D):
    """漲停（漲幅 ≥ 9.5%）、成交 ≥ 1,000 張、成交值 ≥ 1 億、收盤 ≥ 10 元"""
    out = set()
    with open(MG / f"{D}.csv", encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            c, d, v, w = fl(r["收盤"]), fl(r["漲跌"]), fl(r["成交張數"]), fl(r["成交值(億)"])
            if STOCK.fullmatch(r["代號"]) and None not in (c, d, v, w) and c - d > 0 and d / (c - d) >= .095 and v >= 1000 and w >= 1 and c >= 10:
                out.add(r["代號"])
    return out


def rank(test=False):
    ds = [d for d in dates() if d <= json.loads(OUT.read_text("utf-8"))["upto"]][-(15 if test else WIN):]   # 只算分點資料已公布的日子
    LU = {d: limitups(d) for d in ds}
    LU = {d: s for d, s in LU.items() if len(s) < BROAD}
    # 1) 從漲停股反查買超分點，找出候選（總公司、外資不列入：客戶太多，看不出是誰）
    cnt, code, cache = collections.defaultdict(lambda: [0, 0]), {}, {}

    def zco(c, D):
        if (c, D) not in cache:
            t = get(f"/z/zc/zco/zco.djhtm?a={c}&e={q(D)}&f={q(D)}") or ""
            o = {}
            for m in RE_ZC.finditer(t):
                b, a, nm, x, y, _, p = m.groups()
                o[nm] = (iv(x), iv(y), float(p))
                code[nm] = (a, b)
            cache[c, D] = o
        return cache[c, D]

    for i, D in enumerate(ds[:-1]):
        for c in sorted(LU.get(D, ())):
            a, z = zco(c, D), zco(c, ds[i + 1])
            for nm, (x, y, p) in a.items():
                if x > y and p >= 1 and y <= SELL * x and code[nm][0] != code[nm][1]:
                    cnt[nm][0] += 1
                    w = z.get(nm)
                    cnt[nm][1] += bool(w and (w[1] - w[0]) >= DUMP * (x - y))
        print(D, len(cache), flush=True)
    old = json.loads(LIST.read_text("utf-8")) if LIST.exists() else {"list": []}
    cand = {n for n, (k, f) in cnt.items() if k >= 8 and f >= .4 * k}
    cand |= {b["name"] for b in old["list"]}
    code.update({b["name"]: (b["a"], b["b"]) for b in old["list"] if b["name"] not in code})
    print("候選", len(cand), sorted(cand), flush=True)
    # 2) 候選分點逐日抓買賣超，算漲停日／非漲停日大買之後的倒貨率
    res, miss = [], 0
    for nm in sorted(cand):
        b = dict(name=nm, a=code[nm][0], b=code[nm][1])
        P = {D: branch_day(b, D) for D in ds}
        if sum(v is None for v in P.values()) > 6:
            miss += 1
            continue
        k = {True: [0, 0, 0], False: [0, 0, 0]}
        t90 = []          # 非漲停日大買：第幾個交易日累計賣超達買超 9 成（10 天內），沒達到記 None
        for i, D in enumerate(ds[:-1]):
            if D not in LU or not P[D] or P[ds[i + 1]] is None:
                continue
            for c, n in big(P[D]).items():
                lu = c in LU[D]
                x, cum, d1, d3, hit = k[lu], 0, 0, 0, None
                full = i + 10 < len(ds)      # 後面有滿 10 天資料，才算進 9 成統計
                for j in range(1, 11):
                    if i + j < len(ds) and P[ds[i + j]]:
                        y = P[ds[i + j]].get(c)
                        cum += (y[1] - y[0]) if y else 0
                    if j <= 3 and cum >= DUMP * n:
                        d3 = 1
                        d1 = d1 or j == 1
                    if hit is None and cum >= T90 * n:
                        hit = j
                if not lu and (full or hit is not None):
                    t90.append(hit)
                x[0], x[1], x[2] = x[0] + 1, x[1] + d1, x[2] + d3
        u, o = k[True], k[False]
        pc = lambda v, n: round(v / n * 100) if n else None  # noqa: E731
        hs = [h for h in t90 if h is not None]
        b.update(n=u[0], d1=pc(u[1], u[0]), d3=pc(u[2], u[0]), on=o[0], o1=pc(o[1], o[0]),
                 o90=round(sum(hs) / len(hs), 1) if hs else None, o90n=len(t90), o90r=pc(len(hs), len(t90)))
        res.append(b)
        print(b, flush=True)
    if test:
        (REP / "rank_test.json").write_text(json.dumps({"days": ds, "miss": miss, "res": res}, ensure_ascii=False), "utf-8")
        return status(f"OK 試算 {len(res)} 個分點、{miss} 個抓不到", "rank_run.txt")
    new = sorted([b for b in res if b["n"] >= R_N and b["d1"] >= R_D1 and b["d3"] >= R_D3], key=lambda b: -b["d1"])
    if len(new) < 8 or miss > 5:
        raise RuntimeError(f"只有 {len(new)} 個分點符合、{miss} 個抓不到，保留舊名單")
    was, now = {b["name"] for b in old["list"]}, {b["name"] for b in new}
    LIST.write_text(json.dumps({"made": dt.datetime.now(TZ).strftime("%Y-%m-%d"), "from": ds[0], "to": ds[-1], "add": sorted(now - was),
                                "drop": sorted(was - now), "list": new}, ensure_ascii=False, indent=1), "utf-8")
    status(f"OK {len(new)} 個分點；新增 {'、'.join(sorted(now - was)) or '無'}；移除 {'、'.join(sorted(was - now)) or '無'}", "rank_run.txt")


if __name__ == "__main__":
    R = "--rank" in sys.argv
    try:
        rank("--test" in sys.argv) if R else daily("--any" in sys.argv)
    except Exception as e:  # noqa: BLE001
        traceback.print_exc()
        status(f"ERROR {str(e)[:120]}", "rank_run.txt" if R else "last_run.txt")
        sys.exit(1)
