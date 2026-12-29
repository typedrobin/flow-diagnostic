"""和上一次比較：只看改善做完之後的資料、不夠就說看不出來、起伏之內不算改善、版本不同要警告並重算。預期值是用紙筆算的。"""
import json
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path
from unittest import mock

from fake_github import END, FakeRepo, day, iso, mins
from helper import compare, compared, kept, measure, measured, named, trial
from test_measure import by_hand
from test_previous import NUMBERS
from test_trial import AFTER, BEFORE, timed

GOAL = {"指標": "等待時間中位數（秒）", "原本": 600, "預期": 390, "目標": "<= 420", "靠哪幾項": ["1"], "需要": 20}
TIMES = {"等待時間中位數（秒）": 600, "起伏": {"等待時間中位數（秒）": [560, 640]}}


def last(*goals, numbers=(), hand=(), ideas=("1",), raw=None, **more):
    plan = {"kind": "計畫", "repo": "acme/x", "建議": [{"編號": i, "做什麼": f"第 {i} 件事"} for i in ideas], "目標": list(goals or [GOAL]), "自己量的": list(hand)}
    return {"metrics.json": {**NUMBERS, **TIMES, "合併的一般 PR（個）": 50, "to": iso(day(60)), **dict(numbers), **more}, "plan.json": plan, **({"github.json": raw} if raw else {})}


def faster(done=60, before=10, after=6, wave=0):
    """每天合併一個 PR，開 60 分鐘。檢查本來要 before 分鐘，第 done 天（改善 #900 合併）之後要 after 分鐘；wave 讓每天多少差一點。"""
    r = FakeRepo("x")
    for i, d in enumerate(range(5, 90), 1):
        t = day(d, 6)
        r.pr(i, t, t + mins(60), changed=[f"src/{i}.py"])
        r.run("pull_request", f"f{i}", f"h{i}", t, [("test", 0, (after if d >= done else before) + wave * (i % 3 - 1))])
    r.pr(900, day(done, 1), day(done, 5), changed=[".github/workflows/ci.yml"], title="分成兩份")
    return r


def row(text, name):
    return next([c.strip() for c in line.strip("|").split("|")] for line in text.split("\n") if line.startswith(f"| {named(name)} |"))


