"""高殖利率股：每週六抓證交所、櫃買中心的「個股殖利率、本益比、股價淨值比」（最近一個交易日），存檔給彙整頁用。
另外補上「穩健」「穩健＋成長」篩選要用的資料（任一項抓不到不影響基本資料，狀態寫在 last_run.txt 第 3 行起）：
  hist  各股利年度的殖利率：過去 5 個年底最後交易日的交易所公布值（data/yield/hist.json，年底資料只抓一次）＋這次的值
  eps / eps0  近四季 EPS 與一年前的近四季 EPS：收盤價 ÷ 交易所公布的本益比（虧損時交易所不公布本益比 → None）
  rev / rev0  最近 3 個月營收合計與去年同 3 個月合計（千元，公開資訊觀測站每月營收彙總）；revm＝最後一個月份
  y     殖利率（只算現金股利，並換算成發完股票股利後的股數）；y0＝交易所公布的原始值；free＝今年每股配發的股票股利倍數（1.2＝每股多 0.2 股）
        證交所、櫃買中心公布的殖利率都把股票股利算進去（每配 1 股算 10 元），也沒有因為後來除權而調整，所以要自己拆開、換算
  sh0   一年前的發行張數（判斷面額變更，換算一年前的 EPS 用）
  ind   產業別（同上，每月營收彙總表）

由 Claude 排程每週六寫入 yield_trigger/run.txt 觸發（也可手動執行）。
寫入：data/yield/YYYYMMDD.json（YYYYMMDD＝資料日期）
狀態：reports/yield/last_run.txt（第 2 行 OK／ERROR）
"""
import datetime as dt
import json
import re
import sys
import traceback

import report

OUT = report.ROOT / "reports" / "yield"
DATA = report.ROOT / "data" / "yield"
STOCK = re.compile(r"^[1-9]\d{3}$")


def num(s):
    try:
        v = float(str(s).replace(",", "").strip())
        return v if v == v else None
    except Exception:  # noqa: BLE001
        return None


def twse(d):
    j = report.get(f"https://www.twse.com.tw/rwd/zh/afterTrading/BWIBBU_d?date={d:%Y%m%d}&selectType=ALL&response=json")
    if j.get("stat") != "OK" or not j.get("data"):
        return None
    F = [re.sub(r"<[^>]+>", "", f).strip() for f in j["fields"]]
    ix = lambda *ks: next((F.index(k) for k in ks if k in F), None)  # noqa: E731
    ic, inm, iy, iyr, ipe, ipb = ix("證券代號"), ix("證券名稱"), ix("殖利率(%)"), ix("股利年度"), ix("本益比"), ix("股價淨值比")
    out = {}
    for r in j["data"]:
        c = str(r[ic]).strip()
        if STOCK.match(c):
            out[c] = dict(code=c, name=str(r[inm]).strip(), mkt="市", y=num(r[iy]),
                          yr=str(r[iyr]).strip() if iyr is not None else "", pe=num(r[ipe]), pb=num(r[ipb]))
    return out


def tpex(d):
    roc = f"{d.year - 1911}/{d:%m/%d}"
    for url in (f"https://www.tpex.org.tw/www/zh-tw/afterTrading/peQryDate?date={d:%Y/%m/%d}&response=json",
                f"https://www.tpex.org.tw/web/stock/aftertrading/peratio_analysis/pera_result.php?l=zh-tw&o=json&d={roc}"):
        try:
            j = report.get(url)
        except Exception:  # noqa: BLE001
            continue
        if j.get("tables"):
            t = j["tables"][0]
            F, rows = [str(f).strip() for f in t.get("fields", [])], t.get("data") or []
        else:
            F = [str(f).strip() for f in j.get("fields", [])] or ["股票代號", "名稱", "本益比", "每股股利", "股利年度", "殖利率(%)", "股價淨值比"]
            rows = j.get("aaData") or j.get("data") or []
        if not rows:
            continue
        ix = lambda *ks: next((F.index(k) for k in ks if k in F), None)  # noqa: E731
        ic, inm, iy, iyr, ipe, ipb = ix("股票代號", "代號"), ix("名稱", "公司名稱"), ix("殖利率(%)", "殖利率"), ix("股利年度"), ix("本益比"), ix("股價淨值比")
        out = {}
        for r in rows:
            c = str(r[ic]).strip()
            if STOCK.match(c):
                out[c] = dict(code=c, name=str(r[inm]).strip(), mkt="櫃", y=num(r[iy]),
                              yr=str(r[iyr]).strip() if iyr is not None else "", pe=num(r[ipe]), pb=num(r[ipb]))
        if out:
            return out
    return None


