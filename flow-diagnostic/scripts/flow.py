"""把執行、檢查和 PR 接起來，算出等多久、時間花在哪一段、有沒有人審查。只做計算，不連網路。

一個檢查是一個 dict：flow（哪個設定檔或服務）、name、conclusion、ok、start、end、queue（不知道就是 None）、secs、steps（成功的步驟各花多久）、stuck（停在哪一步）、actions。
同一個檢查可能有好幾次（重跑、重複回報），每一次各一個 dict。
"""
import re
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from datetime import timedelta

PR_EVENTS = ("pull_request", "pull_request_target")
GOOD = ("success", "neutral", "skipped")
BAD = ("failure", "timed_out", "startup_failure")
SOON = timedelta(days=7)  # 合併之後這麼久之內又修，才算返工；外部的 PR 開了這麼久沒有人回應，才算沒人理
ENOUGH, FEW = 20, 5  # 20 筆以上才有「最慢的 5%」可言；5 筆以上，中位數才有九成把握落在看到的範圍內
FIXING, PEOPLE, BOTH, MACHINE = "作者在修改", "等人處理", "作者和審查的人來回", "等電腦跑完"
STAGES = {"草稿": FIXING, "修改中": FIXING, "等第一次審查": PEOPLE, "審查後來回修改": BOTH, "等核准跑檢查": PEOPLE, "等檢查": MACHINE, "等合併": PEOPLE, "合併佇列": MACHINE}  # {階段: 哪一種時間}
REASONS = {"程式或測試寫錯": "檢查抓到真的錯，改了程式或測試才通過", "設定或權限": "改了設定檔、密鑰或權限才通過", "環境或外部服務": "下載失敗、機器斷線、別人的服務停擺，和改了什麼無關",
           "確認誤報": "重複試過，同樣的內容有時過、有時不過，而且找到原因", "疑似誤報": "看起來像誤報，但沒有重複試過", "看不出來": "記錄已經清掉，或看了還是不確定"}  # 失敗的原因，六選一


def seconds(a, b):
    return (b - a).total_seconds()


# ---------- 資料夠不夠 ----------

def grade(n):
    return "夠用" if n >= ENOUGH else "只能參考" if n >= FEW else "不夠"


def level(prs, checks):
    """整份診斷做得到哪裡。"""
    grades = {grade(prs), grade(checks)}
    return "完整診斷" if grades == {"夠用"} else "只看設定" if grades == {"不夠"} else "初步觀察"


def evenly(items, n):
    """平均抽 n 個，涵蓋整段期間，不是只看最近的。"""
    return list(items) if len(items) <= n else [items[round(i * (len(items) - 1) / (n - 1))] for i in range(n)]


def main_line(prs, default):
    """平常合併到哪個分支。有些團隊合併到 develop，和 GitHub 的預設分支不同。"""
    bases = Counter(p["base"] for p in prs if p["merged"] and p["by"] != "機器人")
    return next((name for name, n in bases.items() if n * 2 > sum(bases.values())), default)


# ---------- 主線 ----------

def land(prs, commits, branch):
    """GitHub 只有按合併按鈕時才顯示「合併」；由機器人或人另外推上主線的，只顯示「關閉」。照主線的 commit 把這些 PR 認出來，改成合併。回傳認出幾個。

    commit 直接寫是哪個 PR 的，就是它。只寫 Closes #12 的，常常是在說 issue；要剛好是這時候關閉的 PR，而且 commit 不屬於別的 PR，才算。
    """
    others, closed, found = {p["sha"] for p in prs if p["merged"]}, {p["n"]: p for p in prs if p["closed"] and not p["merged"]}, {}
    for c in commits:  # 舊的在前：推上去好幾次的，算最後一次
        for n in () if c["sha"] in others else [c["pr"]] if c["pr"] else c["closes"]:
            p = closed.get(n)
            if p and p["created"] <= c["at"] and (c["pr"] or p["base"] == branch and timedelta(hours=-1) <= p["closed"] - c["at"] <= timedelta(days=2)):
                found[n] = c
    for n, c in found.items():
        closed[n].update(merged=c["at"], sha=c["sha"], base=branch, landed=True)
    return len(found)


