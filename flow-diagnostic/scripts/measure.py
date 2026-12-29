#!/usr/bin/env python3
"""量測一個 GitHub repo 從開 PR 到上線的流程。

只讀 GitHub，不寫入。需要已登入的 gh，或環境變數 GITHUB_TOKEN。只用 Python 標準函式庫（3.9 以上）。

  python3 measure.py owner/name --out 資料夾 --tz Asia/Taipei

資料夾裡會多出 metrics.md（給人看）、metrics.json（下次比較用）和 github.json（原始資料，下次重算用）。
有上一次的診斷時，先用同一個資料夾跑 ready.py；這裡會接著只看改善做完之後的資料，再多寫一份 compare.md。

每個數字怎麼算，見下面的 DEFINITIONS；同樣的文字會印在 metrics.md 裡。
"""
import argparse
import json
import re
import sys
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

import compare
import gates
import gh_api
from checkpoints import after_review, first_review, pace as weekly_pace, still_open, verdict
from collect import CI_FILES, find_deploys, list_edits, list_prs, list_runs, merge_rules, read_checks, read_files, read_jobs, read_lines, read_main, read_reported, read_timeline, read_versions
from enough import ALL_BAD, APPROVED, BARE, BEHIND, BY_KIND, CHECKED, COUNTED, CROWD, DROPPED, EACH, EDITED, ELSEWHERE, FIRST_BAD, HIT, KEEP, LANDED, LEAST, MADE, NEXT, ONCE, OPEN, OPENED, OUTSIDE, PRS, PUSHES, RUNS, SETTLED, SLOWEST, STUMBLED, UNIT, WATCHED, WHOLE, counted_by, days_for, lead, \
    needed
from figures import between, wide, label, mid, num, pct, rate_spread, share, shown, slow, span, spread, sudden, table
from flow import BAD, ENOUGH, FEW, REASONS, SOON, STAGES, behind, by_pr, by_push, came_and_went, confirmed, copied, evenly, final_runs, first_answer, grade, green, idle, level, link, main_line, not_waited, owners, passes, review_load, reviews, same_check, \
    seconds, so_far, split_time, stumbles, tries, unclear, waited_for, without, worth_reading
from gates import GATES
from gh_api import ApiError, Gaps, Raw, keep, pages, together, when
from rework import GAP, HOW_MANY, LIKELY, MAYBE, RATE, UNLIKELY, UNSURE, clue, find, named, to_check, undoings
from rounds import find_empty, to_read, to_sample, BLIND, MANY, collisions, habits, redone, refused, together_with
from version import VERSION, order

FROM_ELSEWHERE = "主線的 commit 大多是從別的地方（例如公司內部的程式庫）匯出來的。寫程式和審查可能在那裡進行，所以這裡看到的時間，不代表真正的開發時間"
UNSEEN = "作者打開 PR 之前，花了多少時間寫程式，GitHub 沒有紀錄，所以量不到。「作者在修改」和「等人處理」的時間，也包含沒有人在工作的時候（例如晚上、假日，或先去忙別的事），所以不等於真的花在寫程式或審查的時間"
WHEN = {"草稿": "作者還沒有請人審查", "修改中": "從打開 PR 到最後一次推送；有別人審查的 PR 沒有這一段", "等第一次審查": "到第一次有別人審查或留言；AI 和機器人的不算", "審查後來回修改": "到最後一次推送或核准",
        "等核准跑檢查": "到維護者同意為止", "等檢查": "到要等的自動檢查都跑完", "等合併": "到有人合併，或 PR 排進合併佇列", "合併佇列": "到 PR 合併；GitHub 的和別家工具的合併佇列都算"}  # {階段: 到什麼時候為止}
BY_HAND, OLDER, AT_MOST, SEE_FIRST, AFTER_YES = "另外推上主線的 PR", "合併的 PR 開了多久", "只改快一項，最多能省到哪裡", "看到第一個失敗的時間", "核准之後又改"
RECENT = 30  # 「現在」指最近幾次通過的檢查；太多會混進以前比較短的檢查
ONLY = {BY_HAND: LANDED, AT_MOST: NEXT, SEE_FIRST: FIRST_BAD, EDITED: EDITED, AFTER_YES: APPROVED, "一次就過": CHECKED, "互撞": WATCHED}  # 有量到才需要解釋的：{說明: 看哪個數字}
DEFINITIONS = [
    ("一般 PR、機器人 PR", "人或 AI 開的算一般 PR；自動升級套件這類程式開的算機器人 PR，分開算"),
    ("等待時間", "一次推送之後，到最後一個會擋合併的檢查結束。只算第一次就全部通過的。外部貢獻者的 PR，等維護者核准的時間另外算。檢查在別家服務跑時，只看得到每個 PR 最後一次推送"),
    ("會擋合併的檢查", "依序看：使用者指定的、合併規則設定的；都沒有時，看合併之前是不是多半已經通過（推測）"),
    ("排隊等電腦的時間", "一項自動檢查從建立到開始執行"),
    ("最後才跑完的那一項自動檢查", "等多久由這一項決定。這一項如果是接在別的檢查後面才開始，就往回找同一條線上跑最久的"),
    (AT_MOST, "假設最後才跑完的那一項完全不花時間，接在它後面的檢查也跟著提早，再看最後跑完的是哪一項、要等多久。所以這是最好的情況"),
    (SEE_FIRST, f"一次推送之後，到第一個會擋合併的檢查失敗為止。看最近 {RECENT} 次沒有通過的推送。檢查在別家服務跑時，看不到前面沒有通過的版本，所以量不到"),
    (EDITED, "看兩件事：哪些改動改到自動檢查的設定檔（只有定時或手動執行的不算，機器人升級版本的也不算）；哪一項檢查中途才開始執行，或後來不再執行。不是每次都跑的檢查，會先看它平常多久跑一次，剛好沒有跑到的不算"),
    (BY_HAND, "GitHub 只顯示「關閉」，其實改動已經由人或程式推上主線。看主線的 commit 寫的是哪個 PR，算成合併"),
    ("PR 從打開到合併的時間", "只算這段期間打開的 PR。還沒合併的也算進去：它已經等了多久，就當作至少要這麼久，不然卡住的 PR 會看不見。更早就打開的不算，因為前面那段時間不在這段期間裡。關掉、沒有合併的也不算"),
    ("PR 的各段時間", "依照順序是：" + "；".join(f"「{label(name)}」（{until}）" for name, until in WHEN.items()) + "。每一段不重疊，加起來等於 PR 從打開到合併的時間。「平均占多少」是每個 PR 先算比例再平均，不會被一兩個開很久的 PR 帶偏"),
    ("哪一種時間", "；".join(f"「{kind}」包括{'、'.join(f'「{label(name)}」' for name in STAGES if STAGES[name] == kind)}" for kind in dict.fromkeys(STAGES.values()))),
    (OLDER, "「每週的變化」「每月的變化」和「分期比較」用的。看那段時間合併的 PR，不管什麼時候打開，所以和「PR 從打開到合併的時間」不一樣"),
    ("量不到的時間", UNSEEN),
    ("合併到上線", "合併之後，到上線開始。看發布版本的，會核對每個版本真的包含哪些改動；其他的，或核對不了的，假設下一次上線就包含這個 PR，所以可能偏短"),
    ("檢查失敗", "失敗或逾時的次數，除以成功加失敗的次數；取消和略過的不算。記錄成失敗、裡面卻沒有任何檢查的也不算，另外列出來；沒有讀細節的，照同一種（設定檔、觸發方式和分支種類都相同）最近一次讀過的推算。PR、主線、排程分開算"),
    ("程式沒有改，自動檢查卻有時失敗（疑似誤報）", "同一個版本沒有改動，重新執行就通過；或合併之後內容和 PR 相同，PR 通過、主線卻失敗"),
    ("停在哪一步", "失敗的工作裡，第一個沒有成功的步驟。後面的步驟常常是跟著失敗的，不算。同一天停在同一個地方的 PR 至少 3 個、至少是平常的 3 倍，而且剛好碰上的可能性不到千分之一，才說比較像同一個故障"),
    ("失敗的原因", "要看記錄才知道，程式分不出來。" + "；".join(f"{k}：{v}" for k, v in REASONS.items())),
    ("獨立驗證", "合併之前，有沒有作者以外的人或程式確認過：要等的檢查都通過了，而且打開設定檔看過、真的有檢查內容；或有別人、別家的 AI 審查過。只看標題格式的檢查、執行檢查的那一步被略過、只有留言、作者自己說好了、同一家的 AI 寫了又自己審，都不算。只改文件的 PR 不看"),
    ("只改文件", "PR 改動的檔案全部是文件（規則見 --docs）；包含合併後在主線的那次檢查"),
    ("重複檢查", "合併後在主線又跑一次，而且 PR 最後一次檢查之後主線沒有別的變動，或合併佇列已經測過同一個版本，所以內容相同（推算）"),
    (AFTER_YES, "看最後一次有人審查的是哪個版本，和合併的版本之間，作者有沒有再改內容。只是把主線併進來的不算；AI 的審查也不算"),
    ("審查集不集中", "抽到的 PR 裡，每個人審過或留言過幾個，最多的那個人占全部的幾 %。只看集不集中，不列是誰"),
    ("返工", f"PR 合併之後 {SOON.days} 天內，同一個地方又要修一次。程式先找出可能是的：後來的 PR 或主線的 commit 撤回它；或後來的 PR 標題、分支看起來是修正，而且說明寫了是它造成的，或改到同樣的程式檔案（一次修正只算給相同檔案最多的那個 PR）。候選照可能性排：看有沒有改到前一個 PR 寫的那幾行、問題是不是早就有人回報、是不是在處理套件的安全通報。人打開看過、確認是的才算數。文件、超過兩成的 PR 都改過的共用檔案，和最近 {SOON.days} 天才合併的不算"),
    ("一次就過", "合併之前，從來沒有一次推送被要等的檢查擋下。只看這段期間打開的 PR。同一份程式重跑才通過的，也算一次就過，檢查穩不穩定另外看；被取消的推送不算。別家服務的檢查只看得到最後一個版本，所以看不出來"),
    ("互撞", "PR 還開著的時候，別的 PR 先改了同一個檔案並合併。只表示改到同一個檔案，不表示真的有衝突。文件、鎖定檔、超過兩成的 PR 都改過的共用檔案不算；疊在另一個 PR 上面做的不算；機器人的 PR 不看。只看這段期間打開、改到自己程式檔案的 PR"),
    ("各關卡擋下多少", "自動檢查看的是「一次就過」那些 PR，被退回過至少一次的算擋下。審查只看這段期間打開、也合併了的 PR；要正式送出審查才算，只有留言的不算；看第一次審查的版本之後，作者有沒有再改內容，把主線併進來的不算。AI 審查做成自動檢查的，算在自動檢查。合併之後的，是返工的候選，確認過的才算數"),
    ("做完的速度跟不跟得上", "做完是指合併或關掉。沒做完的，期間結束比開始多了至少 5 個，而且比開始多兩成以上，才說越堆越多；開始的時候一個都沒有的，看有沒有超過打開的一成。包含草稿；機器人的不算。更早打開、這段期間完全沒有動靜的看不到，但它們前後都在，不影響多了幾個"),
    ("外部貢獻者多久有人回應", f"開 PR 到第一次有別人審查、留言、合併或關閉；機器人和 AI 的不算。沒人回應的，等多久算到現在。只看開了 {SOON.days} 天以上的"),
    ("平常的起伏", "換一批同樣的 PR 再算一次，大約九成會落在的範圍。兩次的數字差在這個範圍內，不能說有改善"),
    ("資料夠不夠", f"{ENOUGH} 筆以上夠用；{FEW} 到 {ENOUGH - 1} 筆只能參考，不列最慢的 5%；少於 {FEW} 筆不算中位數。中位數是 p50，最慢的 5% 是 p95"),
]
DOCS = r"^[Dd]ocs?/|/docs?/.+\.(png|jpe?g|gif|svg|webp)$|\.(md|mdx|rst|adoc)$|(^|/)(LICENSE|CODEOWNERS)|^\.(claude|agents|codex)/|^\.github/(ISSUE_TEMPLATE|PULL_REQUEST_TEMPLATE)"
CONTENT = r"(?!)"  # 文件就是主要內容的專案：什麼檔案都不當成「只是文件」
MORE, LOOK = 500, 100  # 分不出是哪一項檢查失敗時，最多補讀幾次執行的細節；沒有讀過的那幾種失敗，再各挑一次來看，最多幾種
MOST_PRS, MOST_RUNS, MOST_COMMITS, SAMPLE = 3000, 10000, 5000, 200  # 專案很大時，最多列這麼多 PR、執行和 commit，再平均抽這麼多個 PR 看細節
GRADES = {"夠用": "可以訂目標、估改善幾 %", "只能參考": "列出來就好，不要訂目標值，也不要估改善幾 %（在副本裡實測得到的除外）", "不夠": "不要用數字下結論；先看設定和規則，並說明要累積什麼資料"}
RUN_LIST, PR_LIST = "GitHub Actions 的執行紀錄", "PR 清單"
LOCKS = r"(^|/)(package-lock\.json|npm-shrinkwrap\.json|yarn\.lock|pnpm-lock\.yaml|bun\.lockb?|[\w.-]+\.lock|go\.sum|packages\.lock\.json|CHANGELOG[\w.]*|CHANGES[\w.]*)$"  # 很多 PR 都會改到，改到同一份不代表在修同一個地方
SMALL = 10  # 占等待時間不到這個 % 的步驟，先不改


