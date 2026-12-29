#!/usr/bin/env python3
"""試跑：把改前、改後兩份副本放在同一台電腦輪流執行，記下每一次，再判斷有沒有真的變快，或失敗有沒有真的變少。

  python3 trial.py 資料夾/試跑-名稱.json

檔案裡先寫好主張和怎麼跑，格式見 references/evidence.md。每跑完一次就存檔；中途斷掉的話，用同樣的指令再執行，會接著跑。
都跑完之後再執行，只會印出結果。開始之後改了主張、指令或副本，要加 --again 重新跑，之前的紀錄會留著。

比時間：各跑 5 次。差 5% 以上，而且剛好碰上的可能性不到 2.5%，才說變快或變慢（Mann–Whitney 的精確算法）。
比失敗：各跑很多次，數失敗幾次。剛好碰上的可能性不到 5%，才說失敗變少（Fisher 的精確算法）。
有一次沒成功、改後少做了事、看不出做了多少，都不能下結論。
"""
import argparse
import json
import math
import os
import platform
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from contextlib import suppress
from datetime import datetime
from functools import lru_cache
from math import comb
from pathlib import Path
from statistics import median

from figures import span
from version import VERSION

try:
    import resource
except ImportError:  # Windows 沒有，量不到用了幾個核心
    resource = None

SIDES = BEFORE, AFTER = "改前", "改後"
TIME, FAIL = "時間", "失敗"
FASTER, SLOWER, FEWER, MORE, SAME, CANNOT = "變快", "變慢", "失敗變少", "失敗變多", "看不出差別", "不能下結論"
LEAST = .05  # 差不到 5%，就算每一次都比較快也不算：兩份一樣的程式也會差這麼多
CHANCE = .025  # 比時間：剛好碰上的可能性要比這個小（變快、變慢各算一邊）
LUCK = .05  # 比失敗：剛好碰上的可能性要比這個小
FULL, SHORT, MOST = 5, 3, 10  # 比時間要跑幾次：平常、最少、最多
REPEAT = 10  # 比失敗平常跑幾次；很少失敗的要更多，見 rounds_for
WAITING, SINGLE, FILLED = .5, 1.2, .7  # 平均用不到半個核心是在等；一個左右是大多一次只做一件事；用到七成以上是快用滿了
AROUND = .3  # 別的程式同時用掉這麼多核心，就說不準卡在哪
NEEDED = {"名稱": "這次試跑叫什麼，例如 後端全部測試", "主張": "做完會怎樣、少不到多少就不做。跑之前先寫", BEFORE: "改前那份副本的資料夾", AFTER: "改後那份副本的資料夾",
          "指令": "兩邊都執行的指令，例如 dotnet test。兩邊不同時寫成 {\"改前\": …, \"改後\": …}", "數量": "怎麼從印出來的文字看出做了幾個，例如 total: (\\d+)。不會印的話，在指令後面接一個會印數量的"}
ONLY = {TIME: {"至少要少（%）": "少不到幾 % 就不做，例如 20", "最多能少（%）": "要改的那一段占全部的幾 %。省下的不會比它多，例如 60"},
        FAIL: {"失敗的樣子": "失敗的時候會印出什麼，例如測試的名稱。用來確認每次都是同一種失敗"}}
MISSED = "沒有量到什麼"  # 跑完才想到的也可以補上，所以不算事後改主張
MORE_WORDS = ("比什麼", "輪數", "核心", "環境變數", "每次先做", "最久（分）", "怎麼讓它失敗")  # 可以不寫的


# ---------- 判斷 ----------

@lru_cache(None)
def ways(upset, n, m):
    """n 次和 m 次混在一起排，剛好有 upset 對是反過來的，排法有幾種。"""
    if upset < 0:
        return 0
    return ways(upset - m, n - 1, m) + ways(upset, n, m - 1) if n and m else int(not upset)


def slack(n, m):
    """兩邊各跑 n、m 次，最多可以有幾對是反過來的，還不算剛好碰上。不管怎樣都不夠就是 -1。"""
    upset, seen = -1, 0
    while (seen + ways(upset + 1, n, m)) / comb(n + m, n) <= CHANCE:
        upset += 1
        seen += ways(upset, n, m)
    return upset


def lucky(bad, n, then, m):
    """改前 n 次失敗 bad 次，改後 m 次失敗 then 次。兩邊其實一樣的話，改後剛好這麼少的可能性。"""
    return sum(comb(m, k) * comb(n, bad + then - k) for k in range(then + 1)) / comb(n + m, bad + then)


def at_most(bad, n):
    """跑 n 次失敗 bad 次，失敗率最多可能有多高（95% 的把握）。"""
    low, high = bad / n, 1.0
    for _ in range(50):
        rate = (low + high) / 2
        low, high = (rate, high) if sum(comb(n, k) * rate ** k * (1 - rate) ** (n - k) for k in range(bad + 1)) > LUCK else (low, rate)
    return high


