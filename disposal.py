"""注意股／處置股整理（每日盤勢彙整頁「處置」區段）

資料來源（官方）：
  證交所 公布注意股票  /rwd/zh/announcement/notice   處置股票 /rwd/zh/announcement/punish
  櫃買中心 注意股      /www/zh-tw/bulletin/attention  處置股   /www/zh-tw/bulletin/disposal

處置條件（2026/8/10 起，12/18 修正時沿用，證交所與櫃買相同）：注意股達下列任一，隔日起處置
（已經據以處置過的注意紀錄不重複計算，本程式只計算最近一次處置公布日之後的注意）：
  ① 連續 3 個營業日因第 1 款被公布注意
  ② 連續 5 個營業日因第 1～8 款被公布注意
  ③ 最近 10 個營業日內有 6 個營業日因第 1～8 款被公布注意
  ④ 最近 30 個營業日內有 12 個營業日因第 1～8 款被公布注意
本程式依公告自行計算次數，標記「已達處置標準」（今天已達標，處置公告可能稍晚才發布）、
「明天可能處置」（再 1 次注意即達標）、「接近處置」（差 2 次）。
交易所也可能不依上述條件直接處置，或經會報決議暫停、終止、調整處置（12/18 起），僅供參考。

第 1 款門檻（2026/12/18 新制，上市、上櫃相同；舊制的價差條件已刪除）：
  最近 6 個營業日（含當日）累積漲跌幅超過 35%，且與全體、同類股平均的差距都在 30 個百分點以上。
  官方的「累積漲跌幅」＝6 天每日漲跌幅相加（不是頭尾兩天收盤價相除）。
  本程式只比對全體（同市場個股）平均，沒有比對同類股平均，所以是估計值。

範圍：個股與 ETF（不含權證、可轉債）。
輸出：data/notice/YYYYMMDD.json（每日注意股原始資料，留 60 天）
      data/disposal/YYYYMMDD.json（每日計算結果，留 10 天）
用法：python disposal.py            （計算最近一個交易日，並補齊缺少的注意紀錄）
"""
import datetime as dt
import json
import pathlib
import re
import sys
import time

import requests

ROOT = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "dashboard"))
import strong  # noqa: E402

NOTICE = ROOT / "data" / "notice"
OUT = ROOT / "data" / "disposal"
H = {"User-Agent": "Mozilla/5.0"}
CN = {"一": 1, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9, "十": 10,
      "十一": 11, "十二": 12, "十三": 13, "十四": 14}
RK = re.compile(r"第\s*([一二三四五六七八九十]+|\d+)\s*款")


def code_ok(c):
    c = c.strip()
    return bool(re.fullmatch(r"[1-9]\d{3}", c) or re.fullmatch(r"00\d{2,4}[A-Z]?", c))


def kuan(text):
    out = set()
    for k in RK.findall(text or ""):
        out.add(int(k) if k.isdigit() else CN.get(k, 0))
    return sorted(x for x in out if x)


def roc(s):
    s = re.sub(r"[年月]", "/", s.strip().replace(".", "/")).replace("日", "")
    y, m, d = [int(x) for x in s.split("/")[:3]]
    return f"{y + 1911:04d}{m:02d}{d:02d}"


def get(url):
    for k in range(3):
        try:
            r = requests.get(url, headers=H, timeout=40)
            r.raise_for_status()
            return r.json()
        except Exception:  # noqa: BLE001
            if k == 2:
                raise
            time.sleep(4)


def clean_name(s):
    return re.sub(r"\(.*?\)", "", s or "").strip()


def fetch_notices(a, b):
    """{日期: {代號: {name, mkt, kuan, text}}}"""
    out = {}
    j = get("https://www.twse.com.tw/rwd/zh/announcement/notice?querytype=1&stockNo=&selectType=&"
            f"startDate={a}&endDate={b}&sortKind=STKNO&response=json")
    F = j.get("fields") or []
    for r in j.get("data") or []:
        x = dict(zip(F, r))
        c = str(x.get("證券代號", "")).strip()
        if not code_ok(c):
            continue
        d = roc(x["日期"])
        t = re.sub(r"<[^>]+>", " ", x.get("注意交易資訊", ""))
        out.setdefault(d, {})[c] = dict(name=x.get("證券名稱", "").strip(), mkt="市", kuan=kuan(t), text=t.strip())
    time.sleep(2)
    A = f"{a[:4]}/{a[4:6]}/{a[6:]}"
    B = f"{b[:4]}/{b[4:6]}/{b[6:]}"
    j = get(f"https://www.tpex.org.tw/www/zh-tw/bulletin/attention?startDate={A}&endDate={B}&response=json")
    for t in j.get("tables") or []:
        F = t.get("fields") or []
        for r in t.get("data") or []:
            x = dict(zip(F, r))
            c = str(x.get("證券代號", "")).strip()
            if not code_ok(c) or not x.get("公告日期"):
                continue
            d = roc(x["公告日期"])
            tx = re.sub(r"<[^>]+>", " ", x.get("注意交易資訊", ""))
            out.setdefault(d, {})[c] = dict(name=clean_name(x.get("證券名稱")), mkt="櫃", kuan=kuan(tx), text=tx.strip())
    return out


