"""盤中均量比＋權證成交熱度（每日盤勢彙整頁「盤中」區段）

由 Claude 排程在交易日 09:05、09:25、10:00、12:00、13:35 寫入 intraday_trigger/run.txt 觸發。
13:35（收盤）那次用同一批報價順便算「布林位置」，寫 reports/boll_live/（原本另外跑一次）。

均量比：
  範圍：最近一份融資 CSV 中 10 日均量 ≥ 1,000 張、收盤 ≥ 10 元的個股（約 500 檔）
  盤中累計量來自證交所基本市況報導網站（mis.twse.com.tw）
  預估全日量 ＝ 累計量 ÷ 該時間點通常已完成全天量的比例（量能曲線）
  均量比 ＝ 預估全日量 ÷ 前 N 個交易日平均量（N＝1（昨日量）、5、10、20，不含今天）
  上漲（現價＞昨收）、下跌各取前 30
  量能曲線：預設值見 DEFAULT_CURVE；每次執行時用過去的盤中快照（data/intraday/）
  與當天最終成交量比對，自動校正（至少 3 天資料後才採用）。

權證成交熱度：
  前一交易日有成交的權證（證交所 MI_INDEX＋櫃買 OpenAPI，含標的與認購／認售）
  盤中抓各權證累計成交量 × 現價 ≈ 成交金額，依標的加總，認購、認售各取前 20

處置股累積漲跌：
  今天在處置期間內的股票（data/disposal/ 最近一份），以「處置開始前一個交易日收盤」為基準，
  算到現在的累積漲跌幅；同時列今日漲跌、處置第幾天、剩餘天數

輸出：reports/intraday/latest.json、reports/intraday/last_run.txt（第 2 行 OK／HOLIDAY／ERROR）
      data/intraday/YYYYMMDD.json（各時間點的累計量快照，校正量能曲線用，只留 30 天）
用法：python intraday.py [--test]   （--test：不檢查交易日，輸出 test.json）
"""
import datetime as dt
import json
import pathlib
import statistics
import sys
import time
import traceback

from concurrent.futures import ThreadPoolExecutor, as_completed

import requests

ROOT = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "dashboard"))
import strong  # noqa: E402
import abn as abnmod  # noqa: E402
sys.path.insert(0, str(ROOT))
import news  # noqa: E402
import warrant  # noqa: E402

TZ = dt.timezone(dt.timedelta(hours=8))
OUT = ROOT / "reports" / "intraday"
SNAP = ROOT / "data" / "intraday"
CURVE_FILE = ROOT / "data" / "intraday_curve.json"
UA = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
                    "(KHTML, like Gecko) Chrome/120.0 Safari/537.36",
      "Referer": "https://mis.twse.com.tw/stock/index.jsp"}
API = "https://mis.twse.com.tw/stock/api/getStockInfo.jsp?ex_ch={}&json=1&delay=0&_={}"
TOP = 20          # 權證熱度
VOL_TOP = 30      # 均量比
WARR_MAX = 6000   # 權證熱度只抓前一日成交金額前幾檔
WARR_SECS = 300   # 權證報價最多花幾秒
WORKERS = 2       # 報價最多同時抓幾批（盤中同時抓太多，網站會慢到全部逾時）
REQ_TIMEOUT = 30  # 一批最多等幾秒（盤中回應常超過 12 秒，不要調短）
QUOTE_SECS = 420  # 全部報價最多花幾秒（sched.py 等 9 分鐘，要留時間給安裝與存檔）
ROUNDS = 8        # 沒抓到的最多補抓幾輪
VOL_ENTER = 5     # 新衝進均量比（5日）前幾名才通知
VOL_JUMP = 10     # 均量比（5日）名次一次往前幾名以上才提醒
# 開盤後分鐘數 → 通常已完成全天量的比例（概略值，會自動校正）
DEFAULT_CURVE = [(0, 0.0), (15, 0.15), (30, 0.25), (60, 0.35), (90, 0.43), (120, 0.50), (150, 0.56),
                 (180, 0.62), (210, 0.70), (240, 0.80), (265, 0.90), (270, 1.0)]


