import requests,re
H={"User-Agent":"Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120 Safari/537.36"}
for u in ["https://fubon-ebrokerdj.fbs.com.tw/z/zc/zco/zco_2330.djhtm","https://fubon-ebrokerdj.fbs.com.tw/z/zc/zco/zco0/zco0.djhtm?a=2330&b=9600"]:
    try:
        r=requests.get(u,headers=H,timeout=30); t=r.text
        print("==",u,r.status_code,len(t),re.findall(r"最後更新日：[\d/]+",t)[:1]); print(re.sub(r"\s+"," ",re.sub(r"<[^>]+>"," ",t))[:400])
    except Exception as e: print("ERR",e)