class Compare(unittest.TestCase):
    def test_only_after_it_went_live(self):
        """第 60 天做完，之後 30 天都是 6 分鐘。只看做完之後，所以是 360 秒，不會被以前的 600 秒稀釋。"""
        text, metrics, now = compared(faster(), last(), "1=#900")
        self.assertEqual(row(text, "等待時間中位數")[1:7], ["10 分 0 秒", "6 分 0 秒", "-40%", "6 分 30 秒（-35%）", "7 分 0 秒以下", "達到"])
        self.assertIn("有目標的 1 項：達到 1 項、沒達到 0 項、還看不出來 0 項", text)
        self.assertIn("| 1 | 第 1 件事 | 做了 | 2026-03-01 | #900 |", text)
        self.assertEqual((now["from"], now["合併的一般 PR（個）"]), ("2026-03-01T05:00+00:00", 30))  # 新的基準也從做完那天算起
        self.assertIn("只看上次的改善做完之後的資料", metrics)

    def test_too_few(self):
        """做完之後只有 8 個 PR：看得到數字，但不能說達到。只有 3 個時連數字都不列。"""
        text, metrics, now = compared(faster(82), last(), "1=#900")
        self.assertEqual(row(text, "等待時間中位數")[2:4], ["6 分 0 秒", "還看不出來"])
        self.assertIn("還看不出來（要 20 個 PR，現在 8 個）", row(text, "等待時間中位數")[6])
        self.assertIn("還看不出來 1 項", text)
        self.assertIn("也包含改善之前的", metrics)
        self.assertEqual(now["from"], "2025-12-31T00:00+00:00")  # 資料不夠當基準，退回最近 90 天
        self.assertEqual(row(compared(faster(87), last(), "1=#900")[0], "等待時間中位數")[2:4], ["—", "還看不出來"])

    def test_usual_ups_and_downs(self):
        """上次 600 秒、平常在 560 到 640 之間。這次 580 秒還在起伏裡，不算改善；目標看數字，照樣沒達到。"""
        text = compared(faster(after=580 / 60, wave=1), last(), "1=#900")[0]
        self.assertIn("平常的起伏之內", row(text, "等待時間中位數")[3])
        self.assertEqual(row(text, "等待時間中位數")[6], "**沒達到**")

    def test_reached_by_chance(self):
        """上次的範圍很大，這次達到目標的數字本來就在範圍裡：可能只是碰巧，不能說達到。範圍外的才算。"""
        for low, expected in ((300, "還看不出來（還在平常的起伏之內）"), (400, "達到")):
            text = compared(faster(), last(numbers={"起伏": {"等待時間中位數（秒）": [low, 1000]}}), "1=#900")[0]
            self.assertEqual(row(text, "等待時間中位數")[6], expected)

    def test_wording(self):
        text = compared(faster(), last(GOAL, {**GOAL, "指標": "疑似偶發失敗（次）", "原本": 3, "預期": 0, "目標": "<= 0"}, {**GOAL, "指標": "PR 檢查失敗（%）", "原本": 5, "預期": 1, "目標": "<= 2"}), "1=#900")[0]
        self.assertEqual((row(text, "疑似偶發失敗（次）")[5], row(text, "PR 檢查失敗")[5]), ("0", "2% 以下"))
        self.assertEqual([compare.aim("規則做到的比例（%）", goal) for goal in (">= 100", ">= 98", "<= 0")], ["100%", "98% 以上", "0%"])  # 已經到頭的，不寫以上、以下
        self.assertIn(f"上次：2026-01-01 到 2026-03-01，50 個 PR，版本 {measure.VERSION}。", text)

    def test_got_worse(self):
        text = compared(faster(after=15), last(numbers={"開出到合併中位數（分）": 30, "起伏": {"開出到合併中位數（分）": [28, 33]}}), "1=#900")[0]
        self.assertEqual(row(text, "等待時間中位數")[3], "+50%，**變差**")
        self.assertEqual(row(text, "開出到合併中位數")[1:], ["30 分 0 秒", "60 分 0 秒", "+100%，**變差**"])  # 沒有訂目標的也要看

    def test_same_speed_everywhere(self):
        """第 75 天做完，之前每天合併 1 個，之後 2 個。速度看最近 30 天：15 + 30 + 改善自己，46 ÷ 30 = 1.53，20 個要 13.04 天，算 14 天。給人看的和程式用的要一樣。"""
        r = faster(75)
        for d in range(75, 90):
            r.pr(300 + d, day(d, 6), day(d, 7))
            r.run("pull_request", f"f{300 + d}", f"h{300 + d}", day(d, 6), [("test", 0, 6)])
        _, metrics, now = compared(r, last(), "1=#900")
        self.assertEqual((now["from"], now["最近每天"]["合併的一般 PR（個）"]), ("2026-03-16T05:00+00:00", 1.53))
        self.assertIn("| 等自動檢查跑完的時間，和其他沒有列出來的數字 | 合併的一般 PR 20 個 | 1.5 | 14 天 |", metrics)

    def test_not_done(self):
        """靠的建議沒做：列出現在的數字，不判斷有沒有達到。"""
        text = compared(faster(), last(GOAL, {**GOAL, "指標": "開出到合併中位數（分）", "原本": 90, "預期": 60, "目標": "<= 60", "靠哪幾項": ["2"]}, ideas=("1", "2")), "1=#900", "2=no")[0]
        self.assertEqual(row(text, "開出到合併中位數")[6], "建議還沒做")
        self.assertIn("| 2 | 第 2 件事 | 沒做 | — | — |", text)
        text = compared(faster(), last(), "1=no")[0]
        self.assertIn("都還沒做", text)
        self.assertEqual(row(text, "等待時間中位數")[6], "建議還沒做")

    def test_each_goal_from_its_own_day(self):
        """兩項建議不同天做完，各算各的：第 40 天變 6 分鐘；第 70 天 PR 變成只開 30 分鐘。"""
        r = faster(40)
        for i, p in enumerate((p for p in r.prs.values() if iso(day(70)) <= p["created_at"]), 1):
            p["merged_at"] = p["closed_at"] = p["updated_at"] = p["created_at"][:14] + "30:00Z"
        text = compared(r, last(GOAL, {**GOAL, "指標": "開出到合併中位數（分）", "原本": 60, "預期": 30, "目標": "<= 35", "靠哪幾項": ["2"], "需要": 18}, ideas=("1", "2"), to=iso(day(35))), "1=#900", "2=" + iso(day(70)))[0]
        self.assertEqual(row(text, "等待時間中位數")[7], "2026-02-09 起 50 個 PR")
        self.assertEqual((row(text, "開出到合併中位數")[2], row(text, "開出到合併中位數")[7]), ("30 分 0 秒", "2026-03-11 起 20 個新開並已合併的 PR"))

    def test_first_numbers_are_kept(self):
        """上次就還看不出來、沿用到這次的目標：和最早的「原本」比，不是和上次（已經改善之後）的數字比。"""
        text = compared(faster(), last(numbers={"等待時間中位數（秒）": 360, "起伏": {}}), "1=#900")[0]
        self.assertEqual(row(text, "等待時間中位數")[1:4], ["10 分 0 秒", "6 分 0 秒", "-40%"])