def snap(d, back=10):
    """d 當天或往前最近一個交易日的上市＋上櫃殖利率資料：(日期, {代號: row})"""
    for _ in range(back):
        if d.weekday() < 5:
            a = twse(d)
            if a:
                b = tpex(d)
                if not b:
                    raise RuntimeError(f"{d} 上櫃資料抓取失敗")
                return d, {**a, **b}
        d -= dt.timedelta(days=1)
    raise RuntimeError(f"{d} 附近沒有資料")


def closes(d):
    """某交易日收盤價 {代號: 收盤}"""
    q = report.fetch_quotes(d)
    if not q:
        raise RuntimeError(f"{d} 沒有行情")
    return {k: v["close"] for k, v in q.items() if v["close"] == v["close"]}


def otc_ex(y, end=None):
    """上櫃某年除權息事件 {代號: [[日期, 除權息前收盤, 每股現金股利, 每股無償配股（股）], ...]}"""
    e = end or dt.date(y, 12, 31)
    j = report.get(f"https://www.tpex.org.tw/www/zh-tw/bulletin/exDailyQ?startDate={y}/01/01&endDate={e:%Y/%m/%d}&response=json")
    out = {}
    for t in j.get("tables") or []:
        F = [re.sub(r"<[^>]+>|\s", "", str(f)) for f in t.get("fields") or []]
        if not t.get("data"):
            continue
        i1 = next(i for i, f in enumerate(F) if f.startswith("現金股利"))
        i2 = next(i for i, f in enumerate(F) if "無償配股" in f)
        for r in t["data"]:
            c = str(r[1]).strip()
            if STOCK.match(c):
                q = [int(v) for v in re.findall(r"\d+", str(r[0]))]
                out.setdefault(c, []).append([f"{q[0] + (1911 if q[0] < 1911 else 0)}{q[1]:02d}{q[2]:02d}", num(r[3]), num(r[i1]) or 0,
                                              (num(r[i2]) or 0) / 1000])
    if len(out) < 100 and (end is None or end.month > 8):
        raise RuntimeError(f"上櫃 {y} 除權息只有 {len(out)} 檔")
    return {c: sorted(v) for c, v in out.items()}


def tse_ex(y, end=None):
    """上市某年除權息事件 {代號: [[日期, 除權息前收盤, 參考價, 權/息], ...]}"""
    e = end or dt.date(y, 12, 31)
    a, out = dt.date(y, 1, 1), {}
    while a <= e:
        b = min(a + dt.timedelta(days=89), e)
        j = report.get(f"https://www.twse.com.tw/rwd/zh/exRight/TWT49U?startDate={a:%Y%m%d}&endDate={b:%Y%m%d}&response=json")
        for r in j.get("data") or []:
            c = str(r[1]).strip()
            pc, ref = num(r[3]), num(r[4])
            if STOCK.match(c) and pc and ref:
                q = [int(v) for v in re.findall(r"\d+", str(r[0]))]
                out.setdefault(c, []).append([f"{q[0] + 1911}{q[1]:02d}{q[2]:02d}", pc, ref, str(r[6]).strip()])
        a = b + dt.timedelta(days=1)
    if len(out) < 100 and (end is None or end.month > 8):
        raise RuntimeError(f"上市 {y} 除權息只有 {len(out)} 檔")
    return {c: sorted(v) for c, v in out.items()}


def jump(J, day, s):
    """除權後 80 天內、跟推算配股倍數 1＋s 最接近的發行張數增加倍數；差太多回傳 None"""
    e = dt.datetime.strptime(day, "%Y%m%d").date()
    K = [k for jd, k in J if 0 <= (dt.datetime.strptime(jd, "%Y%m%d").date() - e).days <= 80]
    k = min(K, key=lambda v: abs(v - 1 - s), default=None)
    return k if k and abs(k - 1 - s) <= max(0.004, 0.12 * s) else None


