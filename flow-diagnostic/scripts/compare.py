#!/usr/bin/env python3
"""把這次和上一次的診斷並排：上次的建議做了沒有、每個目標達到沒有、其他指標有沒有變差。

measure.py 會自動寫一次 compare.md。自己量的數字（plan.json 的「自己量的」）補好之後，再跑一次就會一起比：

  python3 compare.py 資料夾

只看每項改善做完之後的資料。資料不夠就寫「還看不出來」；差距在平常的起伏之內，不算改善。
數字達到目標，也可能不是改善的功勞，所以還要看四件事：檢查有沒有少跑、別的數字有沒有變差、改善之前是不是就已經在變好、檢查的設定有沒有又改過。
"""
import json
import math
import re
import sys
from pathlib import Path

import gates
from enough import BARE, EACH, EDITED, ELSEWHERE, HIT, LANDED, MADE, ONCE, PRS, SETTLED, SLOWEST, UNIT, WAITS, WHOLE, counted_by, looked_at, needed
from figures import wide, label, num, quoted, rate_spread, shown, span, table
from flow import ENOUGH, FEW
from gh_api import when
from proof import LESS as RELATIVE, names_of
from rework import GAP, RATE, named, settle, unsettled
from trial import judge, load as trials_in
from version import VERSION, changed, order, reasons

SCOPE = "等待時間看哪些檢查"
SHIP, INSIDE = "合併到上線中位數（小時）", "核對過每個版本的內容"
UNITS = ("（秒）", "（分）", "（小時）", "（%）")
MORE_IS_BETTER = {"每天合併的 PR", "每週上線（次）", ONCE}
UNSURE = "還沒確認是不是返工"
UNCHECKED = "還沒確認把關的檢查"
ASK = {UNSURE: "要先確認返工", UNCHECKED: "要先確認把關的檢查"}
NO_SIDE = {"審查最多的人占（%）", SLOWEST, "最花時間的一段"}  # 變多變少都說不上好壞
CLOSE = .05  # 差不到 5%，不管起伏多小都算差不多
EASED = {WHOLE, "送審到合併中位數（分）", "PR 檢查失敗（%）", "疑似偶發失敗（%）", ONCE}  # 檢查少跑，這些數字也會變好看（還有等待時間）
LESS = {"依改動的檔案略過": "改動和它有關的時候還是會跑", "移到合併之後或排程": "問題會晚一點才發現", "不再擋合併": "它沒有通過，也能合併", "只是改名或重新分組": "檢查的內容沒有變少", "刪掉了": "它以前抓得到的錯，現在沒有檢查會抓"}  # 檢查為什麼變少，五選一


def reached(value, goal):
    """目標寫成 "<= 135" 或 ">= 80"。"""
    m = re.fullmatch(r"\s*(<=|>=)\s*(-?[\d.]+)\s*", str(goal))
    if not m or not isinstance(value, (int, float)):
        return "要自己看"
    return "達到" if (value <= float(m[2]) if m[1] == "<=" else value >= float(m[2])) else "**沒達到**"


def aim(metric, goal):
    m = re.fullmatch(r"\s*(<=|>=)\s*(-?[\d.]+)\s*", str(goal))
    if not m:
        return str(goal or "—")
    text = shown(metric, float(m[2]))
    if float(m[2]) == 0 and m[1] == "<=" or float(m[2]) == 100 and m[1] == ">=" and metric.endswith("（%）"):  # 已經到頭了，不會更低或更高
        return text
    return text + (" " if text[-1].isascii() else "") + ("以下" if m[1] == "<=" else "以上")


def differ(metric, old, now):
    """差多少。一般的數字用百分比，本來就是百分比的用百分點。"""
    if metric.endswith("（%）"):
        return f"{now - old:+.1f}".replace(".0", "") + " 個百分點"
    return f"{now / old - 1:+.0%}" if old else f"從 0 變成 {num(now)}"


def change(metric, old, now, usual=(None, None), better=None):
    """變化，加上能不能當真。usual 是兩次平常的起伏；better 是 -1（少才好）、1（多才好）或 None（說不上好壞）。"""
    if isinstance(old, str) and isinstance(now, str):
        return "沒變" if old == now else "變了"
    if not all(isinstance(v, (int, float)) for v in (old, now)):
        return "—"
    if now == old:
        return "沒變"
    text, close = differ(metric, old, now), abs(now - old) < CLOSE * abs(old)
    if close or any(r and r[0] <= v <= r[1] for r, v in zip(usual, (now, old))):
        return text + "，平常的起伏之內"
    return text + ("，**變差**" if better and (now - old) * better < 0 else "")


