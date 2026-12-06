import requests, re, time
H={"User-Agent":"Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120 Safari/537.36"}
B="https://fubon-ebrokerdj.fbs.com.tw"
r=requests.get(B+"/z/zg/zg_F_0_1.djhtm",headers=H,timeout=25); h=r.text
print("LINKS",sorted(set(re.findall(r'zg_F_\d+_\d+\.djhtm',h))))
rows=re.findall(r'<tr[^>]*>(.*?)</tr>',h,re.S)
def cells(x): return [re.sub(r'\s+|&nbsp;',' ',re.sub(r'<[^>]+>','',c)).strip() for c in re.findall(r'<td[^>]*>(.*?)</td>',x,re.S)]
data=[cells(x) for x in rows]; data=[c for c in data if len(c)>=7 and c[0].isdigit()]
print("N",len(data)); print(data[:2], data[-1])
# raw html sample of row with stock link
i=h.find('2890'); print("RAW",h[i-300:i+200])
z=requests.get(B+"/z/zc/zco/zco_3715.djhtm",headers=H,timeout=25).text
zr=[cells(x) for x in re.findall(r'<tr[^>]*>(.*?)</tr>',z,re.S)]
zr=[c for c in zr if c]
for c in zr[-30:]: print("Z",c)
t0=time.time()
for c in ["2330","2317","3715","6187","8069"]:
    x=requests.get(B+f"/z/zc/zco/zco_{c}.djhtm",headers=H,timeout=25); print(c,x.status_code,len(x.text))
    time.sleep(1)
print("t",time.time()-t0)