def fetch_punish(a, b):
    """[{code, name, mkt, pub, start, end, cond, measure, n}]"""
    out = []
    j = get("https://www.twse.com.tw/rwd/zh/announcement/punish?querytype=3&stockNo=&selectType=&proceType=&remarkType=&"
            f"startDate={a}&endDate={b}&sortKind=STKNO&response=json")
    F = j.get("fields") or []
    for r in j.get("data") or []:
        x = dict(zip(F, r))
        c = str(x.get("證券代號", "")).strip()
        if not code_ok(c):
            continue
        per = re.split(r"[～~]", x.get("處置起迄時間", ""))
        if len(per) != 2:
            continue
        out.append(dict(code=c, name=x.get("證券名稱", "").strip(), mkt="市", pub=roc(x["公布日期"]),
                        start=roc(per[0]), end=roc(per[1]), cond=x.get("處置條件", "").strip(),
                        measure=x.get("處置措施", "").strip()))
    time.sleep(2)
    A = f"{a[:4]}/{a[4:6]}/{a[6:]}"
    B = f"{b[:4]}/{b[4:6]}/{b[6:]}"
    j = get(f"https://www.tpex.org.tw/www/zh-tw/bulletin/disposal?startDate={A}&endDate={B}&response=json")
    for t in j.get("tables") or []:
        F = t.get("fields") or []
        for r in t.get("data") or []:
            x = dict(zip(F, r))
            c = str(x.get("證券代號", "")).strip()
            if not code_ok(c):
                continue
            per = re.split(r"[～~]", x.get("處置起訖時間", ""))
            if len(per) != 2:
                continue
            out.append(dict(code=c, name=clean_name(x.get("證券名稱")), mkt="櫃", pub=roc(x["公布日期"]),
                            start=roc(per[0]), end=roc(per[1]), cond=str(x.get("處置原因", "")).strip(),
                            measure=str(x.get("處置措施", "")).strip()))
    return out


def weekdays_between(a, b):
    """a（不含）之後到 b（含）的平日數，估算剩餘營業日"""
    da, db = dt.datetime.strptime(a, "%Y%m%d").date(), dt.datetime.strptime(b, "%Y%m%d").date()
    n, d = 0, da
    while d < db:
        d += dt.timedelta(days=1)
        if d.weekday() < 5:
            n += 1
    return n


K1_PCT, K1_GAP = 35.0, 30.0   # 第 1 款：6 日累積漲跌幅、與全體平均的差距（2026/12/18 起）


def cum_pct(ad, i, c, n):
    """到 ad[i] 為止最近 n 個有成交的營業日，每日漲跌幅相加（官方算法）；資料不足回傳 None"""
    if c not in strong.day_rows(ad[i]):
        return None
    v = []
    for d in reversed(ad[max(0, i - n - 9):i + 1]):   # 沒有成交的日子跳過，往前多取
        r = strong.day_rows(d).get(c)
        if not r:
            continue
        if r.get("diff") is None or not r["close"] - r["diff"]:
            return None
        v.append(r["diff"] / (r["close"] - r["diff"]) * 100)
        if len(v) == n:
            return sum(v)
    return None


def market_avg(ad, i, n):
    """{市場: 該市場個股最近 n 個營業日累積漲跌幅的平均}"""
    g = {}
    for c, r in strong.day_rows(ad[i]).items():
        if re.fullmatch(r"[1-9]\d{3}", c):
            v = cum_pct(ad, i, c, n)
            if v is not None:
                g.setdefault(r.get("mkt"), []).append(v)
    return {k: sum(v) / len(v) for k, v in g.items()}


