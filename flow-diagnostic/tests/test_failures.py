"""失敗停在哪一步、要看原因的有幾次；時間是在改、等人還是等機器，哪些量不到；合併前有沒有獨立驗證。預期值是用紙筆算的。"""
import unittest

from fake_github import FakeRepo, day, mins
from helper import kept, measured, named, all_real, gates
from test_measure import by_hand
from test_projects import section

FAILED, SPENT, SURE = "失敗與偶發失敗", "一個 PR 的時間花在哪裡", "合併前有沒有獨立驗證"
RATE = "沒有獨立驗證的 PR（%）"


class WhereItStopped(unittest.TestCase):
    def repo(self, *stuck):
        """25 個 PR，前面幾個失敗，停在 stuck 裡的那一步。"""
        r = FakeRepo("stuck")
        for n in range(1, 26):
            t, bad = day(n * 3), stuck[n - 1:n]
            r.pr(n, t, None if bad else t + mins(60))
            r.run("pull_request", f"f{n}", f"h{n}", t, [("lint", 0, 1), ("build", 0, 3, "failure", 1, bad[0]) if bad else ("build", 0, 5)])
        return r

    def test_step(self):
        """3 次停在單元測試、1 次停在安裝套件、1 次機器斷線，沒有停在哪一步的紀錄。"""
        m, text = measured(self.repo("單元測試", "安裝套件", "單元測試", None, "單元測試"))
        self.assertEqual(m["要看原因的失敗（次）"], 5)
        said = section(text, FAILED)
        for row in ("| build | 單元測試 | 3 |", "| build | 安裝套件 | 1 |", "| build | （沒有紀錄） | 1 |"):
            self.assertIn(row, said)
        self.assertEqual(said.count("build：單元測試"), 3)  # 每一次的那一列也看得到
        self.assertIn("build：安裝套件", said)

    def test_only_the_first_one(self):
        """後面的步驟常常是跟著失敗的，只算第一個。"""
        r = self.repo("單元測試")
        steps = r.jobs[1000][1]["steps"]
        steps.append({**steps[1], "name": "上傳報告"})
        said = section(measured(r)[1], FAILED)
        self.assertIn("| build | 單元測試 | 1 |", said)
        self.assertNotIn("上傳報告", said)

    def test_rerun_until_green(self):
        """重跑才通過的也要看原因：停在哪一步，看失敗的那一次。"""
        r = FakeRepo("again")
        for n in range(1, 26):
            t = day(n * 3)
            r.pr(n, t, t + mins(60))
            first = [("build", 0, 3, "failure", 1, "下載套件"), ("build", 600, 5, "success", 2)] if n == 25 else [("build", 0, 5)]
            r.run("pull_request", f"f{n}", f"h{n}", t, first, attempt=len(first), conclusion="success")
        m, text = measured(r)
        self.assertEqual((m["要看原因的失敗（次）"], m["疑似偶發失敗（次）"]), (1, 1))
        said = section(text, FAILED)
        self.assertIn("| build | 下載套件 | 1 |", said)
        self.assertIn("https://github.test/1024/attempts/1 |", said)  # 平常的連結會打開通過的那一次，看不到失敗的記錄

    def test_link_of_the_last_failure(self):
        """前兩次失敗、第三次才過的，連到第二次；到最後都沒有過的，連到最後一次。"""
        r = self.repo("單元測試")
        r.run("pull_request", "f25", "h25", day(76), [("build", 0, 3, "failure", 1), ("build", 600, 3, "failure", 2), ("build", 1200, 5, "success", 3)], attempt=3, conclusion="success")
        said = section(measured(r)[1], FAILED)
        self.assertIn("https://github.test/1025/attempts/2 |", said)
        self.assertIn("https://github.test/1000 |", said)

    def test_stopped_halfway(self):
        """逾時或手動取消的，也說停在哪一步。"""
        r = self.repo()
        r.run("pull_request", "f25", "h25", day(76), [("build", 0, 30, "cancelled", 1, "整合測試")], conclusion="cancelled")
        self.assertIn("停在「整合測試」", section(measured(r)[1], FAILED))

    def test_nothing_failed(self):
        m, text = measured(self.repo())
        self.assertEqual(m["要看原因的失敗（次）"], 0)
        self.assertNotIn("停在哪一步", section(text, FAILED))

    def test_too_many_to_read(self):
        """失敗很多時，只看最近 20 次。"""
        self.assertEqual(measured(self.repo(*["單元測試"] * 24))[0]["要看原因的失敗（次）"], 20)

    def test_other_services_have_no_steps(self):
        """別家服務只回報結果，不知道停在哪一步，也沒有執行紀錄可以打開。"""
        r = FakeRepo("outer")
        for n in range(1, 26):
            t = day(n * 3)
            r.pr(n, t, t + mins(60))
            r.check(f"h{n}", "buildkite/all", t, t + mins(9), "failure" if n < 3 else "success")
        self.assertEqual(measured(r)[0]["要看原因的失敗（次）"], 0)


