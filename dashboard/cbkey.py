"""CB 關鍵時間點（彙整頁）
清單 1：滿 3 個月可轉換——即將可轉換（未來 10 個交易日內）／剛開始可轉換（最近 10 個交易日內）
清單 2：有流通 CB 且突然大漲——單日漲 ≥5%、5 日漲 ≥15%、剛突破轉換價（任一）
資料：data/cb/issues.json（cb.py 從櫃買中心抓）＋ data/margin 每日收盤價
"""
import datetime as dt
import json
import pathlib

import strong

ROOT = pathlib.Path(__file__).resolve().parent.parent
FILE = ROOT / "data" / "cb" / "issues.json"
N_DAYS, P1, P5 = 10, 5.0, 15.0


def _d(s):
    return dt.datetime.strptime(s, "%Y%m%d").date()


def _weekdays_after(D, n):
    d, out = _d(D), []
    while len(out) < n:
        d += dt.timedelta(days=1)
        if d.weekday() < 5:
            out.append(d.strftime("%Y%m%d"))
    return out


def status(start, D):
    """已可轉換 N 個月／還不能轉換剩 N 個月"""
    a, b = _d(start), _d(D)
    if start <= D:
        m = (b - a).days // 30
        return ("已可轉換未滿 1 個月" if m < 1 else f"已可轉換 {m} 個月"), True
    m = -(-(a - b).days // 30)
    return (f"還不能轉換，剩 {m} 個月" if m > 1 else "還不能轉換，剩不到 1 個月"), False


def compute(D, ad):
    try:
        doc = json.loads(FILE.read_text("utf-8"))
    except Exception:  # noqa: BLE001
        return None
    if D not in ad:
        return None
    i = ad.index(D)
    rows = [strong.day_rows(x) for x in ad[max(0, i - 5):i + 1]]
    today, prev, base5 = rows[-1], (rows[-2] if len(rows) > 1 else {}), (rows[0] if len(rows) > 5 else {})
    pc = lambda a, b: round((a / b - 1) * 100, 2) if a and b else None  # noqa: E731

    def px(c):
        r = today.get(c) or {}
        c0 = r.get("close")
        return c0, pc(c0, (prev.get(c) or {}).get("close")), pc(c0, (base5.get(c) or {}).get("close"))

    cbs = doc.get("rows") or []
    fut = _weekdays_after(D, N_DAYS)
    lo = ad[i - N_DAYS] if i >= N_DAYS else "0"
    up, rec = [], []
    for x in cbs:
        s = x.get("start") or ""
        if not s:
            continue
        if D < s <= fut[-1]:
            lst = up
        elif lo < s <= D:
            lst = rec
        else:
            continue
        c0, p1, _ = px(x["code"])
        lst.append(dict(code=x["code"], name=x["name"], short=x["short"], start=s, close=c0, p1=p1, conv=x["conv"],
                        gap=pc(c0, x["conv"]), balance=x.get("balance"),
                        cbpx=x.get("cbpx"), cbchg=x.get("cbchg"), cbtraded=x.get("cbtraded")))
    up.sort(key=lambda r: r["start"])
    rec.sort(key=lambda r: r["start"], reverse=True)

    # 清單 2：每檔股票取最新發行的那檔 CB 當代表
    by = {}
    for x in cbs:
        if x["code"] not in by or x["issue"] > by[x["code"]]["issue"]:
            by[x["code"]] = x
    cnt = {}
    for x in cbs:
        cnt[x["code"]] = cnt.get(x["code"], 0) + 1
    jump = []
    for c, x in by.items():
        c0, p1, p5 = px(c)
        if not c0:
            continue
        pv = (prev.get(c) or {}).get("close")
        why = []
        if p1 is not None and p1 >= P1:
            why.append(f"單日漲 ≥{P1:g}%")
        if p5 is not None and p5 >= P5:
            why.append(f"5 日漲 ≥{P5:g}%")
        if pv and c0 >= x["conv"] > pv:
            why.append("剛突破轉換價")
        if not why:
            continue
        st, can = status(x["start"], D)
        jump.append(dict(code=c, name=x["name"], short=x["short"], close=c0, p1=p1, p5=p5, conv=x["conv"],
                         gap=pc(c0, x["conv"]), status=st, can=can, n=cnt[c], why="、".join(why),
                         cbpx=x.get("cbpx"), cbchg=x.get("cbchg"), cbtraded=x.get("cbtraded")))
    jump.sort(key=lambda r: -(r["p1"] or -99))
    return {"date": D, "src": doc.get("date"), "up": up, "rec": rec, "jump": jump,
            "fut_end": fut[-1], "rec_from": ad[i - N_DAYS + 1] if i >= N_DAYS - 1 else ad[0],
            "total": len(cbs), "firms": len(by)}
