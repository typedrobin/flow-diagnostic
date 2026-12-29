"""各關卡擋下多少，和做完的速度跟不跟得上打開的速度。預期值是用紙筆算的。"""
import re
import unittest

from fake_github import FakeRepo, day, iso, mins
from helper import checkpoints, measured
from test_projects import section

GATES, PACE = "各關卡擋下多少", "做完的速度跟不跟得上"


def rows(text, title):
    return {c[0]: c[1:] for line in section(text, title).split("\n") if line.startswith("| ") for c in [[x.strip() for x in line.strip("|").split("|")]]}


def commit(r, n, sha, t, parents=1):
    r.events[n].append({"event": "committed", "sha": sha, "message": "改", "parents": [{}] * parents, "author": {"date": iso(t)}, "committer": {"date": iso(t)}})


class Gates(unittest.TestCase):
    def repo(self, changed=10, failed=6, name="gates"):
        """30 個 PR 各開 5 小時，檢查 6 分鐘。前 failed 個先被檢查退回一次。#1–#25 有 AI 在 20 分鐘後審查，#1–#20 有人在 60 分鐘後審查。
        前 changed 個在人審查之後又改了內容；下一個只把主線併進來。"""
        r = FakeRepo(name)
        for n in range(1, 31):
            t = day(n * 2.5)
            r.pr(n, t, t + mins(300), changed=[f"src/{n}.py"])
            if n <= failed:
                r.run("pull_request", f"f{n}", f"x{n}", t, [("test", 0, 6, "failure")])
            r.run("pull_request", f"f{n}", f"h{n}", t + mins(100), [("test", 0, 6)])
            after = 1 if n <= changed else 2 if n == changed + 1 else 0
            commit(r, n, f"a{n}" if after else f"h{n}", t)
            if n <= 25:
                r.event(n, "reviewed", t + mins(20), "coderabbitai[bot]", state="commented", commit_id=f"a{n}" if after else f"h{n}")
            if n <= 20:
                r.event(n, "reviewed", t + mins(60), "rita", state="approved", commit_id=f"a{n}" if after else f"h{n}")
            if after:
                commit(r, n, f"h{n}", t + mins(90), parents=after)
        return r

    def test_table(self):
        """檢查：30 個裡 6 個被退回，20%。AI 審查：25 個裡 10 個之後有再改，40%。人審查：20 個裡 10 個，50%。#11 只把主線併進來，不算。"""
        got = rows(measured(self.repo())[1], GATES)
        self.assertEqual(got["自動檢查"], ["30", "6 個被檢查退回", "20%", "6 分 0 秒（等一次檢查跑完）"])
        self.assertEqual(got["AI 審查"], ["25", "10 個審查之後有再改", "40%", "20 分 0 秒（從打開到第一次審查）"])
        self.assertEqual(got["人審查"], ["20", "10 個審查之後有再改", "50%", "60 分 0 秒（從打開到第一次審查）"])
        self.assertRegex(got["合併之後 7 天"][1], "^0 個")

    def test_only_what_is_known(self):
        """只說審查之後有再改，不說是因為審查才改，也不寫出是誰審的。"""
        said = section(measured(self.repo())[1], GATES)
        self.assertIn("不表示是因為審查才改", said)
        self.assertNotRegex(said, "rita|coderabbit|太快")

    def test_never_sent_anything_back(self):
        """從來沒有退回東西的，提醒要打開看，不說沒有用。退回過的關卡不列。"""
        said = section(measured(self.repo(changed=0))[1], GATES)
        self.assertIn("AI 審查、人審查從來沒有退回東西", said)
        self.assertIn("不能直接說沒有用", said)
        self.assertNotIn("從來沒有退回東西", section(measured(self.repo())[1], GATES))

    def test_rewritten(self):
        """審查之後重寫過提交，找不到審的是哪個版本：不算有改，也不算沒改。人審查剩 19 個。"""
        r = self.repo()
        for e in r.events[20]:
            if e["event"] == "reviewed":
                e["commit_id"] = "gone"
        got = rows(measured(r)[1], GATES)
        self.assertEqual(got["人審查（另有 1 個重寫過提交，看不出來）"][0:3], ["19", "10 個審查之後有再改", "53%"])

    def test_comments_are_not_reviews(self):
        """只有留言的不算審查。沒有 AI 審查的專案，不列那一關。"""
        r = FakeRepo("talk")
        for n in range(1, 31):
            r.pr(n, day(n * 2.5), day(n * 2.5) + mins(300), changed=[f"src/{n}.py"])
            r.event(n, "commented", day(n * 2.5) + mins(30), "rita")
        self.assertEqual({name for name in rows(measured(r)[1], GATES) if "審查" in name}, set())

    def test_rework_is_a_guess(self):
        """返工還沒有打開確認，只寫可能，不寫比例。"""
        r = self.repo()
        r.pr(40, day(6), day(6) + mins(60), changed=["src/2.py"], title="fix: 算錯")
        got = rows(measured(r)[1], GATES)["合併之後 7 天"]
        self.assertEqual(got[1:3], ["1 個可能要返工，還要打開確認", "—"])


