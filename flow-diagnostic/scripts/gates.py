#!/usr/bin/env python3
"""合併之前靠哪些檢查把關，那些檢查是不是真的有確認過內容。

檢查是綠燈，不代表有人看過：可能是 AI 審自己寫的程式，可能 AI 那一步根本沒有執行，也可能只看標題的格式。
程式從名稱分不出來，所以先列出來，等人打開設定檔確認、寫進 plan.json 的「把關確認」，才算比例。確認完之後看數字：

  python3 gates.py 資料夾
"""
import json
import re
import sys
from collections import Counter
from pathlib import Path

from collect import which_ai
from enough import BARE
from figures import rate_spread, share, table
from flow import ENOUGH, FEW, UNKNOWN_AI, reviews, writers

GATES = "合併前靠什麼把關"  # 每一種 PR 靠哪些檢查，確認之後用它算比例
LOOKED, HOW_MANY = "看過獨立驗證的 PR（個）", "沒有獨立驗證的 PR（個）"
REAL, AI, FORM, UNSEEN = KINDS = ("真的檢查", "AI 審查", "只看格式", "看不出來")
AROUND = re.compile(r"(Set up job|Complete job|Post .*)$")  # GitHub 自己加的步驟
EXAMPLE = {"檢查": "test", "是什麼": REAL, "哪一步": "Run tests", "怎麼看出來的": "設定檔執行全部的測試"}


def collect_all(prs, whole, bare, about):
    """記下每一種 PR 靠哪些檢查。prs 是 [(PR, {檢查: 通過的那幾次})]，bare 是已經確定沒有的。同樣的檢查、同一家 AI 寫的放在一起。"""
    groups, checks = {}, {}
    for p, found in prs:
        rows = []
        for name, times in sorted(found.items()):
            seen = checks.setdefault(name, {"設定檔": [], "步驟": []})
            off = None if any(c["skipped"] is None for c in times) else set.intersection(*(set(c["skipped"]) for c in times))
            rows.append((name, None if off is None else tuple(sorted(x for x in off if not AROUND.match(x)))))
            for key, more in (("設定檔", [c["flow"] for c in times if "." in c["flow"]]), ("步驟", [x for c in times for x in [*(step for step, _ in c["steps"]), *(c["skipped"] or [])] if not AROUND.match(x)])):
                seen[key] += [x for x in dict.fromkeys(more) if x not in seen[key]]
        writer = writers(p)
        other = any(set(e["ai"]) - writer for e in reviews(p, "AI") if e["event"] == "reviewed")
        groups.setdefault((tuple(rows), tuple(sorted(writer)), other), []).append(p["n"])
    return {"看了": whole, "哪些 PR": about, "沒有": bare, "檢查": checks,
            "只靠檢查": [{"檢查": [[name, off if off is None else list(off)] for name, off in rows], "寫的": list(writer), "可能有別家 AI 審過": other, "PR": numbers} for (rows, writer, other), numbers in groups.items()]}


def steps_of(answer):
    """真正在確認內容的是哪幾步。只有一步時可以直接寫名稱。"""
    said = answer.get("哪一步") or []
    return [said] if isinstance(said, str) else said


def lacking(name, answer, found):
    """這項檢查的回答還缺什麼；不缺就是空的。"""
    if not answer or answer.get("是什麼") not in KINDS:
        return "還沒確認"
    if answer["是什麼"] in (FORM, UNSEEN):
        return ""
    if answer["是什麼"] == AI and not answer.get("哪一家"):
        return "要寫「哪一家」的 AI"
    if skips(found).get(name) and not steps_of(answer):
        return "有步驟被略過，要寫真正在檢查的是「哪一步」"
    known = found["檢查"].get(name, {}).get("步驟")
    if known and steps_of(answer) and not set(steps_of(answer)) & set(known):
        return f"「哪一步」寫的名稱找不到，這項檢查的步驟有：{'、'.join(known)}"
    return ""


def skips(found):
    """{檢查: {被略過的步驟: 幾個 PR}}"""
    out = {}
    for group in found["只靠檢查"]:
        for name, skipped in group["檢查"]:
            for step in skipped or []:
                out.setdefault(name, Counter())[step] += len(group["PR"])
    return out


def looked(answer, skipped, writer):
    """這項檢查有沒有獨立確認過這種 PR：有、沒有，或看不出來（None）。"""
    kind, steps = answer["是什麼"], set(steps_of(answer))
    if kind in (FORM, UNSEEN):
        return False if kind == FORM else None
    if steps and skipped and steps <= set(skipped):
        return False
    if kind == REAL:
        return True
    if skipped is None and steps:  # 只看得到結果，看不到 AI 那一步有沒有執行
        return None
    name = str(answer["哪一家"])
    who = set(which_ai(name))
    who = {name.strip().lower()} if who == {UNKNOWN_AI} and name.strip() not in (UNKNOWN_AI, UNSEEN) else who
    if not writer:
        return True
    if not who - set(writer):
        return False if who != {UNKNOWN_AI} else None
    return None if UNKNOWN_AI in who | set(writer) else True