class ByHandNumbers(unittest.TestCase):
    RULE = {"指標": "規則做到的比例（%）", "數值": 70, "看了幾筆": 30, "怎麼量": "平均抽 30 個 PR，看說明有沒有寫怎麼驗證"}
    TARGET = {"指標": "規則做到的比例（%）", "原本": 70, "預期": 95, "目標": ">= 90", "靠哪幾項": ["1"], "需要": 20}

    def result(self, *hand, **more):
        return compared(faster(), last(self.TARGET, hand=[{**self.RULE, **more}]), "1=#900", hand=list(hand))[0]

    def test_small_change_in_a_sample(self):
        """30 個裡從 70% 到 80%，可能只是抽到的不同；到 97% 才算。"""
        self.assertIn("平常的起伏之內", row(self.result({**self.RULE, "數值": 80}), "規則做到的比例")[3])
        better = row(self.result({**self.RULE, "數值": 97}), "規則做到的比例")
        self.assertEqual((better[1:4], better[6]), (["70%", "97%", "+27 個百分點"], "達到"))

    def test_not_measured_again(self):
        """自己量的還沒量：列出上次怎麼量，提醒照同樣的方法再量。"""
        for text in (self.result(), compared(faster(), last(self.TARGET, hand=[self.RULE]), "1=#900")[0]):
            self.assertEqual(row(text, "規則做到的比例")[6], "還沒量")
            self.assertIn("平均抽 30 個 PR，看說明有沒有寫怎麼驗證", text)

    def test_copied_from_last_time(self):
        """從上次的計畫照抄過來的，不是這次量的。以前會寫成「70% → 70%，沒達到」。日期不同才算重新量過，數字剛好一樣也可以。"""
        old = {**self.RULE, "哪天量的": "2026-02-28"}
        for first, again in ((old, old), (self.RULE, self.RULE), (self.RULE, old)):  # 舊版的計畫沒有日期，抄過來才補上
            text = compared(faster(), last(self.TARGET, hand=[first]), "1=#900", hand=[again])[0]
            self.assertEqual(row(text, "規則做到的比例")[2:7:4], ["—", "還沒量"])
            self.assertIn("## 還要自己量的", text)
        for first in (old, self.RULE):
            text = compared(faster(), last(self.TARGET, hand=[first]), "1=#900", hand=[{**self.RULE, "哪天量的": "2026-03-30"}])[0]
            self.assertEqual(row(text, "規則做到的比例")[2:7:4], ["70%", "**沒達到**"])

    def test_too_few_in_the_sample(self):
        self.assertIn("還看不出來（要 20 筆，這次只看了 8 筆）", row(self.result({**self.RULE, "數值": 97, "看了幾筆": 8}), "規則做到的比例")[6])

    def test_timed_on_a_computer(self):
        """在電腦上量的時間沒有起伏可看：差不到 10% 就不算。"""
        run = {"指標": "本機跑完測試（秒）", "數值": 100, "看了幾筆": 5, "怎麼量": "跑 5 次取中位數"}
        goal = {**self.TARGET, "指標": "本機跑完測試（秒）", "原本": 100, "預期": 50, "目標": "<= 60", "需要": 5}
        for value, expected in ((93, "平常的起伏之內"), (55, "-45%")):
            text = compared(faster(), last(goal, hand=[run]), "1=#900", hand=[{**run, "數值": value}])[0]
            self.assertIn(expected, row(text, "本機跑完測試")[3])