# ---------- 記下指標 ----------

def put(s, key, values, unit=1, q=.5, still=()):
    """記下中位數（q=.95 是最慢的 5%）和它平常的起伏。still 是還沒結束的已經過了多久。資料不夠就是 None。"""
    values, still = [v / unit for v in values], [v / unit for v in still]
    s[key] = mid(values, still) if q == .5 else slow(values, still)
    if s[key] is not None:
        s["起伏"][key] = spread(values, q, still)


def put_rate(s, key, part, whole, least=FEW):
    """記下比例（%）和它平常的起伏。"""
    s[key] = 100 * part / whole if whole >= least else None
    if s[key] is not None:
        s["起伏"][key] = rate_spread(min(part, whole), whole)


# ---------- 各節 ----------

def settings_section(d, s):
    """這段期間改過檢查的設定時，數字混合了改之前和改之後的情況，要先說。"""
    day, when_ran = lambda t: t.astimezone(d["tz"]).strftime("%m/%d"), defaultdict(set)
    for r in d["runs"]:
        when_ran[r["path"]].add(r["kind"])
    matters = lambda files: any(CI_FILES.search(f) and (f not in when_ran or when_ran[f] & {"PR", "合併佇列", "主線"}) for f in files or [])  # 只有定時或手動執行的不算
    owner, robots = owners(d["merged"], d["commits"] or []), {p["n"] for p in d["robots"]}
    owner.update({e["sha"]: p["n"] for p in d["sample"] for e in p["events"] or [] if e["event"] == "committed" and e["sha"]})
    real = defaultdict(list)  # {誰改的: 每個 commit 有沒有真的改到檢查}。0 是跟著合併一起進來、看不出屬於哪個 PR 的
    for c in d["edits"]:
        by = c["pr"] or owner.get(c["sha"], 0)
        real[c["sha"][:7] if by is None else by].append(matters(c["files"]) and c["by"] != "機器人" and c["at"])
    edits = {p["n"]: p["merged"] for p in d["normal"] if matters(p["files"]) and any(real.get(p["n"], [True]))}  # 讀不到改了什麼的，當成有改
    edits.update({by: max(filter(None, times)) for by, times in real.items() if by and by not in edits and by not in robots and any(times)})
    tested = [(begun, {same_check(c["name"]) for c in [j for r in runs for j in r["jobs"]] + others}) for begun, runs, others in sorted(d["groups"], key=lambda g: g[0])
              if all(r["jobs"] is not None and r["conclusion"] != "cancelled" for r in runs)]
    came, went = came_and_went(tested)
    if not (edits or came or went):
        s[EDITED] = None
        return []
    dated = lambda found: {name: f"{at.astimezone(d['tz']):%Y-%m-%d}" for name, at in sorted(found.items(), key=lambda kv: (kv[1], str(kv[0])))}
    s[EDITED] = {"改過設定的 PR": [[by, at] for by, at in dated(edits).items()], "中途才有的檢查": dated(came), "後來沒有的檢查": dated(went)}
    switched = max([*came.values(), *(min(t for t, _ in tested if t > at) for at in went.values())], default=None)  # 換成現在這些檢查之後，第一次檢查的時間
    listed, recent = sorted(edits.items(), key=lambda kv: kv[1]), d["passes"][-RECENT:]
    last = max(filter(None, [switched, *edits.values()]))
    by = listed[-1][0] if listed and listed[-1][1] == last else None
    before = lambda at, pr: at < last and pr != by  # 改設定的那個 PR 自己，用的已經是新的設定
    out = ["## 檢查的設定改過", "", f"這段期間，自動檢查的設定有變動。下面有些數字{'' if switched else '可能'}混合了改之前和改之後的情況，不能直接當成現在的樣子。", ""]
    if edits:
        out += [f"- 有 {len(edits)} 個改動改到自動檢查的設定檔：{'、'.join(f'{named(by)}（{day(at)}）' for by, at in listed[-10:])}{'（最近 10 個）' if len(edits) > 10 else ''}。"]
    for found, said in ((came, "從 {} 才開始執行"), (went, "在 {} 之後就沒有再執行")):
        rows = sorted(found.items(), key=lambda kv: kv[1])
        out += [f"- {'；'.join(f'「{name}」{said.format(day(at))}' for name, at in rows[-8:])}{f'。這樣的檢查共有 {len(rows)} 項，這裡只列最近的 8 項' if len(rows) > 8 else ''}。"] if rows else []
    head, mixed, unsure = f"- 最近 {len(recent)} 次通過的檢查", sum(g["start"] < switched for g in recent) if switched else 0, sum(before(g["start"], g["pr"]) for g in recent)
    if mixed:
        out += [f"{head}裡，有 {mixed} 次在檢查項目增加或減少之前，所以等待時間也混合了兩種情況。"]
    elif unsure:
        out += [f"{head}裡，有 {unsure} 次在 {named(listed[-1][0])} 改設定之前。要打開 {named(listed[-1][0])} 看改了什麼，才知道等待時間有沒有混合兩種情況。"]
    elif recent:
        out += [f"{head}都在最後一次變動之後，所以等待時間不受影響。"]
    kind = "PR" if any(r["kind"] == "PR" for r in d["runs"]) else "主線"
    done = [r for r in d["runs"] if r["kind"] == kind and not r["extra"] and not r["empty"] and (r["conclusion"] == "success" or r["conclusion"] in BAD)]
    sides = [[r["conclusion"] in BAD for r in done if before(r["created"], r["pr"]) == earlier] for earlier in (True, False)]
    if all(len(side) >= ENOUGH for side in sides):
        out += [f"- {label('PR 檢查失敗（%）' if kind == 'PR' else '主線檢查失敗（%）')}，在最後一次變動之前是 {share(sum(sides[0]), len(sides[0]))}（{len(sides[0])} 次），之後是 {share(sum(sides[1]), len(sides[1]))}（{len(sides[1])} 次）。"]
    return out + [f"- 要把改之前和改之後分開看，加上 `--split {last.astimezone(d['tz']):%Y-%m-%dT%H:%M}=改設定之後` 再量一次。", ""]


def stage_section(d, s):
    made, out, opened = [p for p in d["normal"] if p["created"] >= d["start"]], ["## 一個 PR 的時間花在哪裡", ""], lambda p: seconds(p["created"], p["merged"])
    split = [(p, split_time(p, d["blocks"])) for p in d["sample"] if p["created"] >= d["start"] and p["events"] is not None]
    prs, ages = [p for p, _ in split], {p["n"]: seconds(p["created"], d["end"]) for p in d["still"]}
    walked = [so_far(p, d["end"], sum(bool(reviews(p)) for p in prs) * 2 > len(prs)) for p in d["waiting"] if p["events"] is not None]  # 還沒合併的走到哪裡
    values = {name: [t[name] for t in [t for _, t in split] + [t for t, _, _ in walked] if name in t] for name in STAGES}
    still = {name: [secs for _, now, secs in walked if now == name] for name in STAGES}
    totals, sent = [opened(p) for p in made], [sum(t.values()) + secs for t, now, secs in walked if now != "草稿"]
    dropped = sum(p["created"] >= d["start"] for p in d["dropped"])
    s.update({OPENED: len(made) + len(ages) + dropped, MADE: len(made), OPEN: len(ages), DROPPED: dropped})
    put(s, WHOLE, totals, 60, still=ages.values())
    put(s, "送審到合併中位數（分）", [opened(p) - t.get("草稿", 0) for p, t in split], 60, still=sent)
    for name in ("等第一次審查", "審查後來回修改", "等核准跑檢查", "等合併", "合併佇列"):
        put(s, f"{name}中位數（分）", values[name], 60, still=still[name])
    parts = [f"合併了 {len(made):,} 個"] + ([f"還開著 {len(ages)} 個（最久的是 #{max(ages, key=ages.get)}，已經開了 {span(max(ages.values()))}）"] if ages else []) + ([f"關掉、沒有合併 {dropped} 個"] if dropped else [])
    rest = f"這段期間打開的一般 PR 有 {s[OPENED]:,} 個：{'，'.join(parts)}。" if s[OPENED] else ""
    rest += "還開著的 PR 等到現在的時間，也算進中位數。" if ages else ""
    earlier = [f"{n} 個{what}" for n, what in ((len(d["normal"]) - len(made), "在這段期間合併"), (len(d["dropped"]) - dropped, "關掉、沒有合併")) if n]
    rest += f"更早就打開的 PR，有 {'，'.join(earlier)}，時間都沒有算進來。" if earlier else ""
    if not split:
        return out + ["這段期間沒有新開又合併的一般 PR，或讀不到 PR 的時間軸，所以這一節沒有資料。" + rest, ""]
    part = {name: sum(t.get(name, 0) / opened(p) for p, t in split if opened(p)) / len(split) for name in STAGES}
    s["最花時間的一段"] = max(STAGES, key=part.get) if len(split) >= FEW else None
    out += [f"這段期間打開、也合併了的一般 PR 有 {len(made):,} 個" + (f"，平均抽 {len(split)} 個來看" if len(split) < len(made) else "")
            + (f"。{label(WHOLE)}是 **{span(s[WHOLE] and s[WHOLE] * 60)}**。最花時間的一段是「**{label(s['最花時間的一段'])}**」。" if s["最花時間的一段"] else "，太少，看不出哪一段最花時間。"), ""]
    out += [rest, ""] if rest else []
    if s["最花時間的一段"]:
        out += table(["這段時間發生什麼事", "平均占多少", "中位數", "最慢的 5%", "看了幾個 PR", "哪一種時間"], [[label(n), f"{part[n]:.0%}", span(mid(v, still[n])), span(slow(v, still[n])), len(v), STAGES[n]] for n, v in values.items() if v])
        kinds = {kind: sum(part[n] for n in STAGES if STAGES[n] == kind) for kind in STAGES.values()}
        out += ["合起來看：" + "、".join(f"{kind} {x:.0%}" for kind, x in kinds.items() if x >= .005) + "。", "", f"**量不到的**：{UNSEEN}。", ""]
    seen = [(p, reviews(p)) for p in prs if reviews(p)]
    by_ai = sum(bool(reviews(p, "AI")) for p in prs)
    if seen:
        rounds = [len({r["sha"] for r in p["runs"] if r["kind"] == "PR" and r["created"] > first[0]["at"]}) for p, first in seen if p["runs"]]
        out += [f"{len(seen)} 個有別人審查或留言，占 {share(len(seen), len(split))}。" + (f"第一次回應之後，平均再推送 {num(sum(rounds) / len(rounds))} 次。" if rounds else "") + (f"{by_ai} 個有 AI 審查。" if by_ai else ""), ""]
    else:
        out += ["沒有審查紀錄：這些 PR 沒有別人審查或留言。" + (f"{by_ai} 個有 AI 審查。" if by_ai else "") + "可能沒有人審，也可能在別的地方審（例如當面或在對話裡），量不到等多久。", ""]
    pressed = [next((e["by"] for e in reversed(p["events"]) if e["event"] == "closed"), "人") for p in prs]
    if pressed.count("機器人") * 2 > len(prs) and not values["合併佇列"]:
        out += [f"{pressed.count('機器人')} 個 PR 是由程式合併的，但看不到程式排隊和測試的紀錄，所以「{label('等合併')}」的時間裡，可能有一部分是在等電腦跑完。", ""]
    longest = sorted(split, key=lambda x: -opened(x[0]))[:5]
    out += ["開最久才合併的：" + "、".join(f"#{p['n']}（{span(opened(p))}，最久的一段是「{label(max(t, key=t.get))}」）" for p, t in longest) + "。", ""]
    if d["robots"]:
        out += [f"這段期間合併的機器人 PR 有 {len(d['robots'])} 個，沒有算在上面。這些 PR 開了多久才合併，中位數是 {span(mid([opened(p) for p in d['robots']]))}。", ""]
    return out