def rounds_for(rate):
    """原本的失敗率是 rate，兩邊各要跑幾次：改前大約失敗 7 次，修好的話八成以上看得出來。"""
    return max(REPEAT, math.ceil(round(7 / rate, 6)))


def rounds(t):
    return t.get("輪數") or (FULL if t["比什麼"] == TIME else REPEAT)


def by_side(t):
    return {side: [r for r in t.get("每一次") or [] if r["哪一邊"] == side] for side in SIDES}


def edited(t):
    """開始試跑之後才改過的欄位。"""
    was = (t.get("條件") or {}).get("怎麼跑")
    return [] if was is None else [k for k in (*NEEDED, *ONLY[TIME], *ONLY[FAIL], *MORE_WORDS) if t.get(k) != was.get(k)]


def unfair(t, side):
    """為什麼不能下結論；可以的話就是空的。"""
    out, want = [], rounds(t)
    if edited(t):
        out.append(f"開始試跑之後，又改過「{'」「'.join(edited(t))}」。要先決定好再跑，看到結果才改的不算數")
    for name, rows in side.items():
        bad = [r for r in rows if not r["成功"]]
        if bad and t["比什麼"] == TIME:
            out.append(f"{name}有 {len(bad)} 次沒有成功，時間不能比")
        elif any(not r.get("同一種失敗") for r in bad):
            out.append(f"{name}有 {sum(not r.get('同一種失敗') for r in bad)} 次失敗的樣子和說好的不一樣，是另一個問題")
        did = {r["做了幾個"] for r in rows if r["成功"]}
        if None in did:
            out.append(f"{name}看不出每次做了幾個，少做了也不會知道")
        elif 0 in did:
            out.append(f"{name}有的時候一個都沒有做")
        elif len(did) > 1:
            out.append(f"{name}每次做的數量不一樣（{min(did):,} 到 {max(did):,} 個）")
    if want < SHORT:
        out.append(f"只跑 {want} 次，至少要 {SHORT} 次")
    if not out and any(len(rows) != want for rows in side.values()):
        out.append(f"還沒跑完：兩邊各要 {want} 次，改前跑了 {len(side[BEFORE])} 次，改後跑了 {len(side[AFTER])} 次")
    did = [[r["做了幾個"] for r in rows if r["做了幾個"] is not None and (r["成功"] or name == BEFORE)] for name, rows in side.items()]
    if all(did) and 0 < min(did[1]) < max(did[0]):
        out.append(f"改後只做了 {min(did[1]):,} 個，改前做了 {max(did[0]):,} 個。少做了事，數字當然比較好看")
    return out


def stuck(rows, have):
    """電腦在忙什麼。回傳（完整的說明, 放進報告的一句話, 說得準嗎）。"""
    used = [(r["運算秒"] / r["秒"], ((r["整台電腦的運算秒"] or r["運算秒"]) - r["運算秒"]) / r["秒"]) for r in rows if r.get("運算秒") is not None]
    if not used:
        return "這台電腦量不到用了幾個核心，要用別的方法說明卡在哪", "", False
    cores, others = median(x[0] for x in used), median(x[1] for x in used)
    said = f"平均用 {cores:.2f} 個核心（共 {have} 個）"
    if others > AROUND:
        return f"{said}，但是別的程式同時用掉 {others:.2f} 個，例如常駐在背景的編譯程式。說不準卡在哪，要先關掉再量，或用別的方法說明", "", False
    if cores < WAITING:
        return f"{said}，大部分時間在等，加核心沒有用", "大部分時間在等，加核心沒有用", True
    if have == 1:
        return f"{said}。只有 1 個核心，看不出加核心有沒有用", "只用 1 個核心執行", True
    if cores <= SINGLE:
        return f"{said}，大多一次只做一件事，加核心幫助不大，要拆開同時做，或少做一些", "大多一次只做一件事，加核心幫助不大", True
    if cores >= FILLED * have:
        return f"{said}，核心快用滿了，少做一些或加核心才會變快", "核心快用滿了，加核心才有用", True
    return f"{said}，有一部分工作同時做，有一部分一件接一件做", "有一部分工作沒有同時做", True


def judge(t):
    """看紀錄下結論，不看當初希望的結果。"""
    side = by_side(t)
    return (judge_time if t["比什麼"] == TIME else judge_failures)(t, side, unfair(t, side))


