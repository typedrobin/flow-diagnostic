"""一個手工算過的小專案，同樣的四天重複七週；還有資料很多、讀不到的情況。預期值是用紙筆算的。"""
import unittest
from datetime import timedelta

from fake_github import END, FakeRepo, iso
from helper import measured
from test_projects import section

SEC = timedelta(seconds=1)


def cells(text, name):
    """某一列的內容（第一格是 name）。"""
    return next([c.strip() for c in line.strip("|").split("|")] for line in text.split("\n") if line.startswith(f"| {name} |"))


def by_hand(main_fails=False, deploy=False):
    """每週的內容（B 是那一天的零點）：
    第一天：#1 開 60 分鐘；CI 和 Lint 兩個設定檔都通過；合併後主線再跑一次，內容相同。
    第二天：#2 只改文件，開 30 分鐘。
    第三天：#3 用和 #1 同名的分支，開 60 分鐘；第一次推送被取消，第二次 build 失敗、重跑就過。
            #4 是 bob 從自己的副本開的，分支也同名，開 49.5 分鐘，比 #3 早合併，所以 #3 合併後的檢查不算重複。
    第四天：#5 失敗，沒有合併。晚上的排程測試通過。另有一次被略過的主線執行。
    一次完整的 CI：推送後 10 秒開始 build（120 秒），15 秒開始 test (3.11)（300 秒），20 秒開始 test (3.12)（361 秒），60 秒開始 mac（120 秒）。
    所以等待時間是 20 + 361 = 381 秒。
    """
    r = FakeRepo("multi")
    full = [("build", 10, 2), ("test (3.11)", 15, 5), ("test (3.12)", 20, 361 / 60), ("mac", 60, 2)]
    red = [("build", 10, 2, "failure"), *full[1:]]
    for w in range(7):
        B, k = END - timedelta(days=49 - 7 * w), w * 10
        t = B + timedelta(hours=10)
        r.pr(k + 1, t, t + 3600 * SEC, branch="feat-a", head=f"s1w{w}")
        r.run("pull_request", "feat-a", f"s1w{w}", t + 5 * SEC, full)
        r.run("pull_request", "feat-a", f"s1w{w}", t + 6 * SEC, [("lint", 10, 1 / 6)], wf="Lint")
        r.run("push", "main", f"m{k + 1}", t + 3603 * SEC, red if main_fails or deploy else full, wf="Deploy" if deploy else "CI")
        t += timedelta(days=1)
        r.pr(k + 2, t, t + 1800 * SEC, branch="docs", head=f"s2w{w}", changed=["README.md", "docs/x.md"])
        r.run("pull_request", "docs", f"s2w{w}", t + 5 * SEC, full)
        t = B + timedelta(days=2, hours=9)
        r.pr(k + 3, t, t + 3600 * SEC, branch="feat-a", head=f"s4w{w}", changed=["src/b.py", "README.md"])
        i = r.run("pull_request", "feat-a", f"s3w{w}", t + 5 * SEC, [("build", 10, 155 / 60, "cancelled"), ("mac", 165, 0, "cancelled")], conclusion="cancelled")
        r.jobs[i][1]["runner_name"] = None  # 還在排隊就取消，沒有真的跑
        r.run("pull_request", "feat-a", f"s4w{w}", t + 180 * SEC, [("build", 10, 1, "failure", 1), ("test (3.11)", 20, 5), ("build", 1030, 1, "success", 2)], attempt=2, conclusion="success")
        r.run("push", "main", f"m{k + 3}", t + 3603 * SEC, full)
        r.pr(k + 4, t + 30 * SEC, t + 3000 * SEC, branch="feat-a", head=f"s5w{w}", user="bob", owner="bob")
        r.run("pull_request", "feat-a", f"s5w{w}", t + 60 * SEC, full, owner="bob")
        t += timedelta(days=1)
        r.pr(k + 5, t, closed=t + 10800 * SEC, branch="bad", head=f"s6w{w}", changed=["requirements.txt"])
        r.run("pull_request", "bad", f"s6w{w}", t + 5 * SEC, [("build", 10, 1, "failure")])
        r.run("schedule", "main", f"m{k + 3}", t + timedelta(hours=8), [("nightly", 10, 10)], wf="Nightly")
        r.run("push", "main", f"x{w}", t + timedelta(hours=9), [], conclusion="skipped")
    r.run("pull_request", "x", "s7", END - timedelta(hours=1), [], status="in_progress")
    r.caches = [{"ref": "refs/heads/main", "size_in_bytes": 5_000_000}, {"ref": "refs/pull/1/merge", "size_in_bytes": 7_000_000}]
    return r


