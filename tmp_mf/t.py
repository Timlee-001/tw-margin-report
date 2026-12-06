import requests, re, time
H={"User-Agent":"Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120 Safari/537.36"}
B="https://fubon-ebrokerdj.fbs.com.tw"
def tot(u):
    z=requests.get(B+u,headers=H,timeout=25).text
    b=re.search(r'合計買超張數</td>\s*<td[^>]*>([\d,]+)',z,re.I); s=re.search(r'合計賣超張數</td>\s*<td[^>]*>([\d,]+)',z,re.I)
    d=re.search(r'最後更新日：([\d/]+)',z)
    return (int(b.group(1).replace(',','')) if b else None, int(s.group(1).replace(',','')) if s else None, d and d.group(1))
z=requests.get(B+"/z/zc/zco/zco_2312.djhtm",headers=H,timeout=25).text
print("DOPT",re.findall(r'<select name="D"[^>]*>(.*?)</select>',z,re.S)[:1])
for c in ["2312","2890","3715","2330","1802"]:
    for suf in ["","_2","_3"]:
        b,s,d=tot(f"/z/zc/zco/zco_{c}{suf}.djhtm"); print("TOT",c,suf,b,s,(b-s) if b is not None and s is not None else None,d); time.sleep(1)
