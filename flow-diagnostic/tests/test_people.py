"""審查負擔、返工、外部貢獻者：從假的 GitHub 一路算到輸出。預期值是用紙筆算的，而且輸出不能點名。"""
import unittest

from fake_github import FakeRepo, day, mins
from helper import measured
from test_projects import section

TITLE = "審查負擔、返工與外部貢獻者"


class People(unittest.TestCase):
    def test_review_load(self):
        """12 個 PR：rita 審 9 個，sam 審 3 個，最多的人占 75%。只看集不集中，不寫是誰。"""
        r = FakeRepo("team")
        for n in range(1, 13):
            r.pr(n, day(n), day(n, 9), changed=[f"src/{n}.py"])
            r.event(n, "reviewed", day(n, 5), "sam" if n % 4 == 0 else "rita", state="approved")
        m, text = measured(r)
        self.assertEqual((m["審查的人（個）"], m["審查最多的人占（%）"]), (2, 75))
        said = section(text, TITLE)
        self.assertIn("12 個有別人審查的 PR，由 2 個人審。審最多的一個人占全部的 75%", said)
        self.assertNotRegex(said, "rita|sam|alice")

    def test_nobody_reviews(self):
        r = FakeRepo("solo")
        for n in range(1, 13):
            r.pr(n, day(n), day(n, 9), changed=[f"src/{n}.py"])
        m, text = measured(r)
        self.assertIsNone(m["審查最多的人占（%）"])
        self.assertNotIn("審查：", section(text, TITLE))

    def test_rework(self):
        """20 個 PR 各改一個檔案。#2 隔天被修、#5 被撤回、#9 只有共用的 lockfile 相同不算：20 個裡 2 個返工，加上修正本身 3 個，共 23 個，占 8.7%。"""
        r = FakeRepo("fixes")
        for n in range(1, 21):
            r.pr(n, day(n * 3, 1), day(n * 3), changed=[f"src/{n}.py", "package-lock.json"])
        r.pr(30, day(7, 1), day(7), changed=["src/2.py", "package-lock.json"], title="fix: 少算一天")
        r.pr(31, day(16, 1), day(16), changed=["src/5.py"], title='Revert "改"', body="Reverts acme/fixes#5")
        r.pr(32, day(28, 1), day(28), changed=["src/new.py", "package-lock.json"], title="fix: 別的地方")
        m, text = measured(r)
        self.assertEqual((m["合併滿 7 天的 PR（個）"], m["返工的 PR（%）"]), (23, 8.7))
        said = section(text, TITLE)
        self.assertIn("#2 → #30（隔 24.0 小時）", said)
        self.assertIn("其中 1 個是直接撤回", said)
        self.assertNotIn("#32", said)

    def test_rework_ignores_shared_files(self):
        """很多 PR 都會改到的檔案（這裡是 routes.py，22 個裡 11 個）看不出在修誰：#30 只有它和別人相同，不算返工。
        #31 和 #7 有兩個檔案相同、和比較晚的 #8 只有一個，所以算給 #7。22 個裡 1 個，4.5%。"""
        r = FakeRepo("wiring")
        for n in range(1, 21):
            more = ["src/routes.py"] * (n % 2) + ["tests/7.py"] * (n in (7, 8))
            r.pr(n, day(n * 3, 1), day(n * 3), changed=[f"src/{n}.py", *more])
        r.pr(30, day(10, 1), day(10), changed=["src/routes.py", "src/new.py"], title="fix: 別的事")
        r.pr(31, day(25, 1), day(25), changed=["src/7.py", "tests/7.py"], title="fix: 算錯")
        m, text = measured(r)
        self.assertEqual((m["合併滿 7 天的 PR（個）"], m["返工的 PR（%）"]), (22, 4.5))
        said = section(text, TITLE)
        self.assertIn("#7 → #31", said)
        self.assertNotIn("#30", said)

    def test_rework_when_everyone_changes_the_same_file(self):
        """整個專案只有一個檔案：每個修正都和前一個 PR 相同，看不出在修誰。要說看不出來，不能當成很多返工，也不能什麼都不說。"""
        r = FakeRepo("single")
        for n in range(1, 21):
            r.pr(n, day(n * 3, 1), day(n * 3), changed=["main.py"], title="fix" if n % 2 == 0 else "改")
        m, text = measured(r)
        self.assertEqual((m["合併滿 7 天的 PR（個）"], m["返工的 PR（%）"]), (0, None))
        self.assertIn("返工看不出來", section(text, TITLE))

    def test_rework_in_a_big_project(self):
        """PR 超過 300 個時，返工看最近連續的 300 個，不能抽樣，不然修正和原本的 PR 會對不起來。"""
        r = FakeRepo("big")
        for n in range(1, 401):  # 每 4 小時一個，單數改檔案，雙數修前一個
            at = day(10) + n * mins(240)
            r.pr(n, at, at + mins(30), changed=[f"src/{(n + 1) // 2}.py"], title="fix" if n % 2 == 0 else "改")
        m, _ = measured(r)
        # 最近 300 個從 #101 開始。最後一個在第 76.7 天，全部都滿 7 天。單數的 150 個都被修過
        self.assertEqual((m["合併滿 7 天的 PR（個）"], m["返工的 PR（%）"]), (300, 50))

    def test_outside_contributors(self):
        """外部的 PR 開了 10 個：6 個等 5 小時有人回應、2 個 3 天才合併、1 個只有機器人關掉、1 個完全沒人理。沒合併的也要算。"""
        r = FakeRepo("open")
        for n in range(1, 11):
            r.pr(n, day(n * 5), day(n * 5 + 3) if n in (7, 8) else None, user=f"fan{n}", owner=f"fan{n}", closed=day(80) if n == 9 else None)
            if n <= 6:
                r.event(n, "commented", day(n * 5, 7), "alice")
        r.event(9, "closed", day(80), "stale[bot]")
        r.event(10, "commented", day(51), "fan10")  # 自己留言不算有人回應
        for n in range(20, 30):
            r.pr(n, day(n), day(n, 9))
        m, text = measured(r)
        self.assertEqual((m["外部貢獻者的 PR（個）"], m["外部 PR 第一次回應中位數（小時）"], m["外部 PR 超過 7 天沒人回應（%）"]), (10, 5, 20))
        said = section(text, TITLE)
        self.assertIn("外部貢獻者開了 10 個 PR。第一次有人回應的中位數 5.0 小時；2 個超過 7 天才有人回應或一直沒有，占 20%", said)
        self.assertNotIn("fan", said)


if __name__ == "__main__":
    unittest.main()
