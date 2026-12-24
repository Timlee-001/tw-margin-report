"""主力紅包：最後一盤才被拉到漲停、當天投信又大買的股票，以及隔天的走勢紀錄

條件（使用者 2026/12/24 定案）
  1. 13:25 還沒漲停，13:30 最後一盤才收漲停
  2. 當天投信買超 ÷ 當天成交量 ≥ 5%（投信買賣超是全天合計，不能證明是最後一盤買的）
跌停版（2026/12/24 加入）：條件完全相反——13:25 還沒跌停、13:30 最後一盤才收跌停，且投信賣超 ÷ 成交量 ≥ 5%
隔天紀錄：開盤、收盤漲跌%，以及 09:00～10:30 最高價、最低價之中，從先發生的那個走到後發生的漲跌%（mv）
  （負數＝先高後低，正數＝先低後高）

資料：data/k5/（5 分 K，約 450 檔熱門股）、data/margin/（正式收盤）、投信買賣超（證交所 T86、櫃買中心三大法人）
輸出：data/trust/YYYYMMDD.json  {"代號": 投信買賣超張數}（只存不是 0 的，留 120 天）
      data/redpack.json          {"since","made","days":{日期:{"cov","lim"}},"ev":[…],"dn":{"days","ev"}}（dn＝跌停版）
      reports/redpack/last_run.txt  第 1 行時間、第 2 行狀態（OK／NOT_READY／ERROR）
每次執行都會補做還沒處理的日子，並補上隔天結果。用法：python redpack.py
"""
import csv
import datetime as dt
import gzip
import json
import pathlib
import re
import time
import traceback

import requests

ROOT = pathlib.Path(__file__).resolve().parent
K5, MG, TR = ROOT / "data" / "k5", ROOT / "data" / "margin", ROOT / "data" / "trust"
OUT, LOG = ROOT / "data" / "redpack.json", ROOT / "reports" / "redpack" / "last_run.txt"
TZ = dt.timezone(dt.timedelta(hours=8))
UA = {"User-Agent": "Mozilla/5.0"}
SINCE, MIN_SHARE, KEEP_TRUST = "20261027", 5.0, 120
STOCK = re.compile(r"[1-9]\d{3}")


def fl(x):
    try:
        v = float(str(x).replace(",", "").replace("+", ""))
        return v if v == v else None
    except (TypeError, ValueError):
        return None


def tick(c):                      # 價格單位都用「分」，避免小數誤差
    return 1 if c < 1000 else 5 if c < 5000 else 10 if c < 10000 else 50 if c < 50000 else 100 if c < 100000 else 500


def limit_up(ref):
    x = round(ref * 100) * 11 // 10
    return (x - x % tick(x)) / 100


