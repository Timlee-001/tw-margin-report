"""每日盤勢彙整頁的資料檔

把最近 5 個交易日的「爆量上漲股」「融資增幅／減幅排行」「盤前新聞整理」整理成一個 data.json，
給 Claude 網頁（每日盤勢彙整）讀取。只讀 repository 裡已經存好的檔案，不連網。

用法：python dashboard/build.py [輸出路徑，預設 dashboard/data.json]
"""
import csv
import datetime as dt
import json
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
REP = ROOT / "reports"
KEEP = 5
TZ = dt.timezone(dt.timedelta(hours=8))


def r1(x, n=2):
    try:
        x = float(x)
        return round(x, n) if x == x else None
    except (TypeError, ValueError):
        return None


def quotes(D):
    """data/margin/D.csv → {代號: (收盤, 漲跌幅%, 成交張數, 市場)}"""
    p = ROOT / "data" / "margin" / f"{D}.csv"
    out = {}
    if not p.exists():
        return out
    with open(p, encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            try:
                c, chg = float(r["收盤"]), float(str(r["漲跌"]).replace("+", "") or 0)
                out[r["代號"]] = (c, round(chg / (c - chg) * 100, 2) if c - chg else None,
                                  int(float(r["成交張數"] or 0)), r["市場"])
            except (ValueError, KeyError, ZeroDivisionError):
                pass
    return out


def parse_digest(text):
    """digest.md → {range, sections:[{title, groups:[{title, items:[str]}]}]}"""
    rng, secs = "", []
    for line in text.splitlines():
        s = line.strip()
        if not s or s.startswith("# "):
            continue
        if s.startswith("時間範圍"):
            rng = s
        elif s.startswith("## "):
            secs.append({"title": s[3:].strip(), "groups": [{"title": "", "items": []}]})
        elif s.startswith("### ") and secs:
            secs[-1]["groups"].append({"title": s[4:].strip(), "items": []})
        elif secs and (s.startswith(("- ", "* ")) or re.match(r"^\d+[.、]\s*", s)):
            secs[-1]["groups"][-1]["items"].append(re.sub(r"^(?:[-*]|\d+[.、])\s*", "", s))
        elif secs and s not in ("---",):
            secs[-1]["groups"][-1]["items"].append(s)
    for sec in secs:
        sec["groups"] = [g for g in sec["groups"] if g["items"] or g["title"]]
    return {"range": rng, "sections": secs}


def day(D):
    out = {"date": D, "surge": None, "inc": None, "dec": None, "news": None}
    a = REP / D / "analysis.json"
    if a.exists():
        j = json.loads(a.read_text(encoding="utf-8"))
        q = quotes(D)
        out["surge"] = [dict(code=s["code"], name=s["name"], mkt=s.get("mkt", ""), close=r1(s.get("close")),
                             pct=r1(s.get("pct")), vol=round(s.get("vol") or 0), ratio=r1(s.get("ratio"), 1),
                             amt=r1(s.get("amt")), md=s.get("d"), mbal=r1(s.get("bal"), 1), mpct=r1(s.get("mpct")),
                             flags=s.get("flags", [])) for s in j.get("surge", [])]
        vol = (j.get("margin") or {}).get("vol") or {}
        for k in ("inc", "dec"):
            rows = []
            for s in vol.get(k, []):
                c = q.get(s["code"], (None, None, None, ""))
                rows.append(dict(code=s["code"], name=s["name"], mkt=c[3], close=c[0], pct=c[1], vol=c[2],
                                 mbal=r1(s.get("bal"), 1), md=s.get("d"), mpct=r1(s.get("mpct"))))
            out[k] = rows
    n = REP / "news" / D / "digest.md"
    if n.exists():
        out["news"] = parse_digest(n.read_text(encoding="utf-8"))
    return out


def main():
    dest = pathlib.Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "dashboard" / "data.json"
    dates = set()
    for p in REP.glob("2*/analysis.json"):
        dates.add(p.parent.name)
    for p in (REP / "news").glob("2*/digest.md"):
        dates.add(p.parent.name)
    today = dt.datetime.now(TZ).strftime("%Y%m%d")
    dates = sorted(d for d in dates if re.fullmatch(r"\d{8}", d) and d <= today)[-KEEP:]
    days = [day(D) for D in reversed(dates)]
    data = {"updated": dt.datetime.now(TZ).strftime("%Y-%m-%d %H:%M"), "days": days}
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"寫入 {dest}：" + "、".join(
        f"{d['date']}({'融' if d['inc'] is not None else '-'}{'新' if d['news'] else '-'})" for d in days))


if __name__ == "__main__":
    main()