def owners(prs, commits):
    """主線的每個版本是哪個 PR 的：{版本: PR 編號}。直接推上去的，或推的時候沒有寫編號的，是 None。"""
    merged, mine = {p["sha"]: p for p in prs if p["merged"]}, None
    out = {sha: p["n"] for sha, p in merged.items()}
    for c in reversed([c for c in commits if c["line"]]):
        if c["sha"] in merged:
            mine = merged[c["sha"]]
        elif c["pr"] or not (mine and (seconds(c["at"], mine["merged"]) <= 60 or mine["head"] == mine["sha"] and c["user"] == mine["login"])):  # 一個 PR 的好幾個 commit 會一起進主線
            mine = None
        out[c["sha"]] = mine["n"] if mine else c["pr"]
    return out


def loose(prs, commits):
    """主線上看不出屬於哪個 PR 的 commit，舊的在前。"""
    owner = owners(prs, commits)
    return [c for c in commits if c["line"] and owner[c["sha"]] is None]


def copied(commits):
    """主線的 commit 是不是大多從別的地方匯出來的，例如公司內部的程式庫。"""
    line = [c["copied"] for c in commits if c["line"]]
    return len(line) >= ENOUGH and sum(line) * 2 > len(line)


def unclear(prs, commits, branch, start, end):
    """只顯示關閉、認不出有沒有進主線的 PR 有幾個；主線上看不出是哪個 PR 的 commit 有幾個。回傳要說的那句話；看起來沒有問題就是空的。"""
    near = [p for p in prs if p["closed"] and start <= p["closed"] <= end and p["by"] != "機器人" and p["base"] == branch]
    lost, left = sum(not p["merged"] for p in near), len(loose(prs, commits))
    if lost < FEW or lost * 3 < len(near) or left * 2 < lost:
        return ""
    return f"{lost} 個 PR 在 GitHub 上顯示「關閉、沒有合併」，同一段時間主線又有 {left} 個 commit 看不出是哪個 PR 的。這些 PR 的改動可能是另外推上主線的，程式認不出來，合併的 PR 就會少算"


# ---------- 檢查 ----------

def tries(checks):
    """{檢查: 每一次的結果，照結束時間排}。被取消的不算一次，除非只有它。"""
    out = defaultdict(list)
    for c in sorted(checks or [], key=lambda c: c["end"]):
        out[(c["flow"], c["name"])].append(c)
    return {k: [c for c in cs if c["conclusion"] != "cancelled"] or cs for k, cs in out.items()}


def green(results):
    """第一次通過的時間；一直沒有通過就是 None。"""
    return next((c["end"] for c in results if c["ok"]), None)


def waited_for(p):
    """{檢查的名稱: 合併之前有沒有通過}"""
    out = {}
    for (_, name), results in tries(p["checks"]).items():
        out[name] = out.get(name, True) and (green(results) or p["merged"] + timedelta(1)) <= p["merged"]
    return out


def same_check(name):
    """不同的組合和版本算同一項檢查：去掉括號和數字，例如 test (3.12) 和 test (3.13)。"""
    plain = re.sub(r"\([^()]*\)|\[[^\[\]]*\]|\bv?\d+(\.\d+)*\b", " ", name)
    return " ".join(plain.split()).strip(" -_/:,.") or name


def not_waited(prs):
    """沒有合併規則時的推測：合併的時候多半還沒通過的檢查，就是大家沒有在等的。"""
    seen, early = Counter(), Counter()
    for p in prs:
        waited = waited_for(p)
        seen.update(list(waited))
        early.update(name for name, yes in waited.items() if not yes)
    return {name for name in seen if early[name] * 2 > seen[name]}


def idle(prs, blocks):
    """不擋合併，而且多半比會擋的還晚結束的檢查：{名稱: 每次跑多久}。"""
    seen, late = Counter(), defaultdict(list)
    for p in prs:
        first = {name: results[0] for (_, name), results in tries(p["checks"]).items()}
        ends = [c["end"] for name, c in first.items() if blocks(name)]
        for name, c in first.items():
            if ends and not blocks(name):
                seen[name] += 1
                late[name] += [c["secs"]] if c["end"] > max(ends) else []
    return {name: secs for name, secs in late.items() if len(secs) * 2 > seen[name]}