def judge_time(t, side, why):
    a, b = ([r["秒"] for r in side[name]] for name in SIDES)
    if not a or not b:
        return {"結論": CANNOT, "理由": why, "把握最高": "低", "說得準": False}
    first, then, ratios, spare = median(a), median(b), sorted(y / x for x in a for y in b), max(0, slack(len(a), len(b)))
    less, low, high = 1 - then / first, 1 - ratios[-1 - spare], 1 - ratios[spare]  # 少了多少；換一次再跑，大概會落在 low 到 high
    did, limit, worth = [max((r["做了幾個"] or 0 for r in side[name]), default=0) for name in SIDES], t.get("最多能少（%）") or 100, t.get("至少要少（%）") or 0
    if not why and 100 * less > limit + 100 * LEAST:
        why = [f"少了 {100 * less:.0f}%，但是當初算過最多只能少 {limit}%。不是哪裡量錯，就是改後少做了事，要先找出原因"]
    if not why and did[1] > did[0] and less < LEAST:
        why = [f"改後多做了 {did[1] - did[0]:,} 個，時間沒有變短。分不出是變慢，還是因為做得比較多"]
    result = CANNOT if why else FASTER if low > 0 and less >= LEAST else SLOWER if high < 0 and less <= -LEAST else SAME
    if result == SAME:
        why = [f"差 {abs(100 * less):.1f}%，不到 {100 * LEAST:.0f}%。一樣的程式多跑幾次，也會差這麼多" if abs(less) < LEAST else "兩邊的時間有重疊，換一次再跑，結果可能就反過來"]
    before, after = stuck(side[BEFORE], t["條件"]["核心"]), stuck(side[AFTER], t["條件"]["核心"])
    return {"結論": result, "理由": why, "改前": first, "改後": then, "少多少（%）": round(100 * less, 1), "範圍（%）": [round(100 * low, 1), round(100 * high, 1)], "沒有重疊": max(b) < min(a) or max(a) < min(b),
            "值得做": result == FASTER and 100 * less >= worth, "卡在哪": f"改前{before[0]}。改後{after[0]}。", "一句話卡在哪": f"改前{before[1]}。" if before[1] else "", "說得準": before[2],
            "把握最高": "低" if result != FASTER else "高" if min(len(a), len(b)) >= FULL else "中"}


def judge_failures(t, side, why):
    (n, bad), (m, then) = ((len(side[name]), sum(not r["成功"] for r in side[name])) for name in SIDES)
    if not n or not m:
        return {"結論": CANNOT, "理由": why, "把握最高": "低", "說得準": False}
    chance = lucky(bad, n, then, m)
    result = CANNOT if why else FEWER if then < bad and chance <= LUCK else MORE if then > bad and lucky(then, m, bad, n) <= LUCK else SAME
    if result == FEWER and then:
        why = [f"失敗變少，但是還沒有修好：改後還是失敗 {then} 次"]
    if result == SAME:
        why = ["改前也沒有失敗過，所以還沒有重現。先想辦法故意讓它失敗，才知道原因找對了沒有"] if not bad and not then else [f"改前沒有失敗，改後失敗 {then} 次。次數太少，看不出是不是變多"] if not bad else \
            [f"改後還是失敗 {then} 次，沒有比較少。原因可能找錯了"] if then >= bad else \
            [f"改前本來就只是有時候失敗，改後失敗比較少可能只是剛好（可能性{percent(100 * chance)}）。照改前的失敗率，兩邊各要跑大約 {rounds_for(bad / n):,} 次才看得出來。想得出辦法故意讓它失敗的話，就不必跑這麼多次"]
    return {"結論": result, "理由": why, "改前": [bad, n], "改後": [then, m], "剛好的可能性（%）": 100 * (lucky(then, m, bad, n) if result == MORE else chance), "最多還會失敗（%）": 100 * at_most(then, m), "說得準": True,
            "把握最高": "低" if result in (CANNOT, MORE) or then >= bad else "中" if then or result == SAME else "高"}


# ---------- 寫成文字 ----------

def secs(value):
    return f"{value:.2f} 秒" if value < 1 else f"{value:.1f} 秒" if value < 120 else span(value)


def percent(value):
    """接在中文字後面的百分比。"""
    return "不到 0.1%" if value < .1 else f" {value:.0f}%" if value >= 10 else f" {value:.1f}%"


def short(t):
    """放進報告「把握」那一行的一句話。"""
    r, n = judge(t), rounds(t)
    if t["比什麼"] == TIME:
        return f"{t['名稱']}：改前 {secs(r['改前'])}，改後 {secs(r['改後'])}，{'少' if r['少多少（%）'] >= 0 else '多'} {abs(r['少多少（%）']):.0f}%（輪流各跑 {n} 次，{'範圍沒有重疊，' if r['沒有重疊'] else ''}每次都成功）。{r['一句話卡在哪']}"
    return f"{t['名稱']}：改前 {r['改前'][1]} 次裡失敗 {r['改前'][0]} 次，改後 {r['改後'][1]} 次裡失敗 {r['改後'][0]} 次（在同一台電腦輪流執行）。"