class ByHand(unittest.TestCase):
    def test_numbers(self):
        m, text = measured(by_hand())
        for key, value in {
            "合併的一般 PR（個）": 28,  # 每週 4 個
            "通過的檢查（次）": 21,  # 每週 #1、#2、#4；#3 被取消或重跑，#5 失敗
            "等待時間中位數（秒）": 381, "等待時間最慢 5%（秒）": 381, "決定等待時間的工作": "test (3.12)", "這個工作的中位數（秒）": 361,
            "開出到合併中位數（分）": 54.8,  # 7 個 30、7 個 49.5、14 個 60，中間兩個是 49.5 和 60
            "檢查執行（次）": 77,  # 每週 11 次
            "PR 檢查失敗（%）": 16.7,  # 每週成功 5 次、失敗 1 次
            "主線檢查失敗（%）": 0, "排程檢查失敗（%）": 0, "疑似偶發失敗（次）": 7, "疑似偶發失敗（%）": 9.1, "只改文件的 PR 占執行次數（%）": 9.1,
        }.items():
            self.assertEqual(m[key], value, key)
        self.assertEqual(cells(text, "PR 合併之後，在 main 又跑一次內容相同的檢查")[1:], ["7", "9%"])
        self.assertEqual(cells(text, "還沒跑完就被取消的檢查")[1:], ["7", "9%"])
        self.assertEqual(cells(text, "重新執行的檢查")[1:], ["7", "9%"])
        self.assertEqual(cells(section(text, "失敗與偶發失敗"), "build")[1:3], ["63", "14"])  # 每週跑 9 次、失敗 2 次
        self.assertEqual(cells(text, "PR")[1:], ["1", "7"])  # 快取
        self.assertIn("自動檢查跑了 77 次，其中 7 次（9.1%）程式沒有改，自動檢查卻有時失敗，疑似誤報。", text)  # 總數也要寫，報告才引用得到
        self.assertIn("1 次執行還沒結束", text)
        self.assertIn("1 次 PR 檢查對不到 PR", measured(self.stray())[1])
        self.assertNotIn("對不到 PR", text)

    def stray(self):
        r = by_hand()
        r.run("pull_request", "unknown", "zzz", END - timedelta(days=3), [("build", 10, 2)])
        return r

    def test_split(self):
        """從第四週開始算另一段：前段 3 週，每週合併 4 個。"""
        _, text = measured(by_hand(), "--split", iso(END - timedelta(days=28)) + "=後段", days="49")
        head = section(text, "分期比較")
        self.assertEqual(cells(head, "期間")[1:], ["02/10–03/03", "後段"])
        self.assertEqual(cells(head, "天數")[1:], ["21", "28"])
        self.assertEqual(cells(head, "每天合併幾個一般 PR")[1:], ["0.6", "0.6"])  # 12 ÷ 21、16 ÷ 28

    def test_main_fails_after_the_pr_passed(self):
        """合併後同樣的內容卻失敗：每週多一次疑似偶發。只在主線跑的部署失敗則不算。"""
        m, text = measured(by_hand(main_fails=True))
        self.assertEqual(m["疑似偶發失敗（次）"], 14)
        self.assertIn("同樣內容在 PR 通過", text)
        m, text = measured(by_hand(deploy=True))
        self.assertEqual(m["疑似偶發失敗（次）"], 7)
        self.assertNotIn("PR 合併之後，在 main 又跑一次內容相同的檢查", text)


class Limits(unittest.TestCase):
    def test_more_runs_than_one_query_returns(self):
        """GitHub 一次查詢最多給 1,000 筆：2,100 次執行要切開讀，不能漏。"""
        r = FakeRepo("busy")
        for i in range(2100):
            r.run("push", "main", f"c{i}", END - timedelta(minutes=20 * (i + 1)), [("build", 0, .5)])
        m, text = measured(r, "--limit", "150")
        self.assertEqual((m["檢查執行（次）"], m["通過的檢查（次）"], m["等待時間中位數（秒）"]), (2100, 150, 30))
        self.assertIn("有 2,100 次執行，次數和失敗率看全部；工作的時間和失敗挑 150 次來看", text)

    def test_repo_not_found(self):
        r = FakeRepo("gone", deny={"": "gh: Not Found (HTTP 404)"})
        with self.assertRaises(SystemExit) as stop:
            measured(r)
        self.assertIn("讀不到 GitHub 的資料：不存在，或沒有權限看", str(stop.exception))


if __name__ == "__main__":
    unittest.main()