class Trials(unittest.TestCase):
    """自己量的時間：上次的版本和現在的版本，放在同一台電腦輪流再量，比少了幾 %。"""
    NAME = "跑完全部測試比改善前少（%）"
    BASE = {"指標": NAME, "數值": 0, "看了幾筆": 5, "怎麼量": "改善前是 abc1234，輪流各跑 5 次", "哪天量的": "2026-02-28"}
    AIM = {**GOAL, "指標": NAME, "原本": 0, "預期": 87, "目標": ">= 50", "需要": 5}

    def test_measured_again_by_trial(self):
        now = {**self.BASE, "數值": 87.4, "試跑": "跑完全部測試", "範圍": [86.7, 87.9], "哪天量的": "2026-03-30"}
        cells = row(compared(faster(), last(self.AIM, hand=[self.BASE]), "1=#900", hand=[now])[0], "跑完全部測試比改善前少")
        self.assertEqual((cells[1:4], cells[6]), (["0%", "87.4%", "+87.4 個百分點"], "達到"))

    def test_real_range_decides(self):
        """這次量到少 8%，但是範圍從 -2% 到 15%，包含 0：不算改善。範圍從試跑的檔案讀，不必自己抄。"""
        self.assertEqual(compare.usual_of({**self.BASE, "數值": 8, "範圍": [-2, 15]}), [-2, 15])
        with tempfile.TemporaryDirectory() as out:
            t = timed(BEFORE, AFTER, 名稱="跑完全部測試")
            Path(out, "試跑-跑完全部測試.json").write_text(json.dumps(t, ensure_ascii=False), encoding="utf-8")
            self.assertEqual([round(x, 1) for x in compare.ranged({**self.BASE, "數值": 87.4, "試跑": "跑完全部測試"}, out)["範圍"]], [86.7, 87.9])

    def test_how_to_measure_again(self):
        """還沒再量的時間：提醒兩個版本要一起重跑。上次試過的改動也列出來，結果照上次的紀錄。"""
        old = {**last(self.AIM, hand=[self.BASE]), "試跑-跑完全部測試.json": {**(t := timed(BEFORE, AFTER, 名稱="跑完全部測試")), "結論": trial.judge(t)}}
        text = compared(faster(), old, "1=#900")[0]
        self.assertIn("同一台電腦", text.partition("## 還要自己量的")[2])
        self.assertIn("| 跑完全部測試 | 變快 | 少 87% |", text.partition("## 上次試過的改動")[2])


class LocalTime(unittest.TestCase):
    def test_same_moment(self):
        """同一個時刻，用台灣時間或標準時間寫，量到的要一樣：第 60 天 1 點做完，當天 6 點那次檢查要算進來。"""
        here, there = (compared(faster(), last(), f"1={text}")[2] for text in ("2026-03-01T09:00+08:00", "2026-03-01T01:00+00:00"))
        self.assertEqual((here["檢查執行（次）"], here["合併的一般 PR（個）"]), (30, 31))  # 第 60 到 89 天，加上改善自己
        self.assertEqual(here["檢查執行（次）"], there["檢查執行（次）"])


