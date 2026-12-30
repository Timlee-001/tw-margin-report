"""主力買賣超（前 15 大券商分點）蒐集，給每日盤勢彙整頁「強勢股 → 主力買超」用

資料來源：券商網站「主力進出」頁（MoneyDJ 系統，公開頁面；富邦優先，不能用時自動換元大、凱基等）
  近一日：/z/zc/zco/zco_{代號}.djhtm
  近五日：/z/zc/zco/zco_{代號}_2.djhtm
每頁有「合計買超張數」（前 15 大買超分點合計）與「合計賣超張數」（前 15 大賣超分點合計），
主力買賣超＝合計買超 − 合計賣超。

範圍：最近一份融資 CSV 中，10 日均量 ≥ 1,000 張、收盤 ≥ 10 元的個股（約 500 檔）。
速度：每秒約 1 次請求，避免造成對方網站負擔。
輸出：data/mainforce/YYYYMMDD.json  {"代號": [近1日買, 近1日賣, 近5日買, 近5日賣]}
      reports/mainforce/last_run.txt  第 1 行時間、第 2 行狀態（OK／STALE／ERROR）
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

OUT = ROOT / "data" / "mainforce"
REP = ROOT / "reports" / "mainforce"
# MoneyDJ 系統的券商網站（內容相同）；目前這個不能用時自動換下一個
HOSTS = ["https://fubon-ebrokerdj.fbs.com.tw", "https://jdata.yuanta.com.tw", "https://kgieworld.moneydj.com",
         "https://concords.moneydj.com", "https://newjust.masterlink.com.tw", "https://stock.capital.com.tw"]
_HI = [0]
PATH = "/z/zc/zco/zco_{}{}.djhtm"
H = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120 Safari/537.36"}
TZ = dt.timezone(dt.timedelta(hours=8))
RB = re.compile(r"合計買超張數</td>\s*<td[^>]*>([\d,]+)", re.I)
RS = re.compile(r"合計賣超張數</td>\s*<td[^>]*>([\d,]+)", re.I)
RD = re.compile(r"最後更新日：(\d{4})/(\d{1,2})/(\d{1,2})")


def universe():
    ad = strong.all_dates()
    D = ad[-1]
    i = len(ad) - 1
    w10 = ad[max(0, i - 9):i + 1]
    out = []
    for c, r in strong.day_rows(D).items():
        if r["close"] < strong.PRICE_MIN:
            continue
        v = strong._avgvol(c, w10)
        if v is not None and v >= strong.VOL10:
            out.append(c)
    return sorted(out)


def page(sess, code, suf):
    for k in range(3 + len(HOSTS)):
        try:
            r = sess.get(HOSTS[_HI[0]] + PATH.format(code, suf), headers=H, timeout=15)
            if r.status_code in (403, 404, 410) and _HI[0] < len(HOSTS) - 1:   # 這個網站不能用了：換下一個
                print("換網站：", HOSTS[_HI[0]], r.status_code, flush=True)
                _HI[0] += 1
                continue
            if r.status_code == 200:
                t = r.text
                b, s, d = RB.search(t), RS.search(t), RD.search(t)
                day = f"{int(d.group(1)):04d}{int(d.group(2)):02d}{int(d.group(3)):02d}" if d else None
                if b and s:
                    return int(b.group(1).replace(",", "")), int(s.group(1).replace(",", "")), day
                return None, None, day
        except Exception:  # noqa: BLE001
            pass
        time.sleep(3 * (k % 3 + 1))
    return None, None, None


def status(line):
    REP.mkdir(parents=True, exist_ok=True)
    now = dt.datetime.now(TZ)
    (REP / "last_run.txt").write_text(f"{now:%Y-%m-%d %H:%M:%S}\n{line}\n", "utf-8")
    print(line)


def main():
    want = dt.datetime.now(TZ).strftime("%Y%m%d")
    codes = universe()
    sess = requests.Session()
    # 先確認網站資料已經是今天
    _, _, day = page(sess, "2330", "")
    if day != want and "--any" not in sys.argv:
        status(f"STALE 網站最後更新日 {day}，不是今天 {want}（休市或尚未更新）")
        return
    want = day
    res, bad = {}, 0
    t0 = time.time()
    LIMIT = 70 * 60   # 網站變慢時最多抓 70 分鐘，時間到就先存已抓到的（workflow 上限 90 分鐘）
    for n, c in enumerate(codes):
        if time.time() - t0 > LIMIT:
            print(f"時間到，先存 {len(res)}/{len(codes)} 檔", flush=True)
            break
        b1, s1, d1 = page(sess, c, "")
        time.sleep(0.6)
        b5, s5, _ = page(sess, c, "_2")
        time.sleep(0.6)
        if b1 is None or d1 != want:
            bad += 1
            continue
        res[c] = [b1, s1, b5, s5]
        if n % 50 == 0:
            print(f"{n}/{len(codes)}  {time.time() - t0:.0f} 秒", flush=True)
    if len(res) < len(codes) * 0.5:
        status(f"ERROR 只抓到 {len(res)}/{len(codes)} 檔")
        sys.exit(1)
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / f"{want}.json").write_text(json.dumps(res, separators=(",", ":")), "utf-8")
    for p in sorted(OUT.glob("2*.json"))[:-10]:  # 只留最近 10 天
        p.unlink()
    status(f"OK {want} {len(res)}/{len(codes)} 檔")


if __name__ == "__main__":
    main()