class Pace(unittest.TestCase):
    def repo(self, stuck, name="pace"):
        """第 6 天（2026-01-06，星期二）起每天打開 2 個，隔天合併；stuck(第幾個) 的一直開著。另有一個更早打開、一直沒合併的，和一個機器人的。"""
        r = FakeRepo(name)
        for k in range(60):
            n, t = k + 1, day(6 + k // 2, 1 + k % 2)
            r.pr(n, t, None if stuck(n) else day(7 + k // 2, 3), changed=[f"src/{n}.py"])
        r.pr(90, day(1), changed=["src/old.py"])
        r.pr(91, day(10), changed=["package-lock.json"], user="renovate[bot]")
        return r

    def test_keeps_up(self):
        """61 個打開，60 個隔天就做完，一直剩 1 個：跟得上。"""
        said = section(measured(self.repo(lambda n: False))[1], PACE)
        self.assertIn("差不多，跟得上。這段期間打開 61 個一般 PR，做完 60 個（合併或關掉）。沒做完的，開始的時候有 0 個，結束的時候有 1 個。", said)

    def test_piles_up(self):
        """單數的都沒做完：做完 30 個，剩 31 個，越堆越多。關掉的也算做完。"""
        r = self.repo(lambda n: n % 2)
        said = section(measured(r)[1], PACE)
        self.assertIn("**沒做完的越堆越多**", said)
        self.assertIn("做完 30 個（合併或關掉）", said)
        self.assertIn("結束的時候有 31 個", said)

    def test_each_week(self):
        """每一列結束時還開著的，等於前一列加上打開的、減掉做完的。"""
        before = None
        for name, came, done, left in ([x.strip() for x in line.strip("|").split("|")] for line in section(measured(self.repo(lambda n: n % 3 == 0))[1], PACE).split("\n") if re.match(r"\| 20", line)):
            if before is not None:
                self.assertEqual(int(left), before + int(came) - int(done), name)
            before = int(left)
        self.assertEqual(before, 21)

    def test_weeks_and_months(self):
        start, end = day(1, 0), day(20, 0)
        self.assertTrue(all(a < b for _, a, b in checkpoints.spans(start, end, True)))
        for weekly in (True, False):
            cut = checkpoints.spans(start, end, weekly)
            self.assertEqual((cut[0][1], cut[-1][2]), (start, end))
            self.assertTrue(all(x[2] == y[1] for x, y in zip(cut, cut[1:])))

    def test_grew_by_a_fifth(self):
        """比開始的時候多兩成，而且至少多 5 個，就是越堆越多，不管打開了幾個。"""
        for numbers, said in (((757, 132, 182), "越堆越多"), ((757, 132, 158), "跟得上"), ((757, 132, 159), "越堆越多"), ((757, 20, 24), "跟得上"), ((757, 132, 105), "越來越少")):
            self.assertIn(said, checkpoints.verdict(*numbers), numbers)

    def test_verdict(self):
        """差不到 5 個或不到一成，不下結論；打開不到 20 個，也不下結論。"""
        for numbers, said in (((19, 0, 19), "還看不出"), ((40, 3, 7), "跟得上"), ((100, 0, 9), "跟得上"), ((100, 0, 10), "越堆越多"), ((40, 12, 2), "越來越少")):
            self.assertIn(said, checkpoints.verdict(*numbers))


if __name__ == "__main__":
    unittest.main()