def commands(t):
    say = lambda c: c if isinstance(c, str) else " ".join(map(str, c))
    c = t["指令"]
    return f"改前執行 `{say(c[BEFORE])}`，改後執行 `{say(c[AFTER])}`" if isinstance(c, dict) else f"都執行 `{say(c)}`"


def card(t):
    """一次試跑的完整紀錄，放進附錄。"""
    r, side, name, set_up = judge(t), by_side(t), t["名稱"], t.get("條件") or {}
    rows, many = lambda key: [key(side[s]) for s in SIDES], lambda key, show: [show([x[key] for x in side[s]]) for s in SIDES]
    did = lambda v: "—" if not v else "、".join("看不出來" if x is None else f"{x:,}" for x in sorted(set(v), key=lambda x: x or 0))
    versions, table = set_up.get("版本") or {}, []
    if t["比什麼"] == TIME:
        moves = "" if r["結論"] == CANNOT or "改前" not in r else f"，{'少' if r['少多少（%）'] >= 0 else '多'} {abs(r['少多少（%）']):.0f}%"
        out = [f"**結論：{r['結論']}。**" + (f"{name}：改前 {secs(r['改前'])}，改後 {secs(r['改後'])}{moves}（中位數）。" if "改前" in r else "")]
        if r["結論"] in (FASTER, SLOWER):
            low, high = sorted(abs(x) for x in r["範圍（%）"])
            out[0] += f"換一次再跑，{name}大概會{'少' if r['結論'] == FASTER else '多'} {low:.0f}% 到 {high:.0f}%。"
        table = [["每一次", *many("秒", lambda v: "、".join(f"{x:.2f}" if x < 120 else f"{x:.0f}" for x in v) + " 秒" if v else "—")], ["中位數", *many("秒", lambda v: secs(median(v)) if v else "—")],
                 ["最快到最慢", *many("秒", lambda v: f"{secs(min(v))}到 {secs(max(v))}" if v else "—")], ["成功", *rows(lambda x: f"{len(x)} 次裡 {sum(i['成功'] for i in x)} 次")]]
        used = lambda x: "量不到" if not x or x[0].get("運算秒") is None else f"{median(i['運算秒'] / i['秒'] for i in x):.2f} 個"
        table += [["平均用了幾個核心", *rows(used)]]
    else:
        out = [f"**結論：{r['結論']}。**{name}：改前 {len(side[BEFORE])} 次裡失敗 {sum(not x['成功'] for x in side[BEFORE])} 次，改後 {len(side[AFTER])} 次裡失敗 {sum(not x['成功'] for x in side[AFTER])} 次。"]
        table = [["失敗幾次", *rows(lambda x: f"{len(x)} 次裡 {sum(not i['成功'] for i in x)} 次")]]
    table += [["每次做了幾個", *many("做了幾個", did)], ["程式的版本", *(versions.get(s) or "—" for s in SIDES)]]
    out += ["", *(f"{x}。" for x in r["理由"]), *([""] if r["理由"] else []), f"| {name} | {BEFORE} | {AFTER} |", "|---|---|---|", *("| " + " | ".join(x) + " |" for x in table), ""]
    out += [f"- **跑之前寫的主張**：{str(t['主張']).rstrip('。')}。"]
    if t["比什麼"] == TIME and r["結論"] == FASTER:
        out += [f"- **值不值得做**：當初說少不到 {t.get('至少要少（%）')}% 就不做。" + (f"{name}少了 {r['少多少（%）']:.0f}%，值得做。" if r["值得做"] else f"{name}只少了 {r['少多少（%）']:.0f}%，照當初說的，不值得做。"), f"- **極限**：當初算過，{name}最多只能少 {t.get('最多能少（%）')}%。" + ("結果沒有超過，所以說得通。" if r["少多少（%）"] <= (t.get("最多能少（%）") or 100) else "結果比極限多一點，還在量測的誤差裡。")]
    if t["比什麼"] == TIME and r["結論"] in (FASTER, SLOWER) and slack(len(side[BEFORE]), len(side[AFTER])) < 0:
        n, m = len(side[BEFORE]), len(side[AFTER])
        out += [f"- **會不會只是剛好**：只跑 {n} 次，剛好碰上的可能性有 {100 / comb(n + m, n):.0f}%，比跑 {FULL} 次的寬鬆，所以把握不能寫高。"]
    if "卡在哪" in r:
        out += [f"- **卡在哪**：{r['卡在哪']}"]
    if t["比什麼"] == FAIL:
        out += [f"- **怎麼讓測試失敗**：{str(t['怎麼讓它失敗']).rstrip('。')}。"] if t.get("怎麼讓它失敗") else ["- **怎麼讓測試失敗**：沒有特別做什麼，只是重複執行。"]
        if "剛好的可能性（%）" in r and r["結論"] != CANNOT:
            out += [f"- **會不會只是剛好**：兩邊其實一樣的話，{name}剛好變成這樣的可能性是{percent(r['剛好的可能性（%）'])}。", f"- **修好了嗎**：{name}改後的失敗率，最多可能還有{percent(r['最多還會失敗（%）'])}（95% 的把握）。"]
    changed, past = t.get("改了什麼"), t.get("之前的") or []
    out += [f"- **怎麼跑的**：兩邊在同一台電腦（{set_up.get('機器', '沒有紀錄')}）輪流執行，每一輪交換先後{'，各先跑一次暖身，不算在內' if t['比什麼'] == TIME else ''}。{commands(t)}。" + (f"每次開始之前先做 `{t['每次先做'] if isinstance(t['每次先做'], str) else ' '.join(map(str, t['每次先做']))}`，不算在時間裡。" if t.get("每次先做") else "")]
    out += [f"- **改了什麼**：{changed['檔案']:,} 個檔案，加 {changed['加']:,} 行、刪 {changed['刪']:,} 行。" if changed else "- **改了什麼**：兩份副本的程式一樣，只有指令不同。" if isinstance(t["指令"], dict) else "- **改了什麼**：看不出來，兩份副本的程式一樣，或不是用 git 複製的。"]
    out += [f"- **沒有量到什麼**：{str(t[MISSED]).rstrip('。')}。"] if t.get(MISSED) else []
    out += [f"- **這是第 {len(past) + 1} 次試**：前面的結論是{'、'.join(x['結論'] for x in past)}。每一次的紀錄都在原始資料裡。"] if past else []
    return "\n".join([f"### 試跑：{name}", "", *out, f"- **把握最高可以寫**：{r['把握最高']}。", ""])