class WhatTimeMeans(unittest.TestCase):
    def test_kinds(self):
        """四個 PR 各占四分之一（秒）：
        #1 開 3600：改 5、等檢查 381、等合併 3214。#2 開 1800：5、381、1414。
        #3 開 3600：改 180、等檢查 1090、等合併 2330。#4 開 2970：30、381、2559。
        改 = (0.139 + 0.278 + 5 + 1.010) ÷ 4 = 1.6%；等檢查 = (10.58 + 21.17 + 30.28 + 12.83) ÷ 4 = 18.7%；等合併 = 79.7%。"""
        said = section(measured(by_hand())[1], SPENT)
        self.assertIn("作者在修改 2%、等人處理 80%、等電腦跑完 19%", said)
        for name, kind in {"修改中": "作者在修改", "等檢查": "等電腦跑完", "等合併": "等人處理"}.items():
            row = next(line for line in said.split("\n") if line.startswith(f"| {named(name)} |"))
            self.assertTrue(row.endswith(f"| {kind} |"), row)

    def test_what_cannot_be_measured(self):
        _, text = measured(by_hand())
        for part in (section(text, SPENT), section(text, "怎麼算的")):
            self.assertRegex(part, "開 PR 之前[^。]*量不到")
            self.assertRegex(part, "沒有人在工作的時候")

    def test_no_pull_requests(self):
        """不走 PR 的專案，沒有這一段可以說。"""
        r = FakeRepo("trunk")
        for n in range(30):
            r.run("push", "main", f"c{n}", day(n * 2), [("test", 0, 5)])
        self.assertNotIn("開 PR 之前", section(measured(r)[1], SPENT))


