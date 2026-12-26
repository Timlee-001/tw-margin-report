"""族群熱度（彙整頁「族群熱度」）

族群對照表：data/themes.json（概念族群，一檔股票可屬於多個族群；由 Claude 建立、每週依新聞增補）
成員門檻：最近 5 日平均成交量 > 2,000 張；符合的成員不足 3 檔的族群不排名
族群漲跌：符合門檻成員的平均漲跌幅（今天、近 3、5、10、20 日）
量比：成員近 5 日成交量合計 ÷ 前 20 日（不含近 5 日）平均每 5 日成交量合計 → 代表資金有沒有湧入
最熱／最冷：依各期間族群平均漲跌幅排出前 5 名與後 5 名
對照表裡標 "rank": false 的族群（「其他」）只供查詢成員，不參加排名

近期有量＝最近 20 個交易日內，5 日均量曾超過 2,000 張；這些股票每一檔都要至少歸到一個族群
  python3 dashboard/themes.py gap                              列出有量但未歸類的股票（全部歸類就印 ALLOK）
  python3 dashboard/themes.py add 族群名=代號,代號 [...] [--new] 把股票加進族群（新族群要加 --new），自動檢查、記錄
股價未還原除權息；資料範圍為可融資個股。
"""
import json

import strong

FILE = strong.ROOT / "data" / "themes.json"
VOL5_MIN, MIN_N, TOP = 2000, 3, 5
SMALL_TOTAL, SMALL_MIN_N = 5, 1   # 成員不到 5 檔的小族群：只要 1 檔達標就排名
PERIODS = (1, 3, 5, 10, 20)


def load():
    try:
        return json.loads(FILE.read_text("utf-8"))
    except Exception:  # noqa: BLE001
        return None


def compute(D, ad=None):
    ad = ad or strong.all_dates()
    if D not in ad:
        return None
    i = ad.index(D)
    if i < 25:
        return None
    doc = load()
    if not doc:
        return None
    rows = [strong.day_rows(x) for x in ad[i - 25:i + 1]]   # 26 天，最後一天＝D
    today = rows[-1]

    def member(c):
        r = today.get(c)
        if not r:
            return None
        s = [x.get(c) for x in rows]
        if any(x is None for x in s[-6:]):
            return None
        v5 = sum(x["vol"] for x in s[-5:]) / 5
        if v5 <= VOL5_MIN:
            return None
        cl = [x["close"] if x else None for x in s]
        pc = lambda n: round((cl[-1] / cl[-1 - n] - 1) * 100, 2) if cl[-1 - n] else None  # noqa: E731
        prev = [x["vol"] for x in s[-25:-5] if x]
        v20 = sum(prev) / len(prev) if len(prev) >= 15 else None
        return dict(code=c, name=r["name"], close=r["close"], p1=pc(1), p3=pc(3), p5=pc(5),
                    p10=pc(10), p20=pc(20) if cl[-21] else None, vol5=round(v5), vr=round(v5 / v20, 2) if v20 else None)

    cache = {}
    themes = []
    for t in doc.get("themes", []):
        if t.get("rank") is False:
            continue
        ms = []
        for c in t["codes"]:
            if c not in cache:
                cache[c] = member(c)
            if cache[c]:
                ms.append(cache[c])
        if len(ms) < (SMALL_MIN_N if len(t["codes"]) < SMALL_TOTAL else MIN_N):
            continue
        avg = {}
        for n in PERIODS:
            vs = [m[f"p{n}"] for m in ms if m[f"p{n}"] is not None]
            avg[n] = round(sum(vs) / len(vs), 2) if vs else None
        vrs = [(m["vol5"], m["vr"]) for m in ms if m["vr"]]
        v5s = sum(a for a, _ in vrs)
        v20s = sum(a / b for a, b in vrs)
        themes.append(dict(name=t["name"], n=len(ms), total=len(t["codes"]),
                           a1=avg[1], a3=avg[3], a5=avg[5], a10=avg[10], a20=avg[20], vr=round(v5s / v20s, 2) if v20s else None,
                           up=sum(1 for m in ms if (m["p1"] or 0) > 0), dn=sum(1 for m in ms if (m["p1"] or 0) < 0),
                           members=ms))
    rank = {}
    for n in PERIODS:
        k = f"a{n}"
        ok = [t for t in themes if t[k] is not None]
        s = sorted(ok, key=lambda t: -t[k])
        rank[str(n)] = {"hot": [t["name"] for t in s[:TOP]], "cold": [t["name"] for t in s[::-1][:TOP]]}
    return dict(themes=themes, rank=rank, updated=doc.get("updated"), log=(doc.get("log") or [])[-5:],
                ntheme=sum(1 for t in doc.get("themes", []) if t.get("rank") is not False))


HIST_DAYS = 60   # 族群排名走勢：近 3 個月（約 60 個交易日）


def history(D, ad=None, days=HIST_DAYS):
    """族群排名走勢：D 之前（含）最近 days 個交易日，每天各族群在各期間的名次與平均漲跌幅。
    回傳 {"dates":[...], "n":{期間:[當天參與排名族群數]}, "themes":{名稱:{"r5":[名次或None], "a5":[漲跌%或None], ...}}}"""
    ad = ad or strong.all_dates()
    if D not in ad:
        return None
    i = ad.index(D)
    dates = ad[max(26, i - days + 1):i + 1]
    out = {"dates": dates, "n": {str(n): [] for n in PERIODS}, "themes": {}}
    for k, d in enumerate(dates):
        g = compute(d, ad)
        ts = (g or {}).get("themes") or []
        for n in PERIODS:
            key = f"a{n}"
            ok = sorted([t for t in ts if t[key] is not None], key=lambda t: -t[key])
            out["n"][str(n)].append(len(ok))
            rk = {t["name"]: j + 1 for j, t in enumerate(ok)}
            for t in ts:
                h = out["themes"].setdefault(t["name"], {f"{x}{m}": [None] * len(dates) for m in PERIODS for x in "ra"})
                h[f"r{n}"][k] = rk.get(t["name"])
                h[f"a{n}"][k] = t[key]
    for t in (load() or {}).get("themes", []):
        if t.get("rank") is False:   # 「其他」：沒有名次，但可以查成員
            out["themes"].setdefault(t["name"], {f"{x}{m}": [None] * len(dates) for m in PERIODS for x in "ra"})
    out["members"] = members_all(D, ad)
    out["mkt"] = market(dates)
    return out


