"""把握照證據決定：從試跑的紀錄和逐筆看過的判斷，算出每個問題的把握最高可以寫到哪一級。只做計算，不連網路。

規則寫在 references/evidence.md。寫得比紀錄撐得起的高就不能打包；寫得比較低沒有關係。
"""
import re

import facts
from flow import ENOUGH
from plain import split
from trial import AFTER, BEFORE, CANNOT, FAIL, FASTER, FEWER, TIME, card, judge

KINDS = {"等待時間": TIME, "可靠度": FAIL, "合作方式": None}
LEVELS = "低中高"
AGAIN = 10  # 合作方式要重看幾筆
LESS = "比改善前少（%）"  # 自己量的時間，用比例訂目標，換一台電腦也能比


def cap(level, x):
    """兩級裡面比較低的。"""
    return x if LEVELS.index(x) < LEVELS.index(level) else level


def together(x):
    """合作方式最高可以寫到哪一級：看了幾筆、重看有沒有一樣、有沒有真的造成問題。"""
    seen, again = x.get("逐筆看過"), x.get("重看")
    seen, again = seen if isinstance(seen, dict) else {}, again if isinstance(again, dict) else {}
    if not seen:
        return "低", ["沒有寫「逐筆看過」哪些 PR、issue 或開工單"]
    why, wanted = [], min(AGAIN, len(seen))
    if len(seen) < ENOUGH and not x.get("全部"):
        why.append(f"只看了 {len(seen)} 筆，不到 {ENOUGH} 筆。全部就只有這麼多的話，加「全部」說明")
    if len(set(again) & set(seen)) < wanted:
        why.append(f"只重看 {len(set(again) & set(seen))} 筆，要重看 {wanted} 筆")
    differs = [str(k) for k in again if k in seen and again[k] != seen[k]]
    if differs:
        why.append(f"{'、'.join(differs)} 重看的判斷不一樣")
    if not x.get("造成問題的例子"):
        why.append("沒有寫「造成問題的例子」")
    return ("中" if why else "高"), why


def ceiling(x, trials):
    """這份證據最高可以寫到哪一級，和不能更高的理由。"""
    level, why, names = "高", [], x.get("試跑") or []
    if x["重點"] == "合作方式":
        return together(x)
    if not names:
        return "中", ["沒有試跑過"]
    for name in names:
        r = judge(trials[name])
        level = cap(level, r["把握最高"])
        why += [f"試跑「{name}」{r['結論']}{'，' + '；'.join(r['理由']) if r['理由'] else ''}"] if r["把握最高"] == "低" or r["理由"] else [f"試跑「{name}」次數不夠"] if r["把握最高"] == "中" else []
        if x["重點"] == "等待時間" and level == "高":
            lost = [k for k in ("卡在哪", *(() if r["說得準"] else ("怎麼看出來的",))) if not x.get(k)]
            if lost:
                level = "中"
                why.append(f"沒有寫「{'」「'.join(lost)}」" + ("" if r["說得準"] else "。程式說不準電腦在忙什麼，要用別的方法說明"))
    return level, why


def told(t, chunk):
    """報告的這一段，有沒有寫到試跑量到的數字。"""
    r = judge(t)
    if t["比什麼"] == TIME:
        found = [f for f in facts.read(chunk) if f["kind"] == "時間"]
        return all(any(abs(f["value"] - r[side]) <= max(f["off"], .05) + 1e-6 for f in found) for side in (BEFORE, AFTER) if side in r)
    found = {f["value"] for f in facts.read(chunk) if f["kind"] == "個數"}
    return {n for side in (BEFORE, AFTER) for n in r.get(side, ())} <= found


def names_of(x):
    """「試跑」寫一個名稱或一串都可以。"""
    names = x.get("試跑") or []
    return [names] if isinstance(names, str) else list(names)