def group_names(names):
    """工作太多時（例如一個測試跑 24 種組合），把同一個工作的組合合在一起。"""
    if len(names) <= 12:
        return {n: n for n in names}
    base = {n: re.sub(r"\s*\([^()]*\)$", "", n) for n in names}
    many = Counter(base.values())
    return {n: f"{b}（{many[b]} 種組合）" if many[b] > 1 else n for n, b in base.items()}


def queued(checks):
    """知道排了多久的那些。只有回報結果的（別家服務、沒有讀細節的執行）不知道。"""
    return [c["queue"] for c in checks if c["queue"] is not None]


def each_check(d, recent):
    """每一項要等的檢查：最近幾次通過的推送裡有幾次會跑、每次幾項、要多久。不用等的，記它在哪裡跑。不同的組合和版本算同一項。"""
    ran, places, waits = defaultdict(list), defaultdict(set), defaultdict(list)
    for i, g in enumerate(recent):
        mine = defaultdict(list)
        for c in g["checks"]:
            if d["blocks"](c["name"]) and c["conclusion"] != "skipped":
                mine[same_check(c["name"])].append(c["secs"])
        for name, secs in mine.items():
            ran[name].append(secs)
            waits[name].append(i)
    split = lambda name, there: mid([g["wait"] for i, g in enumerate(recent) if (i in waits[name]) == there])  # 只跑一部分檢查的推送本來就比較快，要分開看
    for where, checks in [(r["kind"], r["jobs"] or []) for r in d["runs"]] + [("PR", p["others"]) for p in d["sample"]]:
        for c in checks:
            places[same_check(c["name"])].add(where)
    return {name: {"有跑": len(times), "總共": len(recent), "每次幾項": pct(map(len, times), .5), "中位數（秒）": pct([secs for x in times for secs in x], .5),
                   "有跑時等多久（秒）": split(name, True), "沒跑時等多久（秒）": split(name, False)} for name, times in sorted(ran.items())}, \
        {name: sorted(where) for name, where in sorted(places.items()) if name not in ran}


def wait_section(d, s):
    recent = d["passes"][-RECENT:]
    s[EACH], s[ELSEWHERE] = each_check(d, recent)
    enough, waits, title = len(recent) >= FEW, [g["wait"] for g in recent], group_names({c["name"] for g in recent for c in g["checks"]})
    last, jobs = Counter(title[g["slow"]] for g in recent), defaultdict(list)
    for g in recent:
        for c in g["checks"]:
            jobs[title[c["name"]]].append(c)
    top = last.most_common(1)[0][0] if enough else None
    s["等待時間看哪些檢查"] = d["scope"] if recent else None
    put(s, "等待時間中位數（秒）", waits)
    put(s, "等待時間最慢 5%（秒）", waits, q=.95)
    put(s, "排隊中位數（秒）", queued(c for g in recent for c in g["checks"]))
    s[SLOWEST] = top
    put(s, "這個工作的中位數（秒）", [c["secs"] for c in jobs[top]] if top else [])
    left = [without(g, d["blocks"], lambda name: title[name] == top) for g in recent] if top else []
    after = Counter(title[x[1]] for x in left if x)
    s[NEXT] = after.most_common(1)[0][0] if sum(after.values()) * 2 > len(left) else None
    put(s, LEAST, [x[0] if x else 0 for x in left] if s[NEXT] else [])
    bad, s[STUMBLED] = d["stumbles"][-RECENT:], len(d["stumbles"])
    put(s, FIRST_BAD, [b["first"] for b in bad])
    put(s, ALL_BAD, [b["all"] for b in bad])
    if not recent:
        waited = d["outer"] or any(r["kind"] in ("PR", "主線") for r in d["runs"])
        why = "讀不到檢查的紀錄，見「沒有讀到的資料」。" if RUN_LIST in d["gaps"].rows else "有自動檢查，但沒有第一次就全部通過的紀錄，算不出等多久。" if waited \
            else "只有排程或手動執行的檢查，沒有人在等它。" if d["runs"] else "沒有自動檢查。"
        return ["## 現在的等待時間", "", why, ""]
    out = [f"## 現在的等待時間：最近 {len(recent)} 次通過的{d['basis']}", ""]
    if enough:
        out += [f"作者推送改動之後，等自動檢查跑完的時間：中位數 **{span(mid(waits))}**，最慢的 5% **{span(slow(waits))}**，最久 {span(max(waits))}。看的是{d['scope']}。", ""]
    else:
        out += [f"次數太少，不算中位數。每一次分別是 {'、'.join(map(span, waits))}。", ""]
    if s[FIRST_BAD] is not None:
        out += [f"自動檢查沒有通過的時候，作者看到第一個失敗的時間：中位數 **{span(s[FIRST_BAD])}**，全部檢查跑完要 {span(s[ALL_BAD])}（看的是最近 {len(bad)} 次沒有通過的推送）。", ""]
    late = sorted(((pct(secs, .5), name) for name, secs in idle(d["sample"], d["blocks"]).items()), reverse=True)
    if late:
        out += ["不必等這些檢查通過，也能合併：" + "、".join(f"{name}（{span(secs)}）" for secs, name in late[:8]) + "。沒有算進等待時間。", ""]
    if not enough:
        return out
    out += table(["哪一項檢查", "跑了幾次", "排隊中位數", "執行中位數", "執行最慢的 5%", "最後才跑完的次數"], [
        [name, len(cs), span(mid(queued(cs))), span(mid([c["secs"] for c in cs])), span(slow([c["secs"] for c in cs])), last[name]]
        for name, cs in sorted(jobs.items(), key=lambda kv: (-last[kv[0]], -pct([c["secs"] for c in kv[1]], .5)))[:12]])
    partly = [(name, x) for name, x in s[EACH].items() if FEW <= x["有跑"] <= x["總共"] - FEW]
    if partly:
        out += ["有些檢查只有一部分的推送會跑。不必跑的推送本來就比較快，所以分開看。和上次比的時候，也要同一種和同一種比：", "",
                *table(["哪一項檢查", "有跑幾次", "有跑時等多久（中位數）", "沒跑幾次", "沒跑時等多久（中位數）"], [
                    [name, x["有跑"], span(x["有跑時等多久（秒）"]), x["總共"] - x["有跑"], span(x["沒跑時等多久（秒）"])] for name, x in sorted(partly, key=lambda kv: -(kv[1]["有跑時等多久（秒）"] or 0))[:8]])]
    if s[NEXT]:
        out += [f"就算「{top}」完全不花時間，作者還是要等 {span(s[LEAST])}，因為接下來最後才跑完的是「{s[NEXT]}」。所以只改快「{top}」的話，中位數最多從 {span(mid(waits))}降到 {span(s[LEAST])}。", ""]
    behind_others = []  # 排隊很久，但其實是接在別的工作後面
    for name, cs in jobs.items():
        followed = sum(any(o is not c and 0 <= seconds(o["end"], c["start"]) <= 60 for o in g["checks"]) for g in recent for c in g["checks"] if title[c["name"]] == name)
        if (mid(queued(cs)) or 0) > 60 and followed * 2 > len(cs):
            behind_others.append(name)
    if behind_others:
        out += [f"排隊超過 1 分鐘，而且多半接在同一次檢查的別的工作後面才開始：{'、'.join(behind_others[:5])}。看設定檔是本來就有先後順序（needs），還是執行器不夠用。", ""]
    for name, _ in last.most_common(2):
        steps, total, whole = defaultdict(list), pct([c["secs"] for c in jobs[name]], .5), mid(waits)
        for c in jobs[name]:
            for step, secs in c["steps"]:
                steps[step].append(secs)
        rows = [[k, span(m), share(m, total), share(m, whole) + ("（占比太小）" if m * 100 < SMALL * whole else "")] for m, k in sorted(((pct(v, .5), k) for k, v in steps.items() if len(v) >= FEW), reverse=True)[:10] if m >= 1]
        if rows:
            out += [f"### 「{name}」的步驟（最久的 10 個）", "", *table(["步驟", "中位數", "占這項檢查", "占等待時間"], rows)]
    return out


def trend_section(d):
    """每週的變化；一週不到 5 筆的專案改看每月。"""
    here = lambda t: t.astimezone(d["tz"])
    week, month = lambda t: f"{here(t) - timedelta(days=here(t).weekday()):%Y-%m-%d}", lambda t: f"{here(t):%Y-%m}"
    main = [g["start"] for g in d["passes"]] or [p["merged"] for p in d["normal"]]
    weekly = main and pct(Counter(map(week, main)).values(), .5) >= FEW
    key, rows = week if weekly else month, defaultdict(lambda: {"waits": [], "runs": 0, "opened": []})
    for g in d["passes"]:
        rows[key(g["start"])]["waits"].append(g["wait"])
    for r in d["runs"]:
        rows[key(r["created"])]["runs"] += 1
    for p in d["normal"]:
        rows[key(p["merged"])]["opened"].append(seconds(p["created"], p["merged"]))
    if not rows:
        return []
    return [f"## 每{'週' if weekly else '月'}的變化", "", *table(["週一" if weekly else "月份", "通過的檢查", "等檢查的時間（中位數）", "自動檢查跑了幾次", "合併了幾個一般 PR", f"{OLDER}（中位數）"], [
        [k, len(v["waits"]), span(mid(v["waits"])), v["runs"], len(v["opened"]), span(mid(v["opened"]))] for k, v in sorted(rows.items())])]


