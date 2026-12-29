"""計算用的小函式。預期值是查表或用紙筆算的。"""
import unittest
from datetime import timedelta

from fake_github import day
from helper import figures, flow, rework


class Spread(unittest.TestCase):
    def test_median(self):
        """中位數的九成範圍，查二項分布表：20 筆是第 6 到第 15 小的；5 筆只能說在最小和最大之間。"""
        self.assertEqual(figures.spread(range(1, 21)), [6, 15])
        self.assertEqual(figures.spread(range(1, 6)), [1, 5])
        low, high = figures.spread(range(1, 101))
        self.assertTrue(41 <= low <= 42 and 59 <= high <= 60, (low, high))  # 100 筆是第 42 到第 59，差一筆以內

    def test_rate(self):
        """Wilson 區間，九成把握：10 次裡 0 次是 0%～21.3%；30 次裡 21 次是 55.1%～81.6%。"""
        for part, whole, expected in ((0, 10, (0, 21.3)), (21, 30, (55.1, 81.6)), (250, 250, (98.9, 100))):
            for got, want in zip(figures.rate_spread(part, whole), expected):
                self.assertAlmostEqual(got, want, delta=.1, msg=f"{part}/{whole}")

    def test_wide(self):
        """最大是最小的兩倍以上才算範圍很大。只差幾分鐘的不算；比例另外看要累積多少次。"""
        usual = {"等第一次審查中位數（分）": [1282.5, 5603.8], "開出到合併中位數（分）": [6070, 11540], "等合併中位數（分）": [.3, 3.5], "返工的 PR（%）": [.1, 2.2]}
        m = {"等第一次審查中位數（分）": 3301.2, "開出到合併中位數（分）": 8654.9, "等合併中位數（分）": .6, "返工的 PR（%）": .5, "起伏": usual}
        self.assertEqual(figures.wide(m), {"等第一次審查中位數（分）": [1282.5, 5603.8]})
        self.assertEqual(figures.between("等第一次審查中位數（分）", usual["等第一次審查中位數（分）"]), "可能在 21.4 小時到 3.9 天之間")
        self.assertEqual(figures.wide({"等第一次審查中位數（分）": 3301.2}), {})  # 舊的資料沒有記範圍

    def test_shown(self):
        self.assertEqual(figures.shown("等待時間中位數（秒）", 605), "10 分 5 秒")
        self.assertEqual(figures.shown("開出到合併中位數（分）", 64.6), "64 分 36 秒")
        self.assertEqual(figures.shown("合併到上線中位數（小時）", 50), "2.1 天")
        self.assertEqual(figures.shown("PR 檢查失敗（%）", 0), "0%")
        self.assertEqual(figures.shown("決定等待時間的工作", "test"), "test")
        self.assertEqual(figures.shown("疑似偶發失敗（次）", None), "—")
        self.assertEqual(figures.shown("最花時間的一段", "等檢查"), "PR 等自動檢查跑完")

    def test_names_people_can_read(self):
        """給人看的名稱要說清楚誰在做什麼。自己量的指標沒有另外的說法，只去掉單位。"""
        self.assertEqual(figures.label("等待時間中位數（秒）"), "作者推送改動之後，等自動檢查跑完的時間（中位數）")
        self.assertEqual(figures.label("返工的 PR（%）"), "合併之後 7 天內，同一個地方又要修一次的 PR 的比例")
        self.assertEqual((figures.label("本機跑完全部測試（秒）"), figures.label("後端的測試（個）"), figures.label("檢查執行（次）")), ("本機跑完全部測試", "後端的測試", "檢查執行（次）"))
        self.assertEqual(len(set(figures.PLAIN.values())), len(figures.PLAIN))  # 不能有兩個指標同名


def pr(n, opened, merged, files, title="改", login="alice", by="人", events=(), closed=None, reverts=None):
    return {"n": n, "created": opened, "merged": merged, "closed": closed or merged, "files": list(files), "title": title, "branch": f"b{n}", "login": login, "by": by, "sha": f"m{n}", "revert": title.startswith("Revert"), "reverts": reverts, "undo": [], "blames": [],
            "events": [{"event": e, "at": t, "login": who, "by": kind} for e, t, who, kind in events]}


