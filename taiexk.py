"""加權指數的日 K（開高低收）與 60 分 K，給彙整頁「大盤支撐與壓力」用。
日 K：證交所「發行量加權股價指數歷史資料」，第一次抓約 42 個月，之後只補最近 2 個月。
60 分 K：Yahoo Finance ^TWII，第一次抓約 2 年，之後只補最近 1 個月。
輸出 data/taiex_k.json：{"made","d":[[YYYYMMDD,開,高,低,收]...],"h":[[YYYYMMDDHHMM,開,高,低,收]...]}
紀錄 reports/taiexk/last_run.txt。用法：python taiexk.py [--full]
"""
import datetime as dt
import json
import pathlib
import sys
import time

import requests

from bullbear import get, num, roc_date

TZ = dt.timezone(dt.timedelta(hours=8))
ROOT = pathlib.Path(__file__).resolve().parent
OUT = ROOT / "data" / "taiex_k.json"
LOG = ROOT / "reports" / "taiexk" / "last_run.txt"
KEEP_D, KEEP_H = 900, 2600


def ok(o, h, l, c):
    return None not in (o, h, l, c) and l > 0 and l <= min(o, c) + .01 and h >= max(o, c) - .01


def daily(months):
    t, out = dt.datetime.now(TZ).date(), {}
    for k in range(months):
        y, m = t.year, t.month - k
        while m <= 0:
            y, m = y - 1, m + 12
        j = get(f"https://www.twse.com.tw/rwd/zh/TAIEX/MI_5MINS_HIST?date={y}{m:02d}01&response=json")
        for r in j.get("data") or []:
            v = [num(x) for x in r[1:5]]
            if ok(*v):
                out[roc_date(r[0])] = v
    return out


def yahoo(url):
    last = None
    for i in range(6):   # 常遇到短暫限流，隔一段時間換主機再試
        try:
            r = requests.get(url.replace("query1", f"query{i % 2 + 1}"), headers={"User-Agent": "Mozilla/5.0"}, timeout=30)
            r.raise_for_status()
            return r.json()
        except Exception as e:  # noqa: BLE001
            last = e
            time.sleep(8 * (i + 1))
    raise RuntimeError(last)


def hourly(rng):
    j = yahoo(f"https://query1.finance.yahoo.com/v8/finance/chart/%5ETWII?range={rng}&interval=60m")
    r = j["chart"]["result"][0]
    q, out = r["indicators"]["quote"][0], {}
    for i, ts in enumerate(r.get("timestamp") or []):
        v = [q[k][i] for k in ("open", "high", "low", "close")]
        if ok(*v):
            t = dt.datetime.fromtimestamp(ts, TZ)
            if 9 <= t.hour <= 13:
                out[t.strftime("%Y%m%d%H00")] = [round(x, 2) for x in v]
    return out


def minute(rng):
    """5 分 K 收盤 → {YYYYMMDD: [[開盤後第幾分鐘, 指數]...]}（每根的結束時間；給「當天日盤走勢」迷你線用）"""
    j = yahoo(f"https://query1.finance.yahoo.com/v8/finance/chart/%5ETWII?range={rng}&interval=5m")
    r = j["chart"]["result"][0]
    q, out = r["indicators"]["quote"][0]["close"], {}
    for i, ts in enumerate(r.get("timestamp") or []):
        t = dt.datetime.fromtimestamp(ts, TZ)
        m = t.hour * 60 + t.minute - 540 + 5
        if q[i] and 5 <= m <= 270:
            out.setdefault(t.strftime("%Y%m%d"), []).append([m, round(q[i], 2)])
    return {k: v for k, v in out.items() if len(v) >= 10}


def main():
    try:
        old = json.loads(OUT.read_text("utf-8"))
    except Exception:  # noqa: BLE001
        old = {"d": [], "h": []}
    full = "--full" in sys.argv
    d = {r[0]: r[1:] for r in old["d"]}
    h = {r[0]: r[1:] for r in old["h"]}
    msg = []
    try:
        d.update(daily(42 if full or len(d) < 600 else 2))
    except Exception as e:  # noqa: BLE001
        msg.append(f"日K失敗 {e}")
    try:
        h.update(hourly("730d" if full or len(h) < 1000 else "1mo"))
    except Exception as e:  # noqa: BLE001
        msg.append(f"60分K失敗 {e}")
    mm = old.get("m") or {}
    try:
        for k, v in minute("5d" if len(mm) >= 15 and not full else "60d").items():
            if len(v) >= len(mm.get(k, [])):
                mm[k] = v
    except Exception as e:  # noqa: BLE001
        msg.append(f"5分K失敗 {e}")
    mm = dict(sorted(mm.items())[-30:])
    now = dt.datetime.now(TZ).strftime("%Y-%m-%d %H:%M")
    D = [[k, *v] for k, v in sorted(d.items())][-KEEP_D:]
    H = [[k, *v] for k, v in sorted(h.items())][-KEEP_H:]
    if D or H:
        OUT.write_text('{"made":"%s",\n"d":%s,\n"h":%s,\n"m":%s}\n' % (now, json.dumps(D).replace("], [", "],\n["),
                                                            json.dumps(H).replace("], [", "],\n["),
                                                            json.dumps(mm, separators=(",", ":")).replace(']],"', ']],\n"')), "utf-8")
    LOG.parent.mkdir(parents=True, exist_ok=True)
    LOG.write_text(f"{now}\n{'ERROR ' + '；'.join(msg) if msg else 'OK'} 日K {len(D)} 根（到 {D[-1][0] if D else '—'}）、"
                   f"60分K {len(H)} 根（到 {H[-1][0] if H else '—'}）、5分K {len(mm)} 天（到 {max(mm, default='—')}）\n", "utf-8")
    print(LOG.read_text("utf-8"))


if __name__ == "__main__":
    main()