class Versions(unittest.TestCase):
    def test_same_version(self):
        text = compared(faster(), last(), "1=#900")[0]
        self.assertNotIn("版本不同", text)

    def test_other_version_without_raw_data(self):
        """上次是第 1 版、沒有原始資料：說清楚哪幾項不能比、哪些是第一次量；其他照比。"""
        numbers = {"每天合併的 PR": 3.0, "開出到合併中位數（分）": 90, "失敗的執行（%）": 3.0}
        text = compared(faster(), last(GOAL, numbers=numbers, 版本="1", 起伏={}), "1=#900")[0]
        self.assertIn("版本不同（上次 1，這次", text)
        self.assertIn("不能重算", text)
        self.assertEqual(row(text, "開出到合併中位數")[3], "算法不同，不能比")
        self.assertEqual(row(text, "等待時間中位數")[6], "達到")
        self.assertIn("這次沒有再量：「失敗的執行」", text)
        self.assertRegex(text, f"第一次量：.*「{named('返工的 PR')}」")
        self.assertNotIn("合併佇列中位數", text)  # 這次也沒有值的，不必列

    def test_other_version_is_measured_again(self):
        """有原始資料就用這次的算法重算：上次記 90 分鐘，用這次的算法是 60 分鐘。"""
        before = faster()
        raw = {**kept(before, "--days", "60"), "版本": "2"}
        text = compared(before, last(GOAL, numbers={"開出到合併中位數（分）": 90}, raw=raw, 版本="2"), "1=#900")[0]
        self.assertIn("已經用這次的算法重算上次的資料", text)
        self.assertEqual(row(text, "開出到合併中位數")[1], "60 分 0 秒")

    def test_every_version_is_measured_again(self):
        """只差一版、算法也沒有列出改動，照樣重算：上次記 90 分鐘，用這次的算法是 60 分鐘。"""
        before = faster()
        raw = kept(before, "--days", "60")
        whole = {**measured(before, replay=raw)[0], "開出到合併中位數（分）": 90}
        for was, now in (("7.2", "7.3"), ("8", "9")):
            with mock.patch.object(measure, "VERSION", now), mock.patch.object(compare, "VERSION", now):
                text = compared(before, last(GOAL, numbers=whole, raw=raw, 版本=was), "1=#900")[0]
            self.assertIn("已經用這次的算法重算上次的資料", text)
            self.assertEqual(row(text, "開出到合併中位數")[1], "60 分 0 秒")

    def test_last_time_was_newer(self):
        """上次用的比較新，差多少都要先更新。"""
        for now, was in (("7.3", "7.10"), ("8", "9")):
            with mock.patch.object(compare, "VERSION", now):
                self.assertIn("請先更新到最新版再比", compared(faster(), last(版本=was), "1=#900")[0])

    def test_new_item_is_measured_for_last_time_too(self):
        """3.0 版還沒有「獨立驗證」。拿它留下的原始資料重算，上次的數字也有：第 30 到 89 天每天一個 PR，都有檢查；只有改善自己 #900 沒有，61 個裡 1 個，1.6%。"""
        before = faster()
        raw = {**kept(before, "--days", "60"), "版本": "3.0"}
        text = compared(before, last(GOAL, raw=raw, 版本="3.0"), "1=#900")[0]
        self.assertIn("版本不同（上次 3.0", text)
        self.assertEqual(row(text, "沒有獨立驗證的 PR")[1:3], ["1.6%", "0%"])

    def test_other_checks(self):
        """上次看全部的檢查，這次只看必要的：變快不是改善。"""
        r = by_hand()
        whole = measured(r)[0]
        r.rules = [{"type": "required_status_checks", "parameters": {"required_status_checks": [{"context": "build"}]}}]
        files = {"metrics.json": {**whole, "to": iso(END - timedelta(days=60))}, "plan.json": {"kind": "計畫", "建議": [{"編號": "1", "做什麼": "x"}], "目標": [{**GOAL, "原本": 381}], "自己量的": []}}
        text = compared(r, files, "1=" + iso(END - timedelta(days=50)))[0]
        self.assertEqual(row(text, "等待時間中位數")[3], "看的檢查不同，不能比")

    def test_scope_is_inherited(self):
        """上次指定不看的檢查，這次沒有再指定，也要照樣不看。"""
        r = by_hand()
        saved = kept(r, "--ignore-check", "test (3.12)")
        files = {"metrics.json": measured(r, "--ignore-check", "test (3.12)")[0], "github.json": saved, "plan.json": {"kind": "計畫", "建議": [{"編號": "1", "做什麼": "x"}], "目標": [GOAL], "自己量的": []}}
        _, metrics, now = compared(r, files, "1=" + iso(END - timedelta(days=50)))
        self.assertEqual(now["等待時間中位數（秒）"], 315)  # test (3.11)：排 15 秒、跑 300 秒
        self.assertIn("沿用上次的指定：--ignore-check test (3.12)", metrics)


class Again(unittest.TestCase):
    def test_third_time(self):
        """第二次診斷存下來的，第三次還能接著比：第 60 天做完，第 70 天提早診斷，第 90 天再看。"""
        r = faster()
        first = kept(r, "--until", iso(day(70)))
        self.assertLessEqual(first["to"], day(70).isoformat())
        r.runs = [x for x in r.runs if x["created_at"] >= iso(day(68))]  # GitHub 清掉了
        text, _, now = compared(r, last(raw=json.loads(json.dumps(first))), "1=#900")
        self.assertEqual(row(text, "等待時間中位數")[6], "達到")
        self.assertEqual(now["檢查執行（次）"], 30)  # 第 60 到 89 天，每天一次，被清掉的從上次補回來


if __name__ == "__main__":
    unittest.main()
