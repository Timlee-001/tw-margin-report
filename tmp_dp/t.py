import requests, json
H={"User-Agent":"Mozilla/5.0"}
tests=[
 ("tw_notice","https://www.twse.com.tw/rwd/zh/announcement/notice?querytype=1&stockNo=&selectType=&startDate=20261201&endDate=20261204&sortKind=STKNO&response=json"),
 ("tw_punish","https://www.twse.com.tw/rwd/zh/announcement/punish?startDate=20261101&endDate=20261207&querytype=3&stockNo=&selectType=&proceType=&remarkType=&sortKind=STKNO&response=json"),
 ("tp_att","https://www.tpex.org.tw/www/zh-tw/bulletin/attention?startDate=2026/12/01&endDate=2026/12/04&response=json"),
 ("tp_disp","https://www.tpex.org.tw/www/zh-tw/bulletin/disposal?startDate=2026/11/01&endDate=2026/12/07&response=json"),
 ("tw_oa_notice","https://openapi.twse.com.tw/v1/announcement/notice"),
 ("tw_oa_punish","https://openapi.twse.com.tw/v1/announcement/punish"),
]
for n,u in tests:
    try:
        r=requests.get(u,headers=H,timeout=30); print("==",n,r.status_code)
        try:
            j=r.json()
            if isinstance(j,list): print("LIST",len(j)); print(json.dumps(j[:2],ensure_ascii=False)[:1500])
            else:
                print("KEYS",list(j.keys()), j.get('stat'))
                if 'fields' in j: print("F",j['fields']); print("D",json.dumps(j.get('data',[])[:3],ensure_ascii=False)[:2500]); print("N",len(j.get('data',[])))
                for t in j.get('tables',[])[:2]: print("TF",t.get('fields')); print("TD",json.dumps(t.get('data',[])[:3],ensure_ascii=False)[:2500]); print("TN",len(t.get('data',[])))
        except Exception as e: print("NOTJSON",r.text[:500])
    except Exception as e: print("==",n,"ERR",e)