def fewer(old, now):
    """比上次少跑的檢查：{名稱: (上次, 這次)}。差距可能只是剛好的不算。上次沒有留下紀錄就是 None。"""
    if EACH not in old:
        return None
    new, out = now.get(EACH) or {}, {}
    for name, was in (old[EACH] or {}).items() if new else ():
        got = new.get(name) or {"有跑": 0, "總共": max(x["總共"] for x in new.values())}
        both = (was["有跑"] + got["有跑"]) / (was["總共"] + got["總共"])
        chance = 2.58 * math.sqrt(both * (1 - both) * (1 / was["總共"] + 1 / got["總共"]))
        if was["有跑"] / was["總共"] - got["有跑"] / got["總共"] > chance or got["有跑"] and got["每次幾項"] < was["每次幾項"]:
            out[name] = was, got
    return out


def often(check):
    """一項檢查多常跑、要多久。"""
    part = "每次推送都跑" if check["有跑"] == check["總共"] else f"{100 * check['有跑'] / check['總共']:.0f}% 的推送會跑"
    return part + (f"，每次 {num(check['每次幾項'])} 項" if check["每次幾項"] > 1 else "") + f"，中位數 {span(check['中位數（秒）'])}"


def few_names(names):
    return "、".join(names[:3]) + (f"等 {len(names)} 項" if len(names) > 3 else "")


def cannot_split(metric, halves):
    """為什麼看不出改善之前是不是就已經在變好；看得出來就是空的。"""
    if not halves:
        return "沒有上次的原始資料"
    return f"上次的資料分成前後兩半之後，每一半不到 {ENOUGH} 筆" if min(looked_at(metric, h) or 0 for h in halves) < ENOUGH else ""


def already(metric, halves, numbers, better):
    """改善之前是不是就已經在變好：拿上次的前半段和後半段比，再拿後半段和這次比。不是就是空的。"""
    if cannot_split(metric, halves):
        return ""
    (first, then), value = (h.get(metric) for h in halves), numbers.get(metric)
    usual = lambda *many: [m.get("起伏", {}).get(metric) for m in many]
    clear = lambda a, b, sides: all(isinstance(v, (int, float)) for v in (a, b)) and (b - a) * better > 0 and "起伏" not in change(metric, a, b, sides)
    if not clear(first, then, usual(*halves)):
        return ""
    more = f"這次又變了 {differ(metric, then, value)}，所以只有這一部分可能是這次改善的功勞" if clear(then, value, usual(halves[1], numbers)) else "這次沒有再變好，所以不能算成這次改善的功勞"
    return f"- {label(metric)}：上次的前半段是 {shown(metric, first)}，後半段已經是 {shown(metric, then)}。和後半段比，{more}。"


def kinds(old, now):
    """有跑和沒跑同一項檢查的推送，各自等多久。會跑的比例變了，混在一起的中位數就會跟著變。回傳表格的每一列；比例差不多的不列。"""
    rows = []
    for name, x in (now.get(EACH) or {}).items():
        was, key = (old.get(EACH) or {}).get(name) or {}, "沒跑時等多久（秒）"
        if key not in was or key not in x or abs(was["有跑"] / was["總共"] - x["有跑"] / x["總共"]) < .1:
            continue
        for said, waited, count in (("有跑", "有跑時等多久（秒）", lambda c: c["有跑"]), ("沒跑", key, lambda c: c["總共"] - c["有跑"])):
            rows.append([name, said, *(f"{span(c[waited])}（{count(c)} 次）" for c in (was, x))])
    return rows[:10]


def ranged(sample, folder):
    """用試跑量的，把真正量到的範圍一起帶上。"""
    trials = trials_in(folder)[0] if names_of(sample) else {}
    found = [r["範圍（%）"] for n in names_of(sample) if n in trials and "範圍（%）" in (r := judge(trials[n]))]
    return {**sample, "範圍": found[0]} if found else sample


