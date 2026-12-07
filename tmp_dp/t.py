import requests
H={"User-Agent":"Mozilla/5.0"}
j=requests.get("https://www.twse.com.tw/rwd/zh/announcement/punish?querytype=3&stockNo=&selectType=&proceType=&remarkType=&startDate=20261204&endDate=20261207&sortKind=STKNO&response=json",headers=H,timeout=30).json()
for r in j.get('data',[]): print("TW",r[1],r[2],r[3],r[5],r[6],r[7])
j=requests.get("https://openapi.twse.com.tw/v1/announcement/punish",headers=H,timeout=30).json()
for r in j: print("OA",r['Date'],r['Code'],r['Name'],r['DispositionPeriod'])
j=requests.get("https://www.tpex.org.tw/www/zh-tw/bulletin/disposal?startDate=2026/12/04&endDate=2026/12/07&response=json",headers=H,timeout=30).json()
for t in j.get('tables',[]):
  for r in t['data']: print("TP",r[1],r[2],r[3][:8],r[5],r[6])
