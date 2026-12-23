"""Claude 排程共用小工具：觸發 GitHub 運算並等結果（讓每個排程不用自己寫一長串步驟）

用法：python3 sched.py <項目> [--wait 分鐘] [--no-trigger]
  項目：intraday afternoon margin warrant news weekly etf yield
  寫入觸發檔 → push → 每 10 秒看一次 GitHub 有沒有新結果 → 拉回最新資料
最後一行印出：
  RESULT OK ...／HOLIDAY ...／SKIP ...／NOT_READY ...／ERROR ...（GitHub 回報的狀態）
  RESULT TIMEOUT  （等不到結果；再執行一次並加 --no-trigger 可以繼續等同一次）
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


def main():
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
