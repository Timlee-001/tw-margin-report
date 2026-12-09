"""高殖利率股：每週六抓證交所、櫃買中心的「個股殖利率、本益比、股價淨值比」（最近一個交易日），存檔給彙整頁用。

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


def main():
    now = dt.datetime.now(report.TZ)
    OUT.mkdir(parents=True, exist_ok=True)
    DATA.mkdir(parents=True, exist_ok=True)
    msg = "ERROR"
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
            fn = DATA / f"{d:%Y%m%d}.json"
            fn.write_text(json.dumps({"date": f"{d:%Y%m%d}", "rows": list(rows.values())}, ensure_ascii=False), "utf-8")
            for old in sorted(DATA.glob("2*.json"))[:-8]:
                old.unlink()
            msg = f"OK {d:%Y%m%d} 上市 {na} 檔、上櫃 {nb} 檔" + ("（上櫃抓取失敗）" if not nb else "")
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        msg = "ERROR " + traceback.format_exc().strip().splitlines()[-1][:200]
    (OUT / "last_run.txt").write_text(f"{now:%Y-%m-%d %H:%M:%S} 台北時間\n{msg}\n", encoding="utf-8")
    print(msg)


if __name__ == "__main__":
    sys.exit(main())
