import requests, re
H={"User-Agent":"Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120 Safari/537.36"}
B="https://fubon-ebrokerdj.fbs.com.tw"
h=requests.get(B+"/z/zg/zg_F_0_1.djhtm",headers=H,timeout=25).text
for m in re.findall(r'<option[^>]*>[^<]*',h)[:25]: print("OPT",m)
z=requests.get(B+"/z/zc/zco/zco_3715.djhtm",headers=H,timeout=25).text
for m in re.findall(r'(?:src|href|url)\s*[=:]\s*["\']([^"\']+)',z): print("URL",m)
i=z.find('買超'); print("ZRAW",re.sub(r'\s+',' ',z[i-200:i+2500]))