# ---------- 給打包和比較用 ----------

def place(t, side):
    """這份副本真正的位置。可以寫 ~ 或相對的位置。"""
    return Path(str(t[side])).expanduser().resolve()


def tidy(t):
    """拿掉這台電腦的資料夾位置，才可以放進交付的檔案。只換資料夾，剛好一樣的字不換。"""
    given = {str(t[side]): side for side in SIDES if t.get(side)}
    where = {**{str(f): side for f, side in given.items() if re.search(r"[\\/]", f)}, **{str(Path(f).expanduser()): side for f, side in given.items() if Path(f).expanduser().is_absolute()}, **{str(place(t, side)): side for side in given.values()}, str(Path.home()): "~"}
    where = [(re.compile(("" if Path(a).is_absolute() else r"(?<![A-Za-z0-9_.-])") + re.escape(a) + r"(?![A-Za-z0-9_-]|\.\w)"), b) for a, b in sorted(where.items(), key=lambda x: -len(x[0])) if len(a) > 1]

    def clean(x):
        if isinstance(x, dict):
            return {k: clean(v) for k, v in x.items()}
        if isinstance(x, list):
            return [clean(v) for v in x]
        if not isinstance(x, str) or x in given:
            return given.get(x, x) if isinstance(x, str) else x
        for a, b in where:
            x = a.sub(b, x)
        return x
    return clean(t)


def hidden(t):
    """環境變數可能有密碼，交付的檔案只留名稱。"""
    if isinstance(t, list):
        return [hidden(x) for x in t]
    return {k: {name: "（沒有放進來）" for name in v} if k == "環境變數" and isinstance(v, dict) else hidden(v) for k, v in t.items()} if isinstance(t, dict) else t


def load(folder):
    """資料夾裡的試跑。回傳（{名稱: 紀錄}, 要改的地方）。紀錄多一個「檔名」，沒有副檔名；結論照現在的紀錄重新算。"""
    out, wrong = {}, []
    for path in sorted(Path(folder).glob("試跑-*.json")):
        try:
            t = json.loads(path.read_text(encoding="utf-8-sig"))
            name = t["名稱"]
            if t.get("每一次"):
                card(t)
        except (ValueError, KeyError, TypeError, AttributeError, ZeroDivisionError, re.error) as e:
            wrong.append(f"{path.name} 的格式壞了：{type(e).__name__} {e}")
            continue
        if not t.get("每一次"):
            wrong.append(f"{path.name} 還沒有執行過。先執行，或拿掉檔案")
        elif name in out:
            wrong.append(f"有兩個試跑都叫「{name}」，改掉其中一個的名稱")
        else:
            out[name] = {**t, "結論": judge(t), "檔名": path.stem}
    return out, wrong


# ---------- 執行 ----------

def spent():
    """這支程式執行過的指令，總共用掉幾秒的運算。"""
    if not resource:
        return None
    used = resource.getrusage(resource.RUSAGE_CHILDREN)
    return used.ru_utime + used.ru_stime


def busy():
    """整台電腦總共用掉幾秒的運算，所有核心加起來；只有 Linux 看得到。"""
    try:
        v = [int(x) for x in Path("/proc/stat").read_text().split("\n")[0].split()[1:9]]
        return (sum(v) - v[3] - v[4] - v[7]) / os.sysconf("SC_CLK_TCK")  # 扣掉閒著、等硬碟、被別的虛擬機拿走的
    except (OSError, ValueError, IndexError):
        return None


