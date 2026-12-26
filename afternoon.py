"""收盤後先存當天行情（價格、成交量），讓彙整頁下午就能更新；融資欄位留白，晚上 21:35 融資日報會整份覆寫。

由 Claude 排程在交易日約 14:45 寫入 afternoon_trigger/run.txt 觸發。
寫入：data/margin/YYYYMMDD.csv（融資欄位空白）。已經有完整融資資料的檔案不會覆蓋。
狀態：reports/afternoon/last_run.txt（第 2 行 OK／HOLIDAY／NOT_READY／SKIP／ERROR）
"""
import csv
import datetime as dt
import sys
import traceback

import news  # 共用證交所休市日判斷
import report

OUT = report.ROOT / "reports" / "afternoon"


def has_margin(fn):
    try:
        with open(fn, encoding="utf-8-sig") as f:
            return any((r.get("融資餘額") or "").strip() for r in csv.DictReader(f))
    except Exception:  # noqa: BLE001
        return False


def main():
    now = dt.datetime.now(report.TZ)
    d = now.date()
    OUT.mkdir(parents=True, exist_ok=True)
    msg = "ERROR"
    try:
        fn = report.DATA / f"{d:%Y%m%d}.csv"
        if d.weekday() >= 5:
            msg = f"HOLIDAY {d:%Y%m%d} 週末"
        elif not news.is_trading(d):
            msg = f"HOLIDAY {d:%Y%m%d} 台股休市"
        elif fn.exists() and has_margin(fn):
            msg = f"SKIP {d:%Y%m%d} 已有完整融資資料"
        else:
            q = report.fetch_quotes(d)
            if not q:
                msg = (f"NOT_READY {d:%Y%m%d} 收盤行情尚未公布（上市或上櫃）"
                       if now.time() < dt.time(16, 0) else f"HOLIDAY {d:%Y%m%d} 今天沒有開盤")
            else:
                rows = []
                for c, r in q.items():
                    if r["close"] is None or r["close"] != r["close"]:
                        continue
                    ok = lambda v: v is not None and v == v  # noqa: E731
                    diff = r["diff"] if ok(r["diff"]) else 0
                    rows.append(dict(mkt=r["mkt"], code=c, name=r["name"], close=str(r["close"]),
                                     chg=f"{diff:+.2f}", lots=0, vol=round(r["vol"]) if ok(r["vol"]) else 0,
                                     amt=r["amt"] if ok(r["amt"]) else 0, p=None, t=None))
                report.archive(d, rows, q)
                msg = f"OK {d:%Y%m%d} 收盤行情 {len(rows)} 檔（融資晚上補上）"
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        msg = f"ERROR {d:%Y%m%d} " + traceback.format_exc().strip().splitlines()[-1][:200]
    (OUT / "last_run.txt").write_text(f"{now:%Y-%m-%d %H:%M:%S} 台北時間\n{msg}\n", encoding="utf-8")
    print(msg)


if __name__ == "__main__":
    sys.exit(main())