def check(problems, plan, trials, foreign):
    """每個問題的證據。problems 是報告的「問題與原因」；不是繁體中文的報告看不懂內容，只核對筆數和計畫。"""
    out, seen, given = [], split(problems, "問題"), [x for x in plan.get("證據") or [] if isinstance(x, dict)]
    if not problems.strip():
        return []
    if not foreign and not seen:
        return ["「問題與原因」的每個問題，小標題要寫成「問題 1：」這樣，才知道證據是哪一個問題的"]
    numbered = {}
    for x in given:
        if str(x.get("問題")) in numbered:
            out.append(f"plan.json 的「證據」有兩筆都是問題 {x.get('問題')}，合成一筆")
        numbered[str(x.get("問題"))] = {**x, "試跑": names_of(x)}
    if foreign:
        count = problems.count("<!-- 把握 -->")
        out += [f"報告有 {count} 個問題，plan.json 的「證據」有 {len(numbered)} 筆，要一樣多"] if count != len(numbered) else []
    else:
        out += [f"問題 {i} 沒有證據：plan.json 的「證據」要有一筆，寫清楚把握和根據" for i in seen if i not in numbered]
        out += [f"plan.json 的「證據」有問題 {i}，但報告沒有問題 {i}" for i in numbered if i not in seen]
    for i, x in numbered.items():
        if x.get("重點") not in KINDS or x.get("把握") not in tuple(LEVELS):
            out.append(f"問題 {i} 的證據：「重點」只能寫{'、'.join(KINDS)}，「把握」只能寫高、中、低")
            continue
        lost = [n for n in x["試跑"] if n not in trials]
        if lost:
            out.append(f"問題 {i} 的證據找不到試跑「{'」「'.join(lost)}」。名稱要和試跑檔案裡的一樣，檔案要放在同一個資料夾")
            continue
        wrong = [n for n in x["試跑"] if trials[n]["比什麼"] != KINDS[x["重點"]]]
        if wrong:
            out.append(f"問題 {i} 的證據用錯試跑「{'」「'.join(wrong)}」：等待時間要用比時間的試跑，可靠度要用比失敗的試跑，合作方式不能用試跑")
            continue
        if not x["試跑"] and not x.get("根據") and not (x["重點"] == "合作方式" and x.get("逐筆看過")):
            out.append(f"問題 {i} 的證據沒有試跑，要寫「根據」：看了哪些紀錄、怎麼換算，或只讀了哪些檔案")
        most, why = ceiling(x, trials)
        if LEVELS.index(x["把握"]) > LEVELS.index(most):
            out.append(f"問題 {i} 的把握寫「{x['把握']}」，照證據最高只能寫「{most}」：{'；'.join(why)}")
        if foreign or i not in seen:
            continue
        said = re.search(r"把握\**\s*[：:]\s*\**\s*(高|中|低)", seen[i])
        if said and said[1] != x["把握"]:
            out.append(f"問題 {i} 的把握，報告寫「{said[1]}」，plan.json 的證據寫「{x['把握']}」，要一樣")
        out += [f"問題 {i} 沒有寫到試跑「{n}」的數字。「把握」那一行照抄試跑印出來的那一句" for n in x["試跑"] if not told(trials[n], seen[i])]
    return out


def check_ideas(ideas, trials):
    """這次新的建議列的試跑，要真的有用。可能只是剛好的，不算有用。"""
    out = []
    for x in ideas:
        for name in names_of(x):
            if name not in trials:
                out.append(f"建議 {x.get('編號')} 找不到試跑「{name}」")
                continue
            r = judge(trials[name])
            if r["結論"] not in (FASTER, FEWER) or r.get("值得做") is False:
                out.append(f"建議 {x.get('編號')} 列的試跑「{name}」{'照當初說的不值得做' if r['結論'] == FASTER else r['結論']}，不能當建議的根據。寫進「不建議做的」，說明試過什麼")
    return out


def check_hand(plan, trials, carried, before=()):
    """自己量的時間要用比例訂目標；寫了少幾 %，就要和試跑的一樣。carried 是沿用上次的目標，before 是上次自己量的。"""
    copied = {(x.get("指標"), x.get("數值"), x.get("哪天量的")) for x in before}  # 這次沒有再量，試跑的檔案在上次的壓縮檔裡
    out, mine = [], {x.get("指標"): x for x in plan["自己量的"]}
    for g in plan["目標"]:
        name = str(g.get("指標"))
        if name in mine and name.endswith(("（秒）", "（分）", "（小時）")) and not mine[name].get("每天幾筆") and name not in carried:
            out.append(f"「{name}」換一台電腦就不能比，不能當目標。改用「{name.rsplit('（', 1)[0]}{LESS}」：原本是 0，下次把改善前和現在的版本放在同一台電腦輪流再量。從紀錄數出來的時間，加上「每天幾筆」")
    for name, x in mine.items():
        if not str(name).endswith(LESS) or not x.get("數值") or (name, x["數值"], x.get("哪天量的")) in copied:
            continue
        used = names_of(x)
        if not used or used[0] not in trials:
            out.append(f"自己量的「{name}」要寫「試跑」的名稱，試跑的檔案也要在。這次還沒有改善的話，數值寫 0")
            continue
        r = judge(trials[used[0]])
        if r["結論"] == CANNOT or "少多少（%）" not in r:
            out.append(f"自己量的「{name}」用的試跑「{used[0]}」{r['結論']}，不能用")
        elif abs(r["少多少（%）"] - x["數值"]) > .06:
            out.append(f"自己量的「{name}」寫 {x['數值']}，試跑「{used[0]}」量到的是 {r['少多少（%）']}")
    return out


def cards(trials):
    """每一次試跑的完整記錄，放進附錄。"""
    return "\n".join(["## 試跑的記錄", "", "診斷的時候在副本裡試改，每一次都留著，沒有用的也一樣。改前是現在的樣子，改後是試改的樣子。", "", *map(card, trials.values())]) if trials else ""
