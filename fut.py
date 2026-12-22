"""台指夜盤與外資期貨口數（期交所），給彙整頁「盤前 → 多空指數」下方用。每個交易日 07:56 跟著盤前新聞一起跑。
  n[日期]  夜盤（前一交易日 15:00～當天 05:00，歸屬當天）：外資大台、小台、微台 [買進口數, 賣出口數]，px＝台指近月夜盤行情
  d[日期]  日盤結束後外資未平倉淨口數（大台、小台、微台）
輸出 data/fut.json（保留 60 天）、reports/fut/last_run.txt。只用到期交所公開資料。
"""
import csv
import datetime as dt
import html
import io
import json
import pathlib
import re
import time

import requests

TZ = dt.timezone(dt.timedelta(hours=8))
ROOT = pathlib.Path(__file__).resolve().parent
OUT, LOG = ROOT / "data" / "fut.json", ROOT / "reports" / "fut" / "last_run.txt"
BASE = "https://www.taifex.com.tw/cht/3/"
PROD = {"TXF": ("TX", "臺股期貨"), "MXF": ("MTX", "小型臺指期貨"), "TMF": ("TMF", "微型臺指期貨")}


def post(path, data):
    last = None
    for i in range(3):
        try:
            r = requests.post(BASE + path, data=data, headers={"User-Agent": "Mozilla/5.0"}, timeout=30)
            r.raise_for_status()
            time.sleep(1.5)
            try:
                return r.content.decode("utf-8")
            except UnicodeDecodeError:
                return r.content.decode("cp950", "replace")
        except Exception as e:  # noqa: BLE001
            last = e
            time.sleep(5 * (i + 1))
    raise RuntimeError(f"{path} {last}")


def num(s):
    try:
        return float(str(s).replace(",", "").replace("%", "").replace("▲", "").replace("▼", "-").replace("--", "-").strip())
    except ValueError:
        return None


def rows_html(s):
    out = []
    for tr in re.findall(r"(?s)<tr[^>]*>(.*?)</tr>", s):
        out.append([re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", c))).strip()
                    for c in re.findall(r"(?s)<t[dh][^>]*>(.*?)</t[dh]>", tr)])
    return out


def back(fn, a, b):
    """結束日還沒有資料時期交所會回空的，所以從今天往前找到有資料的那一天"""
    d = dt.datetime.strptime(b, "%Y/%m/%d")
    for i in range(12):
        x = (d - dt.timedelta(days=i))
        if x.weekday() < 5:
            r = fn(a, x.strftime("%Y/%m/%d"))
            if r:
                return r
    return {}


def inst_csv(path, a, b):
    """三大法人下載檔 → {日期: {TX: [買, 賣, 未平倉淨額或 None]}}（外資）"""
    out = {}
    for cid, (k, _) in PROD.items():
        t = post(path, {"queryStartDate": a, "queryEndDate": b, "commodityId": cid})
        if "<html" in t[:500].lower():
            return {}
        for r in csv.reader(io.StringIO(t)):
            if len(r) >= 9 and r[2].startswith("外資"):
                out.setdefault(r[0].replace("/", ""), {})[k] = [int(r[3]), int(r[5]), int(r[13]) if len(r) > 13 else None]
    return out


def night_html(day):
    """夜盤外資：網頁表格（早上下載檔還沒放當天資料時用）；頁面日期不是 day 就當成還沒公布"""
    s = post("futContractsDateAh", {"queryType": "1", "goDay": "", "doQuery": "1", "dateaddcnt": "", "queryDate": day, "commodityId": ""})
    y = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", re.sub(r"(?s)<script.*?</script>", "", s))))
    i = y.find("日期" + day)
    if i < 0:
        return {}
    y, out = y[i:], {}
    for k, nm in PROD.values():
        m = re.search(r"(?<!\S)\d+ " + nm + r" 自營商 (?:-?[\d,]+ ){6}投信 (?:-?[\d,]+ ){6}外資(?:及陸資)? ((?:-?[\d,]+ ){6})", y)
        v = [num(x) for x in m.group(1).split()] if m else []
        if v and v[0] - v[2] == v[4]:
            out[k] = [int(v[0]), int(v[2])]
    return out


def px_csv(a, b):
    out = {}
    t = post("futDataDown", {"down_type": "1", "commodity_id": "TX", "commodity_id2": "", "queryStartDate": a, "queryEndDate": b})
    if "<html" in t[:500].lower():
        return out
    for r in csv.reader(io.StringIO(t)):
        if len(r) > 17 and r[1] == "TX" and r[17] == "盤後" and re.fullmatch(r"\d{6}", r[2].strip()):
            v = [num(x) for x in r[3:10]]
            D = r[0].replace("/", "")
            if None not in v and v[6] > out.get(D, {}).get("vol", 0):   # 成交量最大的月份＝近月
                out[D] = dict(m=r[2].strip(), o=v[0], h=v[1], l=v[2], c=v[3], chg=v[4], pct=v[5], vol=int(v[6]))
    return out


