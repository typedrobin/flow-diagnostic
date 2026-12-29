"""一次就過：有沒有被檢查退回過。互撞：開著的時候，別的 PR 先改了同一個檔案並合併。預期值是用紙筆算的。"""
import unittest

from fake_github import FakeRepo, day, iso, mins, required
from helper import compared, kept, measured, named
from test_projects import section

ONCE, CHECKED = "一次就過的 PR（%）", "看得到每次檢查結果的 PR（個）"
HIT, WATCHED, CROWD = "互撞的 PR（%）", "看得出有沒有互撞的 PR（個）", "同時開著的 PR（個）"
FAILED, TEAM = "失敗與偶發失敗", "審查負擔、返工與外部貢獻者"


def pushes(r, n, *results, at=None, job="test"):
    """每 20 分鐘推送一次，results 是每次的結果。最後一次是合併的版本。"""
    for i, result in enumerate(results):
        r.run("pull_request", f"f{n}", f"h{n}" if i == len(results) - 1 else f"h{n}v{i}", (at or day(n * 2.5)) + mins(20 * i), [(job, 0, 5, result)])


class Rounds(unittest.TestCase):
    def repo(self, results, name="rounds", **more):
        """30 個 PR，各開 5 小時。results(第幾個) 是每次推送的結果。"""
        r = FakeRepo(name, **more)
        for n in range(1, 31):
            r.pr(n, day(n * 2.5), day(n * 2.5) + mins(300), changed=[f"src/{n}.py"])
            pushes(r, n, *results(n))
        return r

    def test_rounds(self):
        """#1–#15 第一次就過，#16–#24 退回 1 次，#25–#28 退回 3 次，#29、#30 退回 4 次：30 個裡 15 個，50%。超過 3 次的只有 2 個。"""
        m, text = measured(self.repo(lambda n: ["failure"] * (0 if n <= 15 else 1 if n <= 24 else 3 if n <= 28 else 4) + ["success"]))
        self.assertEqual((m[ONCE], m[CHECKED]), (50, 30))
        said = section(text, FAILED)
        self.assertIn("有 30 個，其中 15 個（50%）一次就過", said)
        self.assertIn("超過 3 次沒過的有 2 個，要打開看為什麼來回這麼多次：#29（4 次）、#30（4 次）。", said)

    def test_passed_when_run_again(self):
        """#1–#10 同一份程式重跑就通過（同一次執行重跑），#11–#20 再執行一次就通過：都算一次就過。#21–#30 改了程式才過。30 個裡 20 個，66.7%。"""
        r = self.repo(lambda n: ["failure", "success"] if n > 20 else [])
        for n in range(1, 21):
            t = day(n * 2.5)
            if n <= 10:
                r.run("pull_request", f"f{n}", f"h{n}", t, [("test", 0, 5, "failure", 1), ("test", 900, 5, "success", 2)], attempt=2)
            else:
                pushes(r, n, "failure")
                r.run("pull_request", f"f{n}", f"h{n}", t + mins(30), [("test", 0, 5)])
        self.assertEqual(measured(r)[0][ONCE], 66.7)

    def test_cancelled(self):
        """推送新的版本，舊的檢查就被取消：不算退回。"""
        self.assertEqual(measured(self.repo(lambda n: ["cancelled", "success"]))[0][ONCE], 100)

    def test_checks_nobody_waits_for(self):
        """不擋合併的檢查失敗，不算退回；它也不會讓沒有檢查的 PR 變成一次就過。"""
        r = self.repo(lambda n: ["success"] if n <= 20 else [])
        r.rules = [required("test")]
        for n in range(1, 31):
            pushes(r, n, "failure", job="preview")
        m = measured(r)[0]
        self.assertEqual((m[ONCE], m[CHECKED]), (100, 20))

    def test_after_the_merge(self):
        """合併之後檢查才跑完，不能說它退回過這個 PR。"""
        r = self.repo(lambda n: ["success"])
        for n in range(1, 31):
            r.run("pull_request", f"f{n}", f"h{n}", day(n * 2.5) + mins(290), [("slow", 0, 60, "failure")], wf="slow")
        self.assertEqual(measured(r)[0][ONCE], 100)

    def test_nothing_to_see(self):
        """沒有檢查、讀不到檢查、只有別家服務的檢查：都沒有數字，不能寫成 0% 或 100%。"""
        outer = self.repo(lambda n: [], "outer")
        for n in range(1, 31):
            outer.check(f"h{n}", "buildkite/all", day(n * 2.5), day(n * 2.5) + mins(9))
        hidden = self.repo(lambda n: ["success"], "hidden", deny={r"/check-runs|/statuses|/actions/runs": "gh: Resource not accessible by integration (HTTP 403)"})
        for r in (self.repo(lambda n: [], "none"), hidden, outer):
            m, text = measured(r)
            self.assertEqual((m[ONCE], m[CHECKED]), (None, 0), r.name)
            self.assertNotIn("一次就過，從來", text)
        self.assertIn("還看不出來：要等的檢查在別家服務", section(measured(outer)[1], FAILED))

    def test_details_not_read(self):
        """執行太多、只讀了一部分的細節：從同一個設定檔推算是不是要等的檢查。答案和全部讀過一樣，都是 50%。"""
        r = self.repo(lambda n: ["success"] if n % 2 else ["failure", "success"])
        self.assertEqual([measured(r, *limit)[0][ONCE] for limit in ((), ("--limit", "10"))], [50, 50])

    def test_runs_with_nothing_inside(self):
        """記錄成失敗、裡面卻沒有任何檢查的執行，不能讓一次就過算不出來，也不算檢查失敗。#1–#15 真的退回一次。
        一次就過 15 ÷ 30 = 50%；檢查跑了 45 次、失敗 15 次，33.3%。空的 30 次另外說。"""
        r = self.repo(lambda n: ["failure", "success"] if n <= 15 else ["success"])
        for n in range(1, 31):
            r.run("pull_request_target", f"f{n}", f"h{n}", day(n * 2.5), [], wf="Label", conclusion="failure")
        for limit in ((), ("--limit", "20")):
            m, text = measured(r, *limit)
            self.assertEqual((m[ONCE], m[CHECKED], m["PR 檢查失敗（%）"], m["PR 檢查（次）"]), (50, 30, 33.3, 45), limit)
            self.assertIn("30 次執行記錄成失敗，裡面卻沒有任何檢查：Label（30 次）", section(text, FAILED))

    def test_guess_from_the_same_kind(self):
        """只讀 20 次時，用同一種分支的失敗推算有沒有檢查。release/ 的都是空的，fix/ 的都真的有失敗，時間交錯。30 次空的、30 次真的失敗。"""
        r = self.repo(lambda n: ["success"])
        for n in range(1, 31):
            r.run("pull_request", f"release/{n}", f"r{n}", day(n * 2.5), [], wf="Scan", conclusion="failure")
            r.run("pull_request", f"fix/{n}", f"q{n}", day(n * 2.5) + mins(1), [("scan", 0, 5, "failure")], wf="Scan")
        for limit in ((), ("--limit", "20")):
            m, text = measured(r, *limit)
            self.assertEqual((m["PR 檢查（次）"], m["PR 檢查失敗（%）"]), (60, 50), limit)
            self.assertIn("Scan（30 次）", section(text, FAILED))
            self.assertEqual("是推算的" in section(text, FAILED), bool(limit))

    def test_startup_failure_is_not_a_guess(self):
        """GitHub 標明啟動失敗的，裡面一定沒有檢查，不必讀也不必推算；也不能拿來推算別的失敗。"""
        r = self.repo(lambda n: ["failure", "success"] if n <= 15 else ["success"])
        for n in range(1, 31):
            r.run("pull_request", f"f{n}", f"s{n}", day(n * 2.5) + mins(3), [], conclusion="startup_failure")
        m, text = measured(r, "--limit", "20")
        self.assertEqual((m["PR 檢查（次）"], m["PR 檢查失敗（%）"]), (45, 33.3))
        self.assertIn("CI（30 次）", section(text, FAILED))
        self.assertNotIn("是推算的", section(text, FAILED))

    def test_required_check_never_started(self):
        """要等的檢查失敗，而且裡面是空的（例如沒有分配到機器）：看不清楚，不能當成一次就過。"""
        r = self.repo(lambda n: ["success"])
        for n in range(1, 31):
            r.run("pull_request", f"f{n}", f"y{n}", day(n * 2.5) - mins(9), [], conclusion="failure")
            r.prs[n]["created_at"] = iso(day(n * 2.5) - mins(10))
        self.assertIsNone(measured(r)[0][ONCE])

    def test_reads_the_ones_that_matter(self):
        """只讀一部分細節時，分不出是哪一項失敗的，補讀那幾次。#1–#10 是要等的檢查失敗，#11–#30 是不用等的：30 個裡 20 個一次就過，66.7%。"""
        r = FakeRepo("matter")
        r.rules = [required("test")]
        for n in range(1, 31):
            t = day(n * 2.5)
            r.pr(n, t, t + mins(300), changed=[f"src/{n}.py"])
            r.run("pull_request", f"f{n}", f"x{n}", t, [("test", 0, 5, "failure" if n <= 10 else "success"), ("preview", 0, 5, "failure")])
            r.run("pull_request", f"f{n}", f"h{n}", t + mins(20), [("test", 0, 5), ("preview", 0, 5)])
        self.assertEqual([measured(r, *limit)[0][ONCE] for limit in ((), ("--limit", "10"))], [66.7, 66.7])

    def test_cannot_tell_which_job_failed(self):
        """同一個設定檔裡，有要等的也有不用等的，又讀不到細節：不知道是哪一項失敗。太多這樣的，就不下結論。"""
        r = FakeRepo("mixed")
        r.rules = [required("test")]
        for n in range(1, 31):
            t = day(n * 2.5)
            r.pr(n, t, t + mins(300), changed=[f"src/{n}.py"])
            r.run("pull_request", f"f{n}", f"x{n}", t, [("test", 0, 5), ("preview", 0, 5, "failure")])
            r.run("pull_request", f"f{n}", f"h{n}", t + mins(20), [("test", 0, 5), ("preview", 0, 5)])
        self.assertEqual(measured(r)[0][ONCE], 100)
        r.deny = {r"/runs/10[0-3]\d/jobs": "gh: Resource not accessible by integration (HTTP 403)"}  # 前 20 個 PR 的細節讀不到
        m, text = measured(r)
        self.assertIsNone(m[ONCE])
        self.assertIn("沒有讀到是哪一項失敗", section(text, FAILED))


