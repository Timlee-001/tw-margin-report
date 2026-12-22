import requests,re
UA={"User-Agent":"Mozilla/5.0"}
B="https://www.taifex.com.tw/cht/3/"
def p(n,u,d):
    try:
        r=requests.post(B+u,data=d,headers=UA,timeout=30); t=r.content
        try: s=t.decode('utf-8')
        except: s=t.decode('cp950','replace')
        print('=====',n,r.status_code,len(s)); 
        if '<html' in s.lower():
            s=re.sub(r'(?s)<script.*?</script>|<style.*?</style>','',s); s=re.sub(r'<[^>]+>','|',s); s=re.sub(r'[|\s]*\|[|\s]*','|',s); i=s.find('日期'); print(s[max(0,i-100):i+3500])
        else: print(s[:2500])
    except Exception as e: print(n,'ERR',e)
R={"queryStartDate":"2026/12/18","queryEndDate":"2026/12/22"}
for c in ("TXF",):
    p('AhDown','futContractsDateAhDown',{**R,"commodityId":c})
    p('Down','futContractsDateDown',{**R,"commodityId":c})
p('futDataDown','futDataDown',{"down_type":"1","commodity_id":"TX","commodity_id2":"",**R})
p('Ah0','futContractsDateAh',{"queryType":"1","goDay":"","doQuery":"1","dateaddcnt":"","queryDate":"2026/12/21","commodityId":""})
p('mkt','futDailyMarketReport',{"queryType":"2","marketCode":"1","dateaddcnt":"","commodity_id":"TX","commodity_id2":"","queryDate":"2026/12/22","MarketCode":"1","commodity_idt":"TX","commodity_id2t":"","commodity_id2t2":""})
