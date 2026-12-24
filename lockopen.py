"""漲跌停打開：當天鎖住漲停（跌停）後被打開過、最後收盤又鎖回去的股票，用 5 分 K 統計被打開幾次

條件（使用者 2026/12/24 定案）
  1. 正式收盤價＝漲停價（跌停價），當天成交量 ≥ 1,000 張
  2. 鎖住：某根 5 分 K 收在漲停價；當天第一筆就是漲停價也算
  3. 打開：鎖住之後，某根 5 分 K 的最低價低於漲停價（跌停＝最高價高於跌停價）
  4. 次數：連續好幾根都打開只算 1 次；中間至少有一整根都鎖著，之後再打開才算下一次
  一路鎖死沒打開的、收盤沒鎖回去的都不列。同一根 5 分 K 裡快速打開又鎖回好幾次，只能算 1 次。

資料：data/margin/（正式收盤）、data/k5/（有存的熱門股先用），其餘即時抓 Yahoo 5 分 K
輸出：data/lockopen.json  {"made","days":{日期:{"up":{…},"dn":{…}}}}（留 20 個交易日）
      每邊 {"lim":收在漲（跌）停檔數,"liq":其中 ≥1,000 張檔數,"miss":[抓不到 5 分 K 的股票名稱],"list":[…]}
      reports/lockopen/last_run.txt  第 1 行時間、第 2 行狀態（OK／PARTIAL／ERROR）
每次執行會補算最近 5 個交易日裡還沒算、或有股票沒抓到的日子。
用法：python lockopen.py（全部）／python lockopen.py --offline（只用已存的 5 分 K，測試用，不寫檔）
"""
import datetime as dt
import json
import sys
import traceback
from concurrent.futures import ThreadPoolExecutor

import k5daily
import redpack as R

OUT, LOG = R.ROOT / "data" / "lockopen.json", R.ROOT / "reports" / "lockopen" / "last_run.txt"
MIN_VOL, BACK, KEEP, EPS = 1000, 5, 20, .001


def count(bars, L, down=False):
    """bars＝[(HHMM,開,高,低,收)]，L＝漲（跌）停價；沒有鎖住後又打開就回傳 None"""
    far = (lambda b: b[2] > L + EPS) if down else (lambda b: b[3] < L - EPS)     # 這根有成交在漲（跌）停價以外
    at = lambda x: abs(x - L) <= EPS  # noqa: E731
    first, n, k, prev, ext, back = None, 0, 0, False, L, None
    for i, b in enumerate(bars):
        if first is None:
            if i == 0 and at(b[1]):
                first = b[0]                       # 開盤第一筆就鎖住，這一根也要檢查有沒有打開
            elif at(b[4]):
                first = b[0]
                continue
            else:
                continue
        if far(b):
            k += 1
            n += not prev
            prev, back = True, None
            ext = max(ext, b[2]) if down else min(ext, b[3])
        else:
            prev = False
        if n and back is None and at(b[4]):
            back = b[0]                            # 最後一次打開之後，第一根收回漲（跌）停價的 K
    return dict(first=first, n=n, k=k, ext=round(ext, 2), back=back or "1330") if n else None


def targets(D):
    """{"up"/"dn": (收在漲跌停檔數, [成交量夠的代號])}"""
    out = {}
    for key, lim in (("up", R.limit_up), ("dn", R.limit_down)):
        c = [c for c, r in R.daily(D).items() if abs(r["c"] - lim(r["ref"])) <= EPS]
        out[key] = (len(c), [x for x in c if R.daily(D)[x]["vol"] >= MIN_VOL])
    return out


def usable(s, close):
    """5 分 K 要接近收盤才算完整，而且最後價格要和正式收盤對得上"""
    if not s:
        return None
    b = R.bars(s)
    return b if b[-1][0] >= "1300" and abs(b[-1][4] / close - 1) < .11 else None


def main():
    offline = "--offline" in sys.argv
    now = dt.datetime.now(R.TZ)
    J = json.loads(OUT.read_text("utf-8")) if OUT.exists() else dict(days={})
    try:
        todo = [D for D in R.DATES[-BACK:] if D not in J["days"] or any(J["days"][D][k]["miss"] for k in ("up", "dn"))]
        T = {D: targets(D) for D in todo}
        got = {}                                    # {(日期, 代號): bars}
        for D in todo:
            for c in {c for _, cs in T[D].values() for c in cs}:
                b = usable((R.k5(D) or {}).get(c), R.daily(D)[c]["c"])
                if b:
                    got[D, c] = b
        need = sorted({c for D in todo for _, cs in T[D].values() for c in cs if (D, c) not in got})
        print("要另外抓的 5 分 K：", len(need), "檔", flush=True)
        if need and not offline:
            with ThreadPoolExecutor(4) as ex:
                for c, days in zip(need, ex.map(k5daily.fetch, need)):
                    for D in todo:
                        if (D, c) not in got and c in R.daily(D):
                            b = usable(days.get(D), R.daily(D)[c]["c"])
                            if b:
                                got[D, c] = b
        for D in todo:
            day = {}
            for key, (lim, cs) in T[D].items():
                L = []
                for c in cs:
                    r = R.daily(D)[c]
                    x = count(got[D, c], r["c"], key == "dn") if (D, c) in got else None
                    if x:
                        x["ep"] = round((x["ext"] / r["ref"] - 1) * 100, 2)
                        L.append(dict(code=c, name=r["name"], mkt=r["mkt"], close=r["c"],
                                      pct=round((r["c"] / r["ref"] - 1) * 100, 2), vol=round(r["vol"]), **x))
                L.sort(key=lambda x: (-x["n"], -x["k"], -x["vol"]))
                day[key] = dict(lim=lim, liq=len(cs), miss=[R.daily(D)[c]["name"] for c in cs if (D, c) not in got], list=L)
            J["days"][D] = day
            print(D, {k: (v["lim"], v["liq"], len(v["miss"]), len(v["list"])) for k, v in day.items()})
        J["days"] = {D: J["days"][D] for D in sorted(J["days"])[-KEEP:]}
        J["made"] = now.strftime("%Y-%m-%d %H:%M")
        miss = sum(len(J["days"][D][k]["miss"]) for D in todo for k in ("up", "dn"))
        last = J["days"][R.DATES[-1]]
        msg = (f"{'PARTIAL' if miss else 'OK'} {R.DATES[-1]} 漲停打開 {len(last['up']['list'])} 檔、跌停打開 {len(last['dn']['list'])} 檔"
               + (f"；{miss} 檔次沒抓到 5 分 K，下次再補" if miss else ""))
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        msg = "ERROR " + traceback.format_exc().strip().splitlines()[-1][:200]
    print(msg)
    if offline:
        return J
    if not msg.startswith("ERROR"):
        OUT.write_text(json.dumps(J, ensure_ascii=False, indent=0), "utf-8")
    LOG.parent.mkdir(parents=True, exist_ok=True)
    LOG.write_text(f"{now:%Y-%m-%d %H:%M:%S}\n{msg}\n", "utf-8")


if __name__ == "__main__":
    main()
