"""盤中手機通知的內容（盤中排程呼叫）

用法：python3 dashboard/notify.py [--wl 2330,3529,...]
  --wl：使用者的自選股代號
印出一行通知文字；沒有需要通知的股票就印 NONE。
會通知的股票（使用者 2026-12-23 選的條件）：
  1. 自選股新上均量比榜（今天第一次進前 30 名）或名次一次往前 10 名以上
  2. 任何股票新衝進均量比（5 日）上漲榜或下跌榜的前 5 名
  3. 任何股票新出現在「盤中異動」（三項條件都符合）
"""
import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
MAX = 250


def text(d, wl):
    va, t5, ab = d.get("vol_alert") or {}, d.get("top5_new") or {}, d.get("abn_new") or {}
    seg = []
    n = lambda r: f"{r['name']}({r['code']})"  # noqa: E731
    w = []
    for k in ("up", "dn"):
        for r in va.get(k) or []:
            if r["code"] in wl:
                pos = f"第{r['from_rank']}→{r['rank']}名" if r["kind"] == "jump" else f"新上榜第{r['rank']}名"
                w.append(f"{n(r)} {'漲' if k == 'up' else '跌'}榜{pos}")
    if w:
        seg.append("⭐自選：" + "、".join(w))
    for k, lab in (("up", "漲"), ("dn", "跌")):
        L = [r for r in t5.get(k) or [] if r["code"] not in wl]
        if L:
            seg.append(f"量比{lab}榜前5：" + "、".join(f"{n(r)}第{r['rank']}名" for r in L))
    for k, lab in (("up", "突然上漲"), ("dn", "突然下跌")):
        L = ab.get(k) or []
        if L:
            seg.append(f"⚡{lab}：" + "、".join(f"{n(r)}{r['pct']:+.1f}%" for r in L[:5]) + (f"等{len(L)}檔" if len(L) > 5 else ""))
    if not seg:
        return "NONE"
    s = f"📊盤中 {d.get('time')}｜" + "｜".join(seg)
    return s if len(s) <= MAX else s[:MAX - 1] + "…"


if __name__ == "__main__":
    a = sys.argv
    wl = set(a[a.index("--wl") + 1].split(",")) if "--wl" in a and a.index("--wl") + 1 < len(a) else set()
    print(text(json.loads((ROOT / "reports" / "intraday" / "latest.json").read_text("utf-8")), wl))