def usual_of(sample):
    """自己量的數字平常的起伏：試跑過的用真正量到的範圍；比例看抽了幾筆，時間抓一成，數出來的個數沒有起伏。"""
    value, n = sample.get("數值"), sample.get("看了幾筆")
    if sample.get("範圍") or sample["指標"].endswith(RELATIVE):
        return sample.get("範圍") or [value, value]
    if not isinstance(value, (int, float)):
        return None
    return rate_spread(value * n / 100, n) if sample["指標"].endswith("（%）") and n else [value * .9, value * 1.1] if sample["指標"].endswith(("（秒）", "（分）", "（小時）")) else [value, value]


def fresh(sample, last):
    """這次真的量過。從上次的計畫照抄過來的，還沒量：數字一樣，日期也不比上次晚。"""
    until = ((last["metrics"] or {}).get("to") or "")[:10]
    same = [x.get("哪天量的") or "" for x in last["plan"]["自己量的"] if all(x.get(k) == sample.get(k) for k in ("指標", "數值", "看了幾筆"))]
    return sample.get("數值") is not None and not any((sample.get("哪天量的") or "") <= max(day, until) for day in same)


def versions(last, now, redone):
    """兩次的版本不同時的警告：哪些受影響、哪些照比、哪些第一次量。"""
    was, old = last["版本"], last["metrics"] or {}
    if was == VERSION:
        return []
    if order(was) > order(VERSION):
        return [f"**注意：版本不同（上次 {was}，這次 {VERSION}）。**上次用的比較新，數字可能有偏差，請先更新到最新版再比。", ""]
    moved = {k: why for k, why in changed(was).items() if k in old}
    out = [f"**注意：版本不同（上次 {was}，這次 {VERSION}），量的項目和算法可能不一樣。**", ""]
    if redone:
        out += ["- 已經用這次的算法重算上次的資料，下面的「上次」是重算過的，可以直接比。" + (f"原本受影響的是：{reasons(moved, quoted)}。" if moved else "")]
    elif moved:
        out += [f"- 不能直接比：{reasons(moved, quoted)}。沒有上次的原始資料，不能重算。"]
    else:
        out += ["- 兩次都有的數字，算法沒有改，照樣可以比。"]
    if old and not redone:
        plain = lambda s: {k for k, v in s.items() if (k.endswith(UNITS) or k in MORE_IS_BETTER) and v is not None}
        gone, new = plain(old) - set(now), plain(now) - set(old)
        out += [f"- 這次沒有再量：{quoted(sorted(gone))}。"] if gone else []
        out += [f"- 這次第一次量：{quoted(sorted(new))}。"] if new else []
    return out + [""]