def backlog_section(d):
    """做完的速度跟不跟得上打開的速度，沒做完的有沒有越堆越多。"""
    prs, start, end = [p for p in d["prs"] if p["by"] != "機器人"], d["start"].astimezone(d["tz"]), d["end"].astimezone(d["tz"])
    came = sum(start <= p["created"] < end for p in prs)
    if came < FEW:
        return []
    weekly = came / max(1, seconds(start, end) / 604800) >= FEW
    rows, before, now = weekly_pace(prs, start, end, weekly), still_open(prs, start), still_open(prs, end)
    return ["## 做完的速度跟不跟得上", "", f"{verdict(came, before, now)}。這段期間打開 {came} 個一般 PR，做完 {sum(row[2] for row in rows)} 個（合併或關掉）。沒做完的，開始的時候有 {before} 個，結束的時候有 {now} 個。", "",
            *table(["週一" if weekly else "月份", "打開幾個", "做完幾個", "結束時還開著幾個"], rows)]


def gate_section(d, s):
    """自動檢查、AI 審查、人審查、合併之後，各經過幾個 PR、退回幾個、花多久。"""
    prs, known, rows = [p for p in d["sample"] if p["created"] >= d["start"] and p["events"] is not None], d["refused"], []
    if known:
        rows.append(("自動檢查", len(known), sum(times > 0 for times in known.values()), "被檢查退回", span(s["等待時間中位數（秒）"]), "等一次檢查跑完"))
    for who, by in (("AI 審查", "AI"), ("人審查", "人")):
        seen = after_review(prs, by)
        sure = [x for x in seen.values() if x != "?"]
        if seen:
            rows.append((who + (f"（另有 {len(seen) - len(sure)} 個重寫過提交，看不出來）" if len(sure) < len(seen) else ""), len(sure), sum(sure), "審查之後有再改", span(mid([first_review(p, by) for p in prs if p["n"] in seen])), "從打開到第一次審查"))
    if s[SETTLED]:
        rows.append(("合併之後 7 天", s[SETTLED], s[HOW_MANY], "可能要返工，還要打開確認" if s[HOW_MANY] else "要返工", "—", "—"))
    if not any(n >= FEW for _, n, *_ in rows):
        return []
    quiet = [name.partition("（")[0] for name, n, back, *_ in rows if n >= ENOUGH and not back and not name.startswith("合併")]
    return ["## 各關卡擋下多少", "", "每一關看得到的 PR 不一樣多，所以不能上下相減。「審查之後有再改」只表示審查之後又改了內容，不表示是因為審查才改。", "",
            *table(["關卡", "經過幾個 PR", "退回或再改的", "占多少", "花多久（中位數）"], [
                [name, n, f"{back} 個{what}", share(back, n) if n >= FEW and not what.startswith("可能") else "—", took if took == "—" else f"{took}（{what_time}）"] for name, n, back, what, took, what_time in rows]),
            *([f"{'、'.join(quiet)}從來沒有退回東西，也沒有讓人再改。不能直接說沒有用：可能是工作本來就做得好，也可能沒有真的在看。打開幾個 PR 確認。", ""] if quiet else [])]


def period_section(d):
    if not d["splits"]:
        return []
    marks, periods = [(d["start"], "")] + d["splits"] + [(d["end"], "")], []
    day = lambda t: t.astimezone(d["tz"]).strftime("%m/%d")
    for (a, called), (b, _) in zip(marks, marks[1:]):
        length = seconds(a, b) / 86400
        merged, waits = [p for p in d["normal"] if a <= p["merged"] < b], [g["wait"] for g in d["passes"] if a <= g["start"] < b]
        pushes = [len({r["sha"] for r in p["runs"] if r["kind"] == "PR"}) for p in merged if p["runs"]]
        done = [r["conclusion"] in BAD for r in d["runs"] if r["kind"] == "PR" and not r["extra"] and not r["empty"] and a <= r["created"] < b and (r["conclusion"] == "success" or r["conclusion"] in BAD)]
        periods.append([called or f"{day(a)}–{day(b)}", num(length), num(sum(r["kind"] == "PR" for r in d["runs"] if a <= r["created"] < b) / length), num(len(merged) / length), span(mid(waits)),
                        span(slow(waits)), span(mid([seconds(p["created"], p["merged"]) for p in merged])), num(sum(pushes) / len(pushes)) if len(pushes) >= FEW else "—", share(sum(done), len(done)) if len(done) >= FEW else "—"])
    names = ["期間", "天數", "每天跑幾次 PR 的檢查", "每天合併幾個一般 PR", "等檢查的時間（中位數）", "等檢查的時間（最慢的 5%）", f"{OLDER}（中位數）", "每個 PR 推送幾次", "PR 的自動檢查失敗的比例"]
    rows = [[name, *(p[i] for p in periods)] for i, name in enumerate(names)]
    return ["## 分期比較", "", *table(rows[0], rows[1:])]


def waste_section(d, s):
    runs, branch = d["runs"], d["branch"]
    pushes = [r for r in runs if r["event"] == "push" and r["branch"] == branch]
    on_main = [p for p in d["merged"] if p["base"] == branch]
    merges, moves, repeated, checked, passed_before = sorted(p["merged"] for p in on_main), [r["created"] for r in pushes], [], 0, []
    by_sha = defaultdict(list)
    for r in pushes:
        by_sha[r["sha"]].append(r)
    for p in on_main:
        on_pr = sorted((r for r in p["runs"] if r["kind"] == "PR"), key=lambda r: r["created"])
        queued = {r["path"]: r["conclusion"] for r in p["runs"] if r["kind"] == "合併佇列" and r["sha"] == p["sha"]}
        ended = {**{r["path"]: r["conclusion"] for r in on_pr}, **queued}
        mine = [r for r in by_sha[p["sha"]] if r["path"] in ended]  # 只在主線跑的（例如部署）不算重複
        checked += len(mine)
        # PR 最後一次檢查之後、合併之前，主線有沒有別的變動
        moved = not on_pr or any(bisect_left(ts, p["merged"]) > bisect_right(ts, on_pr[-1]["created"]) for ts in (merges, moves))
        same = [r for r in mine if r["path"] in queued or not moved]
        repeated += same
        passed_before += [r for r in same if ended[r["path"]] == "success"]
    d["passed_before"] = passed_before
    docs = [p for p in d["read"] if p["docs"]]
    docs_runs = [r for p in docs for r in p["runs"]] + [r for p in docs if p["merged"] for r in by_sha[p["sha"]]]
    base = len(runs) if len(d["read"]) == len(d["prs"]) else sum(len(p["runs"]) + len(by_sha[p["sha"]]) for p in d["read"])  # 只抽查一部分時，和抽查的那些比
    put_rate(s, "只改文件的 PR 占執行次數（%）", len(docs_runs), 0 if d["docs"] == CONTENT else base, ENOUGH)
    count = lambda test: sum(map(test, runs))
    rows = [["只改文件的 PR" + ("" if base == len(runs) else "（抽查）"), len(docs_runs), base], [f"PR 合併之後，在 {branch} 又跑一次內容相同的檢查", len(repeated), len(runs)],
            ["同一個版本，因為推送和 PR 各跑了一次", count(lambda r: r["twice"]), len(runs)], ["還沒跑完就被取消的檢查", count(lambda r: r["conclusion"] == "cancelled"), len(runs)],
            ["重新執行的檢查", count(lambda r: r["attempt"] > 1), len(runs)]]
    rows = [[name, n, share(n, whole)] for name, n, whole in rows if n]
    if not runs:
        return []
    out = ["## 可能不必跑的檢查", ""] + (["同一次執行可能同時算進兩列，不能直接相加。", "", *table(["哪一種", "跑了幾次", "占全部的比例"], rows)] if rows else ["沒有找到。", ""])
    return out + ([f"PR 合併之後，主線的檢查有 {checked} 次對得到是哪個 PR，其中 {len(repeated)} 次和 PR 檢查過的內容完全相同。", ""] if checked else [])


def together_section(d, places, unread):
    """失敗停在哪裡：影響幾個 PR、發生在哪幾天。同一天很多 PR 停在同一個地方，多半是同一個故障。places 是 {(工作, 停在哪一步): 那幾次執行}；unread 是有幾次失敗沒有讀細節。"""
    if not places:
        return []
    day, rows, hints = lambda r: r["created"].astimezone(d["tz"]).strftime("%m/%d"), [], []
    active = max(1, len({day(r) for r in d["runs"] if r["kind"] == "PR"}))
    for (job, step), runs in sorted(places.items(), key=lambda kv: -len(kv[1])):
        days, prs = Counter(map(day, runs)), defaultdict(set)
        for r in runs:
            if r["pr"]:
                prs[day(r)].add(r["pr"])
        others = [kind for kind in ("合併佇列", "主線", "排程") if any(r["kind"] == kind for r in runs)]
        when_failed = f"{len(days)} 天，{next(iter(days))} 到 {next(reversed(list(days)))}" if len(days) > 3 else "、".join(f"{t}（{n} 次）" if n > 1 else t for t, n in days.items())
        rows.append([job, step or "（沒有紀錄）", len(runs), len(set().union(*prs.values())) or (f"只有{'和'.join(others)}" if others else "—"), when_failed])
        total = sum(map(len, prs.values()))
        hints += [(len(hit) - 3 * (total - len(hit)) / active, len(hit), t, step or job, (total - len(hit)) / active) for t, hit in prs.items() if sudden(len(hit), (total - len(hit) + 1) / active)]
    out = ["這段期間所有的失敗停在哪裡" + (f"（另外 {unread} 次失敗沒有讀細節，不在這裡面）" if unread else "") + "：", "", *table(["哪一項檢查", "停在哪一步", "幾次", "影響幾個 PR", "發生在哪幾天"], rows[:10])]
    out += [f"- 「{where}」在 {t} 這一天讓 {n} 個 PR 一起失敗，其他日子{f'平均一天 {num(usual)} 個' if usual >= .05 else '幾乎沒有'}。這比較像同一個故障，不是 {n} 個不同的問題，所以查原因的時候當成一件事。" for _, n, t, where, usual in sorted(hints, reverse=True)[:5]]
    return out + ([""] if hints else [])


def round_lines(d, s):
    """有幾個 PR 一次就通過檢查，哪些來回太多次。"""
    mine, usual = [p for p in d["sample"] if p["created"] >= d["start"]], habits(d["runs"], d["blocks"])
    outer = any(d["blocks"](c["name"]) for p in d["sample"] for c in p["others"])
    found = {} if outer else {p["n"]: n for p in mine if (n := refused(p, d["blocks"], usual)) is not None}
    known = {n: times for n, times in found.items() if times != "?"}
    lost = len(found) - len(known)
    if lost > BLIND * len(found):
        known = {}
    d["refused"], s[CHECKED] = known, len(known)
    once = sum(times == 0 for times in known.values())
    put_rate(s, ONCE, once, len(known))
    if len(known) < FEW:
        why = "要等的檢查在別家服務，只看得到最後一個版本" if outer else f"{lost} 個 PR 的檢查失敗，但沒有讀到是哪一項失敗" if lost and not known else ""
        return [f"PR 是不是一次就通過檢查，還看不出來：{why}。", ""] if why and len(mine) >= FEW else []
    many = sorted(((n, times) for n, times in known.items() if times > MANY), key=lambda x: (-x[1], x[0]))
    return [f"這段期間打開、也合併了的 PR，看得到每次檢查結果的有 {len(known)} 個，其中 {once} 個（{share(once, len(known))}）一次就過，從來沒有被檢查退回。" + (f"另有 {lost} 個看不清楚，沒有算進來。" if lost else ""), "",
            *([f"超過 {MANY} 次沒過的有 {len(many)} 個，要打開看為什麼來回這麼多次：{'、'.join(f'#{n}（{times} 次）' for n, times in many[:10])}{'（最多的 10 個）' if len(many) > 10 else ''}。", ""] if many else [])]