def market(dates):
    """加權指數各期間漲跌%（data/taiex.json），對齊 dates；沒資料的放 None"""
    try:
        tx = json.loads((strong.ROOT / "data" / "taiex.json").read_text("utf-8"))
    except Exception:  # noqa: BLE001
        return None
    ks = sorted(tx)
    pos = {d: i for i, d in enumerate(ks)}
    out = {}
    for n in PERIODS:
        arr = []
        for d in dates:
            i = pos.get(d)
            arr.append(round((tx[d] / tx[ks[i - n]] - 1) * 100, 2) if i is not None and i >= n else None)
        out[str(n)] = arr
    return out


def members_all(D, ad):
    """族群組成：對照表裡每個族群的全部成員（含 5 日均量未達門檻、未計入的）"""
    doc = load()
    if not doc:
        return {}
    i = ad.index(D)
    rows = [strong.day_rows(x) for x in ad[max(0, i - 20):i + 1]]
    today = rows[-1]
    info = {}

    def one(c):
        r = today.get(c)
        if not r:
            return None
        s = [x.get(c) for x in rows]
        cl = [x["close"] if x else None for x in s]
        pc = lambda n: round((cl[-1] / cl[-1 - n] - 1) * 100, 2) if len(cl) > n and cl[-1 - n] else None  # noqa: E731
        vs = [x["vol"] for x in s[-5:] if x]
        v5 = sum(vs) / len(vs) if vs else 0
        return dict(code=c, name=r["name"], close=r["close"], p1=pc(1), p3=pc(3), p5=pc(5), p10=pc(10), p20=pc(20),
                    vol5=round(v5), ok=len(vs) == 5 and v5 > VOL5_MIN)

    out = {}
    for t in doc.get("themes", []):
        ms = []
        for c in t["codes"]:
            if c not in info:
                info[c] = one(c)
            ms.append(info[c] or dict(code=c, name="", missing=True))
        out[t["name"]] = ms
    return out


RECENT = 20   # 近期有量：回看交易日數


def gap(ad=None):
    """近期有量但沒有歸到任何族群的股票：[(代號, 名稱, 期間最大 5 日均量)]，量大的在前"""
    ad = ad or strong.all_dates()
    rows = [strong.day_rows(x) for x in ad[-(RECENT + 4):]]
    done = {c for t in (load() or {}).get("themes", []) for c in t["codes"]}
    names = {}
    for x in rows:
        names.update({c: r["name"] for c, r in x.items()})
    out = []
    for c in names.keys() - done:
        v = [x[c]["vol"] if c in x else 0 for x in rows]
        m = max(sum(v[i - 4:i + 1]) / 5 for i in range(4, len(v)))
        if m > VOL5_MIN and c in rows[-1]:
            out.append((c, names[c], round(m)))
    return sorted(out, key=lambda x: -x[2])


def add(items, new=False):
    """items：["族群名=代號,代號", ...]。檢查代號、族群名稱後寫回對照表並記一筆 log"""
    import datetime
    doc = load()
    today = strong.day_rows(strong.all_dates()[-1])
    by = {t["name"]: t for t in doc["themes"]}
    text = []
    for it in items:
        n, _, cs = it.partition("=")
        n, cs = n.strip(), [c.strip() for c in cs.split(",") if c.strip()]
        bad = [c for c in cs if c not in today]
        if not cs or bad:
            raise SystemExit(f"ERROR 代號不存在：{it} {bad}")
        if n not in by:
            if not new:
                raise SystemExit(f"ERROR 沒有這個族群：{n}（要開新族群請加 --new）")
            by[n] = {"name": n, "codes": []}
            doc["themes"].append(by[n])
        ok = [c for c in cs if c not in by[n]["codes"]]
        by[n]["codes"] += ok
        if ok:
            text.append(n + "＋" + "、".join(f"{today[c]['name']}({c})" for c in ok))
    if text:
        d = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=8))).strftime("%Y-%m-%d")
        doc["updated"] = d
        doc["log"] = (doc.get("log") or [])[-19:] + [{"date": d, "text": "有量股票歸類：" + "，".join(text)}]
        FILE.write_text(json.dumps(doc, ensure_ascii=False, indent=1), "utf-8")
    print("ADDED", "，".join(text) or "沒有變動")


if __name__ == "__main__":
    import sys
    if sys.argv[1:2] == ["gap"]:
        g = gap()
        print("\n".join(f"MISSING {c} {n} {v}張" for c, n, v in g) or "ALLOK")
        sys.exit()
    if sys.argv[1:2] == ["add"]:
        add([a for a in sys.argv[2:] if a != "--new"], "--new" in sys.argv)
        sys.exit()
    D = sys.argv[1] if len(sys.argv) > 1 else strong.all_dates()[-1]
    g = compute(D)
    by = {t["name"]: t for t in g["themes"]}
    for n, r in g["rank"].items():
        print(n, "熱", [(x, by[x][f"a{n}"]) for x in r["hot"]])
        print(n, "冷", [(x, by[x][f"a{n}"]) for x in r["cold"]])