class Collisions(unittest.TestCase):
    def repo(self, name="hit", pairs=15, same=6, **more):
        """每 5 天兩個 PR：單數開 5 小時；雙數晚 30 分鐘開，在中間合併。前 same 組改同一個檔案。"""
        r = FakeRepo(name, **more)
        for k in range(pairs):
            t = day(k * 5 + 1)
            r.pr(2 * k + 1, t, t + mins(300), changed=[f"src/{k}.py", "README.md"])
            r.pr(2 * k + 2, t + mins(30), t + mins(120), changed=[f"src/{k}.py" if k < same else f"lib/{k}.py", "README.md"])
        return r

    def merge_main(self, r, n, t, sha="z"):
        r.events[n].append({"event": "committed", "sha": f"{sha}{n}", "message": "併入主線", "parents": [{}, {}], "author": {"date": iso(t)}, "committer": {"date": iso(t)}})

    def test_collisions(self):
        """6 組改到同一個檔案，都是單數的撞到（雙數合併的時候，單數還沒合併）：30 個裡 6 個，20%。大家都改的 README.md 不算。
        #1 撞到之後把主線併進來，#3 重寫過提交，#5 是撞到之前就併的：2 個。雙數打開時有 1 個開著，單數打開時沒有：中位數 0.5。"""
        r = self.repo()
        self.merge_main(r, 1, day(1) + mins(200))
        r.event(3, "head_ref_force_pushed", day(6) + mins(200))
        self.merge_main(r, 5, day(11) + mins(60))
        m, text = measured(r)
        self.assertEqual((m[HIT], m[WATCHED], m[CROWD]), (20, 30, .5))
        said = section(text, TEAM)
        self.assertIn("有 30 個，其中 6 個（20%）撞到", said)
        self.assertIn("2 個把主線併進來或重寫過提交", said)
        self.assertIn("#1（#2 先合併）", said)

    def test_files_that_do_not_count(self):
        """鎖定檔不算；只改文件的 PR 看不出來，不算進去。前 6 組只剩文件和鎖定檔，剩 18 個，0 個撞到。"""
        r = self.repo()
        for n in range(1, 13):
            r.changed[n] = ["package-lock.json", f"docs/{(n + 1) // 2}.md"]
        m = measured(r)[0]
        self.assertEqual((m[HIT], m[WATCHED]), (0, 18))

    def test_stacked(self):
        """疊在另一個 PR 上面做的，不算撞到：#1 帶著 #2 的提交，#3 對著 #4 的分支，#5 在 #6 合併之後自動改成對著主線。剩 #7、#9、#11：30 個裡 3 個，10%。"""
        r = self.repo()
        r.events[1].append({"event": "committed", "sha": "h2", "message": "改", "parents": [{}], "author": {"date": iso(day(1))}, "committer": {"date": iso(day(1))}})
        r.prs[3]["base"]["ref"] = "f4"
        r.event(5, "automatic_base_change_succeeded", day(11) + mins(121))
        self.assertEqual(measured(r)[0][HIT], 10)

    def test_moved_long_after(self):
        """很久以後才改對象，和那個 PR 無關，照樣算撞到。"""
        r = self.repo()
        r.event(5, "base_ref_changed", day(11) + mins(290))
        self.assertEqual(measured(r)[0][HIT], 20)

    def test_opened_before_the_period(self):
        """期間開始之前就打開的，看不到前面撞過什麼，不算進去：最近 30 天是第 61 到 90 天，只有 #25–#30。"""
        r = self.repo(same=15)
        r.pr(99, day(50), day(80), changed=["src/12.py"])
        self.assertEqual(measured(r, days="30")[0][WATCHED], 6)

    def test_cannot_read(self):
        """讀不到改了哪些檔案，或讀不到時間軸：寫看不出來，不能寫 0%。"""
        for what in (r"/files", r"/timeline"):
            m, text = measured(self.repo(deny={what: "gh: Resource not accessible by integration (HTTP 403)"}))
            self.assertEqual((m[HIT], m[WATCHED]), (None, 0), what)
            self.assertIn("有沒有互撞，還看不出來", section(text, TEAM))

    def test_robots(self):
        """機器人的 PR 不看。"""
        r = self.repo()
        for n in range(2, 13, 2):
            r.prs[n]["user"] = {"login": "renovate[bot]", "type": "Bot"}
        m = measured(r)[0]
        self.assertEqual((m[HIT], m[WATCHED]), (0, 24))

    def test_no_more_reading(self):
        """兩個指標用的都是本來就會讀的資料：每個 PR 的檔案和時間軸各讀一次，執行的細節也是。"""
        r = self.repo()
        pushes(r, 1, "failure", "success", at=day(1))
        measured(r)
        for what in ("/files", "/timeline", "/jobs"):
            asked = [x for x in r.asked if what in x]
            self.assertEqual(len(asked), len(set(asked)), what)
            self.assertLessEqual(len(asked), 30)