def stop(p):
    """把一個指令和它開的程式一起停掉。"""
    if os.name == "posix":
        with suppress(ProcessLookupError, PermissionError):
            os.killpg(p.pid, signal.SIGKILL)
    elif p.poll() is None:
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(p.pid)], capture_output=True)


def go(command, folder, t):
    """執行一次，不管成功還是失敗。輸出寫到檔案，有程式留在背景的時候才不會一直等。"""
    limit, cores = 60 * (t.get("最久（分）") or 60), t.get("核心")
    only = (lambda: os.sched_setaffinity(0, sorted(os.sched_getaffinity(0))[:cores])) if cores else None
    with tempfile.TemporaryFile() as said:
        used, whole, begun = spent(), busy(), time.perf_counter()
        p = subprocess.Popen(command, cwd=folder, shell=isinstance(command, str), stdin=subprocess.DEVNULL, stdout=said, stderr=subprocess.STDOUT, env={**os.environ, **{k: str(v) for k, v in (t.get("環境變數") or {}).items()}},
                             preexec_fn=only, start_new_session=os.name == "posix")
        timer = threading.Timer(limit, stop, [p])
        timer.start()
        try:
            code = p.wait()
        finally:
            took, used_now, whole_now = time.perf_counter() - begun, spent(), busy()
            timer.cancel()
            stop(p)
            timer.join()
        said.seek(0)
        text = re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", said.read().decode("utf-8", "replace"))
        minus = lambda now, then: None if now is None or then is None else round(now - then, 3)
        return {"秒": round(took, 3), "運算秒": minus(used_now, used), "整台電腦的運算秒": minus(whole_now, whole), "結束碼": code, "太久": took >= limit, "印出來的": text}


def once(t, side):
    """在一邊執行一次。回傳（紀錄, 印出來的文字）。"""
    pick = lambda c: c[side] if isinstance(c, dict) else c
    if t.get("每次先做"):
        ready = go(pick(t["每次先做"]), place(t, side), t)
        if ready["結束碼"]:
            sys.exit(f"{side}的「每次先做」沒有成功（結束碼 {ready['結束碼']}）：\n{ready['印出來的'][-2000:]}")
    r = go(pick(t["指令"]), place(t, side), t)
    said, found = r.pop("印出來的"), []
    for m in re.finditer(t["數量"], said):
        found.append(int(re.sub(r"\D", "", m[1]) or 0))
    late, good = r.pop("太久"), not r["結束碼"]
    row = {"哪一邊": side, **r, "成功": good and not late, "做了幾個": sum(found) if found else None}
    if late:
        row["太久"] = True
    if not row["成功"] and t["比什麼"] == FAIL:
        row["同一種失敗"] = bool(re.search(t["失敗的樣子"], said))
    return row, said


def git(folder, *words, **env):
    """在一份副本裡執行 git。失敗就是 None。不是 UTF-8 的位元組先記著，寫回去的時候不會變。"""
    try:
        r = subprocess.run(["git", "-C", str(folder), "-c", "core.quotepath=off", "-c", "diff.noprefix=false", "-c", "diff.mnemonicprefix=false", *words], capture_output=True, env={**os.environ, **env})
    except OSError:
        return None
    return None if r.returncode else r.stdout.decode("utf-8", "surrogateescape")


def content(folder):
    """這份副本現在的內容，包含還沒 commit 的，不包含 .gitignore 略過的。用另外一份索引算，不動到副本。不是 git 的就是 None。"""
    where = git(folder, "rev-parse", "--git-path", "index")
    if where is None:
        return None
    with tempfile.TemporaryDirectory() as mine:
        index, real = Path(mine, "index"), Path(folder, where.strip())
        if real.exists():
            shutil.copy(real, index)
        return (git(folder, "write-tree", GIT_INDEX_FILE=str(index)) or "").strip() or None if git(folder, "add", "-A", GIT_INDEX_FILE=str(index)) is not None else None


def compared(t, inside):
    """兩份副本差在哪裡。回傳（幾個檔案、幾行, 可以直接套用的差異檔）；一樣或看不出來就是（None, ""）。"""
    if not all(inside) or inside[0] == inside[1]:
        return None, ""
    before, after = place(t, BEFORE), place(t, AFTER)
    there = {"GIT_ALTERNATE_OBJECT_DIRECTORIES": str(Path(before, (git(before, "rev-parse", "--git-path", "objects") or "").strip()).resolve())}
    patch, counts = git(after, "diff", "--no-color", "--no-ext-diff", "--binary", *inside, **there), git(after, "diff", "--numstat", *inside, **there)
    if patch is None or counts is None:
        return None, ""
    rows = [line.split("\t") for line in counts.splitlines()]
    return {"檔案": len(rows), "加": sum(int(r[0]) for r in rows if r[0].isdigit()), "刪": sum(int(r[1]) for r in rows if r[1].isdigit())}, patch