def k1_text(close, s5, avg5):
    """第 1 款估計：明天收盤要到多少才會再被列。s5＝到今天為止 5 天的累積漲跌幅；大盤明天以平盤估計"""
    up = max(K1_PCT, avg5 + K1_GAP) - s5      # 明天至少要漲幾 %
    dn = min(-K1_PCT, avg5 - K1_GAP) - s5     # 明天至多到幾 %（負數＝要跌）
    if up <= -10 or dn >= 10:
        return "第1款估計：明天不論漲跌都會再被列"
    parts = []
    if up <= 10:
        parts.append(f"≥ {close * (1 + up / 100):.2f}（{up:+.1f}%）")
    if dn >= -10:
        parts.append(f"≤ {close * (1 + dn / 100):.2f}（{dn:+.1f}%）")
    if not parts:
        return "第1款：明天不可能達到（其他款仍可能）"
    return "第1款估計：明天收盤約 " + "；或 ".join(parts) + "就會再被列"


def compute(D, ad, notes, punish):
    i = ad.index(D)
    w30 = ad[max(0, i - 29):i + 1]
    day = lambda d: notes.get(d, {})  # noqa: E731
    # 已經據以處置過的注意紀錄不重複計算：只算最近一次處置公布日之後的注意
    lastpub = {}
    for p in punish:
        if p["pub"] <= D and p["pub"] > lastpub.get(p["code"], ""):
            lastpub[p["code"]] = p["pub"]
    q = lambda d, c: d > lastpub.get(c, "") and any(1 <= k <= 8 for k in day(d).get(c, {}).get("kuan", []))  # noqa: E731
    k1 = lambda d, c: d > lastpub.get(c, "") and 1 in day(d).get(c, {}).get("kuan", [])  # noqa: E731
    active = {}
    for p in punish:  # 當天已公布、且處置期間尚未結束
        if p["pub"] <= D <= p["end"] or (p["pub"] <= D and p["start"] > D):
            prev = active.get(p["code"])
            if not prev or p["pub"] > prev["pub"]:
                active[p["code"]] = p
    rows = strong.day_rows(D)
    avg5 = market_avg(ad, i, 5)
    codes = set()
    for d in w30:
        codes |= set(day(d))
    notice = []
    for c in codes:
        consec = consec1 = 0
        for d in reversed(w30):
            if q(d, c):
                consec += 1
            else:
                break
        for d in reversed(w30):
            if k1(d, c):
                consec1 += 1
            else:
                break
        n10 = sum(q(d, c) for d in w30[-10:])
        n30 = sum(q(d, c) for d in w30)
        l9 = sum(q(d, c) for d in w30[-9:])
        l29 = sum(q(d, c) for d in w30[-29:])
        l8 = sum(q(d, c) for d in w30[-8:])
        l28 = sum(q(d, c) for d in w30[-28:])
        today = day(D).get(c)
        why1 = []
        if consec1 >= 2:
            why1.append(f"連續 {consec1} 天第 1 款")
        if consec >= 4:
            why1.append(f"連續 {consec} 天注意")
        if l9 >= 5:
            why1.append(f"近 9 日 {l9} 次")
        if l29 >= 11:
            why1.append(f"近 29 日 {l29} 次")
        why2 = []
        if consec1 == 1:
            why2.append("第 1 款 1 天")
        if consec == 3:
            why2.append("連續 3 天注意")
        if l8 >= 4:
            why2.append(f"近 8 日 {l8} 次")
        if l28 >= 10:
            why2.append(f"近 28 日 {l28} 次")
        met = []
        if consec1 >= 3:
            met.append(f"連續 {consec1} 天第 1 款")
        if consec >= 5:
            met.append(f"連續 {consec} 天注意")
        if n10 >= 6:
            met.append(f"近 10 日 {n10} 次")
        if n30 >= 12:
            met.append(f"近 30 日 {n30} 次")
        risk = 3 if met else 2 if why1 else 1 if why2 else 0
        if met:
            why1 = met
        if c in active:
            risk = 0
        if not today and not risk:
            continue
        # 備註：明天要符合什麼條件，後天就會開始處置
        need = ""
        any18 = consec >= 4 or l9 >= 5 or l29 >= 11
        if risk == 3:
            need = "已達標準，最快明天起處置"
        elif risk == 2:
            need = ("明天再被列注意（任一款）→ 後天處置" if any18 else
                    "明天再因第 1 款被列注意 → 後天處置")
        elif risk == 1:
            need = "明後天都再被列注意 → 大後天處置"
        if need and risk:
            again = any(p["code"] == c and p["end"] >= ad[max(0, i - 29)] and p["pub"] <= D for p in punish)
            need += "（再次處置・全部預收）" if again else "（第一次處置）"
        c6 = cum_pct(ad, i, c, 6)   # 近 6 日累積漲跌幅（每日漲跌幅相加，同官方算法）
        c6 = None if c6 is None else round(c6, 2)
        info = today or next((day(d)[c] for d in reversed(w30) if c in day(d)), {})
        # 第 1 款門檻（估計）：明天收盤要漲到／跌到多少，近 6 日累積漲跌幅才會超過門檻
        k1txt = ""
        if risk in (1, 2):
            r0, s5 = rows.get(c), cum_pct(ad, i, c, 5)
            if r0 and s5 is not None:
                k1txt = k1_text(r0["close"], s5, avg5.get(r0.get("mkt"), 0.0))
        r = rows.get(c, {})
        base = (r.get("close") or 0) - (r.get("diff") or 0)
        notice.append(dict(code=c, name=info.get("name") or r.get("name", ""), mkt=info.get("mkt", ""),
                           close=r.get("close"), pct=round(r["diff"] / base * 100, 2) if r.get("diff") is not None and base else None,
                           today=bool(today), kuan=(today or {}).get("kuan", []), text=(today or {}).get("text", "")[:300],
                           consec=consec, consec1=consec1, n10=n10, n30=n30, risk=risk,
                           why="、".join(why1 or why2), disposing=c in active, need=need, c6=c6, k1=k1txt))
    notice.sort(key=lambda x: (-x["risk"], -x["today"], -x["consec"], -x["n10"], x["code"]))
    disp = []
    for c, p in active.items():
        r = rows.get(c, {})
        base = (r.get("close") or 0) - (r.get("diff") or 0)
        disp.append(dict(code=c, name=p["name"] or r.get("name", ""), mkt=p["mkt"], close=r.get("close"),
                         pct=round(r["diff"] / base * 100, 2) if r.get("diff") is not None and base else None,
                         start=p["start"], end=p["end"], left=weekdays_between(D, p["end"]),
                         cond=p["cond"], measure=p["measure"], pub=p["pub"]))
    disp.sort(key=lambda x: (x["end"], x["code"]))
    return dict(date=D, disposing=disp, notice=notice)