def fnum(x):
    try:
        v = float(x)
        return v if v > 0 else None
    except (TypeError, ValueError):
        return None


def _parse(j, out, dates):
    for m in j.get("msgArray", []):
        c = m.get("c")
        z = fnum(m.get("z")) or fnum(m.get("pz"))
        y = fnum(m.get("y"))
        if not z:  # 沒有成交價時用買賣價中間
            b = fnum((m.get("b") or "").split("_")[0])
            a = fnum((m.get("a") or "").split("_")[0])
            z = (a + b) / 2 if a and b else (a or b)
        out[c] = dict(z=z, y=y, v=fnum(m.get("v")) or 0, o=fnum(m.get("o")), h=fnum(m.get("h")), l=fnum(m.get("l")))
        dates[m.get("d")] = dates.get(m.get("d"), 0) + 1


def quotes(sess, chans, deadline=None):
    """chans: [(代號, 'tse'|'otc')]；回傳 ({代號: dict(z, y, v)}, 資料日期)。
    每批 100 檔，最多 WORKERS 批同時抓；一批超過 REQ_TIMEOUT 秒沒回應就先跳過，全部抓完一輪再補抓。
    deadline（time.time() 秒）：時間到就停止，只回傳已取得的部分。
    （2026/12/23 早盤網站回應慢，一批一批等花了 17 分鐘；12/24 改 4 批同時、每批只等 12 秒，
    盤中幾乎全部逾時、5 次失敗 4 次，所以改成 2 批同時、每批等 30 秒）"""
    out, dates = {}, {}
    deadline = deadline or time.time() + QUOTE_SECS
    todo = [chans[i:i + 100] for i in range(0, len(chans), 100)]

    def one(k, chunk):
        if time.time() > deadline:
            raise TimeoutError("時間到")
        time.sleep(0.3 * (k % WORKERS))   # 錯開，不要同一瞬間送出
        ex = "|".join(f"{m}_{c}.tw" for c, m in chunk)
        r = requests.get(API.format(ex, int(time.time() * 1000)), headers=UA, cookies=sess.cookies.get_dict(),
                         timeout=(5, REQ_TIMEOUT))
        j = r.json()
        if not j.get("msgArray"):
            raise ValueError("沒有資料")
        return j

    for rnd in range(ROUNDS):
        if not todo or time.time() > deadline:
            break
        t0, fail, why = time.time(), [], {}
        with ThreadPoolExecutor(WORKERS) as pool:
            fs = {pool.submit(one, k, ch): ch for k, ch in enumerate(todo)}
            for f in as_completed(fs):
                try:
                    _parse(f.result(), out, dates)
                except Exception as e:  # noqa: BLE001
                    fail.append(fs[f])
                    why[type(e).__name__] = why.get(type(e).__name__, 0) + 1
        print(f"報價第 {rnd + 1} 輪：{len(todo)} 批、失敗 {len(fail)} 批、{time.time() - t0:.0f} 秒"
              + (f"（{why}）" if why else ""), flush=True)
        todo = fail
        if todo:
            time.sleep(min(2 * (rnd + 1), 10))
    if todo:
        print(f"報價時間到，還缺 {len(todo)} 批（約 {sum(map(len, todo))} 檔）", flush=True)
    return out, (max(dates, key=dates.get) if dates else None)


def minutes(t):
    return max(0, min(270, (t.hour - 9) * 60 + t.minute))


def curve():
    try:
        c = json.loads(CURVE_FILE.read_text("utf-8"))
        if c.get("days", 0) >= 3:
            return [tuple(x) for x in c["curve"]], c
    except Exception:  # noqa: BLE001
        pass
    return DEFAULT_CURVE, None


def frac_at(m, cv):
    for (m0, f0), (m1, f1) in zip(cv, cv[1:]):
        if m0 <= m <= m1:
            return f0 + (f1 - f0) * (m - m0) / (m1 - m0) if m1 > m0 else f1
    return 1.0