def slowest(last, checks):
    """決定等待時間的工作。最後結束的如果是接在別的工作後面（例如只負責彙總的總關卡），就往回找這條線上跑最久的。"""
    line = [last]
    while True:
        start = line[-1]["start"]
        made = start - timedelta(seconds=line[-1]["queue"] or 0)  # 接在後面的工作可能還要再排隊，所以也看它什麼時候建立
        before = [c for c in checks if c["end"] <= start and (seconds(c["end"], start) <= 60 or 0 <= seconds(c["end"], made) <= 60) and not any(c is x for x in line)]
        if not before:
            return max(line, key=lambda c: c["secs"])
        line.append(max(before, key=lambda c: c["end"]))


def passes(groups, blocks):
    """第一次就全部通過的推送：等多久、誰決定的。groups 的每一項是（開始等的時間, 觸發的執行, 別家服務的檢查）。"""
    needed, out = {r["path"] for _, runs, _ in groups for r in runs if any(blocks(j["name"]) for j in r["jobs"] or [])}, []
    for begun, runs, others in groups:
        if any(r["path"] in needed and (r["jobs"] is None or r["conclusion"] not in (*GOOD, "failure")) for r in runs):
            continue  # 沒有讀到細節的，或中途被取消的
        first = [results[0] for results in tries([j for r in runs for j in r["jobs"] or []] + others).values()]
        must = [c for c in first if blocks(c["name"])]
        if not must or not all(c["ok"] for c in must):
            continue
        end = max(c["end"] for c in must)
        if end <= begun:
            continue  # 看不出什麼時候開始的
        inside = [{**c, "queue": None if c["queue"] is None else min(c["queue"], max(0, seconds(begun, c["start"])))} for c in first if c["end"] <= end]
        last = next(c for c in inside if c["end"] == end and blocks(c["name"]))
        out.append({"start": begun, "wait": seconds(begun, end), "slow": slowest(last, inside)["name"], "checks": inside, "pr": next((r["pr"] for r in runs), None)})
    return sorted(out, key=lambda g: g["start"])


def stumbles(groups, blocks):
    """沒有通過的推送：作者等多久才看到第一個失敗、全部檢查跑完要多久（秒）。groups 和 passes 的一樣。"""
    out = []
    for begun, runs, others in groups:
        first = [results[0] for results in tries([j for r in runs for j in r["jobs"] or []] + others).values()]
        bad = [c["end"] for c in first if blocks(c["name"]) and not c["ok"] and c["conclusion"] in BAD]
        if bad and min(bad) > begun and all(r["jobs"] is not None for r in runs):
            out.append({"start": begun, "first": seconds(begun, min(bad)), "all": seconds(begun, max(c["end"] for c in first))})
    return sorted(out, key=lambda g: g["start"])


def without(passed, blocks, top):
    """最慢的那幾項完全不花時間的話，還要等多久、換誰最慢。接在後面才開始的檢查也跟著提早，所以這是最多能省到哪裡。沒有別的要等就是 None。top(名稱) 說是不是最慢的那幾項。"""
    gone, rest = [c for c in passed["checks"] if top(c["name"])], []
    for c in passed["checks"]:
        early = timedelta(seconds=max((t["secs"] for t in gone if t["end"] <= c["start"]), default=0))
        rest += [] if top(c["name"]) else [{**c, "start": c["start"] - early, "end": c["end"] - early}]
    last = max((c for c in rest if blocks(c["name"])), key=lambda c: c["end"], default=None)
    return last and (seconds(passed["start"], last["end"]), slowest(last, rest)["name"])


def came_and_went(tested):
    """中途才有、後來沒有的檢查：（{檢查: 第一次的時間}, {檢查: 最後一次的時間}）。tested 是每次推送的（時間, 跑了哪些檢查），照時間排。

    不是每次都跑的檢查，前面剛好沒有跑很正常。所以先看它平常多久跑一次，照那個機會，前面（或後面）一次都沒遇到的可能性不到千分之一才算。只試跑過幾次的不算。
    """
    came, went = {}, {}
    for name in {name for _, names in tested for name in names}:
        at = [i for i, (_, names) in enumerate(tested) if name in names]
        miss, before, after = 1 - len(at) / (at[-1] - at[0] + 1), at[0], len(tested) - 1 - at[-1]
        if len(at) >= FEW:
            came.update({name: tested[at[0]][0]} if before >= FEW and miss ** before < .001 else {})
            went.update({name: tested[at[-1]][0]} if after >= FEW and miss ** after < .001 else {})
    return came, went