def split(E, D, J=None):
    """把上市一年的除權息事件拆成 [(日期, 除權息前收盤, 每股現金, 每股配股)]；D＝交易所公布的每股股利合計（現金＋股票，1 股算 10 元）
    同一天又除權又除息：現金＋10×配股＝剩下的股利，且 (前收盤−現金)÷(1＋配股)＝參考價，兩式解出。解不出來回傳 None
    J＝[(日期, 發行張數增加倍數)]：有給的話，配股要跟實際增加的股數對得上（用來分辨現金增資）"""
    out, rest, mix = [], D, []
    for day, pc, ref, k in E:
        if "權" not in k:
            out.append((day, pc, pc - ref, 0.0))
            rest -= pc - ref
        elif "息" not in k:
            s = pc / ref - 1
            if 0 < s and 10 * s <= D * 1.05 + 0.1 and (J is None or jump(J, day, s)):   # 大於公布股利、或股數對不上的是現金增資，不算配股
                out.append((day, pc, 0.0, s))
                rest -= 10 * s
        else:
            mix.append((day, pc, ref))
    if len(mix) > 1:
        return None
    if mix:
        day, pc, ref = mix[0]
        if abs(ref - 10) < 1.5:
            return None
        s = (pc - rest - ref) / (ref - 10)
        c = rest - 10 * s
        if rest <= 0 or s < -0.003 or c < -0.06 - 0.01 * D:
            return None
        k = jump(J or [], day, max(s, 0.0))
        if k and -0.05 <= pc - ref * k <= D:
            s, c = k - 1, pc - ref * k
        out.append((day, pc, max(c, 0.0), max(s, 0.0)))
    return sorted(out)


def shares_hist():
    """data/margin 每天的發行張數與收盤 → {代號: [(日期, 發行張數, 收盤)]}"""
    import csv
    out = {}
    for f in sorted((report.ROOT / "data" / "margin").glob("2*.csv"))[-250:]:
        with open(f, encoding="utf-8-sig") as fh:
            for r in csv.DictReader(fh):
                s = num(r.get("發行張數"))
                if s:
                    out.setdefault(r["代號"], []).append((f.stem, s, num(r.get("收盤"))))
    return out


def fix_yield(rows, d):
    """把殖利率換算成「只算現金股利、以現在股數計」，並記下今年的股票股利倍數 free"""
    p = closes(d)
    ev, tv = otc_ex(d.year, d), tse_ex(d.year, d)
    S = shares_hist()
    n, back = 0, []
    for c, x in rows.items():
        x["y0"], x["free"] = x["y"], 1.0
        if not x["y"] or not p.get(c):
            continue
        D = x["y"] * p[c] / 100
        if x["mkt"] == "櫃":
            E = [(e[0], e[1], e[2], e[3]) for e in ev.get(c) or []]
        else:
            t = tv.get(c) or []
            if not any("權" in e[3] for e in t):
                continue
            q = S.get(c) or []
            J = [(b[0], b[1] / a[1]) for a, b in zip(q, q[1:]) if b[1] / a[1] > 1.003]
            E = split(t, D, J)
            if E is None:       # 解不出來：用除權後增加的發行張數推算配股
                back.append(c)
                e0 = next(e for e in t if "權" in e[3])
                q = [v for v in S.get(c) or [] if v[0] >= e0[0]]
                k = max([b[1] / a[1] for a, b in zip(q, q[1:])], default=1.0)
                k = k if k >= 1.015 else 1.0
                E = [(e0[0], e0[1], max(D - 10 * (k - 1), 0.0), k - 1)]
        if any(e[3] > 0.0005 for e in E):
            cash = 0.0
            for _, _, a, s in E:        # 由舊到新：先前領的現金換算成配股後的股數
                cash = (cash + a) / (1 + s)
                x["free"] *= 1 + s
            x["y"], x["free"] = min(round(cash / p[c] * 100, 2), x["y0"]), round(x["free"], 4)
            n += 1
    return f"已換算股票股利 {n} 檔" + (f"（{len(back)} 檔用發行張數推算：{'、'.join(back[:12])}）" if back else "")


