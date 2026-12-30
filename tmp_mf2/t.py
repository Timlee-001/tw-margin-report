import requests,re
H={"User-Agent":"Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120 Safari/537.36"}
hosts=["https://fubon-ebrokerdj.fbs.com.tw","https://jdata.yuanta.com.tw","https://kgieworld.moneydj.com","https://concords.moneydj.com","https://sjmain.esunsec.com.tw","https://just2.entrust.com.tw","https://stock.capital.com.tw","https://moneydj.emega.com.tw","https://newjust.masterlink.com.tw","https://www.moneydj.com"]
for h in hosts:
    u=h+"/z/zc/zco/zco_2330.djhtm"
    try:
        r=requests.get(u,headers=H,timeout=20); t=r.text
        print("==",h,r.status_code,len(t),re.findall(r"最後更新日：[\d/]+",t)[:1], "合計買超" in t)
    except Exception as e: print("==",h,"ERR",type(e).__name__)
