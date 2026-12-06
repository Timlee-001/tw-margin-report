import requests, re
H={"User-Agent":"Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120 Safari/537.36"}
hosts=["https://fubon-ebrokerdj.fbs.com.tw","https://jdata.yuanta.com.tw","https://kgieworld.moneydj.com"]
paths=["/robots.txt","/z/zc/zco/zco_2330.djhtm","/z/zc/zco/zco.djhtm?a=2330&e=2026-12-4&f=2026-12-4","/z/zg/zg_F_0_1.djhtm","/z/zg/zgk.djhtm?A=D&B=0&C=1","/z/zg/zg_D_0_1.djhtm"]
def txt(h):
    h=re.sub(r'(?s)<script.*?</script>|<style.*?</style>','',h); h=re.sub(r'<[^>]+>',' ',h); return re.sub(r'\s+',' ',h)
for host in hosts:
    for p in paths:
        u=host+p
        try:
            r=requests.get(u,headers=H,timeout=25); r.encoding=r.apparent_encoding if 'charset' not in r.headers.get('content-type','') else r.encoding
            t=txt(r.text)
            print("==",u,r.status_code,len(r.text)); print(t[:900])
        except Exception as e: print("==",u,"ERR",e)