def lines(last, now, after, hand, why, sure=(), checks=()):
    """compare.md 的每一行。after 是 {做完的時間: 之後的指標}；hand 是這次自己量的 {指標: 那一筆}；why 是檢查變少的原因 {檢查: 原因}；sure 是這次確認過的返工；checks 是這次確認過的把關的檢查。"""
    old, redone, windows = last["metrics"] or {}, after.get("上次重算"), after.get("做完之後") or {}
    sure = [*last["plan"].get("返工確認", []), *sure]
    maybe = {tuple(pair[:2]): pair[2] for numbers in (redone or old, *(windows.values() or [now])) for pair in unsettled(numbers, sure)}  # 兩次都要確認過才能比
    old, redone, now, windows = settle(old, sure), redone and settle(redone, sure), settle(now, sure), {t: settle(numbers, sure) for t, numbers in windows.items()}
    then = [*checks, *last["plan"].get("把關確認", [])]  # 上次的檢查以上次確認的為準；上次沒有確認的，用這次補上的
    unopened = {"上次": gates.unsettled(redone or old, then), "這次": [x for numbers in windows.values() or [now] for x in gates.unsettled(numbers, checks)]}
    old, redone, now, windows = gates.settle(old, then), redone and gates.settle(redone, then), gates.settle(now, checks), {t: gates.settle(numbers, checks) for t, numbers in windows.items()}
    after = {**after, "上次的前後半": [gates.settle(half, then) for half in after.get("上次的前後半") or []]}
    before, moved = redone or old, {} if redone else changed(last["版本"])
    live, names = {str(x["編號"]): x["時間"] for x in last["做完"] if x["時間"]}, [str(x["編號"]) for x in last["做完"]]
    asked, results, rows, credit, doubt, blind = {x["指標"]: x for x in last["plan"]["自己量的"]}, [], [], [], {}, False
    apart = False  # 有目標達到了，但看不出獨立驗證有沒有變差
    aims = {g["指標"]: g.get("目標") for g in last["plan"]["目標"]}

    def cannot(metric, numbers):
        """兩次看的東西不同，不能比的原因；可以比就是空的。"""
        if WAITS.match(metric):
            differs = old.get(SCOPE) and numbers.get(SCOPE) and old[SCOPE] != numbers[SCOPE]
            return "看的檢查不同，不能比" if differs else "算法不同，不能比" if metric in moved else ""
        if metric in moved:
            return "算法不同，不能比"
        if metric == SHIP and bool(before.get(INSIDE)) != bool(numbers.get(INSIDE)):  # 只照時間推算的偏短，不能和核對過的比
            return f"{'這次' if before.get(INSIDE) else '上次'}沒有核對版本的內容，不能比"
        if metric in (RATE, GAP) and (unsettled(before, sure) or unsettled(numbers, sure)):
            return UNSURE
        hidden = before and before.get(LANDED) is None and (numbers.get(LANDED) or 0) * 10 > (numbers.get(PRS) or 0)
        if hidden and counted_by(metric, old) in (PRS, MADE, SETTLED):
            return "上次少算了另外推上主線的 PR，不能比"
        if metric != BARE:
            return ""
        if before.get(BARE) is not None and gates.GATES not in before:
            return "上次沒有記下靠哪些檢查把關，不能比"
        return UNCHECKED if gates.unsettled(before, then) or gates.unsettled(numbers, checks) else ""

    def got_worse(metric, numbers):
        """這個數字比上次變差了多少；沒有就是空的。"""
        if metric in (BARE, SHIP) and cannot(metric, numbers):
            return ""
        mine = metric not in now
        a, b = ((asked.get(metric) or {}).get("數值"), (hand.get(metric) or {}).get("數值")) if mine else (before.get(metric), numbers.get(metric))
        sides = [usual_of(s[metric]) if metric in s else None for s in (asked, hand)] if mine else [s.get("起伏", {}).get(metric) for s in (before, numbers)]
        up = metric in MORE_IS_BETTER or ">=" in str(aims.get(metric)) or (asked.get(metric) or {}).get("越高越好")
        bad = "變差" in change(metric, a, b, sides, 1 if up else -1)
        return f"{label(metric)} 從 {shown(metric, a)} 變成 {shown(metric, b)}" if bad else ""

    for g in last["plan"]["目標"]:
        metric, wanted = g["指標"], [str(i) for i in g.get("靠哪幾項") or names]
        ready = [i for i in wanted if i in live]
        begun = max((live[i] for i in ready), key=when, default=None)
        numbers, mine = windows.get(begun) or now, metric not in now
        sample = hand.get(metric) or {} if mine else {}
        first, kept = g.get("原本"), g.get("原本") in (None, old.get(metric))
        if kept and not mine:  # 目標就是上次訂的：用上次的數字（重算過就用重算的）
            first = before.get(metric)
        value = sample.get("數值") if mine else numbers.get(metric)
        key, need = counted_by(metric, old), g["需要"] if isinstance(g.get("需要"), int) else needed(metric, old)
        have, unit = (sample.get("看了幾筆") or 0, "筆") if mine else (numbers.get(key) or 0, UNIT[key])
        sides = [usual_of(s) if (s := asked.get(metric) if kept or first == (asked.get(metric) or {}).get("數值") else None) else None, usual_of(sample) if sample else None] if mine \
            else [before.get("起伏", {}).get(metric) if kept else None, numbers.get("起伏", {}).get(metric)]
        moves, result = "還看不出來", None
        if not ready:
            moves, result = "—", "建議還沒做"
        elif mine and not sample:
            moves, result, value = "—", "還沒量", None
        elif not mine and cannot(metric, numbers) not in ("", *ASK):
            moves, result = cannot(metric, numbers), "不能比"
        elif have >= need and not mine and cannot(metric, numbers):
            moves = cannot(metric, numbers)
            result = f"**{ASK[moves]}**"
        elif have < need or value is None:
            result, value = f"還看不出來（要 {need} {unit}，" + (f"這次只看了 {have} 筆）" if mine else f"現在 {have} {unit[0]}）"), value if have >= FEW else None
        else:
            better = 1 if ">=" in str(g.get("目標")) else -1
            moves, result = change(metric, first, value, sides, better), reached(value, g.get("目標"))
            guards = g.get("不能變差", [BARE] if metric != BARE else [])
            worse = [x for name in guards if (x := got_worse(name, numbers))]
            gone = fewer(before, numbers) if WAITS.match(metric) or metric in EASED else {}
            unsaid = [name for name in gone or {} if why.get(name) not in LESS]
            if result == "達到" and worse:
                result = f"**不算達到**（{'；'.join(worse)}）"
            elif result == "達到" and (left := [name for name in guards if name not in now and name not in hand]):
                result = f"**還沒量**（不能變差的{quoted(left)}還沒有再量）"
            elif result == "達到" and (asks := [ASK[x] for name in guards if (x := cannot(name, numbers)) in ASK]):
                result = f"**{asks[0]}**（不能變差的數字還沒確認）"
            elif result == "達到" and unsaid:
                result = f"**要先查原因**（{few_names(unsaid)} 變少了）"
            elif result == "達到" and gone:
                result += f"（{few_names([f'{name}：{why[name]}' for name in gone])}）"
            if result.startswith("達到") and kept and not mine and metric in (loose := wide(before)) and loose[metric][0] <= value <= loose[metric][1]:
                result = "還看不出來（還在平常的起伏之內）"  # 範圍很大的數字，什麼都沒改也可能碰巧達到
            apart |= result.startswith("達到") and BARE in guards and "靠哪些檢查" in cannot(BARE, numbers)
            blind |= gone is None
            if kept and not mine:
                halves = after.get("上次的前後半")
                credit += [x] if (x := already(metric, halves, numbers, better)) else []
                if result.startswith("達到") and (unknown := cannot_split(metric, halves)):
                    doubt.setdefault(unknown, []).append(metric)
        results.append(re.split("[（*]", result.strip("*"))[0])
        hope = g.get("預期")
        rows.append([label(metric), shown(metric, first), shown(metric, value), moves, shown(metric, hope) + (f"（{differ(metric, first, hope)}）" if all(isinstance(v, (int, float)) for v in (hope, first)) and first else ""),
                     aim(metric, g.get("目標")), result, (f"{begun[:10]} 起 " if begun and not mine else "") + f"{have} {unit}" if ready and (have or not mine) else "—"])

    out = ["# 和上次比較", "", f"上次：{old['from'][:10]} 到 {old['to'][:10]}，" + (f"{num(old[PRS])} 個 PR，" if old.get(PRS) else "") + f"版本 {last['版本']}。" if old else f"上次：版本 {last['版本']}，沒有找到量測的數字。",
           f"這次：到 {now['to'][:10]}，版本 {VERSION}。每個目標只看它靠的建議做完之後的資料。", "", *versions(last, now, redone)]
    out += ["## 上次的建議做了沒有", "", *([] if live else ["上次的建議都還沒做，沒有改善可以比較。下面只列出現在的數字。", ""]),
            *table(["編號", "做什麼", "做了嗎", "什麼時候做完", "PR"], [[x["編號"], x["做什麼"], "做了" if x["時間"] else "沒做", x["時間"][:10] if x["時間"] else "—", "、".join(f"#{n}" for n in x["PR"]) or "—"] for x in last["做完"]])]
    if rows:
        others = [f"、{name} {n} 項" for name in ("不算達到", "要先查原因", *ASK.values(), "建議還沒做", "還沒量", "不能比", "要自己看") if (n := results.count(name))]
        out += ["## 目標達到了沒有", "", f"有目標的 {len(rows)} 項：達到 {results.count('達到')} 項、沒達到 {results.count('沒達到')} 項、還看不出來 {results.count('還看不出來')} 項{''.join(others)}。", "",
                *table(["指標", "上次", "這次", "變化", "預期", "目標", "結果", "看了多少資料"], rows)]
    if maybe:
        out += ["## 還要確認的返工", "", f"這幾組是程式推算的，不一定真的是返工。逐一打開，確認後面的是不是在修前面的 PR 造成的問題，寫進 plan.json 的「返工確認」，再跑一次 compare.py。沒有確認，就不能比「{label(RATE)}」："
                + "、".join(f"#{n} → {named(by)}（隔 {span(hours * 3600)}）" for (n, by), hours in maybe.items()) + "。", ""]
    if any(unopened.values()):
        out += ["## 還要確認的檢查", "", f"這幾項檢查是綠燈，但還不知道是不是真的有確認過內容。打開設定檔看，寫進 plan.json 的「把關確認」，再跑一次 compare.py。沒有確認，就不能比「{label(BARE)}」。上次的檢查，要看當時的設定檔。", "",
                *table(["哪一次", "檢查", "幾個 PR 靠它", "還缺什麼"], [[which, name, f"{n} 個", lack] for which, rows in unopened.items() for name, (n, lack) in {name: (n, lack) for name, n, lack in rows}.items()])]
    ends = [w for w in windows.values() if w.get(EACH)]
    gone = {name: x for w in ends for name, x in (fewer(before, w) or {}).items()}
    if gone:
        where = lambda name: "、".join(ends[-1].get(ELSEWHERE, {}).get(name) or [])
        now_runs = lambda name, got: often(got) if got["有跑"] else "有跑，但不用等它通過" if "PR" in where(name) else "沒有跑"
        out += ["## 比上次少跑的檢查", "", f"等待時間變短，也可能只是因為少檢查了。每一項都要查清楚為什麼變少，寫進 plan.json 的「變少的檢查」，例如 {{\"{next(iter(gone))}\": \"移到合併之後或排程\"}}，再跑一次 compare.py。原因只能寫這五種：{'、'.join(LESS)}。", "",
                *table(["檢查", "上次", "這次", "現在還在哪裡跑", "為什麼變少"], [
                    [name, often(was), now_runs(name, got), "—" if got["有跑"] else where(name) or "看不到它在別的地方跑", f"{why[name]}：{LESS[why[name]]}" if why.get(name) in LESS else "**還沒寫**"] for name, (was, got) in gone.items()])]
    alike = kinds(before, ends[-1]) if ends else []
    if alike:
        out += ["## 同一種推送放在一起比", "", "這幾項檢查，會跑的推送變多或變少了。不必跑的推送本來就比較快，所以整體的中位數會跟著變，不一定是檢查變快。同一種推送的時間有變短，才是真的變快。不到 5 次的看不出來。", "",
                *table(["檢查", "這一次推送有沒有跑", "上次", "這次"], alike)]
    quick = [f"{name}（{span(was['中位數（秒）'])} → {span(x['中位數（秒）'])}）" for name, x in (ends[-1][EACH] if ends else {}).items()
             if name not in gone and (was := (before.get(EACH) or {}).get(name)) and was["中位數（秒）"] >= 60 and x["中位數（秒）"] * 2 <= was["中位數（秒）"]]
    out += [f"這幾項檢查的時間少了一半以上：{few_names(quick)}。打開上次和這次的記錄，看各跑了幾個測試，確認不是因為測試變少。", ""] if quick else []
    out += ["上次沒有留下每一項檢查的紀錄，看不出有沒有檢查比上次少跑。看這段期間改過的檢查設定檔，確認沒有。", ""] if blind else []
    out += [f"上次沒有記下靠哪些檢查把關，也沒有原始資料可以重算，所以「{label(BARE)}」不能比，看不出有沒有變差。報告要說明。", ""] if apart else []
    out += [x for unknown, metrics in doubt.items() for x in (f"看不出{quoted(metrics)}在改善之前是不是就已經在變好：{unknown}。", "")]
    out += ["## 改善之前就已經在變好的", "", *credit, ""] if credit else []
    ours, more = {n for x in last["做完"] for n in x["PR"]}, dict(pair for w in windows.values() for pair in (w.get(EDITED) or {}).get("改過設定的 PR") or [])
    more = [f"{named(by)}（{at}）" for by, at in sorted(more.items(), key=lambda kv: kv[1]) if by not in ours]
    if more:
        out += ["## 檢查的設定又改過", "", f"上次的改善做完之後，又有 {len(more)} 個改動改過檢查的設定：{'、'.join(more[-10:])}{'（最近 10 個）' if len(more) > 10 else ''}。所以等待時間和失敗比例的變化，不一定全部是上次建議的功勞。", ""]
    again = [x for x in last["plan"]["自己量的"] if x["指標"] not in hand]
    if again:
        timed = [x for x in again if x["指標"].endswith((*UNITS[:3], RELATIVE)) and not x.get("每天幾筆")]
        out += ["## 還要自己量的", "", "照上次同樣的方法、看差不多的筆數再量一次，寫進 plan.json 的「自己量的」，再跑一次 compare.py。", "",
                *([f"{quoted([x['指標'] for x in timed])}是在電腦上量的，換一台電腦就不一樣。把改善前和現在的版本放在同一台電腦，用試跑輪流各跑 5 次，看少了幾 %。上次的目標寫的是秒數時，這次的數字寫成：上次的秒數 ×（1 − 少的比例）。", ""] if timed else []),
                *table(["指標", "上次", "看了幾筆", "怎麼量"], [[label(x["指標"]), shown(x["指標"], x.get("數值")), x.get("看了幾筆", "—"), x.get("怎麼量", "—")] for x in again])]

    tried = [t for t in last.get("試跑") or [] if isinstance(t, dict) and isinstance(t.get("結論"), dict)]
    if tried:
        said = lambda r: f"{'少' if r['少多少（%）'] >= 0 else '多'} {abs(r['少多少（%）']):.0f}%" if "少多少（%）" in r else "—"
        out += ["## 上次試過的改動", "", "上次在副本裡試過的結果。沒有用的不必再試一次，除非專案或工具變了。", "", *table(["試了什麼", "結論", "差多少", "當時寫的主張"], [[t.get("名稱"), t["結論"].get("結論"), said(t["結論"]), t.get("主張")] for t in tried])]

    begun, rows, aimed = max(live.values(), key=when, default=None), [], {g["指標"] for g in last["plan"]["目標"]}
    numbers = windows.get(begun) or now
    for metric in before:
        if metric in aimed or metric not in numbers or not (metric.endswith(UNITS) or metric in MORE_IS_BETTER | NO_SIDE) or (before[metric] is None and numbers[metric] is None and cannot(metric, numbers) not in ASK):
            continue
        if cannot(metric, numbers):
            moves = cannot(metric, numbers)
        elif not live or (numbers.get(counted_by(metric, old)) or 0) < ENOUGH:
            moves = "還看不出來" if live else "—"
        else:
            moves = change(metric, before[metric], numbers[metric], [s.get("起伏", {}).get(metric) for s in (before, numbers)], None if metric in NO_SIDE else 1 if metric in MORE_IS_BETTER else -1)
        rows.append([label(metric), shown(metric, before[metric]), shown(metric, numbers[metric]), moves])
    rows += [[label(metric), "—", shown(metric, numbers[metric]), "上次沒有量，不能比"] for metric in (ONCE, HIT) if before and metric not in before and metric not in aimed and numbers.get(metric) is not None]
    if rows:
        out += ["## 其他指標", "", f"沒有訂目標，看有沒有變差。這次看的是 {(begun or numbers['from'])[:10]} 之後的資料。", "", *table(["指標", "上次", "這次", "變化"], rows)]
    return out


def write(out):
    out = Path(out)
    load = lambda name: json.loads((out / name).read_text(encoding="utf-8")) if (out / name).exists() else {}
    last = load("previous.json")
    plan, dictionary = load("plan.json"), lambda x: x if isinstance(x, dict) else {}
    hand = {x["指標"]: ranged(x, out) for x in plan.get("自己量的") or [] if fresh(x, last)}
    (out / "compare.md").write_text("\n".join(lines(last, load("metrics.json"), load("after.json"), hand, dictionary(plan.get("變少的檢查")), plan.get("返工確認") or [], plan.get("把關確認") or [])), encoding="utf-8")


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if len(argv) != 1 or not (Path(argv[0]) / "previous.json").exists() or not (Path(argv[0]) / "after.json").exists():
        sys.exit("用法：python3 compare.py 資料夾。資料夾裡要先有 ready.py 和 measure.py 的結果")
    write(argv[0])
    print(f"完成：{Path(argv[0]) / 'compare.md'}")


if __name__ == "__main__":
    main()
