"""主力紅包（籌碼 → 主力買超 → 主力紅包）：整理 data/redpack.json（由根目錄 redpack.py 每晚更新）給頁面用

J 是漲停版，J["dn"] 是條件相反的跌停版，兩者格式相同。"""
import json
import pathlib

SRC = pathlib.Path(__file__).resolve().parent.parent / "data" / "redpack.json"
SHOW = 60    # 過去紀錄最多列幾筆（平均用全部紀錄算）


def load():
    return json.loads(SRC.read_text("utf-8")) if SRC.exists() else None


def day(J, D):
    """D 當天的名單；當天資料還沒算好回傳 None"""
    if not J or D not in J["days"]:
        return None
    return dict(J["days"][D], list=[{k: v for k, v in e.items() if k != "nx"} for e in J["ev"] if e["d"] == D])


def pack(J, since, made):
    if not J:
        return None
    done = [e for e in J["ev"] if (e.get("nx") or {}).get("close") is not None]
    am = [e["nx"] for e in done if e["nx"].get("mv") is not None]
    avg = lambda v: round(sum(v) / len(v), 2) if v else None  # noqa: E731
    s = dict(n=len(done), days=len({e["d"] for e in done}), open=avg([e["nx"]["open"] for e in done]),
             close=avg([e["nx"]["close"] for e in done]), down=sum(e["nx"]["close"] < 0 for e in done), up=sum(e["nx"]["close"] > 0 for e in done),
             nam=len(am), hf=sum(bool(x["hf"]) for x in am), mv=avg([x["mv"] for x in am]))
    return dict(since=since, made=made, sum=s, hist=J["ev"][:SHOW])