def main():
    ad = strong.all_dates()
    D = ad[-1]
    NOTICE.mkdir(parents=True, exist_ok=True)
    OUT.mkdir(parents=True, exist_ok=True)
    need = ad[-45:]
    have = {p.stem for p in NOTICE.glob("2*.json")}
    miss = [d for d in need if d not in have] or [D]
    a = min(miss)
    notes_new = fetch_notices(a, D)
    for d in need:
        if d >= a:
            (NOTICE / f"{d}.json").write_text(json.dumps(notes_new.get(d, {}), ensure_ascii=False, separators=(",", ":")), "utf-8")
    notes = {p.stem: json.loads(p.read_text("utf-8")) for p in NOTICE.glob("2*.json")}
    time.sleep(2)
    # 處置紀錄：抓最近約 100 天（K 線 60 個交易日標示處置期間用），與既有紀錄合併存檔
    start = (dt.datetime.strptime(ad[-1], "%Y%m%d") - dt.timedelta(days=100)).strftime("%Y%m%d")
    punish = fetch_punish(start, D)
    pf = ROOT / "data" / "punish.json"
    old = json.loads(pf.read_text("utf-8")) if pf.exists() else []
    keyf = lambda p: (p["code"], p["pub"], p["start"])  # noqa: E731
    have_k = {keyf(p) for p in punish}
    punish = sorted(punish + [p for p in old if keyf(p) not in have_k], key=lambda p: (p["start"], p["code"]))
    punish = [p for p in punish if p["end"] >= (dt.datetime.strptime(ad[-1], "%Y%m%d") - dt.timedelta(days=200)).strftime("%Y%m%d")]
    pf.write_text(json.dumps(punish, ensure_ascii=False, separators=(",", ":")), "utf-8")
    for d in ad[-5:]:
        res = compute(d, ad, notes, punish)
        (OUT / f"{d}.json").write_text(json.dumps(res, ensure_ascii=False, separators=(",", ":")), "utf-8")
    for p in sorted(NOTICE.glob("2*.json"))[:-60]:
        p.unlink()
    for p in sorted(OUT.glob("2*.json"))[:-10]:
        p.unlink()
    r = json.loads((OUT / f"{D}.json").read_text("utf-8"))
    print(f"處置／注意 {D}：處置中 {len(r['disposing'])} 檔、注意（含風險）{len(r['notice'])} 檔、"
          f"已達標準 {sum(x['risk'] == 3 for x in r['notice'])} 檔、明天可能處置 {sum(x['risk'] == 2 for x in r['notice'])} 檔")


if __name__ == "__main__":
    main()
