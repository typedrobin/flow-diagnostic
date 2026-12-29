"""要累積多少資料才看得出有沒有改善、照現在的速度哪一天會夠。只做計算，不連網路。"""
import math
import re
from datetime import timedelta

from flow import ENOUGH, SOON

KEEP = timedelta(days=90)  # GitHub 的檢查紀錄預設只留這麼久
HURRY = timedelta(days=10)  # 快滿 90 天，提早這麼多天就該診斷，先把資料存下來
PRS, PUSHES, SETTLED, RUNS, OUTSIDE = "合併的一般 PR（個）", "主線推送（次）", "合併滿 7 天的 PR（個）", "檢查執行（次）", "外部貢獻者的 PR（個）"
LANDED = "不是按合併按鈕的 PR（個）"  # 包含在「合併的一般 PR」裡
MADE = "新開並已合併的 PR（個）"  # 在這段期間打開、也在這段期間合併的
WHOLE = "開出到合併中位數（分）"
BARE = "沒有獨立驗證的 PR（%）"
EACH, ELSEWHERE = "每一項檢查", "不用等的檢查在哪裡跑"  # 看有沒有檢查變少
EDITED = "檢查的設定改過"  # 改過的話，數字混合了改之前和改之後的情況
STUMBLED, FIRST_BAD, ALL_BAD = "沒有通過的推送（次）", "看到第一個失敗中位數（秒）", "沒有通過時全部跑完中位數（秒）"
APPROVED, BEHIND = "有人核准過的 PR（個）", "核准後又改的 PR（%）"
OPENED, OPEN, DROPPED = "打開的一般 PR（個）", "還沒合併的 PR（個）", "關掉、沒有合併的 PR（個）"  # 這段期間打開的，後來怎麼了
ONCE, CHECKED = "一次就過的 PR（%）", "看得到每次檢查結果的 PR（個）"
HIT, WATCHED = "互撞的 PR（%）", "看得出有沒有互撞的 PR（個）"
CROWD = "同時開著的 PR（個）"
SLOWEST, NEXT, LEAST = "決定等待時間的工作", "接下來最慢的工作", "只改快最慢的一項最多降到（秒）"
BY_KIND = {"PR": "PR 檢查（次）", "主線": "主線檢查（次）", "排程": "排程檢查（次）"}
COUNTED = {"疑似偶發失敗（%）": RUNS, "PR 檢查失敗（%）": BY_KIND["PR"], "主線檢查失敗（%）": BY_KIND["主線"], "排程檢查失敗（%）": BY_KIND["排程"], "返工的 PR（%）": SETTLED, BARE: PRS, BEHIND: APPROVED, ONCE: CHECKED, HIT: WATCHED, FIRST_BAD: STUMBLED, ALL_BAD: STUMBLED,
           "疑似偶發失敗（次）": RUNS, "外部 PR 第一次回應中位數（小時）": OUTSIDE, "外部 PR 超過 7 天沒人回應（%）": OUTSIDE}
UNIT = {PRS: "個 PR", MADE: "個新開並已合併的 PR", SETTLED: "個合併滿 7 天的 PR", OUTSIDE: "個外部 PR", APPROVED: "個有人核准過的 PR", CHECKED: "個看得到檢查結果的 PR", WATCHED: "個看得出有沒有互撞的 PR", STUMBLED: "次沒有通過的推送", PUSHES: "次推送", RUNS: "次檢查", BY_KIND["PR"]: "次 PR 檢查", BY_KIND["主線"]: "次主線檢查", BY_KIND["排程"]: "次排程檢查"}
PARTLY = {STUMBLED: BY_KIND["PR"], APPROVED: PRS, CHECKED: MADE, WATCHED: MADE}  # 要一個一個打開才數得出來的，先照上次的比例估：{要數的: 占哪一種的比例}
RARE = {"疑似偶發失敗（%）", "PR 檢查失敗（%）", "主線檢查失敗（%）", "排程檢查失敗（%）", "返工的 PR（%）", BARE, BEHIND, HIT}
WAITS = re.compile("等待時間|排隊|決定|這個工作|只改快")  # 從通過的檢查算出來的
TIMES = re.compile("(開出到合併|送審到合併|等第一次審查|審查後來回修改|等核准跑檢查|等合併|合併佇列)中位數")  # 只看這段期間新開的 PR


def counted_by(metric, metrics):
    """這個指標靠什麼累積資料。平常看合併的 PR；不走 PR 的專案看主線推送。"""
    return COUNTED.get(metric) or (MADE if TIMES.match(metric) else PUSHES if not metrics.get(PRS) and metrics.get(PUSHES) else PRS)


def by_hand(metric, samples):
    """自己量的指標，每天累積幾筆。samples 是計畫裡「自己量的」：{指標: 那一筆}。None 是照合併的 PR 算；無限大是隨時都能再量，不必等。"""
    if metric not in samples:
        return None
    x = samples[metric]
    return x["每天幾筆"] if x.get("每天幾筆") else None if metric.endswith("（%）") and not metric.endswith("比改善前少（%）") else math.inf


def looked_at(metric, metrics):
    """程式量的數字是看了幾筆算出來的；舊版沒有記的是 None。"""
    return metrics.get("通過的檢查（次）" if WAITS.match(metric) else counted_by(metric, metrics))


def needed(metric, metrics):
    """要累積幾筆。平常 20 筆；很少發生的事要更多：照以前的比例，原本應該會遇到 3 次左右，這樣一次都沒遇到才算得上變少。"""
    metric = metric.replace("（次）", "（%）")
    old = metrics.get(metric)
    return max(ENOUGH, math.ceil(300 / old)) if metric in RARE and old else ENOUGH


def lead(key, metrics):
    """做完之後，要先等幾天才會有第一筆：新開的 PR 要等它合併；看有沒有返工，要等它合併滿 7 天。"""
    return SOON.days if key == SETTLED else (metrics.get(WHOLE) or 0) / 1440 if key in (MADE, CHECKED, WATCHED) else 0


def days_for(count, per_day, wait=0):
    """照現在的速度，累積 count 筆要幾天。wait 是要先等幾天。沒有在累積就是 None。"""
    return math.ceil(count / per_day + wait) if per_day else None
