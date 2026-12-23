"""每週容量檢查：直接向 GitHub 查各倉庫容量，不需要使用者的電腦。
用法：python3 repo_size.py   → 印出各倉庫 MB，最後一行 OVER（有倉庫 ≥ 300 MB）／OK／ERROR"""
import json
import pathlib
import subprocess
import tempfile

LIMIT = 300
REPOS = ["tw-margin-report", "tw-fishing", "tim-earth-science", "tim-games"]
top, bad = 0, []
for r in REPOS:
    p = subprocess.run(["gh", "api", f"repos/Timlee-001/{r}"], capture_output=True, text=True, timeout=60)
    try:
        try:
            mb = json.loads(p.stdout)["size"] / 1024
        except (ValueError, KeyError):   # 公開倉庫沒有掛進這個工作階段時：整份下載來量
            with tempfile.TemporaryDirectory() as d:
                p = subprocess.run(["git", "clone", "-q", "--bare", f"https://github.com/Timlee-001/{r}", d + "/r"],
                                   capture_output=True, text=True, timeout=300)
                if p.returncode:
                    raise RuntimeError(p.stderr) from None
                mb = sum(f.stat().st_size for f in pathlib.Path(d).rglob("*") if f.is_file()) / 1048576
        top = max(top, mb)
        print(f"{r} {mb:.1f} MB" + ("  ← 超過" if mb >= LIMIT else ""))
    except Exception:  # noqa: BLE001
        bad.append(r)
        print(f"{r} 查不到：{(p.stderr or p.stdout).strip()[:120]}")
print("ERROR 查不到 " + "、".join(bad) if bad and top < LIMIT else ("OVER" if top >= LIMIT else f"OK 最大 {top:.0f} MB"))
