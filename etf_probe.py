"""暫時：測試 00981A 持股資料來源"""
import re, requests, json, pathlib
UA={"User-Agent":"Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120 Safari/537.36"}
out=[]
def probe(name,url,**kw):
    try:
        r=requests.get(url,headers=UA,timeout=30,**kw)
        t=r.text
        out.append(f"== {name} {r.status_code} len={len(t)} type={r.headers.get('content-type')}")
        for pat in ("2330","台積電","DetailCode","data-content","NavRate","持股","權重"):
            i=t.find(pat)
            out.append(f"  {pat}: {i} {t[max(0,i-150):i+250]!r}" if i>=0 else f"  {pat}: -")
    except Exception as e:
        out.append(f"== {name} ERR {e}")
probe("ezmoney","https://www.ezmoney.com.tw/ETF/Fund/Info?fundCode=49YTW")
probe("ezmoney2","https://www.ezmoney.com.tw/ETF/Transaction/PCF?fundCode=49YTW")
probe("moneydj","https://www.moneydj.com/ETF/X/Basic/Basic0007B.xdjhtm?etfid=00981A.TW")
probe("pocket","https://www.pocket.tw/etf/tw/00981A/fundholding/")
probe("wantgoo","https://www.wantgoo.com/stock/etf/00981A/constituent")
probe("yahoo","https://tw.stock.yahoo.com/quote/00981A.TW/holding")
pathlib.Path("reports/etf").mkdir(parents=True,exist_ok=True); pathlib.Path("reports/etf/probe.txt").write_text("\n".join(out),"utf-8")
print("\n".join(out)[:3000])
