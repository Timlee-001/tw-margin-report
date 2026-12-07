import requests, json
H={"User-Agent":"Mozilla/5.0"}
for name,u in [("TW","https://openapi.twse.com.tw/v1/swagger.json"),("TP","https://www.tpex.org.tw/openapi/swagger.json")]:
    try:
        j=requests.get(u,headers=H,timeout=40).json()
        for p,v in j.get("paths",{}).items():
            d=json.dumps(v,ensure_ascii=False)
            if "轉讓" in d or "內部人" in d or "董監" in d:
                summ=[x.get("summary","") for x in v.values() if isinstance(x,dict)]
                print("PATH",name,p,summ)
    except Exception as e: print("ERR",name,e)
