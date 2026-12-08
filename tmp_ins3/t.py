import requests, json
H={"User-Agent":"Mozilla/5.0"}
for u in ["https://openapi.twse.com.tw/v1/opendata/t187ap12_L","https://www.tpex.org.tw/openapi/v1/mopsfin_t187ap12_O"]:
    j=requests.get(u,headers=H,timeout=40).json()
    print("==",u,len(j))
    for r in j:
        if "一般交易" not in json.dumps(r,ensure_ascii=False): print(json.dumps(r,ensure_ascii=False)); break
    if j: print("KEYS",list(j[0].keys()))