def limit_down(ref):
    x = -(-round(ref * 100) * 9 // 10)
    return -(-x // tick(x)) * tick(x) / 100


# ---------- 讀檔 ----------
_DAY, _K = {}, {}
EX = json.loads((ROOT / "data" / "exdiv.json").read_text("utf-8")) if (ROOT / "data" / "exdiv.json").exists() else {}
DATES = sorted(p.stem for p in MG.glob("2*.csv"))


def daily(D):
    """{代號: {name, mkt, o, c, vol, ref}}；ref＝當天的參考價（除權息日用還原因子換算）"""
    if D not in _DAY:
        prev = {}
        i = DATES.index(D)
        if i:
            with open(MG / f"{DATES[i - 1]}.csv", encoding="utf-8-sig") as f:
                prev = {r["代號"]: fl(r["收盤"]) for r in csv.DictReader(f)}
        out = {}
        with open(MG / f"{D}.csv", encoding="utf-8-sig") as f:
            for r in csv.DictReader(f):
                c, cl, ch = r["代號"], fl(r["收盤"]), fl(r["漲跌"])
                if not STOCK.fullmatch(c) or not cl:
                    continue
                fx = (EX.get(c) or {}).get(D)
                ref = round(prev[c] * fx, 2) if fx and prev.get(c) else cl - ch if ch is not None else None
                if ref:
                    out[c] = dict(name=r["名稱"], mkt=r["市場"], o=fl(r["開盤"]) or cl, c=cl, vol=fl(r["成交張數"]) or 0, ref=round(ref, 2), ex=bool(fx))
        _DAY[D] = out
    return _DAY[D]


def k5(D):
    if D not in _K:
        p = K5 / f"{D}.json.gz"
        _K[D] = json.load(gzip.open(p, "rt", encoding="utf-8")) if p.exists() else None
    return _K[D]


def bars(s):
    return [(x[0], *map(float, x[1:5])) for x in (b.split(",") for b in s.split("|"))]


# ---------- 投信買賣超 ----------
def get(url):
    for k in range(4):
        try:
            r = requests.get(url, headers=UA, timeout=40)
            r.raise_for_status()
            return r.json()
        except Exception as e:  # noqa: BLE001
            print("讀取失敗", k + 1, str(e)[:120], flush=True)
            time.sleep(8 * (k + 1))
    return {}


def trust(D):
    """{代號: 投信買賣超張數}；還沒公布回傳 None"""
    p = TR / f"{D}.json"
    if p.exists():
        return json.loads(p.read_text("utf-8"))
    a = get(f"https://www.twse.com.tw/rwd/zh/fund/T86?date={D}&selectType=ALLBUT0999&response=json")
    b = get(f"https://www.tpex.org.tw/www/zh-tw/insti/dailyTrade?type=Daily&sect=EW&date={D[:4]}/{D[4:6]}/{D[6:]}&response=json")
    time.sleep(3)
    t = (b.get("tables") or [{}])[0]
    if a.get("stat") != "OK" or a.get("date") != D or not a.get("data") or b.get("date") != D or not t.get("data"):
        return None
    i = a["fields"].index("投信買賣超股數")
    out = {}
    # 櫃買欄位依序：外資(不含自營)3、外資自營3、外資合計3、投信3…，投信買賣超是第 14 欄
    for rows, j in ((a["data"], i), (t["data"], 13)):
        for r in rows:
            c, v = str(r[0]).strip(), fl(r[j])
            if STOCK.fullmatch(c) and v:
                out[c] = round(v / 1000, 1)
    TR.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(out, separators=(",", ":")), "utf-8")
    return out


# ---------- 計算 ----------
def scan(D, down=False):
    """D 當天符合的股票（down＝跌停版）；資料不齊回傳 None"""
    limit, sgn = (limit_down, -1) if down else (limit_up, 1)
    K = k5(D)
    if K is None:
        return None
    T = trust(D)
    if T is None:
        return None
    i = DATES.index(D)
    past = [x for x in (trust(d) for d in DATES[max(0, i - 5):i]) if x is not None]
    q, ev, lim = daily(D), [], 0
    for c, s in K.items():
        r = q.get(c)
        if not r or abs(r["c"] - limit(r["ref"])) > .001:
            continue
        y = [b for b in bars(s) if b[0] < "1330"]
        if not y or y[-1][0] < "1300":
            continue
        p = round(y[-1][4], 2)
        if (r["c"] - p) * sgn <= .001 or not .8 < p / r["c"] < 1.25:     # 13:25 已經漲（跌）停，或價格明顯對不上
            continue
        lim += 1
        net = T.get(c, 0)
        sh = net / r["vol"] * 100 if r["vol"] else 0
        if sh * sgn < MIN_SHARE:
            continue
        ev.append(dict(d=D, code=c, name=r["name"], mkt=r["mkt"], p25=p, close=r["c"], pull=round((r["c"] / p - 1) * 100, 2),
                       vol=round(r["vol"]), net=round(net), sh=round(sh, 1), pre5=round(sum(x.get(c, 0) for x in past)), nx=None))
    return dict(cov=len(K), lim=lim), sorted(ev, key=lambda x: -abs(x["sh"]))


def follow(e):
    """補隔天結果；隔天的收盤或 5 分 K 還沒存好就先不補"""
    i = DATES.index(e["d"]) if e["d"] in DATES else None
    if i is None or i + 1 >= len(DATES):
        return None
    N = DATES[i + 1]
    K = k5(N)
    if K is None:
        return None
    r = daily(N).get(e["code"])
    out = dict(d=N)
    if not r:
        return out                # 隔天暫停交易
    out.update(open=round((r["o"] / r["ref"] - 1) * 100, 2), close=round((r["c"] / r["ref"] - 1) * 100, 2))
    y = [b for b in bars(K[e["code"]]) if b[0] < "1030"] if e["code"] in K else []
    if len(y) >= 6:
        H, L = [b[2] for b in y], [b[3] for b in y]
        H[0], L[0] = max(H[0], r["o"]), min(L[0], r["o"])
        hi, lo = max(H), min(L)
        a, z = H.index(hi), L.index(lo)
        if hi > lo:
            # 高低點在同一根 5 分 K：開盤就在最高（低）算先發生，否則看收黑（先高）或收紅（先低）
            o = r["o"] if a == 0 else y[a][1]
            first_hi = a < z if a != z else o >= hi or (o > lo and y[a][4] < o)
            out.update(hi=round(hi, 2), lo=round(lo, 2), th=y[a][0], tl=y[z][0], hf=first_hi,
                       mv=round((lo / hi - 1) * 100 if first_hi else (hi / lo - 1) * 100, 2))
    return out


def main():
    now = dt.datetime.now(TZ)
    J = json.loads(OUT.read_text("utf-8")) if OUT.exists() else dict(since=SINCE, days={}, ev=[])
    J.setdefault("dn", dict(days={}, ev=[]))
    wait, new = [], 0
    try:
        for G, down in ((J, False), (J["dn"], True)):
            for D in [d for d in DATES if d >= SINCE and d not in G["days"]]:
                got = scan(D, down)
                if got is None:
                    if D not in wait:
                        wait.append(D)
                    continue
                G["days"][D], ev = got
                G["ev"] = [e for e in G["ev"] if e["d"] != D] + ev
                new += len(ev)
            for e in G["ev"]:
                if e["nx"] is None or "diff" in e["nx"]:     # diff 是舊的正負號（跌為正），重算
                    e["nx"] = follow(e) or e["nx"]
            G["ev"].sort(key=lambda e: (e["d"], abs(e["sh"])), reverse=True)
        J["made"] = now.strftime("%Y-%m-%d %H:%M")
        OUT.write_text(json.dumps(J, ensure_ascii=False, indent=0), "utf-8")
        for p in sorted(TR.glob("2*.json"))[:-KEEP_TRUST]:
            p.unlink()
        last = max(J["days"], default="—")
        msg = f"{'NOT_READY' if DATES and DATES[-1] in wait else 'OK'} 處理到 {last}、新增 {new} 筆、累積 漲停版 {len(J['ev'])}、跌停版 {len(J['dn']['ev'])} 筆" + (f"；等資料：{'、'.join(wait[-5:])}" if wait else "")
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        msg = "ERROR " + traceback.format_exc().strip().splitlines()[-1][:200]
    LOG.parent.mkdir(parents=True, exist_ok=True)
    LOG.write_text(f"{now:%Y-%m-%d %H:%M:%S}\n{msg}\n", "utf-8")
    print(msg)


if __name__ == "__main__":
    main()
