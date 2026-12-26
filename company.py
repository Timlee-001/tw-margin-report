"""上市櫃公司基本資料（官方公開資料），給彙整頁「？」公司介紹參考
來源：公開資訊觀測站（產業別、主要經營業務）、產業價值鏈資訊平台（在各產業鏈的位置）
用法：python company.py            補抓還沒有的公司（已抓過的跳過）
      python company.py old 代號,…  補抓曾用公司名稱（核對「早期為…」用）
輸出：data/company/raw.json {代號: {n 簡稱, f 全名, m 市場, ind 產業別, biz 主要經營業務, ic [產業鏈位置]}}
"""
import csv, glob, html, json, pathlib, re, subprocess, sys, time
import requests

OUT = pathlib.Path("data/company"); OUT.mkdir(parents=True, exist_ok=True)
RAW = OUT / "raw.json"
S = requests.Session()
S.headers["User-Agent"] = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130 Safari/537.36"


def save(d, msg):
    RAW.write_text(json.dumps(d, ensure_ascii=False, indent=0, sort_keys=True), "utf-8")
    subprocess.run("git config user.name company-bot; git config user.email actions@users.noreply.github.com; "
                   f"git add data/company && git commit -qm '公司基本資料 {msg}' && (git pull --rebase -q; git push -q)", shell=True)


def chains():
    idx = S.get("https://ic.tpex.org.tw/index.php", timeout=40).content.decode("utf-8", "ignore")
    out = {}
    for ic in dict.fromkeys(re.findall(r"introduce\.php\?ic=(\w+)", idx)):
        try:
            t = S.get(f"https://ic.tpex.org.tw/introduce.php?ic={ic}", timeout=60).content.decode("utf-8", "ignore")
        except Exception as e:
            print("ic", ic, e); continue
        m = re.search(r"產業價值鏈資訊平台\s*(?:>|&gt;)\s*([^<]+?)產業鏈簡介", t); chain = m.group(1).strip() if m else ic
        name = {a: re.sub(r"\(\d+家\)", "", html.unescape(re.sub("<[^>]+>", "", b))).replace("►", "").strip() for a, b in re.findall(r'id="sc_link_(\w+)"[^>]*>(.*?)</div>', t, re.S)}
        for part in re.split(r'(?=<div id="companyList_)', t)[1:]:
            seg = re.search(r'title="([^"]*)"', part).group(1).strip()
            if 'id="sc_company_' in part:
                bl = [(name.get(a, ""), b) for a, b in re.findall(r'<table id="sc_company_(\w+)"[^>]*>(.*?)</table>', part, re.S)]
            else:
                bl = [("", part)]
            for sub, b in bl:
                for c in re.findall(r"stk_code=(\w+)", b):
                    v = "／".join(x for x in (chain, seg, sub) if x)
                    if v not in out.setdefault(c, []): out[c].append(v)
        print("ic", ic, chain, len(name)); time.sleep(1.5)
    return out


def main():
    d = json.loads(RAW.read_text("utf-8")) if RAW.exists() else {}
    rows = list(csv.DictReader(open(sorted(glob.glob("data/margin/*.csv"))[-1], encoding="utf-8-sig")))
    for r in rows:
        d.setdefault(r["代號"], {}).update(n=r["名稱"], m=r["市場"])
    for c, v in chains().items():
        if c in d: d[c]["ic"] = v
    save(d, "產業鏈")
    vol = {r["代號"]: float(r["成交張數"] or 0) for r in rows}
    todo = sorted((c for c in d if "biz" not in d[c]), key=lambda c: -vol.get(c, 0)); bad = 0
    for i, c in enumerate(todo):
        for k in range(3):
            try:
                r = S.post("https://mops.twse.com.tw/mops/api/t05st03", json={"companyId": c}, timeout=30)
                q = r.json()["result"]; g = lambda x: re.sub(r"\s+", " ", str((q.get(x) or {}).get("value") or "")).strip()
                d[c].update(f=g("companyName"), ind=g("industryCategory"), biz=g("mainBusiness")); bad = 0; break
            except Exception as e:
                if k == 2: bad += 1; print("X", c, type(e).__name__, str(e)[:80])
                time.sleep(6 * (k + 1))
        if bad >= 8: print("連續失敗，停止"); break
        time.sleep(0.8)
        if i % 300 == 299: save(d, f"{i + 1}/{len(todo)}"); print(i + 1, flush=True)
    save(d, "完成"); print("有業務", sum(1 for v in d.values() if v.get("biz")), "／", len(d))
    (OUT / "last_run.txt").write_text(f"done {time.time():.0f} 有業務 {sum(1 for v in d.values() if v.get('biz'))}／{len(d)}\n", "utf-8")


def old(codes):
    d = json.loads(RAW.read_text("utf-8"))
    for c in codes:
        try:
            q = S.post("https://mops.twse.com.tw/mops/api/t05st03", json={"companyId": c}, timeout=30).json()["result"]
            d[c]["old"] = [str((q.get(k) or {}).get("value") or "").strip() for k in ("beforeChangeName", "beforeChangeAbbreviation", "note")]
        except Exception as e:
            print("X", c, e)
        time.sleep(0.8)
    save(d, "曾用名稱")


if __name__ == "__main__":
    old(sys.argv[2].split(",")) if sys.argv[1:2] == ["old"] else main()
