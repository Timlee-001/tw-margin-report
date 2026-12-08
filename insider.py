"""內部人持股轉讓事前申報（每日盤勢彙整頁「新聞 → 內部人申報／大股東買賣」）

資料來源（官方 OpenAPI，公開資訊觀測站資料）：
  證交所  https://openapi.twse.com.tw/v1/opendata/t187ap12_L        上市公司每日內部人持股轉讓事前申報表
  櫃買中心 https://www.tpex.org.tw/openapi/v1/mopsfin_t187ap12_O     上櫃公司每日內部人持股轉讓事前申報表
OpenAPI 只提供最近一個出表日，所以每天抓一次存檔：data/insider/YYYYMMDD.json（留 40 天）。
興櫃公司沒有對應的 OpenAPI，不包含。
由盤前新聞（news.yml，早上）與融資日報（report.yml，晚上）兩個工作流程順便執行。
"""
import html
import json
import pathlib
import time

import requests

ROOT = pathlib.Path(__file__).resolve().parent
OUT = ROOT / "data" / "insider"
H = {"User-Agent": "Mozilla/5.0"}
SRC = [("市", "https://openapi.twse.com.tw/v1/opendata/t187ap12_L"),
       ("櫃", "https://www.tpex.org.tw/openapi/v1/mopsfin_t187ap12_O")]


def num(x):
    try:
        return float(str(x).replace(",", "").strip())
    except ValueError:
        return None


def roc(s):
    s = str(s).strip()
    return f"{int(s[:-4]) + 1911:04d}{s[-4:]}" if s.isdigit() and len(s) >= 6 else ""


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


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    days = {}
    for mkt, url in SRC:
        try:
            rows = get(url)
        except Exception as e:  # noqa: BLE001
            print("讀取失敗", mkt, e)
            continue
        for r in rows:
            d = roc(r.get("出表日期") or r.get("Date"))
            if not d:
                continue
            days.setdefault(d, [])
            code = (r.get("公司代號") or r.get("SecuritiesCompanyCode") or "").strip()
            if not code:
                continue
            # 一般交易填在「轉讓股數」；贈與、信託等只填在「預定轉讓總股數」
            sh = num(r.get("預定轉讓方式及股數-轉讓股數")) or ((num(r.get("預定轉讓總股數-自有持股")) or 0)
                                                           + (num(r.get("預定轉讓總股數-保留運用決定權信託股數")) or 0))
            held = (num(r.get("目前持有股數-自有持股")) or 0) + (num(r.get("目前持有股數-保留運用決定權信託股數")) or 0)
            per = (r.get("有效轉讓期間") or "").split("~")
            days[d].append(dict(
                code=code, name=html.unescape(r.get("公司名稱") or r.get("CompanyName") or "").strip(), mkt=mkt,
                role=(r.get("申報人身分") or r.get("申請人身分") or "").strip(), person=html.unescape(r.get("姓名") or "").strip(),
                method=(r.get("預定轉讓方式及股數-轉讓方式") or "").strip(), lots=round(sh / 1000),
                daymax=round((num(r.get("每日於盤中交易最大得轉讓股數")) or 0) / 1000),
                held=round(held / 1000), pct=round(sh / held * 100, 1) if held else None,
                to=html.unescape(r.get("受讓人") or "").strip(),
                start=roc(per[0]) if per and per[0] else "", end=roc(per[1]) if len(per) > 1 else ""))
    for d, rows in days.items():
        p = OUT / f"{d}.json"
        old = json.loads(p.read_text("utf-8")) if p.exists() else []
        key = lambda x: (x["code"], html.unescape(x["person"]), x["method"], x.get("start", ""))  # noqa: E731
        new = {key(x) for x in rows}
        rows = rows + [x for x in old if key(x) not in new]   # 同一筆以最新抓到的為準
        rows.sort(key=lambda x: -x["lots"])
        p.write_text(json.dumps(rows, ensure_ascii=False, separators=(",", ":")), "utf-8")
        print(f"內部人申報轉讓 {d}：{len(rows)} 筆")
    for p in sorted(OUT.glob("2*.json"))[:-40]:
        p.unlink()


if __name__ == "__main__":
    main()
