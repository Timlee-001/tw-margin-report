"""抓指定日期、指定股票的 5 分 K（Yahoo Finance），存成 reports/k5/YYYYMMDD.json。
k5_trigger/run.txt 每行：YYYY-MM-DD 代號 代號 …（Yahoo 只留約 60 天，要早點抓）"""
import datetime as dt, json, os, re, time
import requests

TZ = dt.timezone(dt.timedelta(hours=8))
UA = {"User-Agent": "Mozilla/5.0"}


def fetch(code, day):
    end = dt.datetime.combine(day + dt.timedelta(days=1), dt.time(), TZ)
    start = end - dt.timedelta(days=13)          # 往前多抓幾天，讓 MA20 從開盤就有值
    if day < dt.datetime.now(TZ).date() - dt.timedelta(days=45):
        start = end - dt.timedelta(days=1)
    for suf in ("TW", "TWO"):
        for i in range(3):
            try:
                r = requests.get(f"https://query1.finance.yahoo.com/v8/finance/chart/{code}.{suf}", headers=UA, timeout=20,
                                 params={"interval": "5m", "period1": int(start.timestamp()), "period2": int(end.timestamp())})
                if r.status_code == 404:
                    break
                r.raise_for_status()
                res = r.json()["chart"]["result"][0]
                q = res["indicators"]["quote"][0]
                rows = []
                for k, t in enumerate(res.get("timestamp") or []):
                    v = [q[x][k] for x in ("open", "high", "low", "close")]
                    if None in v:
                        continue
                    d = dt.datetime.fromtimestamp(t, TZ)
                    rows.append((d.date(), d.strftime("%H%M"), [round(x, 2) for x in v], int(q["volume"][k] or 0)))
                bars = [x for x in rows if x[0] == day]
                if bars:
                    prev = [x[2][3] for x in rows if x[0] < day][-19:]
                    return {"src": "Yahoo", "prev": ",".join(f"{x:g}" for x in prev),
                            "bars": "|".join(",".join([h] + [f"{x:g}" for x in v] + [str(vol)]) for _, h, v, vol in bars)}
                break
            except Exception as e:
                print(code, suf, i, e)
                time.sleep(3 * (i + 1))
    return None


def main():
    os.makedirs("reports/k5", exist_ok=True)
    msg, bad = [], False
    for line in open("k5_trigger/run.txt", encoding="utf-8"):
        m = re.match(r"(\d{4}-\d\d-\d\d)((?:\s+[0-9A-Z]{4,6})+)\s*$", line)
        if not m:
            continue
        day = dt.date.fromisoformat(m[1])
        path = f"reports/k5/{day:%Y%m%d}.json"
        out = json.load(open(path, encoding="utf-8")) if os.path.exists(path) else {}
        for code in m[2].split():
            got = fetch(code, day)
            if got:
                out[code] = got
            else:
                bad = True
            msg.append(f"{day} {code} {'%d 根' % len(got['bars'].split('|')) if got else '抓不到'}")
        json.dump(out, open(path, "w", encoding="utf-8"), ensure_ascii=False, indent=0)
    with open("reports/k5/last_run.txt", "w", encoding="utf-8") as f:
        f.write(f"{dt.datetime.now(TZ):%F %T}\n{'ERROR' if bad or not msg else 'OK'} {'；'.join(msg)}\n")


if __name__ == "__main__":
    main()
