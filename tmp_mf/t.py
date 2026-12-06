import requests, re
H={"User-Agent":"Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120 Safari/537.36"}
B="https://fubon-ebrokerdj.fbs.com.tw"
z=requests.get(B+"/z/zc/zco/zco_3715.djhtm",headers=H,timeout=25).text
i=z.find('zco0.djhtm'); print("RAW1",re.sub(r'\s+',' ',z[i-600:i+900]))
j=z.find('合計'); print("RAW2",re.sub(r'\s+',' ',z[j-300:j+1500]))
