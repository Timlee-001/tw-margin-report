import requests, json
H={"User-Agent":"Mozilla/5.0"}
tests=[
 ("twse","https://www.twse.com.tw/rwd/zh/exRight/TWT49U?startDate=20260801&endDate=20261205&response=json"),
 ("tpex1","https://www.tpex.org.tw/www/zh-tw/bulletin/exDailyQ?startDate=2026/08/01&endDate=2026/12/05&response=json"),
 ("tpex2","https://www.tpex.org.tw/web/stock/exright/dailyquo/exDailyQ_result.php?l=zh-tw&d=115/08/01&ed=115/12/05"),
 ("tpex3","https://www.tpex.org.tw/www/zh-tw/exRight/exDailyQ?startDate=2026/08/01&endDate=2026/12/05&response=json"),
]
for n,u in tests:
    try:
        r=requests.get(u,headers=H,timeout=30); print("==",n,r.status_code,r.headers.get('content-type'))
        t=r.text; print(t[:1500])
    except Exception as e: print("==",n,"ERR",e)
