"""有上一次的診斷時，第一步先看改善做完之後，資料累積得夠不夠。日期和筆數是用紙筆算的。"""
import re
import unittest
from unittest import mock

from fake_github import FakeRepo, day, iso
from helper import asked, measure, named, run
import ready
from test_previous import NUMBERS

GOAL = {"指標": "等待時間中位數（秒）", "原本": 600, "預期": 390, "目標": "<= 420", "靠哪幾項": ["1"], "需要": 20}


def last(*goals, done=None, ideas=("1",), mine=(), **numbers):
    """上一次的診斷：到第 60 天為止。done 是上次就已經做完的時間。"""
    plan = {"kind": "計畫", "repo": "acme/x", "建議": [{"編號": i, "做什麼": f"第 {i} 件事", "看哪裡": [".github/workflows/ci.yml"], **({"做完": done} if done else {})} for i in ideas], "目標": list(goals or [GOAL]), "自己量的": list(mine)}
    return {"metrics.json": {**NUMBERS, "合併的一般 PR（個）": 50, "主線推送（次）": 50, "to": iso(day(60)), **numbers}, "plan.json": plan}


def daily(live=(80, 5), step=1, begin=40):
    """每 step 天合併一個 PR（2 點），另外每天有一個機器人的 PR。改善是 #900，在第 live 天合併。"""
    r = FakeRepo("x")
    for i, d in enumerate(range(begin, 90, step), 1):
        r.pr(i, day(d, 1), day(d))
        r.pr(500 + i, day(d, 1), day(d, 3), user="dependabot[bot]")
        r.run("pull_request", f"f{i}", f"h{i}", day(d, 1.5), [("test", 0, 5)])
    if live:
        r.pr(900, day(live[0], 1), day(*live), changed=[".github/workflows/ci.yml"], title="把測試分成兩份")
    return r


def verdict(text):
    return re.search(r"\*\*結論：(.*?)\*\*", text)[1]


