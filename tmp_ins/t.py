import sys; sys.argv=['x']
import news
from datetime import datetime, timedelta
for name, region, url in news.RSS:
    if region != "內部人": continue
    got = news.fetch_rss(name, region, url)
    print("==", name, len(got))
    for x in got[:15]: print(x["time"], x["title"])