def available():
    return len(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else os.cpu_count() or 1


def settings(t):
    """比的時候的條件：哪一台電腦、兩份副本的內容、怎麼跑。跑到一半變了，前後就不能放在一起比。"""
    inside, have = [content(place(t, side)) for side in SIDES], t.get("核心") or available()
    try:
        chip = next(line.split(":", 1)[1].strip() for line in Path("/proc/cpuinfo").read_text().split("\n") if line.startswith("model name"))
    except (OSError, StopIteration):
        chip = platform.machine()
    clean = lambda side, now: (git(place(t, side), "rev-parse", "HEAD^{tree}") or "").strip() == now
    versions = {side: (git(place(t, side), "rev-parse", "--short", "HEAD") or "").strip() + ("" if clean(side, now) else "，加上還沒 commit 的改動") if now else None for side, now in zip(SIDES, inside)}
    return {"開始": datetime.now().astimezone().isoformat(timespec="minutes"), "機器": f"{platform.system()}，{chip}，用 {have} 個核心", "核心": have, "版本": versions, "內容": inside, "怎麼跑": {k: v for k, v in t.items() if k in (*NEEDED, *ONLY[TIME], *ONLY[FAIL], *MORE_WORDS)}}


def touched(folder, then, now):
    """兩個時間之間，這份副本有沒有被改過。只看 git 有在管的檔案，執行測試產生的報告不算。"""
    if then == now or not then or not now:
        return then != now
    names = lambda text: set((text or "").split("\0")) - {""}
    return bool(names(git(folder, "diff", "--name-only", "-z", then, now)) & names(git(folder, "ls-files", "-z", "--full-name", ":/")))


def moved(t, now):
    """和開始的時候比，哪些條件變了。"""
    was = t["條件"]
    return edited(t) + [f"{side}的內容" for side, a, b in zip(SIDES, was["內容"], now["內容"]) if touched(t[side], a, b)] + (["電腦"] if was["機器"] != now["機器"] else [])


def problems(t):
    """檔案裡要改的地方；可以跑就是空的。"""
    if t.get("比什麼") not in ONLY:
        return ["「比什麼」要寫「時間」或「失敗」"]
    out = [f"少了「{k}」：{what}" for k, what in {**NEEDED, **ONLY[t["比什麼"]], MISSED: "這次試跑看不出什麼，例如 在 GitHub 的電腦上要多久"}.items() if t.get(k) in (None, "", [], {})]
    for side in SIDES:
        folder = Path(str(t.get(side) or ".")).expanduser()
        if t.get(side) and not folder.is_dir():
            out.append(f"找不到{side}的資料夾：{t[side]}")
        elif t.get(side) and folder.resolve() in (Path.cwd(), *Path.cwd().parents):
            out.append(f"{side}的資料夾，就是現在所在的位置。實驗要在副本裡做，不能在使用者的工作資料夾裡試。確定是副本的話，先切換到別的資料夾再執行")
    for key, group in (("數量", 1), ("失敗的樣子", 0)):
        with suppress(TypeError):
            try:
                if re.compile(t.get(key) or "()").groups < group:
                    out.append(f"「{key}」要用括號圈出數字，例如 total: (\\d+)")
            except re.error as e:
                out.append(f"「{key}」的寫法不對：{e}")
    n, whole = t.get("輪數"), lambda v: isinstance(v, int) and not isinstance(v, bool)
    if n is not None and not (whole(n) and n >= SHORT and (n <= MOST or t["比什麼"] == FAIL)):
        out.append(f"「輪數」比時間要寫 {SHORT} 到 {MOST}，比失敗要寫 {SHORT} 以上")
    if t["比什麼"] == TIME:
        worth, limit = t.get("至少要少（%）"), t.get("最多能少（%）")
        if worth is not None and limit is not None:
            if not all(isinstance(v, (int, float)) and 0 < v <= 100 for v in (worth, limit)):
                out.append("「至少要少（%）」和「最多能少（%）」要寫 1 到 100 的數字")
            elif worth > limit:
                out.append(f"最多只能少 {limit}%，卻要少 {worth}% 才值得做。照這樣算不可能達到，不必試了")
    if t.get("核心") is not None:
        if not hasattr(os, "sched_setaffinity"):
            out.append("這台電腦不能限制核心數，拿掉「核心」")
        elif not whole(t["核心"]) or not 1 <= t["核心"] <= available():
            out.append(f"「核心」要寫 1 到 {available()}，這台電腦只有這麼多")
    return out


def save(path, t):
    """先寫暫存檔再改名，中斷的時候不會留下寫到一半的檔案。"""
    half = path.with_suffix(".tmp")
    half.write_text(json.dumps(t, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(half, path)


def warm(t):
    """正式開始之前，兩邊各跑一次，不算在內。有問題的話現在就停，不要等全部跑完才發現。回傳一輪大約幾秒。"""
    total = 0
    for side in SIDES:
        row, said = once(t, side)
        why = f"超過 {60 * t['最久（分）']:.1f} 秒還沒跑完，已經停掉" if row.get("太久") and t.get("最久（分）") else "跑太久，已經停掉" if row.get("太久") else f"沒有成功（結束碼 {row['結束碼']}）" if not row["成功"] else \
            f"成功了，但是印出來的文字裡找不到「數量」要看的 {t['數量']}" if row["做了幾個"] is None else "成功了，但是一個都沒有做" if not row["做了幾個"] else ""
        if why:
            sys.exit(f"還沒開始就停下來：{side}{why}。最後印出來的是：\n{said[-2000:]}")
        print(f"暖身，{side}：{secs(row['秒'])}，做了 {row['做了幾個']:,} 個", flush=True)
        total += row["秒"]
    return total


def main(argv=None):
    a = argparse.ArgumentParser(description="改前、改後兩份副本輪流執行，判斷有沒有真的變快，或失敗有沒有真的變少")
    a.add_argument("file", help="寫好主張和怎麼跑的檔案：資料夾/試跑-名稱.json")
    a.add_argument("--again", action="store_true", help="重新跑一遍；之前的紀錄會留著")
    args = a.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    path = Path(args.file)
    try:
        t = json.loads(path.read_text(encoding="utf-8-sig"))
    except OSError as e:
        sys.exit(f"讀不到 {path}：{e}")
    except ValueError as e:
        sys.exit(f"{path} 的格式壞了：{e}")
    order = [side for i in range(rounds(t) if t.get("比什麼") in ONLY else 0) for side in (SIDES[::-1] if i % 2 else SIDES)]
    over = lambda: len(t.get("每一次") or []) >= len(order) or any(not r["成功"] and (t["比什麼"] == TIME or not r.get("同一種失敗")) for r in t.get("每一次") or [])
    if args.again or not (t.get("比什麼") in ONLY and t.get("每一次") and over()):
        if wrong := problems(t):
            sys.exit("還不能試跑：\n" + "\n".join(f"- {x}" for x in wrong))
        now = settings(t)
        if args.again and t.get("每一次"):
            r = judge(t)
            t.setdefault("之前的", []).append({"結論": r["結論"], "理由": r["理由"], "條件": t.pop("條件"), "每一次": t.pop("每一次")})
            t.pop("結論", None)
        elif t.get("每一次") and (changed := moved(t, now)):
            sys.exit(f"開始試跑之後，這些變了：{'、'.join(changed)}。前後不能放在一起比。改回來，或加 --again 重新跑（之前的紀錄會留著）")
        if not t.get("每一次"):
            t.update(版本=VERSION, 條件=now, 每一次=[])
            t["改了什麼"], patch = compared(t, now["內容"])
            if patch:
                path.with_suffix(".patch").write_bytes(patch.encode("utf-8", "surrogateescape"))
            elif path.with_suffix(".patch").exists():
                path.with_suffix(".patch").unlink()
            save(path, t)
        with suppress(ValueError):  # 被停掉的時候，連同正在跑的指令一起停
            signal.signal(signal.SIGTERM, lambda *_: sys.exit("被停掉了。已經跑完的都存好了，用同樣的指令再執行，會接著跑"))
        each = warm(t) if t["比什麼"] == TIME else None
        if each and each > 600 and rounds(t) > SHORT and not t["每一次"]:
            print(f"一輪大約要 {span(each)}。太久的話可以現在停掉，把「輪數」改成 {SHORT} 再執行；把握最高就只能寫「中」", flush=True)
        while not over():
            i = len(t["每一次"])
            if each and not i % 2:
                print(f"大約還要 {span(each * (len(order) - i) / 2)}", flush=True)
            row, said = once(t, order[i])
            t["每一次"].append(row)
            save(path, t)
            note = "" if row["成功"] else f"，沒有成功（結束碼 {row['結束碼']}）"
            if not row["成功"]:
                kept = path.with_name(f"{path.stem}-第{i // 2 + 1}輪-{order[i]}.txt")
                kept.write_text(said, encoding="utf-8")
                note += f"，印出來的在 {kept}"
            print(f"第 {i // 2 + 1} 輪，{order[i]}：{secs(row['秒'])}{note}", flush=True)
    t["結論"] = judge(t)
    save(path, t)
    print("\n" + card(t))
    if t["結論"]["結論"] in (FASTER, FEWER):
        print(f"可以放進報告的一句話：**把握：{t['結論']['把握最高']}**。{short(t)}")


if __name__ == "__main__":
    main()
