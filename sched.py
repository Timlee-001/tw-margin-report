"""Claude 排程共用小工具：觸發 GitHub 運算並等結果（讓每個排程不用自己寫一長串步驟）

用法：python3 sched.py <項目> [--wait 分鐘] [--no-trigger]
  項目：intraday afternoon margin warrant news weekly etf yield
  寫入觸發檔 → push → 每 10 秒看一次 GitHub 有沒有新結果 → 拉回最新資料
最後一行印出：
  RESULT OK ...／HOLIDAY ...／SKIP ...／NOT_READY ...／ERROR ...（GitHub 回報的狀態）
  RESULT TIMEOUT  （等不到結果；再執行一次並加 --no-trigger 可以繼續等同一次）

檢查有沒有漏掉的更新：python3 sched.py check close|day|week
  close＝今天 13:35 盤中收盤、布林位置；day＝close＋盤前新聞、收盤行情、00981A、權證、隔日沖大戶；week＝集保週報、高殖利率
  印出 ALLOK，或 MISSING 項目（原因）、…
"""
import datetime as dt
import pathlib
import subprocess
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parent
TZ = dt.timezone(dt.timedelta(hours=8))
JOBS = {  # 項目: (觸發檔, 結果檔, 說明, 預設等幾分鐘)
    "intraday": ("intraday_trigger/run.txt", "reports/intraday/last_run.txt", "盤中均量比", 9),
    "afternoon": ("afternoon_trigger/run.txt", "reports/afternoon/last_run.txt", "收盤行情", 9),
    "margin": ("trigger/run.txt", "reports/last_run.txt", "融資日報", 9),
    "warrant": ("warrant_trigger/run.txt", "reports/warrant/last_run.txt", "權證日報", 9),
    "news": ("news_trigger/run.txt", "reports/news/last_run.txt", "盤前新聞", 9),
    "weekly": ("weekly_trigger/run.txt", "reports/weekly/last_run.txt", "集保大戶週報", 9),
    "etf": ("etf_trigger/run.txt", "reports/etf/last_run.txt", "00981A 持股", 8),
    "yield": ("yield_trigger/run.txt", "reports/yield/last_run.txt", "高殖利率", 9),
}
MARK = ROOT / ".git" / "sched_since"   # 記住這次觸發的時間，給 --no-trigger 用


def git(*a, check=True):
    r = subprocess.run(["git", *a], cwd=ROOT, capture_output=True, text=True, timeout=300)
    if check and r.returncode:
        raise RuntimeError(f"git {a[0]}：{(r.stderr or r.stdout).strip()[-300:]}")
    return r


def push():
    for k in range(5):
        if git("-c", "push.negotiate=true", "push", "origin", "HEAD:main", check=False).returncode == 0:
            return
        git("pull", "--rebase", "--autostash", "origin", "main", check=False)
        time.sleep(2 + k)
    raise RuntimeError("push 失敗")


def check(kind):
    """看各項目最近一次的結果；沒跑、或結果不是 OK／SKIP 就列出來（連排程根本沒啟動也抓得到）"""
    now = dt.datetime.now(TZ)
    today, bad = now.strftime("%Y-%m-%d"), []

    def look(name, path, since):
        try:
            a = (ROOT / path).read_text("utf-8").splitlines()
        except OSError:
            a = []
        if len(a) < 2 or a[0][:19] < since:
            bad.append(f"{name}（沒有執行）")
        elif not a[1].startswith(("OK", "SKIP")):
            bad.append(f"{name}（{a[1][:40]}）")

    if kind in ("close", "day"):
        look("盤中收盤", "reports/intraday/last_run.txt", today + " 13:30")
        look("布林位置", "reports/boll_live/last_run.txt", today + " 13:30")
    if kind == "day":
        look("盤前新聞", "reports/news/last_run.txt", today)
        if not (ROOT / "reports/news" / now.strftime("%Y%m%d") / "digest.md").exists() and not any("盤前新聞" in b for b in bad):
            bad.append("盤前新聞（沒有整理完成）")
        look("收盤行情", "reports/afternoon/last_run.txt", today)
        look("00981A 持股", "reports/etf/last_run.txt", today)
        look("權證籌碼", "reports/warrant/last_run.txt", today)
        look("隔日沖大戶", "reports/flip/last_run.txt", today)
    if kind == "week":
        w = (now - dt.timedelta(days=3)).strftime("%Y-%m-%d")
        look("集保週報", "reports/weekly/last_run.txt", w)
        look("高殖利率", "reports/yield/last_run.txt", w)
    print("MISSING " + "、".join(bad) if bad else "ALLOK")


def main():
    if sys.argv[1:2] == ["check"]:
        check(sys.argv[2] if len(sys.argv) > 2 else "day")
        return
    job = sys.argv[1] if len(sys.argv) > 1 else ""
    if job not in JOBS:
        print("RESULT ERROR 沒有這個項目：" + job)
        return
    trig, res, label, wait = JOBS[job]
    if "--wait" in sys.argv:
        wait = float(sys.argv[sys.argv.index("--wait") + 1])
    try:
        git("config", "user.name", "claude-scheduler")
        git("config", "user.email", "noreply@anthropic.com")
        if "--no-trigger" in sys.argv and MARK.exists():
            since = MARK.read_text("utf-8").strip()
        else:
            git("pull", "--rebase", "--autostash", "origin", "main", check=False)
            since = dt.datetime.now(TZ).strftime("%Y-%m-%d %H:%M:%S")
            (ROOT / trig).write_text(f"由 Claude 排程寫入以觸發{label}\n{since}\n", "utf-8")
            git("add", trig)
            git("commit", "-m", f"觸發{label} {since[:16]}")
            push()
            MARK.write_text(since, "utf-8")
            print(f"已觸發 {label} {since}", flush=True)
        end = time.time() + wait * 60
        while time.time() < end:
            time.sleep(10)
            if git("fetch", "-q", "origin", "main", check=False).returncode:
                continue
            t = git("show", f"origin/main:{res}", check=False).stdout.splitlines()
            if len(t) >= 2 and t[0][:19] > since:
                git("pull", "--rebase", "--autostash", "origin", "main")
                print(f"GitHub 執行時間 {t[0][:19]}")
                print("RESULT " + t[1])
                return
        print(f"RESULT TIMEOUT 等了 {wait:g} 分鐘沒有結果")
    except Exception as e:  # noqa: BLE001
        print(f"RESULT ERROR {type(e).__name__}: {e}"[:400])


if __name__ == "__main__":
    main()