# ---------- 執行與 PR ----------

QUEUE = re.compile(r"(^|/)(gh-readonly-queue|trunk-merge|merge-?queue|gtmq|mq)([/_-]|$)|^ciflow/trunk/", re.I)  # 合併佇列常用的分支名稱


def queue_places(runs, prs, main):
    """別家工具的合併佇列用哪些分支：{(擁有者, 分支)}。這些工具把 PR 和主線併在一起，推到自己的分支測過，才放上主線。

    看兩件事：合併之前測過的版本，後來直接變成主線；或分支名稱看得出來。人開的 PR 自己的分支不算。
    """
    own, landed = {(p["owner"], p["branch"]) for p in prs if p["by"] != "機器人"}, {p["sha"]: p["merged"] for p in prs if p["merged"]}
    return {(r["owner"], r["branch"]) for r in runs if r["event"] in ("push", *PR_EVENTS) and r["branch"] and r["branch"] not in main and (r["owner"], r["branch"]) not in own
            and (QUEUE.search(r["branch"]) or r["event"] == "push" and r["sha"] in landed and r["created"] < landed[r["sha"]])}


def queue_finder(prs):
    """回傳一個函式：佇列的這次檢查在測哪些 PR。看分支名稱或草稿 PR 的標題裡的編號；都沒有，就看測過的版本後來是哪個 PR 進主線，同時進主線的一起算。"""
    by_number, drafts = {p["n"]: p for p in prs}, {(p["owner"], p["branch"]): p["title"] for p in prs if p["by"] == "機器人"}
    merged = sorted((p for p in prs if p["merged"]), key=lambda p: p["merged"])
    by_sha, times = {p["sha"]: p for p in merged}, [p["merged"] for p in merged]

    def find(r):
        numbers = re.findall(r"\bpr[/_-]?(\d+)(?=[/_-]|$)", r["branch"]) or re.findall(r"/(\d+)$", r["branch"]) or re.findall(r"#(\d+)", drafts.get((r["owner"], r["branch"]), ""))
        named = [p for p in (by_number.get(int(n)) for n in numbers) if p and p["created"] <= r["created"] and (not p["closed"] or r["created"] <= p["closed"])]
        if named or r["sha"] not in by_sha:
            return named
        at, near = by_sha[r["sha"]]["merged"], timedelta(minutes=1)
        return [p for p in merged[bisect_left(times, at - near):bisect_right(times, at + near)] if p["created"] <= r["created"]]
    return find


def link(runs, prs, main):
    """把執行歸到 PR，並分成 PR、合併佇列、主線、排程、其他。main 是主線的分支名稱。"""
    by_branch, by_number, places, in_queue = defaultdict(list), {p["n"]: p for p in prs}, queue_places(runs, prs, main), queue_finder(prs)
    for p in prs:
        by_branch[(p["owner"], p["branch"])].append(p)
    for r in runs:
        same = by_branch.get((r["owner"], r["branch"]), [])
        still = [p for p in same if not p["closed"] or r["created"] <= p["closed"]]  # 分支名稱會重複使用，所以要看那時候 PR 還開著沒有
        if (r["owner"], r["branch"]) in places:
            fits, r["kind"] = in_queue(r), "合併佇列"
        elif r["event"] in PR_EVENTS:
            fits = [p for p in still if p["created"] <= r["created"]]
            closing = not fits and any(p["closed"] and seconds(p["closed"], r["created"]) < 600 for p in same if p not in still)
            r["kind"] = "其他" if closing else "PR"  # PR 關閉時才觸發的（例如清掉預覽環境），沒有人在等
        elif r["event"] == "push" and r["branch"] not in main:  # 推送的時候 PR 可能還沒開
            fits = [p for p in still if p["created"] - r["created"] <= timedelta(days=7)][:1]
            r["kind"] = "PR" if fits else "其他"
        elif r["event"] == "merge_group":
            number = re.search(r"/pr-(\d+)-", r["branch"] or "")
            fits, r["kind"] = [by_number[int(number[1])]] if number and int(number[1]) in by_number else [], "合併佇列"
        else:
            fits, r["kind"] = [], "主線" if r["event"] == "push" else "排程" if r["event"] == "schedule" else "其他"
        for p in fits:
            r["pr"] = p["n"]
            p["runs"].append(r)
    # 同一個工作流程，推送和 PR 都會觸發：只看 PR 那一次，推送那一次算重複
    on_pr, tested = ({key(r) for r in runs if r["event"] in PR_EVENTS and r["kind"] != "合併佇列"} for key in (lambda r: r["path"], lambda r: (r["sha"], r["path"])))
    for r in runs:
        r["extra"] = r["kind"] == "PR" and r["event"] == "push" and r["path"] in on_pr
        r["twice"] = r["extra"] and (r["sha"], r["path"]) in tested