def sort_out(metrics, sure):
    """照確認的結果分開：（沒有獨立驗證的 PR, 看不出來的 PR, 還要確認的 PR, 還要確認的 [(檢查, 幾個 PR 靠它, 缺什麼)]）。"""
    found = metrics.get(GATES)
    if not found:
        return [], [], [], []
    done = {x.get("檢查"): x for x in sure if isinstance(x, dict)}
    bare, unseen, waiting, left, why = list(found["沒有"]), [], [], Counter(), {}
    for group in found["只靠檢查"]:
        missing = {name: lack for name, _ in group["檢查"] if (lack := lacking(name, done.get(name), found))}
        told = [looked(done[name], skipped, group["寫的"]) for name, skipped in group["檢查"] if name not in missing]
        if True in told:  # 有一項真的確認過就夠了，其他的不必再看
            continue
        if missing:
            why.update(missing)
            left.update(dict.fromkeys(missing, len(group["PR"])))
            waiting += group["PR"]
        elif None in told or group["可能有別家 AI 審過"]:
            unseen += group["PR"]
        else:
            bare += group["PR"]
    return sorted(bare), sorted(unseen), sorted(waiting), [(name, n, why[name]) for name, n in sorted(left.items(), key=lambda kv: (-kv[1], kv[0]))]


def unsettled(metrics, sure):
    """還要打開設定檔確認的檢查：[(檢查, 幾個 PR 靠它, 缺什麼)]。PR 太少時，本來就不下結論，不必確認。"""
    return sort_out(metrics, sure)[3] if (metrics.get(GATES) or {}).get("看了", 0) >= FEW else []


def settle(metrics, sure):
    """把確認的結果套進量到的數字。還有沒確認的，就沒有比例可以用；看不出來的 PR 不算進去。"""
    found = metrics.get(GATES)
    if not found:
        return metrics
    bare, unseen, waiting, _ = sort_out(metrics, sure)
    out = {**{k: v for k, v in metrics.items() if k not in (LOOKED, HOW_MANY)}, BARE: None, "起伏": {k: v for k, v in metrics.get("起伏", {}).items() if k != BARE}}
    if waiting:
        return out
    whole = found["看了"] - len(unseen)
    out.update({LOOKED: whole, HOW_MANY: len(bare)})
    if whole >= ENOUGH:
        out[BARE], out["起伏"][BARE] = round(100 * len(bare) / whole, 1), [round(v, 1) for v in rate_spread(len(bare), whole)]
    return out


def said(metrics, sure=()):
    """可以寫進報告的一句話。還沒確認完的，只說個數，不說比例。"""
    found = metrics[GATES]
    (bare, unseen, waiting, _), about = sort_out(metrics, sure), found["哪些 PR"]
    if waiting:
        return f"{about} 有 {found['看了']} 個。{len(waiting)} 個只靠自動檢查把關，還要確認那些檢查是什麼，才知道算不算獨立驗證。" + (f"PR 不到 {FEW} 個，不下結論，所以不必確認。" if found["看了"] < FEW else "") + (f"另外 {len(bare)} 個已經確定沒有。" if bare else "")
    whole = found["看了"] - len(unseen)
    return f"{about} 有 {whole} 個，其中 {len(bare)} 個（{share(len(bare), whole)}）合併之前沒有別人、也沒有自動檢查確認過。" + (f"另外有 {len(unseen)} 個看不出來，沒有算進去。" if unseen else "")


def to_open(metrics, sure=()):
    """還要確認的檢查，和要打開哪個設定檔。"""
    found = metrics[GATES]
    off = skips(found)
    return table(["檢查", "幾個 PR 靠它", "設定檔", "被略過的步驟", "還缺什麼"], [
        [name, f"{n} 個", "、".join(found["檢查"].get(name, {}).get("設定檔") or []) or "不在 GitHub Actions，看那個服務的設定", "、".join(f"{step}（{k} 個 PR）" for step, k in off.get(name, Counter()).most_common(8)) or "—", why]
        for name, n, why in sort_out(metrics, sure)[3]])


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if len(argv) != 1 or not (Path(argv[0]) / "metrics.json").exists():
        sys.exit("用法：python3 gates.py 資料夾。資料夾裡要先有 measure.py 的結果")
    load = lambda name: json.loads((Path(argv[0]) / name).read_text(encoding="utf-8-sig")) if (Path(argv[0]) / name).exists() else {}
    metrics, sure = load("metrics.json"), load("plan.json").get("把關確認") or []
    if not metrics.get(GATES):
        sys.exit("這份量測結果沒有可以確認的 PR")
    bare, unseen, _, left = sort_out(metrics, sure)
    print("\n".join([said(metrics, sure), *([f"沒有的：{listed(bare)}"] if bare else []), *([f"看不出來的：{listed(unseen)}"] if unseen else []), *(["", "還要確認，寫進 plan.json 的「把關確認」：", "", *to_open(metrics, sure)] if left else [])]))


def listed(numbers):
    return "、".join(f"#{n}" for n in numbers[-10:]) + ("（最近 10 個）" if len(numbers) > 10 else "")


if __name__ == "__main__":
    main()