class ComparedWithLast(unittest.TestCase):
    def repo(self):
        """第 5 到 59 天每個 PR 都退回一次，第 60 天做了改善，之後都一次就過。"""
        r = FakeRepo("then")
        for d in range(5, 90):
            r.pr(d, day(d, 6), day(d, 9), changed=[f"src/{d}.py"])
            pushes(r, d, *(["failure"] if d < 60 else []), "success", at=day(d, 6))
        r.pr(900, day(60, 1), day(60, 5), changed=["ci.yml"], title="改善")
        return r

    def last(self, r, old=False, raw=False):
        options = ("--until", iso(day(60)))
        m = {k: v for k, v in measured(r, *options, days="60")[0].items() if not old or k not in (ONCE, HIT, CHECKED, WATCHED, CROWD)}
        goal = {"指標": ONCE, "原本": 0, "預期": 90, "目標": ">= 80", "靠哪幾項": ["1"], "需要": 20, "不能變差": ["等待時間中位數（秒）"]}
        plan = {"kind": "計畫", "建議": [{"編號": "1", "做什麼": "先在電腦上跑測試", "看哪裡": ["ci.yml"], "預計做完": "2026-03-01"}], "目標": [] if old else [goal], "自己量的": []}
        return {"metrics.json": m, "plan.json": plan, **({"github.json": kept(r, *options, "--days", "60")} if raw else {})}

    def row(self, text, name):
        return next([c.strip() for c in line.strip("|").split("|")] for line in text.split("\n") if line.startswith(f"| {named(name)} |"))

    def test_goal(self):
        """0% 變成 100%，越高越好，不能說變差。"""
        r = self.repo()
        got = self.row(compared(r, self.last(r), "1=#900")[0], "一次就過的 PR")
        self.assertEqual((got[1:3], got[6]), (["0%", "100%"], "達到"))

    def test_redo_from_the_old_records(self):
        """以前沒有量，但有原始資料：重算上次的再比。"""
        r = self.repo()
        text = compared(r, self.last(r, old=True, raw=True), "1=#900")[0]
        self.assertEqual(self.row(text, "一次就過的 PR")[1:], ["0%", "100%", "+100 個百分點"])
        self.assertEqual(self.row(text, "互撞的 PR")[1:3], ["0%", "0%"])

    def test_last_version_counted_differently(self):
        """7.0 算失敗率的方法不同：沒有原始資料就不能比，有的話重算再比。上次 110 次裡 55 次失敗。"""
        r = self.repo()
        for raw in (False, True):
            last = self.last(r, raw=raw)
            last["metrics.json"].update({"版本": "7.0", "PR 檢查失敗（%）": 90})
            row = self.row(compared(r, last, "1=#900")[0], "PR 檢查失敗")
            self.assertEqual(row[1:3] == ["50%", "0%"], raw)
            self.assertEqual("算法不同，不能比" in row[3], not raw)

    def test_not_enough_to_redo(self):
        r = self.repo()
        text = compared(r, self.last(r, old=True), "1=#900")[0]
        for name in ("一次就過的 PR", "互撞的 PR"):
            self.assertIn("不能比", self.row(text, name)[3])


if __name__ == "__main__":
    unittest.main()
