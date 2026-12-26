"""上市櫃公司基本資料（產業別、主要經營業務、產業鏈位置），給彙整頁「？」公司介紹用
用法：python company.py probe   只試各來源，把樣本存到 data/company/probe/
"""
import json, pathlib, re, sys, time
import requests

OUT = pathlib.Path("data/company"); OUT.mkdir(parents=True, exist_ok=True)
S = requests.Session()
S.headers["User-Agent"] = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130 Safari/537.36"


def probe():
    p = OUT / "probe"; p.mkdir(exist_ok=True); log = []
    form = {"encodeURIComponent": 1, "step": 1, "firstin": 1, "off": 1, "queryName": "co_id", "inpuType": "co_id", "TYPEK": "all", "co_id": "3051"}
    for name, m, u, kw in [
        ("twse_L.json", "GET", "https://openapi.twse.com.tw/v1/opendata/t187ap03_L", {}),
        ("tpex_O.json", "GET", "https://www.tpex.org.tw/openapi/v1/mopsfin_t187ap03_O", {}),
        ("mopsov.html", "POST", "https://mopsov.twse.com.tw/mops/web/ajax_t05st03", {"data": form}),
        ("mopsapi.json", "POST", "https://mops.twse.com.tw/mops/api/t05st03", {"json": {"companyId": "3051"}}),
        ("ic_index.html", "GET", "https://ic.tpex.org.tw/index.php", {}),
        ("ic_D000.html", "GET", "https://ic.tpex.org.tw/introduce.php?ic=D000", {}),
        ("ic_co.html", "GET", "https://ic.tpex.org.tw/company_basic.php?stk_code=3051", {}),
    ]:
        try:
            r = S.request(m, u, timeout=40, **kw)
            log.append(f"{name} {r.status_code} {len(r.content)} {r.headers.get('content-type')}")
            (p / name).write_bytes(r.content[:400000])
        except Exception as e:
            log.append(f"{name} ERR {type(e).__name__} {str(e)[:150]}")
        time.sleep(3)
    (p / "log.txt").write_text("\n".join(log), "utf-8"); print("\n".join(log))


if __name__ == "__main__":
    probe()