def final_runs(p):
    """PR 最後一個版本的檢查，照時間排。"""
    return sorted((r for r in p["runs"] if r["kind"] == "PR" and not r["extra"] and r["sha"] == p["head"]), key=lambda r: r["created"])


def pushed_at(p):
    """最後一次推送的時間：那個版本最早的執行或檢查；都沒有就看提交的時間。"""
    times = [r["created"] for r in final_runs(p)] + [c["start"] for c in p["checks"] or [] if c["secs"]]
    commits = [e["at"] for e in p["events"] or [] if e["event"] in ("committed", "head_ref_force_pushed")]
    return min(times) if times else max([p["created"], *commits])


def held(p, runs):
    """外部貢獻者的 PR 要維護者核准，檢查才會跑。回傳檢查真正開始的時間；沒有在等核准就是 None。"""
    asked = [r for r in runs if r["event"] == "pull_request"]  # pull_request_target 不用核准，馬上就跑，例如貼標籤
    start = min((j["start"] for r in asked for j in r["jobs"] or []), default=None)
    return start if p["outside"] and start and seconds(asked[0]["created"], start) > 600 else None


def pushes(runs):
    """把執行分成一次一次的推送（同一個版本、2 分鐘內、不同的設定檔），照時間排。"""
    by_sha, out = defaultdict(list), []
    for r in runs:
        by_sha[(r["pr"], r["sha"])].append(r)
    for group in by_sha.values():
        batch = []
        for r in sorted(group, key=lambda r: r["created"]):
            if batch and (r["created"] - batch[0]["created"] > timedelta(minutes=2) or r["path"] in {x["path"] for x in batch}):
                out.append(batch)
                batch = []
            batch.append(r)
        out.append(batch)
    return sorted(out, key=lambda b: b[0]["created"])


def by_push(runs, prs):
    """每一次推送觸發的檢查。只看 GitHub Actions。"""
    by_number = {p["n"]: p for p in prs}
    return [((b[0]["pr"] in by_number and held(by_number[b[0]["pr"]], b)) or b[0]["created"], b, []) for b in pushes(runs)]


def within(groups, most):
    """平均抽幾組，加起來不超過 most 次執行。"""
    n = min(len(groups), max(2, int(most * len(groups) / max(1, sum(map(len, groups))))))
    while n > 2 and sum(map(len, evenly(groups, n))) > most:
        n -= 1
    return [r for g in evenly(groups, n) for r in g]


def worth_reading(runs, most):
    """執行太多時，挑哪些來讀細節，大約 most 次。回傳（挑中的, 為了看偶發失敗才讀的重跑）。
    一次推送要嘛全讀、要嘛不讀：少讀一個設定檔，就算不出等多久。"""
    waited = [r for r in runs if r["kind"] == "PR" and not r["extra"]] or [r for r in runs if r["kind"] == "主線"]
    older, recent, seen = pushes(waited), [], {r["id"] for r in waited}
    while older and len(recent) + len(older[-1]) <= most * .4:  # 「現在的等待時間」要看最近的
        recent += older.pop()
    picked = recent + within(pushes([r for r in runs if r["id"] not in seen]), most * .15)  # 主線、排程這些，沒有人在等
    spare = min(most * .15, sum(r["attempt"] > 1 for r in runs))  # 留給重跑的
    picked += within(older, most - len(picked) - spare)
    seen = {r["id"] for r in picked}
    return picked, within([[r] for r in runs if r["attempt"] > 1 and r["id"] not in seen], most - len(picked))


