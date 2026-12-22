"""抓指定日期、指定股票的 5 分 K（Yahoo Finance），存成 reports/k5/YYYYMMDD.json。
k5_trigger/run.txt 每行：YYYY-MM-DD 代號 代號 …，或 HIST 代號 代號 …（抓最近約 58 天）（Yahoo 只留約 60 天，要早點抓）"""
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
                            "bars": "|".join(",".join([h] + [f"{x:g}" for x in v] + [str(vol)]) for _, h, v, vol in bars),
                            **fetch_m1(code, suf, day)}
                break
            except Exception as e:
                print(code, suf, i, e)
                time.sleep(3 * (i + 1))
    return None


def fetch_m1(code, suf, day):
    """當天 1 分鐘收盤價（走勢圖用，Yahoo 約只留 30 天）與昨收；抓不到就回傳空的，網頁會改用 5 分 K 畫。"""
    start = dt.datetime.combine(day, dt.time(), TZ)
    for i in range(3):
        try:
            r = requests.get(f"https://query1.finance.yahoo.com/v8/finance/chart/{code}.{suf}", headers=UA, timeout=20,
                             params={"interval": "1m", "period1": int(start.timestamp()), "period2": int(start.timestamp()) + 86400})
            r.raise_for_status()
            res = r.json()["chart"]["result"][0]
            c = res["indicators"]["quote"][0].get("close") or []
            pts = [f"{dt.datetime.fromtimestamp(t, TZ):%H%M},{round(v, 2):g}" for t, v in zip(res.get("timestamp") or [], c) if v is not None
                   and dt.datetime.fromtimestamp(t, TZ).strftime("%H%M") < "1330"]   # 13:30 那點是抓取當下的最新價，不是當天收盤
            out = {"m1": "|".join(pts)} if len(pts) > 30 else {}
            if res["meta"].get("chartPreviousClose"):
                out["pc"] = round(res["meta"]["chartPreviousClose"], 2)
            return out
        except Exception as e:
            print(code, "1m", i, e)
            time.sleep(3 * (i + 1))
    return {}


def hist(code):
    """最近約 58 天的 5 分 K（算歷史統計用），存成 reports/k5/hist/代號.json：{"src","days":{"YYYYMMDD":"HHMM,開,高,低,收,量|…"}}"""
    now = int(time.time())
    for suf in ("TW", "TWO"):
        for i in range(3):
            try:
                r = requests.get(f"https://query1.finance.yahoo.com/v8/finance/chart/{code}.{suf}", headers=UA, timeout=30,
                                 params={"interval": "5m", "period1": now - 58 * 86400, "period2": now})
                if r.status_code == 404:
                    break
                r.raise_for_status()
                res = r.json()["chart"]["result"][0]
                q, days = res["indicators"]["quote"][0], {}
                for k, t in enumerate(res.get("timestamp") or []):
                    v = [q[x][k] for x in ("open", "high", "low", "close")]
                    if None in v:
                        continue
                    d = dt.datetime.fromtimestamp(t, TZ)
                    days.setdefault(f"{d:%Y%m%d}", []).append(",".join([f"{d:%H%M}"] + [f"{round(x, 2):g}" for x in v] + [str(int(q["volume"][k] or 0))]))
                if days:
                    return {"src": "Yahoo", "days": {d: "|".join(x) for d, x in days.items()}}
                break
            except Exception as e:
                print(code, suf, "hist", i, e)
                time.sleep(3 * (i + 1))
    return None


def histset():
    """k5_trigger/set.txt 裡的代號（空白分隔）全部抓最近約 58 天，壓縮存成 reports/k5/set.json.gz"""
    import gzip
    from concurrent.futures import ThreadPoolExecutor
    codes = open("k5_trigger/set.txt").read().split()
    with ThreadPoolExecutor(4) as ex:
        out = {c: g["days"] for c, g in zip(codes, ex.map(hist, codes)) if g}
    with gzip.open("reports/k5/set.json.gz", "wt", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False)
    return len(out), len(codes)


def main():
    os.makedirs("reports/k5", exist_ok=True)
    msg, bad = [], False
    for line in open("k5_trigger/run.txt", encoding="utf-8"):
        if line.strip() == "HISTSET":
            a, b = histset()
            bad = bad or a < b * 0.9
            msg.append(f"整批歷史 {a}／{b} 檔")
            continue
        h = re.match(r"HIST((?:\s+[0-9A-Z]{4,6})+)\s*$", line)
        if h:
            os.makedirs("reports/k5/hist", exist_ok=True)
            for code in h[1].split():
                got = hist(code)
                if got:
                    json.dump(got, open(f"reports/k5/hist/{code}.json", "w", encoding="utf-8"), ensure_ascii=False, indent=0)
                else:
                    bad = True
                msg.append(f"歷史 {code} {'%d 天' % len(got['days']) if got else '抓不到'}")
            continue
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
            msg.append(f"{day} {code} {'%d 根、走勢 %d 點、昨收 %s' % (len(got['bars'].split('|')), len(got.get('m1', '').split('|')), got.get('pc')) if got else '抓不到'}")
        json.dump(out, open(path, "w", encoding="utf-8"), ensure_ascii=False, indent=0)
    with open("reports/k5/last_run.txt", "w", encoding="utf-8") as f:
        f.write(f"{dt.datetime.now(TZ):%F %T}\n{'ERROR' if bad or not msg else 'OK'} {'；'.join(msg)}\n")


if __name__ == "__main__":
    main()