def failure_section(d, s):
    runs, out, rows, broken_now = d["runs"], ["## 失敗與偶發失敗", ""], [], []
    s[PUSHES] = len({r["sha"] for r in runs if r["kind"] == "主線"})
    day = lambda t: t.astimezone(d["tz"]).strftime("%m/%d")
    failed = lambda r: r["conclusion"] in BAD
    for kind in ("PR", "合併佇列", "主線", "排程", "其他"):
        done = [r for r in runs if r["kind"] == kind and not r["extra"] and (r["conclusion"] == "success" or failed(r))]
        back, flows = [], defaultdict(list)
        for r in done:
            flows[(r["path"], r["branch"])].append(r)
        done = [r for r in done if not r["empty"]]
        bad = [r for r in done if failed(r)]
        for flow in flows.values() if kind in ("主線", "排程") else []:  # 從第一次失敗，到下一次成功
            streak = []
            for r in flow:
                if failed(r):
                    streak.append(r)
                elif streak:
                    back.append(seconds(streak[0]["created"], r["created"]))
                    streak = []
            if streak and seconds(flow[-1]["created"], d["end"]) < 14 * 86400:  # 很久沒跑的可能已經停用
                broken_now.append(f"{kind}的 {flow[-1]['workflow']}（{day(streak[0]['created'])} 開始，已經失敗 {len(streak)} 次）")
        if done:
            rows.append(["其他執行（手動、部署等）" if kind == "其他" else f"{'PR ' if kind == 'PR' else kind}檢查", len(done), len(bad), share(len(bad), len(done)), f"{span(pct(back, .5))}（{len(back)} 次）" if back else "—"])
        if kind in ("PR", "主線", "排程"):
            s[BY_KIND[kind]] = len(done)
            put_rate(s, f"{'PR ' if kind == 'PR' else kind}檢查失敗（%）", len(bad), len(done))
    if rows:
        out += table(["哪一種檢查", "成功加失敗幾次", "失敗幾次", "失敗的比例", "從失敗到恢復要多久（中位數）"], rows)
    out += [f"到現在還沒恢復：{'、'.join(broken_now)}。", ""] if broken_now else []
    out += ["別家服務的檢查只看得到每個 PR 最後一個版本，算不出平常的失敗率。", ""] if d["outer"] else []
    nothing, guessed = Counter(r["workflow"] for r in runs if r["empty"]), sum(r["guess"] for r in runs)
    if nothing:
        out += [f"另有 {sum(nothing.values()):,} 次執行記錄成失敗，裡面卻沒有任何檢查：{'、'.join(f'{name}（{n:,} 次）' for name, n in nothing.most_common(5))}{'（最多的 5 個）' if len(nothing) > 5 else ''}。{f'其中 {guessed:,} 次沒有讀細節，是推算的。' if guessed else ''}沒有算進上面的比例。可能是設定壞了、沒有權限，或沒有分配到機器，要打開看。", ""]
    out += round_lines(d, s)

    by_job, title = defaultdict(list), group_names({j["name"] for r in runs for j in r["jobs"] or []})
    for r in runs:
        for j in r["jobs"] or [] if r["fair"] else []:
            by_job[title[j["name"]]].append(j["conclusion"] in BAD)
    failing = sorted(((sum(c), n, len(c)) for n, c in by_job.items() if any(c)), reverse=True)[:12]
    out += table(["哪一項檢查", "跑了幾次", "失敗幾次", "失敗的比例"], [[n, total, bad, share(bad, total)] for bad, n, total in failing]) if failing else []

    flaky = [r for r in runs if r["conclusion"] == "success" and any(j["attempt"] < r["attempt"] and j["conclusion"] in BAD for j in r["jobs"] or [])]
    unlucky = [r for r in d["passed_before"] if failed(r)]
    outside = [p for p in d["sample"] if p["others"]]
    again = [p["n"] for p in outside if any(cs[0]["conclusion"] in BAD and green(cs) for cs in tries(p["others"]).values())]
    passed_later = [r["jobs"] is not None for r in runs if r["conclusion"] == "success" and r["attempt"] > 1]
    part = sum(passed_later) / len(passed_later) if any(passed_later) else 1  # 重跑後通過的，讀了多少
    total, odd = len(runs) + len(outside), round(len(flaky) / part) + len(unlucky) + len(again)
    s.update({RUNS: total, "疑似偶發失敗（次）": odd if total >= ENOUGH else None})
    put_rate(s, "疑似偶發失敗（%）", odd, total, ENOUGH)
    out += [f"自動檢查跑了 {total:,} 次，其中 {odd} 次（{num(100 * odd / total)}%）程式沒有改，自動檢查卻有時失敗，疑似誤報" + (f"（重跑後通過的 {len(passed_later)} 次只讀了 {sum(passed_later)} 次，照比例推算）" if part < 1 else "") + "。" + (f"別家服務的：{'、'.join(f'#{n}' for n in again[:10])}。" if again else ""), ""] if odd else []

    broken = [r for r in runs if failed(r) and not r["empty"] or r in flaky][-20:]
    s["要看原因的失敗（次）"] = len(broken)
    if broken:
        stuck = lambda r, name: sorted({(name(j["name"]), j["stuck"] or "") for j in r["jobs"] or [] if j["conclusion"] in BAD})
        link = lambda r: r["url"] + (f"/attempts/{max(j['attempt'] for j in r['jobs'] if j['conclusion'] in BAD)}" if r in flaky else "")  # 平常的連結打開的是通過的那一次
        out += [f"最近 {len(broken)} 次失敗。每一次都要打開連結看記錄，分成六種原因：{'、'.join(REASONS)}（意思見「怎麼算的」）。重跑就通過不一定是誤報，也可能是外部服務剛好恢復：", ""]
        out += table(["日期", "工作流程", "分支", "哪一項檢查失敗：停在哪一步", "是不是疑似誤報", "連結"], [
            [day(r["created"]), r["workflow"], r["branch"], "、".join(job + (f"：{step}" if step else "") for job, step in stuck(r, str)[:3]) or "—", "重跑就通過" if r in flaky else "同樣內容在 PR 通過" if r in unlucky else "", link(r)] for r in broken[::-1]])
        again_passed, places = {r["id"] for r in flaky}, defaultdict(list)
        for r in runs:
            for x in stuck(r, title.get) if failed(r) or r["id"] in again_passed else []:
                places[x].append(r)
        out += together_section(d, places, sum(failed(r) and r["jobs"] is None and not r["empty"] for r in runs))
    newer = defaultdict(list)
    for r in runs:
        newer[(r["path"], r["owner"], r["branch"])].append(r["created"])
    stopped = [r for r in runs if r["conclusion"] == "cancelled" and r["jobs"]
               and not any(r["created"] < t <= max(j["end"] for j in r["jobs"]) + timedelta(minutes=1) for t in newer[(r["path"], r["owner"], r["branch"])])]
    if stopped:
        where = lambda r: next((f"（停在「{j['stuck']}」）" for j in r["jobs"] if j["stuck"]), "")
        out += [f"另有 {len(stopped)} 次執行被取消，但看不到有更新的推送取代它，可能是逾時，或有人手動取消：{'、'.join(r['url'] + where(r) for r in stopped[-5:])}", ""]

    ready = [(p["n"], [ok for name, ok in waited_for(p).items() if d["blocks"](name)]) for p in d["sample"]]
    ready = [(n, oks) for n, oks in ready if oks]
    early = [n for n, oks in ready if not all(oks)]
    if early:
        out += [f"合併的時候，要等的檢查還沒跑完或沒有通過：{len(early)} 個 PR，占看得到檢查的 {share(len(early), len(ready))}（{'、'.join(f'#{n}' for n in early[-10:])}）。", ""]
    return out if len(out) > 2 else []


def deploy_section(d, s):
    live, out = d["live"], ["## 合併之後到上線", ""]
    times, main = live["times"], [p for p in d["normal"] if p["base"] == d["branch"]]
    inside = live.get("inside")
    if live["source"]:
        s["核對過每個版本的內容"] = inside is not None
    waits = [seconds(p["merged"], times[i]) for p in main if (i := bisect_left(times, p["merged"])) < len(times)] if inside is None else [seconds(p["merged"], inside[p["n"]]) for p in main if p["n"] in inside]
    put(s, "合併到上線中位數（小時）", waits, 3600)
    s["每週上線（次）"] = len(times) / (seconds(d["start"], d["end"]) / 604800) if times else None
    if not times:
        return out + ["看不到上線紀錄：沒有部署紀錄、名稱像部署的工作流程，也沒有發布版本。有上線的話，問使用者怎麼上線，再用 `--deploy` 指定。", ""]
    out += [f"上線看的是 `{live['source']}`，這段時間 {len(times)} 次，每週約 {num(s['每週上線（次）'])} 次。PR 合併之後，等到上線的時間：中位數 **{span(mid(waits))}**，最慢的 5% {span(slow(waits))}（{len(waits)} 個 PR）。"
            + (f"還沒上線的 {len(main) - len(waits)} 個沒有算進來。" if len(main) > len(waits) else ""), ""]
    out += ["逐一核對過每個版本真的包含哪些改動。" if inside is not None else "這是推算的：假設合併之後的下一次上線就包含這個 PR。實際上可能更晚，所以這個時間可能偏短。", ""]
    return out + ([f"其他可能的來源：{'、'.join(f'`{k}`（{n} 次）' for k, n in live['others'].items())}。看錯的話用 `--deploy` 指定。", ""] if live["others"] else [])


def sure_section(d, s):
    """合併之前，有沒有作者以外的人或程式確認過。只看有改程式的 PR；讀不到檢查的不算，免得把「讀不到」說成「沒有」。"""
    whole = [p for p in d["sample"] if p["events"] is not None and not p["docs"] and not p["blind"]]
    sure = {p["n"]: confirmed(p, d["blocks"]) for p in whole}
    bare, doubt = ([p for p in whole if sure[p["n"]] is answer] for answer in (False, None))
    s[BARE], s[GATES] = None, gates.collect_all([(p, sure[p["n"]]) for p in whole if isinstance(sure[p["n"]], dict)], len(whole), [p["n"] for p in bare], f"有改程式{'或文件' if d['docs'] == CONTENT else ''}的 PR") if whole else None
    s.update(gates.settle(s, []))
    if not whole:
        return []
    seen = sum(bool(reviews(p)) or any(e["event"] == "closed" and e["by"] == "人" and e["login"] != p["login"] for e in p["events"]) for p in bare)
    out = [f"{gates.said(s)}「確認過」是指要等的檢查都通過了，而且真的有檢查內容，或有別人、別家的 AI 審查過（看的是{d['scope']}）。", ""]
    if gates.unsettled(s, []):
        out += ["檢查是綠燈，不代表有人確認過：可能是同一家的 AI 審自己寫的程式，可能執行檢查的那一步被略過，也可能只看標題的格式。從下面第一項開始，打開設定檔看它真的做了什麼，寫進 plan.json 的「把關確認」。一個 PR 只要有一項是真的，其他的就不必看。"
                "寫完執行 `gates.py`，它會說還剩哪些，全部確認完就印出比例。沒有確認完之前，不能寫比例。", "", *gates.to_open(s)]
    if bare:
        out += [f"沒有的：{gates.listed([p['n'] for p in bare])}。" + (f"其中 {seen} 個有別人留言，或由別人按下合併，要點開看是不是真的看過。" if seen else ""), ""]
    own = sum(any(e["event"] == "reviewed" for e in reviews(p, "AI")) for p in bare)
    out += [f"沒有的裡面，{own} 個是 AI 寫的，也只有同一家的 AI 審過，這樣不算獨立。", ""] if own else []
    out += [f"另有 {len(doubt)} 個只有 AI 審過，看不出寫的和審的是不是同一家的 AI：{'、'.join('#' + str(p['n']) for p in doubt[-10:])}。沒有算進上面的 {len(bare)} 個。", ""] if doubt else []
    return ["## 合併前有沒有獨立驗證", "", *out]