def calibrate():
    """用過去的盤中快照 ÷ 當天最終成交量，算各時間點的中位數比例，寫回 CURVE_FILE"""
    pts = {}
    days = 0
    for p in sorted(SNAP.glob("2*.json")):
        D = p.stem
        final = strong.day_rows(D)
        if not final:
            continue
        snap = json.loads(p.read_text("utf-8"))
        used = False
        for hm, vols in snap.items():
            m = minutes(dt.time(int(hm[:2]), int(hm[2:])))
            if m <= 0 or m >= 270:
                continue
            r = [v / final[c]["vol"] for c, v in vols.items() if c in final and final[c]["vol"] >= 500 and v > 0]
            if len(r) >= 100:
                pts.setdefault(m, []).append(statistics.median(r))
                used = True
        days += used
    if not pts:
        return
    cv = dict(DEFAULT_CURVE)
    for m, rs in pts.items():
        cv[m] = round(min(0.99, statistics.median(rs)), 4)
    xs = sorted(cv.items())
    # 確保遞增
    fixed, last = [], 0.0
    for m, f in xs:
        last = max(last, f)
        fixed.append([m, last])
    fixed[-1] = [270, 1.0]
    CURVE_FILE.write_text(json.dumps({"days": days, "curve": fixed}, separators=(",", ":")), "utf-8")


def vol_rank(ad, uni, q, m, cv):
    fr = frac_at(m, cv)
    i = len(ad) - 1
    win = {n: ad[max(0, i - n + 1):i + 1] for n in (1, 5, 10, 20)}
    rows = []
    for c, info in uni.items():
        x = q.get(c)
        if not x or not x["z"] or not x["y"] or not x["v"]:
            continue
        est = x["v"] / fr if fr > 0 else None
        r = dict(code=c, name=info["name"], mkt=info["mkt"], close=round(x["z"], 2),
                 pct=round((x["z"] / x["y"] - 1) * 100, 2), vol=round(x["v"]), est=round(est) if est else None)
        for n, w in win.items():
            a = strong._avgvol(c, w)
            r[f"a{n}"] = round(a) if a else None
            r[f"r{n}"] = round(est / a, 2) if est and a else None
        rows.append(r)
    keep = {}
    for n in (1, 5, 10, 20):
        for side, cond in (("up", lambda r: r["pct"] > 0), ("dn", lambda r: r["pct"] < 0)):
            lst = sorted([r for r in rows if cond(r) and r[f"r{n}"]], key=lambda r: -r[f"r{n}"])[:VOL_TOP]
            for r in lst:
                keep[r["code"]] = r
    return list(keep.values()), round(fr, 3)


def vol_ranks(vrows, n=5):
    """5 日均量比上漲／下跌前 30 名的名次 {side: {代號: 名次}}（和彙整頁預設那張表一致）"""
    out = {}
    for side, cond in (("up", lambda r: r["pct"] > 0), ("dn", lambda r: r["pct"] < 0)):
        lst = sorted([r for r in vrows if cond(r) and r.get(f"r{n}")], key=lambda r: -r[f"r{n}"])[:VOL_TOP]
        out[side] = {r["code"]: i + 1 for i, r in enumerate(lst)}
    return out


def vol_alerts(vrows, old, D):
    """和今天上一次盤中更新比：新上榜（今天之前幾次都沒上過）、名次一次往前 VOL_JUMP 名以上。
    今天第一次更新沒有比較對象 → 不提醒。"""
    ranks = vol_ranks(vrows)
    by = {r["code"]: r for r in vrows}
    first = old.get("date") != D or not old.get("vol_rank")
    prev = {} if first else old.get("vol_rank") or {}
    seen = {k: set() for k in ("up", "dn")}
    if not first:
        for k in ("up", "dn"):
            seen[k] = set((old.get("vol_seen") or {}).get(k, [])) | set((prev.get(k) or {}).keys())
    alert = {"prev_time": None if first else old.get("time"), "up": [], "dn": []}
    for k in ("up", "dn"):
        for c, rk in sorted(ranks[k].items(), key=lambda x: x[1]):
            r = by[c]
            base = dict(code=c, name=r["name"], pct=r["pct"], r5=r.get("r5"), rank=rk)
            if first:
                continue
            if c not in seen[k]:
                alert[k].append(dict(base, kind="new"))
            elif c in (prev.get(k) or {}) and prev[k][c] - rk >= VOL_JUMP:
                alert[k].append(dict(base, kind="jump", from_rank=prev[k][c]))
    newseen = {k: sorted(seen[k] | set(ranks[k])) for k in ("up", "dn")}
    return ranks, newseen, alert