class Rework(unittest.TestCase):
    """合併之後 7 天內，同一個地方又修一次。"""

    def again(self, *prs, end=day(90)):
        seen, fixed = rework.find(list(prs), end, lambda f: f.endswith(".md"))
        return [p["n"] for p in seen], {n: secs / 3600 for n, (secs, _) in fixed.items()}

    def test_fixed_soon(self):
        seen, fixed = self.again(pr(1, day(1), day(2), ["a.py"]), pr(2, day(3), day(3, 14), ["a.py", "b.py"], title="fix: 算錯了"), pr(3, day(5), day(6), ["b.py"]))
        self.assertEqual((seen, fixed), ([1, 2, 3], {1: 36}))  # 第 2 天 2 點合併，第 3 天 14 點修好

    def test_only_the_latest_one_counts(self):
        """一次修正只算給一個 PR，不是以前改過的都算。相同的檔案一樣多時，算給最近的。"""
        self.assertEqual(self.again(pr(1, day(1), day(2), ["a.py"]), pr(2, day(1), day(3), ["a.py"]), pr(3, day(4), day(4, 2), ["a.py"], title="修正錯字"))[1], {2: 24})

    def test_not_rework(self):
        base = pr(1, day(1), day(2), ["a.py", "README.md"])
        for name, later in {"不是修正": pr(2, day(3), day(4), ["a.py"], title="加功能"), "只改到同一份文件": pr(2, day(3), day(4), ["README.md"], title="fix typo"), "超過 7 天": pr(2, day(9), day(10), ["a.py"], title="fix"),
                            "合併之前就開了": pr(2, day(1), day(4), ["a.py"], title="fix"), "別的檔案": pr(2, day(3), day(4), ["b.py"], title="fix")}.items():
            self.assertEqual(self.again(base, later)[1], {}, name)

    def test_revert(self):
        """撤回的看它寫撤回哪一個，不看檔案。"""
        self.assertEqual(self.again(pr(1, day(1), day(2), ["a.py"]), pr(2, day(1), day(3), ["a.py"]), pr(3, day(3, 3), day(3, 4), ["a.py"], title='Revert "改"', reverts=1))[1], {1: 26})

    def test_too_early_to_tell(self):
        """最近 7 天才合併的還看不出來，不放進分母；只改文件的也不算。"""
        self.assertEqual(self.again(pr(1, day(80), day(82), ["a.py"]), pr(2, day(80), day(84), ["b.py"]), pr(3, day(80), day(81), ["README.md"]))[0], [1])


class People(unittest.TestCase):
    def test_review_load(self):
        """10 個 PR：甲看 7 個，乙看 2 個，丙看 1 個。自己留言、機器人都不算。"""
        prs = [pr(n, day(n), day(n + 1), [], events=[("reviewed", day(n, 5), who, "人"), ("commented", day(n, 6), who, "人"), ("commented", day(n, 6), "alice", "人"), ("reviewed", day(n, 6), "ci[bot]", "機器人")])
               for n, who in enumerate(["甲"] * 7 + ["乙"] * 2 + ["丙"], 1)]
        self.assertEqual(flow.review_load(prs), [7, 2, 1])

    def test_first_answer(self):
        """外部貢獻者的 PR 多久有人回應：別人的審查、留言、關閉，或直接合併。"""
        hours = lambda p: None if (at := flow.first_answer(p)) is None else (at - p["created"]) / timedelta(hours=1)
        self.assertEqual(hours(pr(1, day(1), None, [], events=[("commented", day(1, 3), "alice", "人"), ("commented", day(1, 4), "stale[bot]", "機器人"), ("commented", day(1, 8), "bob", "人")])), 6)
        self.assertEqual(hours(pr(1, day(1), day(2), [])), 24)
        self.assertEqual(hours(pr(1, day(1), None, [], closed=day(3), events=[("closed", day(3), "bob", "人")])), 48)
        self.assertIsNone(hours(pr(1, day(1), None, [], closed=day(3), events=[("closed", day(3), "alice", "人")])))
        self.assertIsNone(hours(pr(1, day(1), None, [], closed=day(3), events=[("closed", day(3), "stale[bot]", "機器人")])))


if __name__ == "__main__":
    unittest.main()
