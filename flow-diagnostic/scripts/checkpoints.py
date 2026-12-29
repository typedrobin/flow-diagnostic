"""各關卡擋下多少，和做完的速度跟不跟得上打開的速度。只做計算，不連網路。"""
from datetime import timedelta

from flow import ENOUGH, FEW, changed_since, reviews


def after_review(prs, by):
    """by（人或 AI）審查過的 PR：{PR: 第一次審查之後，作者有沒有再改內容}。重寫過提交、看不出來的是 "?"。只有留言的不算審查。"""
    out = {}
    for p in prs:
        first = next((e for e in reviews(p, by) if e["event"] == "reviewed"), None)
        if first:
            out[p["n"]] = changed_since(p, first["sha"]) if first["sha"] else "?"
    return out


def first_review(p, by):
    """打開之後，多久才有 by（人或 AI）第一次審查（秒）。沒有就是 None。"""
    at = next((e["at"] for e in reviews(p, by) if e["event"] == "reviewed"), None)
    return at and (at - p["created"]).total_seconds()


def done_at(p):
    return p["merged"] or p["closed"]


def still_open(prs, at):
    """那個時候還開著幾個。"""
    return sum(p["created"] < at and (not done_at(p) or done_at(p) >= at) for p in prs)


def spans(start, end, weekly):
    """把期間切成一週一週（週一開始）或一個月一個月：[(名稱, 從, 到)]。頭尾不滿的照樣列。start、end 要是使用者的時區。"""
    day, out = start.replace(hour=0, minute=0, second=0, microsecond=0), []
    day = day - timedelta(days=day.weekday()) if weekly else day.replace(day=1)
    while day < end:
        then = day + timedelta(days=7) if weekly else (day + timedelta(days=32)).replace(day=1)
        out.append((f"{day:%Y-%m-%d}" if weekly else f"{day:%Y-%m}", max(day, start), min(then, end)))
        day = then
    return out


def pace(prs, start, end, weekly):
    """每一段時間打開幾個、做完幾個（合併或關掉）、結束時還開著幾個。"""
    return [(name, sum(a <= p["created"] < b for p in prs), sum(bool(done_at(p)) and a <= done_at(p) < b for p in prs), still_open(prs, b)) for name, a, b in spans(start, end, weekly)]


def verdict(came, before, now):
    """沒做完的有沒有越堆越多。差不到 5 個，或不到開始時的兩成，算差不多。開始時一個都沒有，沒有兩成可以算，改看打開的一成。"""
    if came < ENOUGH:
        return "打開的 PR 不到 20 個，還看不出跟不跟得上"
    if abs(now - before) < max(FEW, before / 5 if before else came / 10):
        return "差不多，跟得上"
    return "**沒做完的越堆越多**" if now > before else "沒做完的越來越少"