def top5_new(vrows, ranks, old, D):
    """今天第一次衝進均量比（5日）前 VOL_ENTER 名的股票（給手機通知）。今天第一次更新只記錄、不通知。"""
    by = {r["code"]: r for r in vrows}
    first = old.get("date") != D or not old.get("vol_rank")
    seen, new = {}, {}
    for k in ("up", "dn"):
        now5 = sorted((c for c, rk in ranks[k].items() if rk <= VOL_ENTER), key=lambda c: ranks[k][c])
        was = set() if first else (set((old.get("top5_seen") or {}).get(k, [])) |
                                   {c for c, rk in ((old.get("vol_rank") or {}).get(k) or {}).items() if rk <= VOL_ENTER})
        new[k] = [] if first else [dict(code=c, name=by[c]["name"], pct=by[c]["pct"], rank=ranks[k][c]) for c in now5 if c not in was]
        seen[k] = sorted(was | set(now5))
    return seen, new


def boll_close(D, ad, q, names, hm):
    """收盤那次順便算布林位置（內容、格式同 boll_live.py）"""
    import boll
    live = {}
    for c, x in q.items():
        if c in names and x.get("z") and x.get("y"):
            z = x["z"]
            live[c] = dict(name=names[c]["name"], mkt=names[c]["mkt"], close=z, diff=round(z - x["y"], 4), vol=x["v"],
                           h=max(x.get("h") or z, z), l=min(x.get("l") or z, z))
    g = boll.groups(D, ad=ad, live=live)
    if g is None:
        raise RuntimeError("布林位置：歷史資料不足")
    g["asof"] = {"date": D, "time": hm, "label": "收盤即時價"}
    o = ROOT / "reports" / "boll_live"
    o.mkdir(parents=True, exist_ok=True)
    (o / "latest.json").write_text(json.dumps({"date": D, "time": hm, "label": "收盤即時價", "groups": g},
                                              ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    return "、".join(f"{k}{v}" for k, v in g["n"].items()) + f"（報價 {len(live)} 檔）"


def warrant_heat(sess, prev, stockq, names):
    ws = warrant.fetch_warrants(dt.datetime.strptime(prev, "%Y%m%d").date())
    # 只看前一交易日成交金額最大的 WARR_MAX 檔（其餘成交極小，對熱度幾乎沒影響），
    # 並限制最多 WARR_SECS 秒，避免早盤證交所報價慢時整個盤中更新逾時
    ws = sorted([w for w in ws if w[3] and w[3] > 0], key=lambda w: -w[3])[:WARR_MAX]
    # 上櫃權證代號 7 開頭，上市 0 開頭
    chans = [(w[0], "otc" if w[0].startswith("7") else "tse") for w in ws]
    q, _ = quotes(sess, chans, deadline=time.time() + WARR_SECS)
    agg = {}
    for code, und, side, _amt in ws:
        x = q.get(code)
        if not x or not x["v"] or not x["z"]:
            continue
        a = agg.setdefault(und, {"call": 0.0, "put": 0.0, "nc": 0, "np": 0})
        amt = x["v"] * 1000 * x["z"] / 1e6
        if side > 0:
            a["call"] += amt
            a["nc"] += 1
        else:
            a["put"] += amt
            a["np"] += 1
    rows = []
    for und, a in agg.items():
        s = stockq.get(und)
        nm = names.get(und)
        if not nm:
            continue
        rows.append(dict(code=und, name=nm["name"], mkt=nm["mkt"],
                         close=round(s["z"], 2) if s and s["z"] else None,
                         pct=round((s["z"] / s["y"] - 1) * 100, 2) if s and s["z"] and s["y"] else None,
                         call=round(a["call"], 2), put=round(a["put"], 2), nc=a["nc"], np=a["np"]))
    tc = round(sum(r["call"] for r in rows), 1)
    tp = round(sum(r["put"] for r in rows), 1)
    return dict(call=sorted(rows, key=lambda r: -r["call"])[:TOP], put=sorted(rows, key=lambda r: -r["put"])[:TOP],
                total_call=tc, total_put=tp, n=len(q))


def abn_keep(abn, old, q, hm, uni=None):
    """把今天前幾次更新出現過、這次已不符合的異動股留在名單後面。
    每檔加 t0＝第一次出現時間、t1＝最後一次符合時間、now＝這次是否仍符合。"""
    if abn is None:
        return None
    prev = old.get("abn") or {}
    out = {}
    for k in ("up", "dn"):
        po = {r["code"]: r for r in prev.get(k) or []}
        # 舊版只記代號（abn_seen）的也補回來（只有名稱與最新價）
        for c in (old.get("abn_seen") or {}).get(k) or []:
            if c not in po and uni and c in uni:
                po[c] = dict(code=c, name=uni[c]["name"], mkt=uni[c].get("mkt", ""))
        cur = []
        for r in abn.get(k) or []:
            o = po.get(r["code"]) or {}
            cur.append(dict(r, t0=o.get("t0") or hm, t1=hm, now=True))
        have = {r["code"] for r in cur}
        gone = []
        for c, o in po.items():
            if c in have:
                continue
            o = dict(o, now=False)
            x = q.get(c)
            if x and x.get("z") and x.get("y"):
                o["close"], o["pct"] = round(x["z"], 2), round((x["z"] / x["y"] - 1) * 100, 2)
                o["lim"] = abs(o["pct"]) >= 9.5
                if x.get("v"):
                    o["vol"] = round(x["v"])
            gone.append(o)
        gone.sort(key=lambda r: r.get("t0") or "")
        out[k] = cur + gone
    return out


def disp_track(sess, D, ad, q):
    """處置中股票：從處置開始算的累積漲跌幅（基準＝處置開始前一個交易日收盤）"""
    files = sorted(p for p in (ROOT / "data" / "disposal").glob("2*.json") if p.stem < D)
    if not files:
        return None
    P = json.loads(files[-1].read_text("utf-8"))
    rows = [x for x in P.get("disposing") or [] if x.get("start") and x.get("end") and x["start"] <= D <= x["end"]]
    miss = [(x["code"], "otc" if x.get("mkt") == "櫃" else "tse") for x in rows if x["code"] not in q]
    if miss:
        q2, _ = quotes(sess, miss, time.time() + 40)
        q = {**q, **q2}
    out = []
    for x in rows:
        c, st = x["code"], x["start"]
        before = [d for d in ad if d < st]
        base, bd = None, None
        if before:
            bd = before[-1]
            r = strong.day_rows(bd).get(c)
            if r:
                base = r["close"]
            else:  # ETF 等不在融資資料裡：用當天處置檔的收盤
                bp = ROOT / "data" / "disposal" / f"{bd}.json"
                if bp.exists():
                    bj = json.loads(bp.read_text("utf-8"))
                    hit = [y for y in (bj.get("disposing") or []) + (bj.get("notice") or []) if y["code"] == c and y.get("close")]
                    if hit:
                        base = hit[0]["close"]
        z = q.get(c) or {}
        now = z.get("z")
        day_n = len([d for d in ad if st <= d]) + 1   # 今天是處置第幾個營業日
        left = len([1 for k in range(1, 40) if (lambda t: t.weekday() < 5 and t.strftime("%Y%m%d") <= x["end"])(
            dt.datetime.strptime(D, "%Y%m%d") + dt.timedelta(days=k))])
        out.append(dict(code=c, name=x["name"], mkt=x.get("mkt"), start=st, end=x["end"], measure=x.get("measure"),
                        cond=x.get("cond"), base=base, bd=bd, close=round(now, 2) if now else None,
                        pct=round((now / z["y"] - 1) * 100, 2) if now and z.get("y") else None,
                        cum=round((now / base - 1) * 100, 2) if now and base else None,
                        hi=round(z["h"], 2) if z.get("h") else None, lo=round(z["l"], 2) if z.get("l") else None,
                        day=day_n, left=left))
    out.sort(key=lambda r: -(r["cum"] if r["cum"] is not None else -1e9))
    return out


def main():
    now = dt.datetime.now(TZ)
    D = now.strftime("%Y%m%d")
    test = "--test" in sys.argv
    OUT.mkdir(parents=True, exist_ok=True)
    status = "ERROR"
    try:
        if not test and not news.is_trading(now.date()):
            raise SystemExit
        ad = [x for x in strong.all_dates() if x < D]
        last = ad[-1]
        allrows = strong.day_rows(last)
        names = {c: dict(name=r["name"], mkt=r["mkt"]) for c, r in allrows.items()}
        w10 = ad[-10:]
        uni = {c: names[c] for c, r in allrows.items()
               if r["close"] >= strong.PRICE_MIN and (strong._avgvol(c, w10) or 0) >= strong.VOL10}
        sess = requests.Session()
        sess.headers.update(UA)
        for k in range(2):  # 先開首頁取得 cookie；拿不到也照樣試著抓報價
            try:
                sess.get("https://mis.twse.com.tw/stock/index.jsp", timeout=(5, 10))
                break
            except Exception:  # noqa: BLE001
                time.sleep(2)
        # 均量比範圍內的約 500 檔先抓、補齊，再用剩下的時間抓其他股票
        def ch(cs):
            return [(c, "otc" if names[c]["mkt"] == "櫃" else "tse") for c in sorted(cs)]
        end = time.time() + QUOTE_SECS
        q, qd = quotes(sess, ch(uni), end)
        tq = now if test else dt.datetime.now(TZ)   # 報價時間：以均量比範圍抓完的時間為準（預估全日量要用）
        q2, qd2 = quotes(sess, ch(c for c in names if c not in uni), end)
        q = {**q2, **q}
        qd = qd or qd2
        got = sum(1 for c in uni if c in q)
        print(f"均量比範圍 {len(uni)} 檔，取得 {got} 檔", flush=True)
        if not test and (qd != D or len(q) < 300 or got < len(uni) * 0.8):
            raise RuntimeError(f"報價日期 {qd}，只取得 {len(q)} 檔（均量比範圍 {got}/{len(uni)}）")
        D2 = qd if test else D
        m = 270 if test else minutes(tq.time())
        try:
            calibrate()
        except Exception:  # noqa: BLE001
            traceback.print_exc()
        cv, cinfo = curve()
        vrows, fr = vol_rank(ad, uni, q, m, cv)
        wh = {"off": True}   # 盤中權證熱度已取消（使用者只看盤後權證籌碼）
        try:
            abn = abnmod.abnormal(ad, uni, q, frac_at(m, cv))
        except Exception:  # noqa: BLE001
            traceback.print_exc()
            abn = None
        try:
            dsp = disp_track(sess, D2, ad, q)
        except Exception:  # noqa: BLE001
            traceback.print_exc()
            dsp = None
        hm = tq.strftime("%H:%M")
        label = "收盤" if m >= 270 else "盤中"
        # 今天盤中 K 棒（給彙整頁個股 K 線）：{代號: [開, 高, 低, 現價, 累計量(張)]}
        kq = {}
        for c in names:
            x = q.get(c)
            if x and x["z"] and x["v"]:
                o, h, lo = x.get("o") or x["z"], x.get("h") or x["z"], x.get("l") or x["z"]
                kq[c] = [round(o, 2), round(max(h, x["z"]), 2), round(min(lo, x["z"]), 2), round(x["z"], 2), round(x["v"])]
        # 盤中異動：今天前幾次已出現過的股票 → 這次新出現的（給手機通知用）
        seen = {"up": [], "dn": []}
        try:
            old = json.loads((OUT / "latest.json").read_text("utf-8")) if not test else {}
            if old.get("date") == D2:
                for k in ("up", "dn"):
                    seen[k] = sorted(set((old.get("abn_seen") or {}).get(k, [])) |
                                     {r["code"] for r in ((old.get("abn") or {}).get(k) or [])})
        except Exception:  # noqa: BLE001
            pass
        try:
            old2 = json.loads((OUT / "latest.json").read_text("utf-8")) if not test else {}
        except Exception:  # noqa: BLE001
            old2 = {}
        vrank, vseen, valert = vol_alerts(vrows, old2, D2)
        t5seen, t5new = top5_new(vrows, vrank, old2, D2)
        # 盤中異動當日累積：今天出現過的股票都保留在表上（不再符合的標 now=False，價格更新成最新）
        try:
            abn = abn_keep(abn, old2 if old2.get("date") == D2 else {}, q, hm, uni)
        except Exception:  # noqa: BLE001
            traceback.print_exc()
        abn_new = {k: [dict(code=r["code"], name=r["name"], pct=r["pct"], x10=r["x10"])
                       for r in ((abn or {}).get(k) or []) if r["code"] not in seen[k]] for k in ("up", "dn")}
        res = dict(date=D2, time=hm, label=label, frac=fr, minutes=m,
                   curve_days=(cinfo or {}).get("days", 0), vol=vrows, warrant=wh, kq=kq, disp=dsp, abn=abn, abn_seen=seen, abn_new=abn_new,
                   vol_rank=vrank, vol_seen=vseen, vol_alert=valert, top5_seen=t5seen, top5_new=t5new)
        (OUT / ("test.json" if test else "latest.json")).write_text(
            json.dumps(res, ensure_ascii=False, separators=(",", ":")), "utf-8")
        if not test:  # 量能曲線校正用快照
            SNAP.mkdir(parents=True, exist_ok=True)
            sp = SNAP / f"{D}.json"
            snap = json.loads(sp.read_text("utf-8")) if sp.exists() else {}
            snap[tq.strftime("%H%M")] = {c: round(q[c]["v"]) for c in uni if c in q and q[c]["v"]}
            sp.write_text(json.dumps(snap, separators=(",", ":")), "utf-8")
            for p in sorted(SNAP.glob("2*.json"))[:-30]:
                p.unlink()
            # 盤中高低價快照（模擬交易：盤中下的單只用「下單後」的價格判斷當天有沒有成交）
            hd = SNAP / "hl"
            hd.mkdir(parents=True, exist_ok=True)
            hp = hd / f"{D}.json"
            hl = json.loads(hp.read_text("utf-8")) if hp.exists() else {}
            hl[tq.strftime("%H%M")] = {c: v[1:4] for c, v in kq.items()}
            hp.write_text(json.dumps(hl, separators=(",", ":")), "utf-8")
            for p in sorted(hd.glob("2*.json"))[:-7]:
                p.unlink()
        status = (f"OK {D2} {hm} {label}：均量比 {len(vrows)} 檔（已完成比例 {fr:.0%}）、"
                  f"處置股 {len(dsp or [])} 檔、"
                  f"異動 漲 {len((abn or {}).get('up') or [])} 跌 {len((abn or {}).get('dn') or [])}")
        if m >= 270:
            bs = ""
            try:
                bs = boll_close(D2, ad, q, names, hm) if not test else "測試略過"
            except Exception as e:  # noqa: BLE001
                traceback.print_exc()
                bs = f"失敗 {type(e).__name__}: {e}"[:120]
            status += f"、布林位置 {bs}"
            if not test:
                bd = ROOT / "reports" / "boll_live"
                bd.mkdir(parents=True, exist_ok=True)
                (bd / "last_run.txt").write_text(tq.strftime("%Y-%m-%d %H:%M:%S") + "\n" +
                                                 (f"ERROR {bs}" if bs.startswith("失敗") else f"OK {D2} {hm} 收盤即時價：{bs}") + "\n", "utf-8")
    except SystemExit:
        status = f"HOLIDAY {D} 台股休市"
    except Exception as e:  # noqa: BLE001
        traceback.print_exc()
        status = f"ERROR {type(e).__name__}: {e}"[:300]
    (OUT / "last_run.txt").write_text(now.strftime("%Y-%m-%d %H:%M:%S") + "\n" + status + "\n", encoding="utf-8")
    print(status)


if __name__ == "__main__":
    main()
