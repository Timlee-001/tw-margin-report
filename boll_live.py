"""盤中／收盤後即時「布林位置」（每日盤勢彙整頁 → 強勢股 → 布林位置）

由 Claude 排程在交易日 12:00、13:35 寫入 boll_trigger/run.txt 觸發。
用證交所即時報價（mis.twse.com.tw）把「今天到目前為止」的價格接在歷史日線（data/margin/*.csv）後面，
算出布林位置四類，存到 reports/boll_live/latest.json。晚上 21:35 有正式收盤資料後，彙整頁改用正式結果。

reports/boll_live/last_run.txt：第 1 行執行時間（台北），第 2 行 OK / HOLIDAY / ERROR 與說明。
"""
import datetime as dt
import json
import pathlib
import sys
import time
import traceback

import requests

ROOT = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "dashboard"))
import boll  # noqa: E402
import strong  # noqa: E402
sys.path.insert(0, str(ROOT))
import news  # noqa: E402  （共用證交所休市日判斷）

TZ = dt.timezone(dt.timedelta(hours=8))
OUT = ROOT / "reports" / "boll_live"
UA = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
                    "(KHTML, like Gecko) Chrome/120.0 Safari/537.36",
      "Referer": "https://mis.twse.com.tw/stock/index.jsp"}
API = "https://mis.twse.com.tw/stock/api/getStockInfo.jsp?ex_ch={}&json=1&delay=0&_={}"


def f(x):
    try:
        v = float(x)
        return v if v > 0 else None
    except (TypeError, ValueError):
        return None


def fetch(universe):
    """universe: {代號: (名稱, 市場)}；回傳 ({代號: 報價}, 資料日期)"""
    s = requests.Session()
    s.headers.update(UA)
    s.get("https://mis.twse.com.tw/stock/index.jsp", timeout=30)
    codes = sorted(universe)
    out, dates = {}, {}
    for i in range(0, len(codes), 50):
        chunk = codes[i:i + 50]
        ex = "|".join(f"{'otc' if universe[c][1] == '櫃' else 'tse'}_{c}.tw" for c in chunk)
        for k in range(3):
            try:
                j = s.get(API.format(ex, int(time.time() * 1000)), timeout=30).json()
                break
            except Exception:
                if k == 2:
                    raise
                time.sleep(2)
        for m in j.get("msgArray", []):
            c = m.get("c")
            y = f(m.get("y"))
            z = f(m.get("z")) or f((m.get("trade") or {}).get("z")) or f(m.get("pz"))
            h, l = f(m.get("h")), f(m.get("l"))
            v = f(m.get("v")) or 0
            if c not in universe or not z or not y:
                continue
            h, l = max(h or z, z), min(l or z, z)
            out[c] = dict(name=universe[c][0], mkt=universe[c][1], close=z, diff=round(z - y, 4), vol=v, h=h, l=l)
            dates[m.get("d")] = dates.get(m.get("d"), 0) + 1
        time.sleep(0.4)
    d = max(dates, key=dates.get) if dates else None
    return out, d


def main():
    now = dt.datetime.now(TZ)
    D = now.strftime("%Y%m%d")
    OUT.mkdir(parents=True, exist_ok=True)
    status = "ERROR"
    try:
        ad = strong.all_dates()
        last = ad[-1]
        uni = {c: (r["name"], r["mkt"]) for c, r in strong.day_rows(last).items()}
        if "--test" not in sys.argv and not news.is_trading(now.date()):
            raise SystemExit
        live, qd = fetch(uni)
        test = "--test" in sys.argv
        if not test and not news.is_trading(now.date()):
            status = f"HOLIDAY {D} 台股休市"
        elif qd != D or len(live) < 300:
            status = f"ERROR 報價日期 {qd}，只取得 {len(live)} 檔"
        else:
            if D in ad:
                ad = [x for x in ad if x < D]
            g = boll.groups(D, ad=ad, live=live)
            if g is None:
                raise RuntimeError("歷史資料不足")
            label = "盤中暫定" if now.hour * 60 + now.minute < 13 * 60 + 31 else "收盤即時價"
            g["asof"] = {"date": D, "time": now.strftime("%H:%M"), "label": label}
            (OUT / ("test.json" if test else "latest.json")).write_text(json.dumps({"date": D, "time": now.strftime("%H:%M"), "label": label, "groups": g},
                                                         ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
            status = f"OK {D} {now.strftime('%H:%M')} {label}：" + "、".join(f"{k}{v}" for k, v in g["n"].items()) + f"（報價 {len(live)} 檔）"
    except SystemExit:
        status = f"HOLIDAY {D} 台股休市"
    except Exception as e:
        traceback.print_exc()
        status = f"ERROR {type(e).__name__}: {e}"[:300]
    (OUT / "last_run.txt").write_text(now.strftime("%Y-%m-%d %H:%M:%S") + "\n" + status + "\n", encoding="utf-8")
    print(status)


if __name__ == "__main__":
    main()