class Ready(unittest.TestCase):
    def test_not_yet(self):
        """第 80 天做完，之後合併 9 個（第 81 到 89 天）。最近 30 天合併 31 個，還差 11 個要 10.6 天，所以是 4 月 11 日。"""
        text, kept = asked(daily(), last(), "--live", "1=#900")
        self.assertIn(f"| {named('等待時間中位數')} | 1 | 2026-03-21 | 20 個 PR | 9 個 | 2026-04-11 |", text)
        self.assertEqual(verdict(text), "還不夠。建議繼續累積，2026-04-11 以後再來")
        self.assertIn("最晚 2026-06-19", text)  # 做完之後 90 天
        self.assertEqual(kept["做完"], [{"編號": "1", "做什麼": "第 1 件事", "時間": "2026-03-21T05:00:00+00:00", "PR": [900]}])
        self.assertEqual(kept["最近每天"]["合併的一般 PR（個）"], 1.03)

    def test_the_improvement_itself_does_not_count(self):
        """第 70 天做完：之後只有 19 個，加上改善自己才是 20 個，所以還不夠。早一天做完就夠。"""
        self.assertIn("還不夠", verdict(asked(daily((70, 5)), last(), "--live", "1=#900")[0]))
        self.assertEqual(verdict(asked(daily((69, 5)), last(), "--live", "1=#900")[0]), "夠了，可以開始診斷")

    def test_young_project(self):
        """專案第 75 天才開始，第 78 天做了上次的診斷。到第 89 天合併 15 個，加上改善是 16 個，每天 1.07 個，不是除以 30。還差 11 個要 10.3 天，算 11 天。"""
        text, kept = asked(daily(begin=75), last(**{"from": iso(day(75, 1)), "to": iso(day(78))}), "--live", "1=#900")
        self.assertEqual(verdict(text), "還不夠。建議繼續累積，2026-04-11 以後再來")
        self.assertEqual(kept["最近每天"]["合併的一般 PR（個）"], 1.07)  # 第 75 天 1 點到第 90 天零點，是 14.96 天

    def test_slow_project(self):
        """每 10 天合併一個，最近 30 天有 3 個：每天 0.1 個。不能因為第一個是 21 天前開的，就算成 3 ÷ 21。"""
        _, kept = asked(daily((55, 5), step=10, begin=9), last(to=iso(day(50))), "--live", "1=#900")
        self.assertEqual(kept["最近每天"]["合併的一般 PR（個）"], 0.1)

    def test_counts_are_rare_too(self):
        """舊格式用「次數」當目標的，也要照比例看夠多次：原本 2% 就要 150 次檢查。"""
        rare = {**GOAL, "指標": "疑似偶發失敗（次）", "原本": 2, "需要": None}
        text, _ = asked(daily((60, 5)), last(rare, **{"疑似偶發失敗（%）": 2.0}), "--live", "1=#900")
        self.assertIn("| 150 次檢查 | 29 次 |", text)

    def test_nothing_done(self):
        text, kept = asked(daily(None), last(), "--live", "1=no")
        self.assertEqual(verdict(text), "上次的建議都還沒做，沒有改善可以比較")
        self.assertIsNone(kept["做完"][0]["時間"])

    def test_part_done(self):
        """一個目標靠兩件事，只做了一件：從做完的那件算起，並說明另一件還沒做。"""
        text, _ = asked(daily((60, 5)), last({**GOAL, "靠哪幾項": ["1", "2"]}, {**GOAL, "指標": "開出到合併中位數（分）", "靠哪幾項": ["2"]}, ideas=("1", "2")), "--live", "1=#900", "--live", "2=沒做")
        self.assertIn(f"| {named('等待時間中位數')} | 1（2 還沒做） | 2026-03-01 | 20 個 PR | 29 個 | 夠了 |", text)
        self.assertIn(f"| {named('開出到合併中位數')} | 2 還沒做 | — | — | — | — |", text)
        self.assertEqual(verdict(text), "夠了，可以開始診斷")

    def test_find_what_changed(self):
        """還不知道有沒有做：列出上次之後改到那些檔案的 PR，並且先不下結論、也不能開始量。"""
        r = daily()
        text, kept, stopped = asked(r, last(), then=[lambda out: self.stop(measure, r, "--out", out)])
        self.assertIn("| 2026-03-21 | #900 | 把測試分成兩份 | .github/workflows/ci.yml |", text)
        self.assertIn("--live", text)
        self.assertNotIn("結論", text)
        self.assertIsNone(kept["做完"])
        self.assertIn("先用 ready.py", stopped)

    def stop(self, program, r, *options):
        with self.assertRaises(SystemExit) as stop:
            run(program, r, *options)
        return str(stop.exception)

    def test_almost_three_months(self):
        """每 10 天才合併一個。做完 82 天還不夠：建議現在就診斷，因為 GitHub 快要清掉紀錄。"""
        text, _ = asked(daily((8, 5), step=10, begin=0), last(to=iso(day(5))), "--live", "1=#900")
        self.assertIn("快滿 90 天", verdict(text))
        self.assertIn("建議現在就診斷", verdict(text))

    def test_too_slow_to_wait_for(self):
        """每 10 天一個、做完才 20 天：90 天內累積不到，建議做完後第 80 天來，先把資料存下來。"""
        text, _ = asked(daily((69, 5), step=10, begin=0), last(), "--live", "1=#900")
        self.assertIn("90 天內累積不到", verdict(text))
        self.assertIn("2026-05-29", verdict(text))  # 3 月 10 日加 80 天

    def test_rare_things_need_more(self):
        """偶發失敗原本 2%：要 150 次檢查才看得出有沒有變少。每天 1 次，做完後有 29 次，還差 121 次，要 121 天，超過 90 天，就不等它。"""
        rare = {**GOAL, "指標": "疑似偶發失敗（%）", "原本": 2.0, "需要": 150}
        text, _ = asked(daily((60, 5)), last(rare), "--live", "1=#900")
        self.assertIn(f"| {named('疑似偶發失敗')} | 1 | 2026-03-01 | 150 次檢查 | 29 次 |", text)
        self.assertIn("90 天內累積不到", verdict(text))
        text, _ = asked(daily(), last(GOAL, rare), "--live", "1=#900")
        self.assertEqual(verdict(text), "還不夠。建議繼續累積，2026-04-11 以後再來")
        self.assertIn(f"「{named('疑似偶發失敗')}」照現在的速度，90 天內累積不到", text)

    def test_measured_on_a_computer(self):
        """在電腦上量的時間，做完就能再量，不必等 PR 累積。"""
        local = {**GOAL, "指標": "本機跑完全部測試（秒）", "需要": 5}
        text, _ = asked(daily(), last(local, mine=[{"指標": local["指標"], "數值": 600, "看了幾筆": 5}]), "--live", "1=#900")
        self.assertIn("| 本機跑完全部測試 | 1 | 2026-03-21 | 隨時可以量 | — | 夠了 |", text)
        self.assertEqual(verdict(text), "夠了，可以開始診斷")

    def test_counted_by_hand(self):
        """自己數、又不是每個 PR 都有的事，照計畫寫的每天幾筆來估：每天 0.5 筆，做完 9.8 天，大約 4 筆。還差 16 筆要 32 天，是 5 月 2 日。
        沒有寫的，一個合併的 PR 算一筆。"""
        goal, sample = {**GOAL, "指標": "失敗後有人處理（%）", "原本": 50, "目標": ">= 90"}, {"指標": "失敗後有人處理（%）", "數值": 50, "看了幾筆": 20}
        text, _ = asked(daily(), last(goal, mine=[{**sample, "每天幾筆": 0.5}]), "--live", "1=#900")
        self.assertIn("| 失敗後有人處理 | 1 | 2026-03-21 | 20 筆 | 大約 4 筆 | 2026-05-02 |", text)
        text, _ = asked(daily(), last(goal, mine=[sample]), "--live", "1=#900")
        self.assertIn("| 20 個 PR | 9 個 | 2026-04-11 |", text)

    def test_project_without_pull_requests(self):
        """不走 PR，直接推主線：數主線推了幾個版本。"""
        r = FakeRepo("x")
        for d in range(30, 90):
            r.push(f"c{d}", day(d), message="分成兩份" if d == 80 else "改", changed=[".github/workflows/ci.yml"] if d == 80 else ["a.py"])
            r.run("push", "main", f"c{d}", day(d), [("test", 0, 5)])
            r.run("push", "main", f"c{d}", day(d), [("lint", 0, 1)], wf="Lint")
        numbers = {"合併的一般 PR（個）": 0}
        self.assertIn("| 2026-03-21 | c80 | 分成兩份 | .github/workflows/ci.yml |", asked(r, last(**numbers))[0])
        text, _ = asked(r, last(**numbers), "--live", "1=" + iso(day(80)))
        self.assertIn(f"| {named('等待時間中位數')} | 1 | 2026-03-21 | 20 次推送 | 9 次 | 2026-04-11 |", text)  # 還差 11 次，每天 1 次

    def test_local_time(self):
        """使用者的時間要先換成標準時間再問 GitHub。上次到台灣時間 3 月 1 日早上 8 點（標準時間零點），5 小時後合併的 #900 要列得出來；
        台灣時間 9 點做完的，當天 9 點半的那次檢查要算進來，所以是 30 次，不是 29 次。"""
        r, old = daily((60, 5)), {"to": "2026-03-01T08:00+08:00"}
        self.assertIn("| 2026-03-01 | #900 |", asked(r, last(**old), "--tz", "+08:00")[0])
        rare = {**GOAL, "指標": "疑似偶發失敗（%）", "原本": 2.0, "需要": 150}
        self.assertIn("| 150 次檢查 | 30 次 |", asked(r, last(rare, **old), "--tz", "+08:00", "--live", "1=2026-03-01T09:00")[0])

    def test_day_only(self):
        """只知道是哪一天做完的，就從隔天零點算起：第 80 天那個 PR 不算。"""
        _, kept = asked(daily(None), last(), "--live", "1=2026-03-21")
        self.assertEqual(kept["做完"][0]["時間"], "2026-03-22T00:00:00+00:00")

    def test_done_last_time(self):
        """上次就做完、但還看不出來的，沿用到這次，不必再給一次。"""
        text, _ = asked(daily((60, 5)), last(done="2026-03-01T05:00+00:00"))
        self.assertEqual(verdict(text), "夠了，可以開始診斷")

    def test_records_only_kept_last_time(self):
        """GitHub 清掉的檢查，加上次存下來的一起數。"""
        r = daily((40, 5))
        rare, kept_runs = {**GOAL, "指標": "疑似偶發失敗（%）", "原本": 7.0, "需要": 45}, [x for x in r.runs if x["created_at"] <= iso(day(60))]
        r.runs = [x for x in r.runs if x not in kept_runs]
        raw = {"kind": "原始資料", "repo": "acme/x", "from": iso(day(0)), "to": iso(day(60)), "options": {"bot": []}, "data": {"since": {}, "runs": kept_runs}}
        text, _ = asked(r, {**last(rare), "github.json": raw}, "--live", "1=#900")
        self.assertIn("| 45 次檢查 | 49 次 | 夠了 |", text)  # 第 41 到 89 天，每天 1 次

    def test_wrong_input(self):
        r = daily()
        r.pr(901, day(80), title="還沒合併")
        for expected, options in {"#901 還沒合併": ["--live", "1=#901"], "沒有「7」": ["--live", "7=#900"], "看不懂": ["--live", "1=上禮拜"], "找不到 #999": ["--live", "1=#999"]}.items():
            with self.assertRaises(SystemExit) as stop:
                asked(r, last(), *options)
            self.assertIn(expected, str(stop.exception))

    def test_other_repo(self):
        with self.assertRaises(SystemExit) as stop:
            asked(daily(), last(repo="acme/other"), "--live", "1=#900")
        self.assertIn("上一次看的是 acme/other", str(stop.exception))
        r = daily()
        r.was = "acme/other"  # 同一個專案改了名字
        self.assertIn("還不夠", verdict(asked(r, last(repo="acme/other"), "--live", "1=#900")[0]))

    def test_unreadable(self):
        with self.assertRaises(SystemExit) as stop:
            asked(daily(), {"說明.md": "只有文字"})
        self.assertIn("找不到上次的數字", str(stop.exception))

    def test_other_version(self):
        text = asked(daily(), last(版本="2"), "--live", "1=#900")[0]
        self.assertIn("版本不同（上次 2，這次", text)
        self.assertNotIn("版本不同", asked(daily(), last(版本=measure.VERSION), "--live", "1=#900")[0])

    def test_last_time_was_newer(self):
        """上次用的比較新，差多少都要先更新。"""
        for now, was in (("7.3", "7.10"), ("8", "9")):
            with mock.patch.object(ready, "VERSION", now):
                self.assertIn("上次用的比較新，請先更新", asked(daily(), last(版本=was), "--live", "1=#900")[0])

    def test_older_report_without_a_list(self):
        """舊報告沒有建議清單：用自己取的名稱給，全部的目標都從最後做完的那件算起。"""
        old = {"a.md": '```json\n{"kind": "量測結果", "repo": "acme/x", "from": "2026-01-01", "to": "2026-03-01T02:00:00Z", "等待時間中位數（秒）": 600}\n```\n```json\n{"kind": "目標", "repo": "acme/x", "等待時間中位數（秒）": "<= 420"}\n```'}
        self.assertIn("沒有建議清單", asked(daily(), old)[0])
        text, kept = asked(daily(), old, "--live", "分成兩份=#900", "--live", "寫規則=2026-02-10")
        self.assertIn(f"| {named('等待時間中位數')} | 分成兩份、寫規則 | 2026-03-21 | 20 個 PR | 9 個 | 2026-04-11 |", text)
        self.assertEqual([x["編號"] for x in kept["做完"]], ["分成兩份", "寫規則"])


if __name__ == "__main__":
    unittest.main()
