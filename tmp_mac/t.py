import sys, time, json, threading
sys.path.insert(0, "tmp_mac")
import wt
t0=time.time()
r=wt.VOLR.compute()
print("TIME",round(time.time()-t0),"N",r["n"],r["date"],r["closed"],r["frac"])
up=sorted([x for x in r["rows"] if x["pct"]>0],key=lambda x:-(x["r5"] or 0))[:5]
for x in up: print("UP",x)
t0=time.time(); r=wt.VOLR.compute(); print("TIME2",round(time.time()-t0))
# HTTP test
import http.server, urllib.request
srv=wt.ThreadingHTTPServer(("127.0.0.1",8799),wt.H); threading.Thread(target=srv.serve_forever,daemon=True).start()
print("PAGE",len(urllib.request.urlopen("http://127.0.0.1:8799/vol").read()))
d=json.loads(urllib.request.urlopen("http://127.0.0.1:8799/vol/data").read()); print("DATA",d.get("msg"),d.get("busy"))