class IndependentCheck(unittest.TestCase):
    def test_who_confirmed(self):
        """#1–#14 檢查通過才合併；#15–#17 沒有檢查，rita 審過；#18 沒有檢查，AI 審過；#19 檢查還沒跑完就合併；#20 檢查失敗照樣合併；
        #21 沒有檢查，rita 只有留言；#22 沒有檢查，自己審自己的；#23–#25 只改文件，不算。22 個裡 4 個沒有，18.2%。"""
        r = FakeRepo("sure")
        for n in range(1, 26):
            t = day(n * 3)
            r.pr(n, t, t + mins(60), changed=["README.md"] if n > 22 else [f"src/{n}.py"])
            if n <= 14 or n in (19, 20):
                r.run("pull_request", f"f{n}", f"h{n}", t, [("test", 0, 90 if n == 19 else 5, "failure" if n == 20 else "success")])
        for n, name, who in ((15, "reviewed", "rita"), (16, "reviewed", "rita"), (17, "reviewed", "rita"), (18, "reviewed", "coderabbitai[bot]"), (21, "commented", "rita"), (22, "reviewed", "alice")):
            r.event(n, name, day(n * 3) + mins(30), who, state="commented")
        m, text = measured(r)
        self.assertEqual(gates.settle(m, all_real(m))[RATE], 18.2)
        said = section(text, SURE)
        self.assertIn("有改程式的 PR 有 22 個，其中 4 個（18%）合併之前沒有別人、也沒有自動檢查確認過", gates.said(m, all_real(m)))
        self.assertIn("#19、#20、#21、#22", said)
        self.assertIn("其中 1 個有別人留言", said)
        self.assertNotRegex(said, "rita|alice")

    def same_ai(self):
        """25 個 PR 都沒有檢查。#1–#5：Claude 寫、Claude 審。#6–#10：Claude 寫、CodeRabbit 審。#11–#13：人寫、Claude 審。#14–#16：Copilot 開的、Copilot 審。
        #17、#18：Codex 的分支、ChatGPT 審，是同一家。#19、#20：只說用了 AI，沒說哪一家，Claude 審。#21–#25：Claude 寫、Claude 審，rita 也核准。"""
        r = FakeRepo("same-ai")
        reviewer = {**dict.fromkeys(range(6, 11), "coderabbitai[bot]"), **dict.fromkeys(range(14, 17), "copilot-pull-request-reviewer[bot]"), 17: "chatgpt-codex-connector[bot]", 18: "chatgpt-codex-connector[bot]"}
        for n in range(1, 26):
            t = day(n * 3)
            r.pr(n, t, t + mins(60), user="copilot-swe-agent[bot]" if 14 <= n <= 16 else "alice", changed=[f"src/{n}.py"], branch=f"codex/{n}" if n in (17, 18) else None, body="Written with the help of AI" if n in (19, 20) else "")
            if n <= 10 or n > 20:
                r.commit(n, t, "改\n\nCo-Authored-By: Claude <noreply@anthropic.com>")
            r.event(n, "reviewed", t + mins(20), reviewer.get(n, "claude[bot]"), state="commented")
            if n > 20:
                r.event(n, "reviewed", t + mins(30), "rita", state="approved")
        return r

    def test_same_ai_wrote_and_reviewed(self):
        """同一家的 AI 寫了又自己審，不算獨立驗證：#1–#5、#14–#18，25 個裡 10 個，40%。看不出是哪一家寫的 #19、#20 分開說，不能算成沒有。"""
        m, text = measured(self.same_ai())
        self.assertEqual(m[RATE], 40)
        said = section(text, SURE)
        self.assertIn("有改程式的 PR 有 25 個，其中 10 個（40%）合併之前沒有別人", said)
        self.assertIn("10 個是 AI 寫的，也只有同一家的 AI 審過", said)
        self.assertIn("另有 2 個只有 AI 審過，看不出寫的和審的是不是同一家的 AI：#19、#20", said)

    def test_older_records_do_not_say_which_ai(self):
        """第四版存下來的只記「有沒有用 AI」，看不出是哪一家，不能說沒有獨立驗證。#14–#18 從帳號和分支看得出來：25 個裡 5 個，20%。"""
        saved = kept(self.same_ai())
        for name, value in saved["data"].items():
            for row in value if name == "prs" or name.startswith("pr-") else []:
                row["ai"] = bool(row["ai"])
                row.pop("sha", None)
        m, text = measured(self.same_ai(), replay=saved)
        self.assertEqual(m[RATE], 20)
        self.assertIn("另有 12 個只有 AI 審過", section(text, SURE))  # #1–#10、#19、#20：不知道是哪一家寫的，就不知道審的是不是同一家

    def test_merge_queue(self):
        """檢查只在合併佇列跑：也是合併前確認過。"""
        r = FakeRepo("queue")
        for n in range(1, 26):
            t = day(n * 3)
            r.pr(n, t, t + mins(60), changed=[f"src/{n}.py"])
            r.run("merge_group", f"gh-readonly-queue/main/pr-{n}-abc", f"q{n}", t + mins(40), [("test", 0, 10)])
        m = measured(r)[0]
        self.assertEqual(gates.settle(m, all_real(m))[RATE], 0)

    def test_other_service(self):
        """檢查在別家服務跑，一樣算。"""
        r = FakeRepo("outer")
        for n in range(1, 26):
            t = day(n * 3)
            r.pr(n, t, t + mins(60), changed=[f"src/{n}.py"])
            r.check(f"h{n}", "buildkite/all", t, t + mins(9))
        m = measured(r)[0]
        self.assertEqual(gates.settle(m, all_real(m))[RATE], 0)

    def test_nothing_checks_it(self):
        """沒有自動檢查，也沒有人審：全部都沒有。"""
        r = FakeRepo("alone")
        for n in range(1, 26):
            r.pr(n, day(n * 3), day(n * 3) + mins(60), changed=[f"src/{n}.py"])
        self.assertEqual(measured(r)[0][RATE], 100)

    def test_too_few(self):
        """只有 8 個：說得出幾個沒有，但不算比例，免得拿去訂目標。"""
        r = FakeRepo("few")
        for n in range(1, 9):
            r.pr(n, day(n * 3), day(n * 3) + mins(60), changed=[f"src/{n}.py"])
        m, text = measured(r)
        self.assertIsNone(m[RATE])
        self.assertIn("有改程式的 PR 有 8 個，其中 8 個（100%）合併之前沒有別人", section(text, SURE))

    def test_cannot_read(self):
        """讀不到檢查和時間軸時，不能說成沒有驗證。"""
        r = FakeRepo("hidden", deny={r"/check-runs|/statuses|/actions/runs|/timeline": "gh: Resource not accessible by integration (HTTP 403)"})
        for n in range(1, 26):
            r.pr(n, day(n * 3), day(n * 3) + mins(60), changed=[f"src/{n}.py"])
        m, text = measured(r)
        self.assertIsNone(m[RATE])
        self.assertNotIn(SURE, text)

    def test_checks_hidden_but_reviews_visible(self):
        """看得到審查、看不到檢查：沒有審查的那些，不知道檢查有沒有過，不能算沒有驗證。"""
        r = FakeRepo("half", deny={r"/check-runs|/statuses|/actions/runs": "gh: Resource not accessible by integration (HTTP 403)"})
        for n in range(1, 26):
            r.pr(n, day(n * 3), day(n * 3) + mins(60), changed=[f"src/{n}.py"])
            if n % 2:
                r.event(n, "reviewed", day(n * 3) + mins(30), "rita", state="approved")
        self.assertIsNone(measured(r)[0][RATE])


if __name__ == "__main__":
    unittest.main()
