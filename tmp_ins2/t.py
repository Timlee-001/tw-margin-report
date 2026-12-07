import requests, json
H={"User-Agent":"Mozilla/5.0"}
for u in ["https://openapi.twse.com.tw/v1/opendata/t187ap12_L","https://www.tpex.org.tw/openapi/v1/mopsfin_t187ap12_O","https://www.tpex.org.tw/openapi/v1/mopsfin_t187ap12_R","https://openapi.twse.com.tw/v1/opendata/t187ap13_L"]:
    try:
        j=requests.get(u,headers=H,timeout=40).json()
        print("==",u,len(j)); print(json.dumps(j[:3],ensure_ascii=False)[:2500])
        print("DATES",sorted({x.get('出表日期') or x.get('Date') or x.get('申報日期','') for x in j})[-5:])
    except Exception as e: print("==",u,"ERR",e)