def shares_at(d):
    """某交易日發行張數 {代號: 張}"""
    q = report.get(f"https://www.twse.com.tw/rwd/zh/fund/MI_QFIIS?date={d:%Y%m%d}&selectType=ALLBUT0999&response=json")
    out = {r[0].strip(): num(r[3]) for r in (q.get("data") or q["tables"][0]["data"])}
    o = report.get(f"https://www.tpex.org.tw/www/zh-tw/afterTrading/otc?date={d:%Y/%m/%d}&type=EW&response=json")["tables"][0]
    i = report.idx(o["fields"], "發行股數")
    out.update({r[0].strip(): num(r[i]) for r in o["data"]})
    return {c: v / 1000 for c, v in out.items() if v}


def add_hist(rows, d):
    """hist＝[[股利年度, 殖利率], ...] 新到舊：這次＋過去 5 個年底；有配股票的年度改用「現金股利 ÷ 除息前股價」"""
    fn = DATA / "hist.json"
    H = json.loads(fn.read_text("utf-8")) if fn.exists() else {}
    want = [str(y) for y in range(d.year - 1, d.year - 6, -1)]
    for y in want:
        if y not in H:
            dd, r = snap(dt.date(int(y), 12, 31))
            ev, tv, py = otc_ex(int(y)), tse_ex(int(y)), closes(dd)
            for c, x in r.items():
                E = ev.get(c) or []
                if x["mkt"] == "櫃" and any(e[3] > 0 for e in E):
                    x["y"] = round(sum(e[2] / e[1] * 100 for e in E if e[1]), 2)
                t = tv.get(c) or []
                if x["mkt"] == "市" and x["y"] and py.get(c) and any("權" in e[3] for e in t):
                    q = split(t, x["y"] * py[c] / 100)
                    if q is not None and any(e[3] > 0.0005 for e in q):
                        x["y"] = round(sum(e[2] / e[1] * 100 for e in q), 2)
            H[y] = {"date": f"{dd:%Y%m%d}", "rows": {c: [x["yr"], x["y"]] for c, x in r.items()}}
            fn.write_text(json.dumps(H, ensure_ascii=False, separators=(",", ":")), "utf-8")
    for y in list(H):
        if y not in want:
            del H[y]
    fn.write_text(json.dumps(H, ensure_ascii=False, separators=(",", ":")), "utf-8")
    for c, x in rows.items():
        got = {}
        for yr, y in [[x["yr"], x["y"]]] + [H[k]["rows"][c] for k in want if c in H[k]["rows"]]:
            if yr and str(yr).isdigit():
                got.setdefault(int(yr), y or 0)
        x["hist"] = [[k, got[k]] for k in sorted(got, reverse=True)]
    return "過去年底 " + "、".join(H[k]["date"] for k in want)


def add_eps(rows, d):
    d0 = d.replace(year=d.year - 1) if not (d.month == 2 and d.day == 29) else dt.date(d.year - 1, 2, 28)
    d0, r0 = snap(d0)
    p1, p0, s0 = closes(d), closes(d0), shares_at(d0)
    n = 0
    for c, x in rows.items():
        o = r0.get(c)
        x["eps"] = round(p1[c] / x["pe"], 2) if x.get("pe") and p1.get(c) else None
        x["eps0"] = round(p0[c] / o["pe"], 2) if o and o.get("pe") and p0.get(c) else None
        x["sh0"] = round(s0[c]) if s0.get(c) else None
        x["had0"] = bool(o)      # 一年前有資料（有資料但沒有本益比＝當時虧損）
        n += x["eps"] is not None and x["eps0"] is not None
    return f"一年前 {d0:%Y%m%d}、兩期都有 EPS {n} 檔"


