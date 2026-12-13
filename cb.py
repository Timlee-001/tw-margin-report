"""可轉換公司債（CB）發行資料：櫃買中心「轉(交)換債發行資料下載」
每天收盤後跟著其他報表一起跑（afternoon.yml、report.yml），輸出 data/cb/issues.json：
只留還在流通（餘額 > 0、未到期）、公開發行並掛牌、標的為上市櫃股票的 CB。
轉換價是「發行時轉換價格」（資料來源沒有後續除權息調整後的轉換價）。
用法：python cb.py
"""
import csv
import datetime as dt
import io
import json
import pathlib
import time

import requests

TZ = dt.timezone(dt.timedelta(hours=8))
ROOT = pathlib.Path(__file__).resolve().parent
OUT = ROOT / "data" / "cb" / "issues.json"
URL = "https://www.tpex.org.tw/storage/bond_publish/ISSBD5_data.csv"
API = "https://www.tpex.org.tw/openapi/v1/bond_ISSBD5_data"
UA = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
                    "(KHTML, like Gecko) Chrome/130.0 Safari/537.36"}


def num(s):
    try:
        return float(str(s).replace(",", "").strip())
    except ValueError:
        return 0.0


def fetch():
    """回傳 [dict]（中文欄名）；先抓 CSV，失敗或不完整就改抓 OpenAPI JSON"""
    last = None
    for i in range(3):
        try:
            r = requests.get(URL, headers=UA, timeout=180)
            r.raise_for_status()
            txt = r.content.decode("utf-8-sig", errors="replace")
            rows = list(csv.DictReader(io.StringIO(txt)))
            if len(rows) >= 100 and "轉換期間起" in rows[0]:
                return rows
            last = f"CSV 只有 {len(rows)} 筆"
        except Exception as e:  # noqa: BLE001
            last = e
        time.sleep(5 * (i + 1))
    # 備援：OpenAPI（英文欄名）→ 轉成中文欄名
    r = requests.get(API, headers={**UA, "Accept": "application/json"}, timeout=180)
    r.raise_for_status()
    m = {"IssuerCode": "機構代碼", "IssuerName": "機構名稱", "BondCode": "債券代碼", "ShortName": "債券簡稱",
         "IssueDate": "發行日期", "MaturityDate": "到期日期", "IssueAmount": "發行總額", "OutstandingAmount": "目前餘額",
         "ListingDate": "掛牌日期", "ListingCountry": "掛牌地點", "OfferingMethod": "募集方式",
         "Conversion/ExchangePriceAtIssuance": "發行時轉換價格", "Conversion/ExchangePeriodStartDate": "轉換期間起",
         "Conversion/ExchangePeriodEndDate": "迄", "PutOptionDate": "賣回權日期", "PutOptionPrice": "賣回權價格"}
    rows = [{m.get(k, k): v for k, v in x.items()} for x in r.json()]
    if len(rows) < 100:
        raise RuntimeError(f"CB 資料不完整（{last}；API {len(rows)} 筆）")
    return rows


MIS = "https://mis.twse.com.tw/stock/api/getStockInfo.jsp?ex_ch={}&json=1&delay=0&_={}"


def cb_quotes(codes):
    """CB 收盤價（證交所基本市況報導網站，CB 在櫃買中心交易：otc_代號.tw）。
    回傳 {債券代號: dict(px, chg, vol, traded)}；當天沒成交時 px 用前一日收盤、traded=False"""
    sess = requests.Session()
    sess.headers.update({**UA, "Referer": "https://mis.twse.com.tw/stock/index.jsp"})
    try:
        sess.get("https://mis.twse.com.tw/stock/index.jsp", timeout=30)
    except Exception:  # noqa: BLE001
        pass
    out = {}
    for i in range(0, len(codes), 80):
        ex = "|".join(f"otc_{c}.tw" for c in codes[i:i + 80])
        j = {}
        for k in range(3):
            try:
                j = sess.get(MIS.format(ex, int(time.time() * 1000)), timeout=30).json()
                break
            except Exception:  # noqa: BLE001
                time.sleep(3)
        for m in j.get("msgArray", []):
            z, y = num(m.get("z")) or num(m.get("pz")), num(m.get("y"))
            px = z or y
            if px:
                out[m.get("c")] = dict(px=px, chg=round((px / y - 1) * 100, 2) if z and y else None,
                                       vol=int(num(m.get("v"))), traded=bool(z), d=m.get("d"))
        time.sleep(0.5)
    return out


def stock_names():
    files = sorted((ROOT / "data" / "margin").glob("2*.csv"))
    out = {}
    for p in files[-3:]:
        for f in csv.reader(open(p, encoding="utf-8-sig")):
            if len(f) > 3 and f[2]:
                out[f[2]] = f[3]
    return out


def main():
    today = dt.datetime.now(TZ).strftime("%Y%m%d")
    rows = fetch()
    names = stock_names()
    keep = []
    for r in rows:
        code = (r.get("機構代碼") or "").strip()
        bal = num(r.get("目前餘額"))
        if bal <= 0 or (r.get("到期日期") or "") <= today or code not in names:
            continue
        if (r.get("掛牌地點") or "").strip() != "1" or (r.get("募集方式") or "").strip() == "8":   # 只要掛牌、公開發行（排除私募）
            continue
        cp = num(r.get("發行時轉換價格"))
        if cp <= 0:
            continue
        keep.append(dict(code=code, name=names[code], bond=(r.get("債券代碼") or "").strip(),
                         short=(r.get("債券簡稱") or "").strip(), conv=cp,
                         start=(r.get("轉換期間起") or "").strip(), end=(r.get("迄") or "").strip(),
                         issue=(r.get("發行日期") or "").strip(), listed=(r.get("掛牌日期") or "").strip(),
                         maturity=(r.get("到期日期") or "").strip(),
                         amount=round(num(r.get("發行總額")) / 1e8, 2), balance=round(bal / 1e8, 2),
                         put=(r.get("賣回權日期") or "").strip()))
    keep.sort(key=lambda x: (x["code"], x["bond"]))
    try:
        q = cb_quotes([x["bond"] for x in keep if x["bond"]])
    except Exception as e:  # noqa: BLE001
        print("CB 價格抓取失敗：", e)
        q = {}
    for x in keep:
        if x["bond"] in q:
            x.update(cbpx=q[x["bond"]]["px"], cbchg=q[x["bond"]]["chg"], cbvol=q[x["bond"]]["vol"],
                     cbtraded=q[x["bond"]]["traded"], cbdate=q[x["bond"]]["d"])
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps({"date": today, "made": dt.datetime.now(TZ).strftime("%Y-%m-%d %H:%M"),
                               "note": "轉換價為發行時轉換價格（未含除權息調整）", "rows": keep},
                              ensure_ascii=False, separators=(",", ":")), "utf-8")
    print(f"CB {len(rows)} 筆 → 流通中、掛牌、標的上市櫃 {len(keep)} 檔（{len({x['code'] for x in keep})} 家），"
          f"取得 CB 價格 {sum(1 for x in keep if x.get('cbpx'))} 檔")


if __name__ == "__main__":
    main()
