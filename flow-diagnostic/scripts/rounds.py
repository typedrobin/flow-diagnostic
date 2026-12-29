"""一次就過：PR 有沒有被檢查退回過。互撞：PR 還開著的時候，別的 PR 先改了同一個檔案並合併。只做計算，不連網路。"""
import re
from collections import defaultdict

from flow import BAD, GOOD, tries
from rework import own_places

MANY = 3  # 超過這麼多次沒過的，列出來打開看
BLIND = .1  # 看不清楚的超過這個比例，剩下的就不能代表全部
LATER = 3600  # 下面那個 PR 合併之後，GitHub 會自動把疊在上面的改成對著主線，通常馬上就改


def habits(runs, blocks):
    """每個設定檔裡的工作，合併前是不是都要等。沒有讀細節的執行，靠它推算。{設定檔: {有要等的, 有不用等的}}"""
    out = defaultdict(set)
    for r in runs:
        if r["jobs"] is not None:  # 讀過、裡面是空的也要記，才不會當成沒有讀
            out[r["path"]].update(bool(blocks(j["name"])) for j in r["jobs"])
    return dict(out)


def same_kind(r):
    """哪些失敗可以互相推算：同一個設定檔、同一種觸發方式、同一種分支（例如都是 release/ 開頭）。"""
    return r["path"], r["event"], re.split(r"[/\d]", r["branch"] or "")[0]


def to_sample(runs, most):
    """哪一種失敗連一次都沒有讀過，就從裡面挑最中間的一次來讀。次數多的先挑，最多 most 次。"""
    groups = defaultdict(list)
    for r in runs:
        if r["conclusion"] in BAD and r["conclusion"] != "startup_failure":
            groups[same_kind(r)].append(r)
    unread = [rs for rs in groups.values() if all(r["jobs"] is None for r in rs)]
    return [rs[len(rs) // 2] for rs in sorted(unread, key=lambda rs: -len(rs))[:most]]


def find_empty(runs):
    """哪些執行記錄成失敗，裡面卻沒有任何檢查（例如設定壞了，或根本沒有開始）。回傳 {編號: 是不是推算的}。

    GitHub 標明啟動失敗的，裡面一定沒有檢查。其他沒有讀細節的，照同一種失敗裡時間最近、讀過的那次推算；沒有得比的當成一般的失敗。
    """
    read, out = defaultdict(list), {}
    for r in runs:
        if r["conclusion"] in BAD and r["conclusion"] != "startup_failure" and r["jobs"] is not None:
            read[same_kind(r)].append(r)
    for r in runs:
        if r["conclusion"] == "startup_failure" or r["conclusion"] in BAD and r["jobs"] == []:
            out[r["id"]] = False
        elif r["conclusion"] in BAD and r["jobs"] is None and read[same_kind(r)]:
            if not min(read[same_kind(r)], key=lambda x: abs(x["created"] - r["created"]))["jobs"]:
                out[r["id"]] = True
    return out


def to_read(prs, runs, blocks):
    """還要補讀細節的失敗：同一個設定檔裡有要等的、也有不用等的，不讀就分不出是哪一種。"""
    usual, out = habits(runs, blocks), []
    for p in prs:
        mine = [r for r in p["runs"] if r["kind"] == "PR" and not r["extra"] and r["created"] <= p["merged"]]
        passed = {(r["sha"], r["path"]) for r in mine if r["conclusion"] == "success"}
        out += [r for r in mine if r["conclusion"] in BAD and r["jobs"] is None and (r["sha"], r["path"]) not in passed and len(usual.get(r["path"], (True, False))) == 2]
    return out


def refused(p, blocks, usual):
    """合併之前，有幾次推送被要等的檢查擋下。同一個版本重跑就通過的不算，被取消的也不算。看不清楚是 "?"，沒有要等的檢查是 None。"""
    versions, bad, seen, unclear = defaultdict(list), 0, False, False
    for r in p["runs"]:
        if r["kind"] == "PR" and not r["extra"] and r["created"] <= p["merged"] and r["conclusion"] != "cancelled":
            versions[r["sha"]].append(r)
    for runs in versions.values():
        passed = {r["path"] for r in runs if r["conclusion"] == "success"}
        checks = [c for r in runs for c in r["jobs"] or [] if blocks(c["name"]) and c["end"] <= p["merged"]]
        stuck = any(not any(c["ok"] for c in results) and any(c["conclusion"] in BAD for c in results) for (path, _), results in tries(checks).items() if path not in passed)
        seen |= bool(checks)
        for r in runs:
            if r["jobs"]:
                continue
            wait = usual.get(r["path"])  # None 是從來沒有讀過，空的是讀過、裡面沒有檢查
            if r["empty"]:  # 不知道是什麼擋下的；要等的檢查平常不在裡面，就和這個 PR 無關
                if True in (wait or ()):
                    seen = unclear = True
                continue
            if r["conclusion"] in GOOD:
                seen |= r["conclusion"] == "success" and True in (wait or ())
            elif r["conclusion"] in BAD and r["path"] not in passed and (wait is None or True in wait):
                stuck, unclear = stuck or wait == {True}, unclear or wait != {True}
                seen = True
        bad += stuck
    return None if not seen else "?" if unclear and not bad else bad


def stacked(p, q, hits):
    """p 是不是疊在 q 上面做的：開著的時候對著 q 的分支、帶著 q 的提交，或 q 一合併，p 就改成對著別的分支。"""
    events = p["events"]
    if q["head"] in {e["sha"] for e in events if e["event"] == "committed"}:
        return True
    moved = [e["at"] for e in events if e["event"] in ("base_ref_changed", "automatic_base_change_succeeded")]
    return any(q is max((x for x in hits if x["merged"] <= at), key=lambda x: x["merged"], default=None) and (at - q["merged"]).total_seconds() <= LATER for at in moved)


def collisions(prs, since, skip):
    """回傳 {PR: 先改了同一個檔案並合併的 PR}。prs 是讀過檔案的已合併 PR；只看 since 之後打開、讀得到時間軸、改到自己程式檔案的。

    對著不同分支的不算：其中一個是疊在另一個上面做的，或根本沒有碰在一起。
    """
    places = own_places(prs, skip)
    out = {}
    for p in prs:
        if p["created"] < since or p["events"] is None or not places[p["n"]]:
            continue
        hits = [q for q in prs if q is not p and p["created"] < q["merged"] < p["merged"] and q["base"] == p["base"] and places[p["n"]] & places[q["n"]]]
        out[p["n"]] = sorted((q for q in hits if not stacked(p, q, hits)), key=lambda q: q["merged"])
    return out


def redone(p, hits):
    """撞到之後，有沒有把主線併進來，或重寫過提交。"""
    return any((e["event"] == "head_ref_force_pushed" or e["event"] == "committed" and e["merge"]) and hits[0]["merged"] <= e["at"] <= p["merged"] for e in p["events"])


def together_with(prs, since):
    """每個 PR 打開的時候，還有幾個別的 PR 開著。"""
    return [sum(q is not p and q["created"] <= p["created"] and (not q["closed"] or q["closed"] > p["created"]) for q in prs) for p in prs if p["created"] >= since]