def collide_lines(d, s):
    """同時進行的 PR，有沒有改到同一個檔案。"""
    near, since = d["near"], d["start"]
    files = [p for p in near if p["files"] is not None]
    if len(near) < len(d["normal"]):  # 只讀了最近的，更早合併的看不到
        since = max(since, near[0]["merged"])
    lost = len(near) - len(files) > BLIND * len(near) or sum(p["events"] is None for p in d["sample"]) > BLIND * len(d["sample"])
    hits = {} if lost else collisions(files, since, re.compile(f"{d['docs']}|{LOCKS}").search)
    met = {n: qs for n, qs in hits.items() if qs}
    s[WATCHED] = len(hits)
    put_rate(s, HIT, len(met), len(hits))
    crowd = together_with([p for p in d["prs"] if p["by"] != "機器人"], d["start"])
    s[CROWD] = mid(crowd)
    if len(hits) < FEW:
        return ["同時進行的 PR 有沒有互撞，還看不出來：有些 PR 讀不到改了哪些檔案，或讀不到時間軸。", ""] if lost and len(near) >= FEW else []
    by_number = {p["n"]: p for p in files}
    shown = [(n, qs[0]["n"]) for n, qs in met.items()][-10:]
    again = sum(redone(by_number[n], qs) for n, qs in met.items())
    return [f"互撞（PR 還開著的時候，別的 PR 先改了同一個檔案並合併）：看得出來的 PR 有 {len(hits)} 個，其中 {len(met)} 個（{share(len(met), len(hits))}）撞到。只表示改到同一個檔案，不表示真的有衝突。"
            + (f"撞到之後，{again} 個把主線併進來或重寫過提交。" if met else "") + (f"打開 PR 的時候，通常還有 {num(s[CROWD])} 個別的 PR 開著（中位數）。" if s[CROWD] is not None else ""), "",
            *([f"撞到的：{'、'.join(f'#{n}（#{first} 先合併）' for n, first in shown)}{'（最近 10 個）' if len(met) > 10 else ''}。", ""] if met else [])]


def own_files(docs):
    """返工和互撞不看的檔案：文件和鎖定檔。"""
    return re.compile(f"{docs}|{LOCKS}").search


def read_clues(repo, near, merged, commits, end, docs, raw, gaps):
    """返工的候選像不像真的：{(原本的 PR, 後來的): (可能性, 原因)}。只讀候選的 PR 改了哪幾行、它們的票是什麼時候開的。"""
    undone, by_number = undoings(merged, commits or []), {p["n"]: p for p in near}
    _, fixed = find([p for p in near if p["files"] is not None], end, own_files(docs), undone)
    pairs = [(n, by) for n, by, _ in to_check(fixed)]
    sure = {(n, by): by in undone or n in by_number[by]["blames"] for n, by in pairs}
    unsure = [pair for pair in pairs if not sure[pair]]
    ask, issues = {n: by_number[n] for pair in unsure for n in pair}, sorted({n for _, by in unsure for n in by_number[by]["closes"][:3]})
    lines = dict(zip(ask, together(lambda p: read_lines(repo, p, raw, gaps), ask.values())))
    reported = dict(zip(issues, together(lambda n: read_reported(repo, n, raw, gaps), issues)))
    return {(n, by): clue(by_number[n], by_number.get(by), sure[n, by], (lines.get(n), lines.get(by)), reported) for n, by in pairs}


def people_section(d, s):
    """審查集不集中、合併後多快又修同一個地方、外部貢獻者等多久。"""
    out, read = [], [p for p in d["sample"] if p["events"] is not None]
    load, reviewed = review_load(read), sum(bool(reviews(p)) for p in read)
    s["審查的人（個）"] = len(load) if reviewed >= FEW else None
    put_rate(s, "審查最多的人占（%）", max(load, default=0), sum(load) if reviewed >= FEW else 0)
    if reviewed >= FEW:
        half = next(i for i in range(1, len(load) + 1) if sum(load[:i]) * 2 >= sum(load))
        out += [f"審查：{reviewed} 個有別人審查的 PR，由 {len(load)} 個人審。審最多的一個人占全部的 {share(load[0], sum(load))}，前 {half} 個人就占一半以上。", ""]

    seen = {p["n"]: behind(p) for p in read}
    late, known = [n for n, x in seen.items() if x is True], [n for n, x in seen.items() if x is True or x is False]
    s[APPROVED] = len(known)
    put_rate(s, BEHIND, len(late), len(known))
    if known:
        rewrote = sum(x == "?" for x in seen.values())
        out += [f"有人核准過的 PR 有 {len(known)} 個，其中 {len(late)} 個（{share(len(late), len(known))}）在核准之後又改了內容，沒有人再看過就合併" + (f"：{'、'.join(f'#{n}' for n in late[-10:])}{'（最近 10 個）' if len(late) > 10 else ''}" if late else "") + "。只是把主線併進來的不算。"
                + (f"另有 {rewrote} 個在核准之後重寫過提交，看不出有沒有改內容，沒有算進來。" if rewrote else ""), ""]

    files = [p for p in d["near"] if p["files"] is not None]
    undone = undoings(d["merged"], d["commits"] or [])
    seen, fixed = find(files, d["end"], own_files(d["docs"]), undone)
    s[SETTLED], s[MAYBE], s[HOW_MANY] = len(seen), to_check(fixed), len(fixed)
    put_rate(s, RATE, len(fixed), len(seen))
    put(s, GAP, [secs for secs, _ in fixed.values()], 3600)
    if len(seen) >= FEW:
        pulled, lost = sum(by in undone for _, by in fixed.values()), sum(not of and at >= files[0]["merged"] for at, of in undone.values())
        out += [f"返工（PR 合併之後 {SOON.days} 天內，同一個地方又要修一次）：合併滿 {SOON.days} 天的 PR 有 {len(seen)} 個，其中可能是返工的有 {len(fixed)} 個（{share(len(fixed), len(seen))}）。" + (f"其中 {pulled} 個是直接撤回。" if pulled else "")
                + (f"另有 {lost} 次撤回，看不出撤回的是哪個 PR（沒有寫編號，或撤回的是更早以前的改動），沒有算進來。" if lost else ""), ""]
        if fixed:
            out += ["這是程式推算的，不一定真的是返工。要逐一打開下面的 PR，確認後面的是不是在修前面的 PR 造成的問題，把結果寫進 plan.json 的「返工確認」。確認過的才算數。可能性只用來決定先看哪一組，不能代替確認。"
                    + (f"候選太多，所以從 {len(fixed)} 組平均抽這 {len(s[MAYBE])} 組，再照比例算。" if len(fixed) > len(s[MAYBE]) else ""), ""]
            for level in (LIKELY, UNSURE, UNLIKELY):
                rows = [(n, by, hours, d["clues"][n, by][1]) for n, by, hours in s[MAYBE] if d["clues"][n, by][0] == level]
                if rows:
                    out += [f"- {level}的 {len(rows)} 組：" + "；".join(f"#{n} → {named(by)}（隔 {span(hours * 3600)}）：{why}" for n, by, hours, why in rows) + "。"]
            out += [""]

    elif sum(p["merged"] <= d["end"] - SOON for p in files) >= FEW:
        out += [f"返工看不出來：合併滿 {SOON.days} 天的 PR 裡，只有 {len(seen)} 個改到自己的程式檔案。其他的只改了文件，或改的都是大家常改的共用檔案，看不出後來的修正是在修哪一個。", ""]

    out += collide_lines(d, s)

    old = [p for p in d["visitors"] if p["created"] <= d["end"] - SOON and p["events"] is not None]
    waits = [seconds(p["created"], first_answer(p) or d["end"]) for p in old]
    silent = [p for p, w in zip(old, waits) if w > SOON.total_seconds()]
    s[OUTSIDE] = d["outsiders"]
    put(s, "外部 PR 第一次回應中位數（小時）", waits, 3600)
    put_rate(s, "外部 PR 超過 7 天沒人回應（%）", len(silent), len(old))
    if d["outsiders"]:
        out += [f"外部貢獻者開了 {d['outsiders']} 個 PR" + (f"，平均抽 {len(d['visitors'])} 個來看" if len(d["visitors"]) < d["outsiders"] else "") + "。"
                + (f"第一次有人回應的中位數 {span(mid(waits))}；{len(silent)} 個超過 {SOON.days} 天才有人回應或一直沒有，占 {share(len(silent), len(old))}。" if len(old) >= FEW else f"開了 {SOON.days} 天以上的只有 {len(old)} 個，太少，看不出多久有人回應。"), ""]
    return ["## 審查負擔、返工與外部貢獻者", "", *out] if out else []


def next_section(s):
    """下次什麼時候可以再診斷：每一種指標要累積幾筆，照現在的速度要幾天。"""
    rows, pace = [], s["最近每天"]
    for metric in ["等待時間中位數（秒）", WHOLE, *COUNTED]:
        key, count = counted_by(metric, s), needed(metric, s)
        ask = metric == BARE and gates.unsettled(s, [])  # 確認完才知道比例，先照最少的筆數估
        if (s.get(metric) is not None or ask) and pace.get(key):
            days = days_for(count, pace[key], lead(key, s))
            rows.append([{WHOLE: "PR 從打開到合併，每一段的時間", "等待時間中位數（秒）": "等自動檢查跑完的時間，和其他沒有列出來的數字"}.get(metric, label(metric)), f"{key.rsplit('（', 1)[0]} {count} {UNIT[key][0]}", num(pace[key]), f"{days} 天" + (f"（超過 {KEEP.days} 天，下次大概還看不出來）" if days > KEEP.days else "") + ("（確認把關的檢查之後，可能要更久）" if ask else "")])
    return ["## 下次什麼時候可以再診斷", "", "改善做完之後，要累積這麼多資料，才看得出有沒有變好。日期等於做完那天加上下面的天數；最晚不要超過做完之後 90 天，再晚 GitHub 會開始清掉檢查紀錄。", "",
            *table(["哪一個數字", "要累積多少", "最近每天有多少", "大約要幾天"], rows)] if rows else []


def cache_section(d):
    """快取占多少空間、是誰存的。命中率 GitHub 沒有提供，要看執行記錄。"""
    load = lambda: [keep(c, {"ref": 1, "size_in_bytes": 1}) for c in pages(f"repos/{d['repo']}/actions/caches", "actions_caches")]
    items = d["gaps"].read("快取清單", "看不到快取占多少空間、是誰存的", "權杖加上 Actions 的讀取權限", lambda: d["raw"].latest("caches", load), [])
    size = defaultdict(lambda: [0, 0])
    for c in items:
        name = d["branch"] if c["ref"] == f"refs/heads/{d['branch']}" else "PR" if c["ref"].startswith("refs/pull/") else "其他分支"
        size[name][0] += 1
        size[name][1] += c["size_in_bytes"]
    return ["## 快取", "", *table(["由誰存的", "份數", "大小（MB）"], [[k, n, num(b / 1e6, 0)] for k, (n, b) in size.items()])] if items else []