def px_html(day):
    s = post("futDailyMarketReport", {"queryType": "2", "marketCode": "1", "MarketCode": "1", "dateaddcnt": "", "commodity_id": "TX",
                                      "commodity_id2": "", "queryDate": day, "commodity_idt": "TX", "commodity_id2t": "", "commodity_id2t2": ""})
    if day not in re.sub(r"<[^>]+>", " ", s[s.find("盤後"):]):
        return {}
    for r in rows_html(s):
        if len(r) >= 9 and r[0] == "TX" and re.fullmatch(r"\d{6}", r[1]):
            v = [num(x) for x in r[2:9]]
            if None not in v[:6] and v[2] <= v[3] <= v[1]:   # 第一個有成交的月份＝近月（網頁有時不列成交量）
                return dict(m=r[1], o=v[0], h=v[1], l=v[2], c=v[3], chg=v[4], pct=v[5], vol=int(v[6]) if v[6] else None)
    return {}


def main():
    now = dt.datetime.now(TZ)
    try:
        J = json.loads(OUT.read_text("utf-8"))
    except Exception:  # noqa: BLE001
        J = {"n": {}, "d": {}}
    f = "%Y/%m/%d"
    a, b = (now - dt.timedelta(days=10 if len(J["n"]) > 15 else 29)).strftime(f), now.strftime(f)
    msg = []

    def step(name, fn):
        try:
            return fn()
        except Exception as e:  # noqa: BLE001
            msg.append(f"{name}：{e}")
            return {}
    for D, v in step("夜盤外資", lambda: back(lambda p, q: inst_csv("futContractsDateAhDown", p, q), a, b)).items():
        J["n"].setdefault(D, {}).update({k: x[:2] for k, x in v.items()})
    for D, v in step("日盤外資", lambda: back(lambda p, q: inst_csv("futContractsDateDown", p, q), a, b)).items():
        J["d"][D] = {k: x[2] for k, x in v.items()}
    for D, v in step("夜盤行情", lambda: back(px_csv, a, b)).items():
        J["n"].setdefault(D, {})["px"] = v
    D, day = now.strftime("%Y%m%d"), now.strftime(f)
    if now.weekday() < 5 and now.hour >= 6:
        for i in range(4):   # 當天夜盤：下載檔沒有就讀網頁；還沒公布就等一下再試
            n = J["n"].get(D, {})
            if len([k for k in n if k != "px"]) < 3:
                v = step("夜盤外資（網頁）", lambda: night_html(day))
                if v:
                    J["n"].setdefault(D, {}).update(v)
            if "px" not in J["n"].get(D, {}):
                v = step("夜盤行情（網頁）", lambda: px_html(day))
                if v:
                    J["n"].setdefault(D, {})["px"] = v
            if len(J["n"].get(D, {})) == 4 or now.hour >= 9:
                break
            time.sleep(40)
    for k in ("n", "d"):
        J[k] = dict(sorted(J[k].items())[-60:])
    J["made"] = now.strftime("%Y-%m-%d %H:%M")
    OUT.write_text(json.dumps(J, ensure_ascii=False, separators=(",", ":")).replace('},"2', '},\n"2'), "utf-8")
    LOG.parent.mkdir(parents=True, exist_ok=True)
    LOG.write_text(f"{J['made']}\n{'ERROR ' + '；'.join(msg) if msg else 'OK'} 夜盤 {len(J['n'])} 天（到 {max(J['n'], default='—')}）、"
                   f"日盤未平倉 {len(J['d'])} 天（到 {max(J['d'], default='—')}）\n", "utf-8")
    print(LOG.read_text("utf-8"))


if __name__ == "__main__":
    import sys
    if "--test" in sys.argv:   # 用過去的日期確認「網頁備援」和下載檔讀到的一樣
        x = sys.argv[-1]
        k = x.replace("/", "")
        t = post("futContractsDateAh", {"queryType": "1", "goDay": "", "doQuery": "1", "dateaddcnt": "", "queryDate": x, "commodityId": ""})
        y = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", re.sub(r"(?s)<script.*?</script>", "", t))))
        dbg = [y[y.find("日期" + x):][:700]]
        r = "\n".join(dbg) + "\n" + f"{night_html(x)}\n{inst_csv('futContractsDateAhDown', x, x).get(k)}\n{px_html(x)}\n{px_csv(x, x).get(k)}\n"
        (ROOT / "reports" / "fut").mkdir(parents=True, exist_ok=True)
        (ROOT / "reports" / "fut" / "test.txt").write_text(r, "utf-8")
    main()