def by_pr(prs):
    """每個 PR 最後一次推送觸發的檢查。別家服務的結果只看得到最後一個版本，所以有別家服務時用這個。"""
    out = []
    for p in prs:
        first = {}
        for r in final_runs(p):  # 取消後馬上重來的、核准後另開一次的，看真的有跑的那一次
            if r["path"] not in first or first[r["path"]]["conclusion"] in ("cancelled", "action_required"):
                first[r["path"]] = r
        begun = held(p, final_runs(p)) or pushed_at(p)
        early = seconds(begun, p["created"]) > 3600 and any(c["start"] >= p["created"] for c in p["checks"] or [])
        if p["checks"] and not early:  # 推送很久之後才開 PR，中間那段不是在等檢查
            out.append((begun, list(first.values()), p["others"] if first else p["checks"]))
    return out


# ---------- PR 的各段時間 ----------

def reviews(p, by="人"):
    """別人的審查和留言，照時間排。"""
    return [e for e in p["events"] or [] if e["event"] in ("reviewed", "commented") and e["by"] == by and e["login"] != p["login"] and p["created"] <= e["at"] <= p["merged"]]


def drafts(p):
    """草稿的期間。一開始就是草稿的，第一個相關事件會是「轉成可審查」。"""
    marks = [e for e in p["events"] if e["event"] in ("ready_for_review", "convert_to_draft")]
    begun, out = p["created"] if marks and marks[0]["event"] == "ready_for_review" else None, []
    for e in marks:
        if e["event"] == "convert_to_draft":
            begun = begun or e["at"]
        elif begun:
            out.append((begun, e["at"]))
            begun = None
    return out + ([(begun, p["merged"])] if begun else [])


def split_time(p, blocks):
    """把開出到合併切成不重疊的幾段（秒），加起來等於總時間。只放這個 PR 有的階段。"""
    merged, runs, others, push = p["merged"], final_runs(p), reviews(p), pushed_at(p)
    ends = [green(results) or results[-1]["end"] for (_, name), results in tries(p["checks"]).items() if blocks(name)]
    approved = max((e["at"] for e in others if e["state"] == "approved"), default=push)  # 別家工具可能還沒核准就先測一次，那時候是在等人，不是在等佇列
    queue = [max(ts) for ts in [[e["at"] for e in p["events"] if e["event"] == "added_to_merge_queue" and e["at"] <= merged]] if ts] \
        or [min(ts) for ts in [[r["created"] for r in p["runs"] if r["kind"] == "合併佇列" and (push if r["event"] == "merge_group" else max(push, approved)) <= r["created"] <= merged]] if ts]
    cuts = []  # （這一段的名稱, 到什麼時候）
    if others:
        first = others[0]["at"]
        cuts += [("等第一次審查", first), ("審查後來回修改", max([first, push] + [e["at"] for e in others if e["state"] == "approved"]))]
    else:
        cuts += [("修改中", push)]
    cuts += [("等核准跑檢查", held(p, runs))] if held(p, runs) else []
    cuts += [("等檢查", max(ends))] if ends else []
    cuts += [("等合併", queue[0]), ("合併佇列", merged)] if queue else [("等合併", merged)]
    out, now, resting = dict.fromkeys((name for name, _ in cuts), 0), p["created"], drafts(p)
    for name, until in cuts:
        until = min(max(until, now), merged)
        out[name] += seconds(now, until) - sum(max(0, seconds(max(a, now), min(b, until))) for a, b in resting)
        now = until
    if resting:
        out["草稿"] = sum(max(0, seconds(a, min(b, merged))) for a, b in resting)
    return out


def so_far(p, end, reviewed):
    """還開著的 PR，到 end 為止走到哪裡。回傳（已經走完的階段各花多久, 現在在哪一段, 這一段到現在多久）。reviewed：這個專案的 PR 多半有人審。"""
    p = {**p, "merged": end}
    others, resting = reviews(p), drafts(p) or ([(p["created"], end)] if p["draft"] else [])
    awake = lambda a, b: seconds(a, b) - sum(max(0, seconds(max(a, x), min(b, y))) for x, y in resting)
    if resting and resting[-1][1] == end:
        return {}, "草稿", seconds(resting[-1][0], end)
    if not others:
        return {}, "等第一次審查" if reviewed else "修改中", awake(p["created"], end)
    first, yes = others[0]["at"], max((e["at"] for e in others if e["state"] == "approved"), default=None)
    done = {"等第一次審查": awake(p["created"], first)}
    if yes and pushed_at(p) <= yes:
        return {**done, "審查後來回修改": awake(first, yes)}, "等合併", awake(yes, end)
    return done, "審查後來回修改", awake(first, end)


