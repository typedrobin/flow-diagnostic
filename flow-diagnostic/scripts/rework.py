"""返工：PR 合併之後 7 天內，同一個地方又要修一次。先找出可能是的，人打開看過、確認是的才算數。只做計算，不連網路。"""
import re
from collections import Counter, defaultdict
from datetime import timedelta

from enough import SETTLED
from figures import mid, rate_spread, spread
from flow import FEW, SOON, evenly, owners, seconds

RATE, GAP = "返工的 PR（%）", "返工隔多久中位數（小時）"
MAYBE, HOW_MANY = "返工的候選", "返工的候選（個）"  # 候選是 [[原本的 PR, 後來修它的, 隔幾小時]]
MOST = 20  # 候選太多時，平均抽這麼多組來確認，再照比例算
ANSWERS = ("是", "不是", "看不出來")
FIX = re.compile(r"\b(hot|bug)?fix(e[sd]|up)?\b|\bbugs?\b|\bregress|\brepair|\bbroken\b|修正|修復|修复|改正|還原|撤回|回退", re.I)
FIX_BRANCH = re.compile(r"(^|/)(hot|bug)?fix(es)?[/_-]", re.I)
SHARED = .2  # 超過這個比例的 PR 都改過的檔案（例如設定、路由），看不出在修哪一個 PR


def undoings(prs, commits):
    """每一次撤回：{誰撤回的: (什麼時候, 撤回哪些 PR)}。誰撤回的是 PR 編號，或直接推上主線的版本代號；看不出撤回哪些的是空的。

    有人寫 PR 編號，有人只寫程式版本的代號，所以標題、說明和主線的 commit 都看。prs 是全部已合併的 PR，包含機器人開的。
    """
    owner, codes, numbers = owners(prs, commits), defaultdict(list), {p["n"] for p in prs}
    for sha in owner:
        codes[sha[:7]].append(sha)
    whose = lambda code: next((owner[sha] for sha in codes[code[:7]] if sha.startswith(code) or code.startswith(sha)), None)
    rows = [(p["merged"], p["n"], p["revert"], p["reverts"], p["undo"]) for p in prs]
    for c in commits:
        if c["line"]:
            by = owner[c["sha"]] or c["sha"][:7]
            rows.append((c["at"], by, c["revert"] and by not in numbers, c["reverts"], c["undo"]))  # PR 裡面自己改來改去的不算，看 PR 的標題
    out = {}
    for at, by, looks, number, undone in rows:
        of = {n for n in (number, *map(whose, undone)) if n and n != by}
        if looks or of:
            out.setdefault(by, (at, set()))[1].update(of)
    return out


def own_places(prs, skip):
    """每個 PR 改到自己的哪些檔案：{PR: 檔案}。文件這類 skip(檔案) 說不看的，和很多 PR 都會改到的共用檔案，都不算。"""
    touched = Counter(f for p in prs for f in set(p["files"]))
    shared = {f for f, n in touched.items() if n >= FEW and n > SHARED * len(prs)}
    return {p["n"]: {f for f in p["files"] if f not in shared and not skip(f)} for p in prs}


def find(prs, end, skip, undone=None):
    """可能是返工的 PR。回傳（看得出來的 PR, {PR: (隔幾秒, 後來修它的)}）。

    prs 是讀過檔案的已合併 PR。撤回的看它寫撤回哪一個。其他的先看標題或分支像不像修正：說明寫了是哪個 PR 造成的，就算給它；
    沒有寫的，算給相同檔案最多的那個 PR，一樣多就算給最近的。
    skip(檔案) 是不看的檔案，例如文件。大家都會改到的共用檔案也不看。最近 7 天才合併的還看不出來，不算進去。
    """
    prs, undone = sorted(prs, key=lambda p: p["merged"]), undoings(prs, ()) if undone is None else undone
    places, by_number = own_places(prs, skip), {p["n"]: p for p in prs}
    found = [(at, n, by) for by, (at, of) in undone.items() for n in of if n not in undone]  # 撤回之後改好再放回去的，只算原本那一次
    for i, later in enumerate(prs):
        if later["n"] in undone or not (FIX.search(later["title"]) or FIX_BRANCH.search(later["branch"])):
            continue
        near = [by_number[n] for n in later["blames"] if n in by_number and n != later["n"]]
        if not near:
            same = lambda p: len(places[p["n"]] & places[later["n"]])
            near = [p for p in prs[:i] if p["merged"] <= later["created"] and later["merged"] - p["merged"] <= SOON and same(p)]
            near = [max(near, key=lambda p: (same(p), p["merged"]))] if near else []
        found += [(later["merged"], p["n"], later["n"]) for p in near]
    fixed = {}
    for at, n, by in sorted(found, key=lambda x: x[0]):
        if n in by_number and timedelta(0) <= at - by_number[n]["merged"] <= SOON:
            fixed.setdefault(n, (seconds(by_number[n]["merged"], at), by))
    seen = [p for p in prs if p["merged"] <= end - SOON and (places[p["n"]] or p["n"] in fixed) and p["by"] != "機器人"]
    return seen, {p["n"]: fixed[p["n"]] for p in seen if p["n"] in fixed}