# ---------- 收資料 ----------

def choose_checks(prs, rules, wanted, ignored, notes):
    """哪些檢查要等。回傳（判斷函式, 怎麼決定的）。"""
    seen = {c["name"] for p in prs for c in p["checks"]}
    for names, scope in ((wanted, "使用者指定的檢查"), (rules["checks"], "規則設定的必要檢查")):
        names = set(names) - set(ignored)
        if names and (names & seen or not seen):
            return names.__contains__, scope
        if names:
            notes.append(f"{scope}（{'、'.join(sorted(names)[:5])}）沒有出現在最近合併的 PR，可能改過名字，改用推測的。")
    skipped = not_waited(prs)
    if seen and seen <= skipped | set(ignored):
        skipped = set()
        notes.append("大家多半在檢查通過之前就合併，分不出哪些檢查會擋合併，所以等待時間看全部的檢查。")
    skipped |= set(ignored)
    return (lambda name: name not in skipped), "合併前會等的檢查（推測）" if skipped else "全部的檢查"


def gather(args, start, end, raw):
    """收集並整理所有要用的資料。"""
    repo, gaps, notes, asked = args.repo, Gaps(), [], start
    default = raw.latest("repo", lambda: keep(gh_api.fetch(f"repos/{repo}"), {"default_branch": 1}))["default_branch"]
    prs, start = gaps.read(PR_LIST, "量不到 PR 的時間，也分不出檢查屬於哪個 PR", "權杖加上 Pull requests 的讀取權限", lambda: list_prs(repo, start, end, MOST_PRS, raw, args.bot), ([], start))
    runs, start = gaps.read(RUN_LIST, "量不到檢查花多久、失敗幾次", "權杖加上 Actions 的讀取權限", lambda: list_runs(repo, start, end, MOST_RUNS, raw), ([], start))
    branch = args.branch or main_line(prs, default)
    if branch != default:
        notes.append(f"平常合併到 `{branch}`，不是預設的 `{default}`，所以主線看的是 `{branch}`。")
    rules = merge_rules(repo, branch, gaps, raw)
    edits = gaps.read("檢查設定的改動", "看不到直接推上主線、改過檢查設定的改動", "權杖加上 Contents 的讀取權限", lambda: list_edits(repo, branch, start, end, raw, args.bot), [])
    commits, landed, start = read_main(repo, prs, branch, start, end, MOST_COMMITS, raw, gaps)
    if start > asked:
        notes.append(f"專案很大，只看最近 {seconds(start, end) / 86400:.0f} 天。要看更早的，用 `--until` 再跑一次。")
        prs = [p for p in prs if not p["closed"] or p["closed"] >= start]
    busy = sum(not r["done"] for r in runs)
    if busy:
        notes.append(f"{busy} 次執行還沒結束，沒有算進來。")
    runs = [r for r in runs if r["done"]]
    first = min([r["created"] for r in runs[:1]] + [max(p["created"], start) for p in prs], default=start)
    if first - start > timedelta(days=7):
        start = first
        notes.append("第一個 PR 或第一次執行比查詢範圍的開頭晚很多，期間從那時候算起。")
    if landed:
        notes.append(f"{landed} 個 PR 在 GitHub 上顯示「關閉」，其實改動已經推上主線，所以算成合併。")
    doubt = unclear(prs, commits or [], branch, start, end)
    if doubt:
        notes.append(doubt + "。請使用者打開幾個來確認。")
    if copied(commits or []):
        notes.append(f"{FROM_ELSEWHERE}。")
    link(runs, prs, {branch, default})
    merged = [p for p in prs if p["merged"] and start <= p["merged"] <= end]
    normal, robots = [p for p in merged if p["by"] != "機器人"], [p for p in merged if p["by"] == "機器人"]
    sample = evenly(normal, SAMPLE)
    gone = lambda p: p["closed"] and p["closed"] <= end or p["merged"] and p["merged"] <= end
    still = [p for p in prs if p["by"] != "機器人" and p["created"] >= start and not gone(p)]  # 到 end 為止還開著的；後來才合併的也算
    waiting = evenly(still, min(SAMPLE, round(len(still) * len(sample) / len(normal)))) if len(normal) > SAMPLE else still[-SAMPLE:]
    dropped = [p for p in prs if p["closed"] and start <= p["closed"] <= end and not p["merged"] and p["by"] != "機器人"]

    chosen = runs  # GitHub 每小時最多給 5,000 次查詢，不能全部用掉
    if len(runs) > args.limit:
        chosen, again = worth_reading(runs, args.limit)
        for r in again:
            r["fair"] = False
        chosen += again
        notes.append(f"這段時間有 {len(runs):,} 次執行，次數和失敗率看全部；工作的時間和失敗挑 {len(chosen):,} 次來看，最近的推送都看，更早的平均抽。")
    for r, jobs in zip(chosen, together(lambda r: read_jobs(repo, r, raw, gaps), chosen)):
        r["jobs"] = jobs
    docs, read, near = re.compile(args.docs), prs if len(prs) <= 300 else sample, sorted(normal, key=lambda p: p["merged"])[-300:]  # 看改了哪些檔案。返工要看連續的一段，不能抽樣
    more = [p for p in near if not any(p is x for x in read)] if read is sample else []
    for p, files in zip(read + more, together(lambda p: read_files(repo, p, raw, gaps), read + more)):
        p["files"], p["docs"] = files, bool(files) and all(docs.search(f) for f in files)
    mine = [p for p in normal if p["files"]]
    only = sum(all(re.search(DOCS, f) for f in p["files"]) for p in mine)
    if args.guess_docs and len(mine) >= ENOUGH:  # 只判斷一次，不同的期間才會用同一個標準
        args.guess_docs = False
        if only * 2 > len(mine):
            args.docs = CONTENT
            for p in prs:
                p["docs"] = False
    if args.docs == CONTENT:
        notes.append(f"{len(mine)} 個 PR 裡有 {only} 個只改文件，所以把文件當成主要內容，不列成可以省的檢查。不對的話，用 `--docs` 指定哪些檔案不影響檢查。")
    outsiders = [p for p in prs if p["outside"] and p["by"] != "機器人" and p["created"] >= start]
    visitors, look = evenly(outsiders, 100), {p["n"]: p for p in sample}
    look.update((p["n"], p) for p in [*visitors, *waiting])
    for p, events in zip(look.values(), together(lambda p: read_timeline(repo, p, raw, gaps, args.bot), look.values())):
        p["events"] = events
    heads = list(dict.fromkeys(p["head"] for p in sample))
    found = dict(zip(heads, together(lambda sha: read_checks(repo, sha, raw, gaps), heads)))
    for p in sample:  # Actions 的檢查用執行紀錄，因為有排隊和步驟；沒有讀的，用 PR 上回報的結果補
        reported, final = found[p["head"]] or [], final_runs(p)
        own = [c for c in reported if c["actions"] and c["conclusion"] != "skipped"]
        for r in final:
            if r["jobs"] is None:
                r["jobs"], r["fair"] = [c for c in own if c["flow"] == f"github-actions/{r['suite']}"] or None, False  # 最後一個版本多半是通過的，不能拿來算失敗率
        p["others"], p["blind"] = [c for c in reported if not c["actions"]], found[p["head"]] is None
        p["checks"] = p["others"] + ([j for r in final for j in r["jobs"]] if final and all(r["jobs"] is not None for r in final) else own)
        p["blind"] = p["blind"] and not p["checks"]  # 讀不到檢查，不是沒有檢查

    blocks, scope = choose_checks([p for p in sample if p["checks"]], rules, args.required, args.ignore_check, notes)
    robot, mine = {p["n"] for p in prs if p["by"] == "機器人"}, [r for r in runs if r["kind"] == "PR" and not r["extra"]]
    if any(blocks(c["name"]) for p in sample for c in p["others"]):
        basis, groups = " PR 檢查（每個 PR 最後一個版本）", by_pr(sample)
    elif mine:
        basis, groups = " PR 檢查", by_push([r for r in mine if r["pr"] not in robot], prs)
        if len(passes(groups, blocks)) < FEW and robot:
            basis, groups = " PR 檢查（包含機器人的 PR）", by_push(mine, prs)
    else:
        basis, groups = "主線推送檢查（這段時間沒有 PR 檢查）", by_push([r for r in runs if r["kind"] == "主線"], prs)
    good, bad = passes(groups, blocks), [] if any(others for *_, others in groups) else stumbles(groups, blocks)  # 別家服務只看得到最後一個版本，前面沒有通過的看不到
    extra = evenly(to_read([p for p in sample if p["created"] >= start], runs, blocks), MORE)
    for r, jobs in zip(extra, together(lambda r: read_jobs(repo, r, raw, gaps), extra)):
        r["jobs"], r["fair"] = jobs, False  # 專挑失敗的來讀，不能拿來算工作的失敗率
    extra = to_sample(runs, LOOK)
    for r, jobs in zip(extra, together(lambda r: read_jobs(repo, r, raw, gaps), extra)):
        r["jobs"], r["fair"] = jobs, False
    empty = find_empty(runs)
    for r in runs:
        r["empty"], r["guess"] = r["id"] in empty, empty.get(r["id"], False)
    lost = sum(r["kind"] == "PR" and r["pr"] is None for r in runs)
    if lost and PR_LIST not in gaps.rows:
        notes.append(f"{lost} 次 PR 檢查對不到 PR，只算進總數。")
    live = find_deploys(repo, runs, start, end, gaps, raw, args.deploy, args.sure)
    live["inside"] = read_versions(repo, prs, start, end, raw, gaps) if live["source"] == "releases" else None
    return {"repo": repo, "branch": branch, "start": start, "end": end, "runs": runs, "prs": prs, "read": read, "merged": merged, "normal": normal, "robots": robots, "sample": sample, "still": still, "waiting": waiting, "dropped": dropped, "edits": edits, "groups": groups, "stumbles": bad, "blocks": blocks, "scope": scope,
            "outer": any(p["others"] for p in sample), "basis": basis, "passes": good, "live": live, "clues": read_clues(repo, near, merged, commits, end, args.docs, raw, gaps), "gaps": gaps, "notes": notes,
            "commits": commits, "landed": landed, "near": near, "outsiders": len(outsiders), "visitors": visitors, "docs": args.docs, "raw": raw}


def zone(text):
    """時區：Asia/Taipei 這種名稱，或 +08:00。沒有給就用這台電腦的。"""
    if not text:
        return datetime.now().astimezone().tzinfo
    if re.fullmatch(r"[+-]\d\d:\d\d", text):
        return datetime.fromisoformat("2000-01-01T00:00" + text).tzinfo
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo(text)
    except Exception:
        sys.exit(f"這台電腦查不到時區「{text}」，請改寫成 +08:00 這種格式。")


def local(text, tz):
    t = when(text)
    return t if t.tzinfo else t.replace(tzinfo=tz)