# ---------- 合作 ----------

UNKNOWN_AI = "AI"  # 看得出用了 AI，看不出是哪一家的


def gate(p, blocks):
    """合併之前通過的檢查：{檢查: 通過的那幾次}。要等的檢查有一項沒有通過，就只看合併佇列。

    只說得出檢查是綠燈，說不出它有沒有確認過內容；那要打開設定檔看（見 gates.py）。別家服務回報「略過」的，沒有執行，不算。
    """
    passed = [ok for name, ok in waited_for(p).items() if blocks(name)]
    found = [c for c in p["checks"] if blocks(c["name"]) and c["ok"] and c["end"] <= p["merged"]] if passed and all(passed) else []
    for r in p["runs"]:
        if r["kind"] == "合併佇列" and r["conclusion"] == "success":
            found += [c for c in r["jobs"] if c["ok"]] if r["jobs"] else [{"name": r["workflow"], "conclusion": "success", "flow": r["path"], "steps": [], "skipped": None}]
    out = {}
    for c in found:
        if c["conclusion"] != "skipped":
            out.setdefault(same_check(c["name"]), []).append(c)
    return out


def confirmed(p, blocks):
    """合併之前，有沒有作者以外的人或程式確認過。有別人、別家的 AI 審查過是 True；什麼都沒有是 False。只有留言不算；同一家的 AI 寫了又自己審，也不算。
    只有 AI 審過、又看不出是哪一家寫的，回傳 None。只靠檢查把關的，回傳 {檢查: 通過的那幾次}，因為綠燈不代表真的確認過。"""
    if any(e["event"] == "reviewed" for e in reviews(p)):
        return True
    other = [set(e["ai"]) - writers(p) for e in reviews(p, "AI") if e["event"] == "reviewed"]
    if any(other) and UNKNOWN_AI not in writers(p):
        return True
    return gate(p, blocks) or (None if any(other) else False)


def writers(p):
    """這個 PR 是哪幾家的 AI 寫的；人寫的是空的。"""
    return {*p["ai"], *(name for e in p["events"] or [] if e["event"] == "committed" for name in e["ai"])}


def behind(p):
    """有人核准之後，作者又改了內容，沒有人再看過就合併。沒有人核准過是 None；核准之後重寫過提交、看不出改了什麼的，回傳 "?"。

    看最後一次有人審查的是哪個版本，和合併的版本差在哪裡。只是把主線併進來的，不算改內容。AI 核准的、AI 再看過的都不算。
    """
    looked = [e for e in reviews(p) if e["event"] == "reviewed" and e["sha"]]
    if not any(e["state"] == "approved" for e in looked):
        return None
    return changed_since(p, max(looked, key=lambda e: e["at"])["sha"])


def changed_since(p, sha):
    """這個版本之後，作者有沒有再改內容才合併。只是把主線併進來的不算；重寫過提交、找不到這個版本的是 "?"。"""
    made = sorted((e for e in p["events"] if e["event"] == "committed"), key=lambda e: e["nth"])
    at = next((i for i, c in enumerate(made) if c["sha"] == sha), None)
    return False if sha == p["head"] else "?" if at is None else any(not c["merge"] for c in made[at + 1:])


def review_load(prs):
    """每個人審過或留言過幾個 PR，多的在前。只看集不集中，不帶名字。"""
    return [n for _, n in Counter(login for p in prs for login in {e["login"] for e in reviews(p)}).most_common()]


def first_answer(p):
    """外部貢獻者的 PR，第一次有人回應的時間：別人的審查、留言、關閉，或直接合併。沒有就是 None。"""
    answers = [e["at"] for e in p["events"] or [] if e["by"] == "人" and e["login"] != p["login"] and e["event"] in ("reviewed", "commented", "closed") and e["at"] >= p["created"]]
    return min(answers + ([p["merged"]] if p["merged"] else []), default=None)