def to_check(fixed):
    """要打開確認的候選，照原本的 PR 排。太多時平均抽。"""
    return evenly([[n, by, secs / 3600] for n, (secs, by) in sorted(fixed.items())], MOST)


SAFETY = re.compile(r"\bRUSTSEC-|\bCVE-\d|\bGHSA-|\b(security|dependency) (advisor|audit)|安全通報", re.I)
LIKELY, UNSURE, UNLIKELY = "比較可能", "看不出可能性", "不太可能"


def clue(first, later, sure, lines, reported):
    """這一組候選像不像真的返工：（可能性, 原因）。只用來決定先看哪一組，算不算數還是要人確認。

    sure 是後來的有沒有寫明在撤回或修正它。lines 是兩個 PR 的 read_lines()，讀不到是 None。reported 是 {票的編號: 什麼時候開的}。
    """
    if sure:
        return LIKELY, "後來的寫明在修正或撤回前一個 PR"
    if SAFETY.search(later["title"]):
        return UNLIKELY, "在處理套件的安全通報"
    old = [n for n in later["closes"] if reported.get(n) and reported[n] < first["merged"]]
    if old:
        return UNLIKELY, f"#{old[0]} 在前一個 PR 合併之前就有人回報"
    a, b = lines
    if a is None or b is None:
        return UNSURE, "讀不到改了哪幾行"
    both = [f for f in a if f in b]
    touched = sum(len(set(a[f]["寫"]) & set(b[f]["碰"])) for f in both if a[f] and b[f])
    if touched:
        return LIKELY, f"改到或緊鄰前一個 PR 寫的 {touched} 行"
    if not both or any(not a[f] or not b[f] for f in both):
        return UNSURE, "讀不到改了哪幾行"
    return UNLIKELY, "沒有改到前一個 PR 寫的內容"


def named(by):
    return f"#{by}" if isinstance(by, int) else f"直接推上主線的 {by}"


def answers(sure):
    """{(原本, 後來): 是不是返工}，只收看得懂的回答。"""
    return {(x.get("原本"), x.get("後來")): x["是返工"] for x in sure if isinstance(x, dict) and x.get("是返工") in ANSWERS}


def unsettled(metrics, sure):
    """還沒有人打開確認的候選。"""
    done = answers(sure)
    return [pair for pair in metrics.get(MAYBE) or [] if tuple(pair[:2]) not in done]


def settle(metrics, sure):
    """把確認的結果套進量到的數字：只算確認是返工的。還有沒確認的，就沒有數字可以用。只抽了一部分來確認時，照比例算。"""
    pairs, n = metrics.get(MAYBE), metrics.get(SETTLED) or 0
    if pairs is None or n < FEW:
        return metrics
    done, usual = answers(sure), {k: v for k, v in metrics.get("起伏", {}).items() if k not in (RATE, GAP)}
    if unsettled(metrics, sure):
        return {**metrics, RATE: None, GAP: None, "起伏": usual}
    real = [pair[2] for pair in pairs if done[tuple(pair[:2])] == "是"]
    whole = n * len(pairs) / metrics[HOW_MANY] if pairs else n
    neat = lambda x: [round(v, 1) for v in x] if isinstance(x, list) else None if x is None else round(x, 1)
    usual[RATE] = neat(rate_spread(len(real), whole))
    if len(real) >= FEW:
        usual[GAP] = neat(spread(real))
    return {**metrics, RATE: neat(100 * len(real) / whole), GAP: neat(mid(real)), "起伏": usual}