def rev_month(mk, y, m):
    """公開資訊觀測站每月營收彙總 {代號: (當月營收, 去年當月營收, 產業別)}"""
    import csv
    import io

    import requests
    last = None
    for host in ("mopsov.twse.com.tw", "mops.twse.com.tw"):
        try:
            r = requests.get(f"https://{host}/nas/t21/{mk}/t21sc03_{y - 1911}_{m}.csv", headers=report.UA, timeout=40)
            r.raise_for_status()
            R = list(csv.reader(io.StringIO(r.content.decode("utf-8-sig", "replace"))))
            F = [f.strip() for f in R[0]]
            ic, ii = F.index("公司代號"), F.index("產業別")
            i1 = next(i for i, f in enumerate(F) if f.endswith("當月營收") and "去年" not in f)
            i0 = next(i for i, f in enumerate(F) if "去年當月" in f and "增減" not in f)
            out = {r[ic].strip(): (num(r[i1]), num(r[i0]), r[ii].strip()) for r in R[1:] if len(r) > max(i1, i0)}
            if len(out) > 300:
                return out
            last = f"只有 {len(out)} 檔 欄位 {F}"
        except Exception as e:  # noqa: BLE001
            last = repr(e)[:200]
    raise RuntimeError(f"{mk} {y}/{m} 營收抓取失敗：{last}")


def add_rev(rows, d):
    k = d.year * 12 + d.month - 1 - (1 if d.day >= 11 else 2)   # 每月 10 日前公布上月營收
    ms = [((k - i) // 12, (k - i) % 12 + 1) for i in range(3)]
    M = []
    for y, m in ms:
        M.append({**rev_month("sii", y, m), **rev_month("otc", y, m)})
    n = 0
    for c, x in rows.items():
        g = [q.get(c) for q in M]
        x["ind"] = next((v[2] for v in g if v), None)
        ok = all(v and v[0] is not None and v[1] is not None for v in g)
        x["rev"], x["rev0"] = (sum(v[0] for v in g), sum(v[1] for v in g)) if ok else (None, None)
        x["revm"] = f"{ms[0][0]}{ms[0][1]:02d}"
        n += ok
    return f"最近 3 個月到 {ms[0][0]}/{ms[0][1]:02d}、{n} 檔"


def main():
    now = dt.datetime.now(report.TZ)
    OUT.mkdir(parents=True, exist_ok=True)
    DATA.mkdir(parents=True, exist_ok=True)
    msg, notes = "ERROR", []
    try:
        d = now.date()
        got = None
        for _ in range(10):   # 往前找最近一個有資料的交易日
            if d.weekday() < 5:
                a = twse(d)
                if a:
                    b = tpex(d) or {}
                    got = (d, {**a, **b}, len(a), len(b))
                    break
            d -= dt.timedelta(days=1)
        if not got:
            msg = "ERROR 找不到最近 10 天的殖利率資料"
        else:
            d, rows, na, nb = got
            for lab, fnc in (("殖利率換算", fix_yield), ("配息紀錄", add_hist), ("EPS", add_eps), ("營收", add_rev)):
                try:
                    notes.append(f"{lab} OK：{fnc(rows, d)}")
                except Exception as e:  # noqa: BLE001
                    traceback.print_exc()
                    notes.append(f"{lab} 失敗：{e!r}"[:300].replace("\n", " "))
            bad = [x.split(" ")[0] for x in notes if "失敗" in x]
            if bad:       # 缺任何一項都會讓篩選結果不完整：不存檔，頁面保留上一次的資料，排程會重跑並通知
                raise RuntimeError("、".join(bad) + "抓取失敗")
            fn = DATA / f"{d:%Y%m%d}.json"
            fn.write_text(json.dumps({"date": f"{d:%Y%m%d}", "rows": list(rows.values())}, ensure_ascii=False), "utf-8")
            for old in sorted(DATA.glob("2*.json"))[:-8]:
                old.unlink()
            msg = f"OK {d:%Y%m%d} 上市 {na} 檔、上櫃 {nb} 檔" + ("（上櫃抓取失敗）" if not nb else "")
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        msg = "ERROR " + traceback.format_exc().strip().splitlines()[-1][:200]
    (OUT / "last_run.txt").write_text(f"{now:%Y-%m-%d %H:%M:%S} 台北時間\n{msg}\n" + "".join(x + "\n" for x in notes), encoding="utf-8")
    print(msg)


if __name__ == "__main__":
    sys.exit(main())