def once(args, start, end, raw, extra=(), usual=None):
    """量一段時間，回傳（指標, metrics.md 的文字）。usual 是 ready.py 算好的最近 30 天速度，這段時間不到 30 天時用它。"""
    tz, d = zone(args.tz), gather(args, start, end, raw)
    start, days, ago = d["start"], seconds(d["start"], end) / 86400, end - timedelta(days=30)
    splits = sorted((local(t, tz), label) for t, _, label in (s.partition("=") for s in args.split))
    d.update(tz=tz, splits=[(t, label) for t, label in splits if start < t < end])
    prs, good, recent = len(d["normal"]), len(d["passes"]), max(1, min(30, days))
    s = {"kind": "量測結果", "版本": VERSION, "repo": args.repo, "from": start.astimezone(tz).isoformat(timespec="minutes"), "to": end.astimezone(tz).isoformat(timespec="minutes"), "資料等級": level(prs, good),
         PRS: prs, LANDED: None if d["landed"] is None else sum(p["landed"] for p in d["normal"]), "機器人 PR（個）": len(d["robots"]), "通過的檢查（次）": good, "每天合併的 PR": prs / days if days >= 7 else None, "起伏": {}}
    parts = {"設定": settings_section(d, s), "等待": wait_section(d, s), "階段": stage_section(d, s), "上線": deploy_section(d, s), "可省": waste_section(d, s), "失敗": failure_section(d, s), "驗證": sure_section(d, s), "合作": people_section(d, s)}
    late = lambda items, key: sum(x[key] >= ago for x in items) / recent
    merged, kinds = late(d["normal"], "merged"), {name: late([r for r in d["runs"] if r["kind"] == kind], "created") for kind, name in BY_KIND.items()}
    pace = {PRS: merged, MADE: merged, SETTLED: merged, APPROVED: merged * s[APPROVED] / len(d["sample"]) if d["sample"] else 0, **{key: merged * s[key] / s[MADE] if s[MADE] else 0 for key in (CHECKED, WATCHED)}, STUMBLED: sum(b["start"] >= ago for b in d["stumbles"]) / recent, PUSHES: len({r["sha"] for r in d["runs"] if r["kind"] == "主線" and r["created"] >= ago}) / recent, RUNS: late(d["runs"], "created") or merged, **kinds,
            OUTSIDE: sum(p["outside"] and p["by"] != "機器人" and p["created"] >= max(ago, start) for p in d["prs"]) / recent}
    pace = usual if usual and days < 30 else pace
    s = {**{k: v for k, v in s.items() if k != "起伏"}, "起伏": s["起伏"], "最近每天": pace}
    neat = lambda v: round(v, 1) if isinstance(v, float) else [neat(x) for x in v] if isinstance(v, list) else {k: neat(x) for k, x in v.items()} if isinstance(v, dict) else v
    s = {k: neat(v) if k != "最近每天" else {n: round(x, 2) for n, x in v.items() if x} for k, v in s.items()}

    stamp = lambda t: t.astimezone(tz).strftime("%Y-%m-%d %H:%M")
    offset, gaps = f"{end.astimezone(tz):%z}", d["gaps"]
    head = [f"# {args.repo} 的量測結果", "", f"- 量測期間：{stamp(start)} 到 {stamp(end)}（UTC{offset[:3]}:{offset[3:]}），共 {days:.1f} 天。主線是 `{d['branch']}`。版本 {VERSION}。",
            f"- **資料等級：{s['資料等級']}**。合併的一般 PR {prs:,} 個（{grade(prs)}）、通過的檢查 {good:,} 次（{grade(good)}）。" + "。".join(f"{g}的{GRADES[g]}" for g in GRADES if g in (grade(prs), grade(good))) + "。",
            *(["- 只涵蓋不到兩個禮拜，可能只代表這幾天的步調。"] if days < 14 else []), *(f"- 注意：{n}" for n in [*extra, *d["notes"]]), ""]
    cache = cache_section(d)
    loose = [f"- {label(k)}：{shown(k, s[k])}（{between(k, pair)}）。" for k, pair in wide(s).items() if k != GAP]  # 返工還要打開確認，先不列
    loose = ["## 範圍很大的數字", "", "這幾個數字很會跳：換一批 PR 再量一次，可能差到兩倍以上。寫進報告時要一起寫出範圍，也不要當成最有感的發現。要拿來訂目標的話，目標要在範圍之外，不然什麼都沒改也可能碰巧達到。", "", *loose, ""] if loose else []
    lacking = ["## 沒有讀到的資料", "", *table(["什麼", "原因", "影響", "怎麼補"], [[what + (f"（{gaps.count[what]} 筆）" if gaps.count[what] > 1 else ""), *row] for what, row in gaps.rows.items()])] if gaps.rows else []
    keep_up, stops = backlog_section(d), gate_section(d, s)
    unseen = {name for name, part in (("做完的速度跟不跟得上", keep_up), ("各關卡擋下多少", stops)) if not part}  # 沒有這一節，就不必解釋
    how = ["## 怎麼算的", "", *(f"- **{k}**：{v}。" for k, v in DEFINITIONS if k not in unseen and (k not in ONLY or s[ONLY[k]])), ""]
    body = head + lacking + loose + parts["設定"] + parts["階段"] + parts["等待"] + trend_section(d) + keep_up + period_section(d) + stops + parts["上線"] + parts["失敗"] + parts["可省"] + parts["驗證"] + parts["合作"] + cache + next_section(s) + how
    return s, "\n".join(body)


SCOPE = ("branch", "required", "ignore_check", "deploy", "bot", "docs")  # 決定「看哪些資料」的選項。下次沒有另外指定，就沿用


def again(saved, start=None, end=None):
    """拿存下來的原始資料重算，不連 GitHub。可以只看其中一段。"""
    return once(argparse.Namespace(**{**saved["options"], "repo": saved["repo"], "sure": False, "guess_docs": False}), start or when(saved["from"]), end or when(saved["to"]), Raw(old=saved["data"], online=False))


def halves(saved):
    """把上次的期間分成前後兩半，看改善之前是不是本來就在變好。"""
    begun, ended = when(saved["from"]), when(saved["to"])
    middle = begun + (ended - begun) / 2
    return [again(saved, begun, middle)[0], again(saved, middle, ended)[0]]


def main(argv=None):
    a = argparse.ArgumentParser(description="量測一個 GitHub repo 從開 PR 到上線的流程（只讀）")
    a.add_argument("repo", help="owner/name，一次一個")
    a.add_argument("--out", required=True, help="輸出資料夾，不要放在 repo 裡；每次診斷用一個新的")
    a.add_argument("--days", type=float, help="看最近幾天，預設 90。有上一次的診斷時，預設從改善做完那天算起")
    a.add_argument("--until", help="結束時間，預設是現在")
    a.add_argument("--tz", help="使用者的時區，例如 Asia/Taipei 或 +08:00；預設是這台電腦的時區")
    a.add_argument("--branch", metavar="分支", help="平常合併到哪個分支；自動判斷錯了才需要")
    a.add_argument("--required", action="append", default=[], metavar="檢查名稱", help="會擋合併的檢查；自動判斷錯了才需要。可以重複")
    a.add_argument("--ignore-check", action="append", default=[], metavar="檢查名稱", help="沒有人在等的檢查；可以重複")
    a.add_argument("--deploy", metavar="來源", help="怎麼上線：env:環境名稱、workflow:工作流程名稱、releases，或 none")
    a.add_argument("--bot", action="append", default=[], metavar="帳號", help="當成機器人的帳號；可以重複")
    a.add_argument("--split", action="append", default=[], metavar="時間=名稱", help="步調改變的時間，例如 2026-02-10T00:00=連假後；可以重複")
    a.add_argument("--docs", metavar="正規表示式", help="判斷文件檔案的規則")
    a.add_argument("--limit", type=int, default=1000, help="最多讀幾次執行的工作細節；超過時看最近的，更早的平均抽")
    args = a.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if not re.fullmatch(r"[\w.-]+/[\w.-]+", args.repo):
        sys.exit("repo 要寫成 owner/name，一次一個")
    tz, out = zone(args.tz), Path(args.out)
    end = (min(local(args.until, tz), datetime.now(timezone.utc)) if args.until else datetime.now(timezone.utc)).astimezone(timezone.utc).replace(microsecond=0)
    args.tz = args.tz or f"{end.astimezone(tz).isoformat()[-6:]}"
    last = json.loads((out / "previous.json").read_text(encoding="utf-8")) if (out / "previous.json").exists() else {}
    if "做完" in last and last["做完"] is None:
        sys.exit("還不知道上次的建議做了沒有。先用 ready.py 的 --live 補上，再量。")
    before, same = (last.get("raw") or {}).get("options") or {}, []
    args.sure, args.guess_docs = bool(args.deploy), not args.docs and (not before.get("docs") or order(last.get("版本", "1")) < order("5"))  # 上次判斷過文件是不是主要內容的，這次照舊
    for key in SCOPE:  # 看的資料要和上次一樣才能比
        if not getattr(args, key) and before.get(key) and before[key] != DOCS:
            setattr(args, key, before[key])
            same.append("把文件當成主要內容" if before[key] == CONTENT else f"--{key.replace('_', '-')} {'、'.join(before[key]) if isinstance(before[key], list) else before[key]}")
    args.docs, args.guess_docs = args.docs or DOCS, args.guess_docs and not args.docs
    extra = [f"沿用上次的指定：{'；'.join(same)}。"] if same else []
    raw = Raw(gh_api.own_folder(out, args.repo), (last.get("raw") or {}).get("data"))
    try:
        after = {}
        for t in sorted({x["時間"] for x in last.get("做完") or [] if x["時間"]}, key=when):  # 早的先讀，晚的就不必再讀一次清單
            if when(t) < end:
                after[t] = once(args, when(t) + timedelta(seconds=1), end, raw, extra + ["只看上次的改善做完之後的資料。"], last.get("最近每天"))
        whole = [t for t, (s, _) in after.items() if s["資料等級"] == "完整診斷" and s[MADE] >= ENOUGH]
        if whole and not args.days:
            start, (s, text) = when(whole[-1]) + timedelta(seconds=1), after[whole[-1]]
        else:
            start = end - timedelta(days=args.days or 90)
            s, text = once(args, start, end, raw, extra + (["上次的改善做完之後，累積的資料還不夠當基準，所以這裡也包含改善之前的。"] if after and not args.days else []), last.get("最近每天"))
    except ApiError as e:
        more = "讀過的資料已經存下來，過一小時用同一個資料夾再跑，會接著做。" if e.limited else "確認 repo 名稱、gh 是否登入，以及這個帳號有沒有讀取權限。"
        sys.exit(f"讀不到 GitHub 的資料：{e.why()}（{e}）\n{more}")
    write = lambda name, content: (out / name).write_text(content if isinstance(content, str) else json.dumps(content, ensure_ascii=False, indent=None if name == "github.json" else 2), encoding="utf-8")
    write("metrics.md", text)
    write("metrics.json", s)
    options = {k: v for k, v in vars(args).items() if k not in ("repo", "out", "days", "until", "sure", "guess_docs")}
    write("github.json", {"kind": "原始資料", "版本": VERSION, "repo": args.repo, "from": start.isoformat(), "to": end.isoformat(), "options": options, "data": raw.used})
    if last.get("metrics") or last.get("plan"):
        redo = last.get("raw") and (last["版本"] != VERSION or not {GATES, ONCE, HIT} <= set(last.get("metrics") or {}))  # 版本不同，或以前沒有量的，都從原始資料重算
        if redo and before.get("docs") == DOCS:
            before["docs"] = args.docs  # 文件是不是主要內容，兩次要用同一個標準
        write("after.json", {"做完之後": {t: numbers for t, (numbers, _) in after.items()}, "上次重算": again(last["raw"])[0] if redo else None,
                             "上次的前後半": halves(last["raw"]) if (last.get("raw") or {}).get("options") and after else None})
        compare.write(out)
    print(f"完成：{out / 'metrics.md'}（{s['資料等級']}；{s[PRS]} 個 PR、{s[RUNS]} 次執行）" + (f"，和 {out / 'compare.md'}" if (out / "compare.md").exists() else ""))


if __name__ == "__main__":
    main()
