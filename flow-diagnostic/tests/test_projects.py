"""各種類型的專案：先寫下真正的情況，再看量測說得對不對。

預期值在造資料的時候就決定了，不是程式算出來的。資料是模擬的，只能證明「算得對」，不代表真實專案的比例。
"""
import unittest
from datetime import timedelta

from fake_github import END, FakeRepo, day, iso, mins, required
from helper import measured, named, surveyed

HOURS = timedelta(hours=1)
NO_ACCESS = "gh: Resource not accessible by integration (HTTP 403)"
PLAN = "gh: Upgrade to GitHub Pro or make this repository public to enable this feature. (HTTP 403)"


def section(text, title):
    """metrics.md 裡某一節的內容。"""
    return text.split(f"\n## {title}", 1)[1].split("\n## ", 1)[0]


class ProjectTypes(unittest.TestCase):
    def test_team_with_upgrade_bot(self):
        """40 個人寫的 PR：檢查 10 分鐘，20 小時後才有人審，30 小時合併。另有 50 個自動升級套件的 PR，12 分鐘合併。"""
        r = FakeRepo("team")
        for k in range(40):
            t = day(1 + k * 2.2)
            r.pr(k + 1, t, t + 30 * HOURS)
            r.run("pull_request", f"f{k + 1}", f"h{k + 1}", t + mins(.1), [("test", 8, 10)])
            r.event(k + 1, "reviewed", t + 20 * HOURS, "bob", state="approved")
        for k in range(50):
            t, n = day(1 + k * 1.7, 9), 100 + k
            r.pr(n, t, t + mins(12), user="dependabot[bot]", changed=["package-lock.json"])
            r.run("pull_request", f"f{n}", f"h{n}", t + mins(.1), [("test", 8, 10)])
        m, text = measured(r)
        self.assertEqual((m["合併的一般 PR（個）"], m["機器人 PR（個）"]), (40, 50))
        self.assertEqual(m["開出到合併中位數（分）"], 1800)
        self.assertEqual(m["等第一次審查中位數（分）"], 1200)
        self.assertEqual(m["等合併中位數（分）"], 600)
        self.assertEqual(m["最花時間的一段"], "等第一次審查")
        self.assertIn(f"| {named('等第一次審查')} | 67% |", text)
        self.assertEqual(m["等待時間中位數（秒）"], 608)

    def test_checks_on_another_service(self):
        """檢查跑在別家服務，18 分鐘；GitHub Actions 只有一個貼標籤的小程式，16 秒。"""
        r = FakeRepo("external", files=[".circleci/config.yml", ".github/workflows/label.yml", "go.mod"])
        for k in range(40):
            t, n = day(1 + k * 2.2), k + 1
            r.pr(n, t, t + 5 * HOURS)
            r.run("pull_request_target", f"f{n}", f"h{n}", t, [("label", 4, .2)], wf="Labeler")
            r.status(f"h{n}", "ci/circleci: build", ("pending", t + mins(.2)), ("success", t + mins(18)))
        m, text = measured(r)
        self.assertEqual(m["等待時間中位數（秒）"], 18 * 60)
        self.assertEqual(m["決定等待時間的工作"], "ci/circleci: build")
        self.assertIn("ci/circleci", surveyed(r))
        self.assertIn("CircleCI", surveyed(r))

    def test_other_service_reports_check_runs(self):
        """別家服務用另一種格式回報（check run）。5 個 PR 失敗後沒改程式，重跑就過。"""
        r = FakeRepo("buildkite")
        for k in range(30):
            t, n = day(1 + k * 2.2), k + 1
            r.pr(n, t, t + 5 * HOURS)
            r.commit(n, t - mins(1))
            if k < 5:
                r.check(f"h{n}", "buildkite/all", t, t + mins(9), "failure")
                r.check(f"h{n}", "buildkite/all", t + mins(20), t + mins(29))
            else:
                r.check(f"h{n}", "buildkite/all", t, t + mins(9))
        m, _ = measured(r)
        self.assertEqual(m["等待時間中位數（秒）"], 9 * 60)
        self.assertEqual(m["通過的檢查（次）"], 25)
        self.assertEqual(m["疑似偶發失敗（次）"], 5)

    def optional_checks(self, **more):
        """會擋合併的檢查 3 分鐘；另有一個 45 分鐘的測試沒有人等，大家 6 分鐘就合併。"""
        r = FakeRepo("optional", **more)
        for k in range(40):
            t, n = day(1 + k * 2.2), k + 1
            r.pr(n, t, t + mins(6))
            r.run("pull_request", f"f{n}", f"h{n}", t, [("unit", 5, 3), ("e2e", 5, 45)])
        return r

    def test_optional_checks_by_rule(self):
        r = self.optional_checks()
        r.rules = [required("unit")]
        m, text = measured(r)
        self.assertEqual((m["等待時間中位數（秒）"], m["決定等待時間的工作"]), (185, "unit"))
        self.assertEqual(m["等待時間看哪些檢查"], "規則設定的必要檢查")
        self.assertIn("不必等這些檢查通過，也能合併：e2e", text)

    def test_optional_checks_by_classic_protection(self):
        r = self.optional_checks()
        r.contexts = ["unit"]
        self.assertEqual(measured(r)[0]["等待時間中位數（秒）"], 185)

    def test_optional_checks_by_behaviour(self):
        """沒有設合併規則：看大家合併前有沒有等它跑完。"""
        m, _ = measured(self.optional_checks(deny={r"^/rules": PLAN}))
        self.assertEqual((m["等待時間中位數（秒）"], m["決定等待時間的工作"]), (185, "unit"))
        self.assertEqual(m["等待時間看哪些檢查"], "合併前會等的檢查（推測）")

    def test_user_corrects_required_checks(self):
        """使用者說 e2e 其實也要等：以使用者說的為準。"""
        m, _ = measured(self.optional_checks(), "--required", "unit", "--required", "e2e")
        self.assertEqual((m["等待時間中位數（秒）"], m["等待時間看哪些檢查"]), (2705, "使用者指定的檢查"))

    def test_large_project(self):
        """一天 400 個 PR，每次檢查有 24 個組合（3 種系統乘 8 份）。每個組合排隊 10 到 125 秒、跑 20 到 27.7 分鐘。"""
        r = FakeRepo("mono", files=["nx.json", "package.json", "apps/web/package.json"])
        for k in range(4800):
            t, n = END - timedelta(days=12) + mins(3.6 * k), k + 1
            r.pr(n, t, t + 8 * HOURS)
            r.run("pull_request", f"f{n}", f"h{n}", t, [(f"test ({o}, {v})", 10 + 5 * (v * 3 + i), 20 + v * 1.1) for i, o in enumerate(("linux", "mac", "win")) for v in range(8)])
        m, text = measured(r)
        # 最慢的是 test (win, 7)：排隊 10+5×23=125 秒，跑 27.7 分鐘，合計 1,787 秒
        self.assertEqual(m["等待時間中位數（秒）"], 125 + 27.7 * 60)
        self.assertEqual(m["決定等待時間的工作"], "test（24 種組合）")
        self.assertIn("專案很大", text)
        covered = (END - timedelta(days=7)).isoformat()
        self.assertLess(m["from"], covered)  # 至少涵蓋一個禮拜，不是最近一兩天
        self.assertLess(len(r.asked), 2600)  # GitHub 每小時最多給 5,000 次查詢
        self.assertLess(section(text, "現在的等待時間").count("\n| "), 15)

    def merge_queue(self, events):
        """PR 檢查 5 分鐘，第 7 分鐘按下合併，進佇列再跑 12 分鐘，第 20 分鐘合併。"""
        r = FakeRepo("queue")
        for k in range(40):
            t, n = day(1 + k * 2.2), k + 1
            r.pr(n, t, t + mins(20))
            r.run("pull_request", f"f{n}", f"h{n}", t, [("test", 0, 5)])
            r.run("merge_group", f"gh-readonly-queue/main/pr-{n}-abc", f"q{n}", t + mins(7), [("full", 5, 12)])
            if events:
                r.event(n, "added_to_merge_queue", t + mins(7))
        return r

    def test_merge_queue(self):
        for events in (True, False):  # 時間軸沒有紀錄時，改看佇列的檢查什麼時候開始
            with self.subTest(events=events):
                m, text = measured(self.merge_queue(events))
                self.assertEqual((m["合併佇列中位數（分）"], m["等合併中位數（分）"]), (13, 2))
                self.assertEqual(m["最花時間的一段"], "合併佇列")
                self.assertIn("合併佇列", surveyed(self.merge_queue(events)))

    def test_newborn_project(self):
        """只有 2 個 PR、2 次檢查：不夠下結論，不能給看起來很準的數字。"""
        r = FakeRepo("newborn")
        for k, (check, open_for) in enumerate([(4, 30), (9, 200)]):
            t, n = day(88 + k * .8), k + 1
            r.pr(n, t, t + mins(open_for))
            r.run("pull_request", f"f{n}", f"h{n}", t, [("test", 5, check)])
        m, text = measured(r)
        self.assertEqual(m["資料等級"], "只看設定")
        self.assertEqual((m["等待時間中位數（秒）"], m["等待時間最慢 5%（秒）"], m["開出到合併中位數（分）"]), (None, None, None))
        self.assertIn("只看設定", text.split("怎麼算的")[0])
        self.assertNotIn("最花時間的一段是", text)
        self.assertNotIn("步驟", text.split("怎麼算的")[0])
        self.assertIn("只看設定", surveyed(r))

    def test_few_samples(self):
        """12 個 PR：可以給中位數當參考，但不給最慢的 5%。"""
        r = FakeRepo("small")
        for k in range(12):
            t, n = day(20 + k * 5), k + 1
            r.pr(n, t, t + mins(60))
            r.run("pull_request", f"f{n}", f"h{n}", t, [("test", 0, 5)])
        m, _ = measured(r)
        self.assertEqual((m["資料等級"], m["等待時間中位數（秒）"], m["等待時間最慢 5%（秒）"]), ("初步觀察", 300, None))

    def test_nightly_failures_are_not_pr_failures(self):
        """每晚的排程測試 90 次失敗 45 次；PR 檢查 60 次只失敗 1 次。"""
        r = FakeRepo("nightly")
        for k in range(90):
            r.run("schedule", "main", f"n{k}", day(k, 18), [("nightly", 5, 60, "failure" if k % 2 else "success")], wf="Nightly")
        for k in range(60):
            t, n = day(1 + k * 1.4), k + 1
            r.pr(n, t, t + 3 * HOURS)
            r.run("pull_request", f"f{n}", f"h{n}", t, [("test", 5, 6, "failure" if k == 5 else "success")])
        m, _ = measured(r)
        self.assertEqual((m["PR 檢查失敗（%）"], m["排程檢查失敗（%）"], m["主線檢查失敗（%）"]), (1.7, 50, None))

    def test_draft_first(self):
        """先開草稿 5 天，標成可審查之後 2 小時合併。"""
        r = FakeRepo("draft")
        for k in range(20):
            t, n = day(1 + k * 4), k + 1
            r.pr(n, t, t + 122 * HOURS)
            r.event(n, "ready_for_review", t + 120 * HOURS)
            r.run("pull_request", f"f{n}", f"h{n}", t + 120 * HOURS, [("test", 5, 6)])
        m, text = measured(r)
        self.assertEqual((m["送審到合併中位數（分）"], m["最花時間的一段"]), (120, "草稿"))
        self.assertIn(f"| {named('草稿')} | 98% | 5.0 天 |", text)

    def test_back_to_draft(self):
        """送審後又退回草稿一天：那一天算草稿，不算別人沒審。"""
        r = FakeRepo("redraft")
        for k in range(20):
            t, n = day(1 + k * 4), k + 1
            r.pr(n, t, t + 30 * HOURS)
            r.event(n, "convert_to_draft", t + 1 * HOURS)
            r.event(n, "ready_for_review", t + 25 * HOURS)
            r.event(n, "reviewed", t + 27 * HOURS, "bob", state="approved")
        m, _ = measured(r)
        self.assertEqual((m["等第一次審查中位數（分）"], m["送審到合併中位數（分）"]), (180, 360))

    def test_outside_contributors_wait_for_approval(self):
        """外部貢獻者的 PR，維護者 9 小時後才按同意，檢查才開始跑（7 分鐘）。GitHub 可能沿用同一次執行，也可能另開一次。"""
        for same_run in (True, False):
            with self.subTest(same_run=same_run):
                r = FakeRepo("oss", private=False)
                for k in range(30):
                    t, n, who = day(1 + k * 2.8), k + 1, f"user{k}"
                    r.pr(n, t, t + 40 * HOURS, user=who, owner=who)
                    if same_run:
                        r.run("pull_request", f"f{n}", f"h{n}", t, [("test", 9 * 3600, 7)], owner=who)
                    else:
                        r.run("pull_request", f"f{n}", f"h{n}", t, [], conclusion="action_required", owner=who)
                        r.run("pull_request", f"f{n}", f"h{n}", t + 9 * HOURS, [("test", 0, 7)], owner=who)
                m, text = measured(r)
                self.assertEqual((m["等待時間中位數（秒）"], m["等核准跑檢查中位數（分）"]), (420, 540))
                self.assertEqual(m["排隊中位數（秒）"], 0)  # 等核准不是排隊
                self.assertIn(f"| {named('等核准跑檢查')} | 22% |", text)
                self.assertIn("外部", surveyed(r))

    def test_release_every_two_weeks(self):
        """PR 一小時合併，但每兩週才上線一次：合併後平均再等約一週。"""
        r = FakeRepo("release")
        for k in range(60):
            t, n = day(1 + k * 1.4), k + 1
            r.pr(n, t, t + mins(60))
            r.run("pull_request", f"f{n}", f"h{n}", t, [("test", 5, 6)])
        for k in range(6):
            r.run("push", "release", f"rel{k}", day(14 * (k + 1)), [("deploy", 5, 9)], wf="Deploy")
        m, text = measured(r)
        self.assertAlmostEqual(m["合併到上線中位數（小時）"], 7 * 24, delta=24)
        self.assertAlmostEqual(m["每週上線（次）"], .5, delta=.1)
        self.assertIn("Deploy", surveyed(r))

    def test_release_sources(self):
        """上線可以從部署紀錄、發布版本看出來；預覽環境不算。使用者也可以指定。"""
        def repo():
            r = FakeRepo("deployed")
            for k in range(30):
                t, n = day(1 + k * 2), k + 1
                r.pr(n, t, t + mins(60))
                r.deployments.append({"environment": "Preview", "created_at": iso(t + mins(5)), "production_environment": False, "transient_environment": True})
                r.deployments.append({"environment": "production", "created_at": iso(t + mins(180)), "production_environment": True, "transient_environment": False})
                r.releases.append({"tag_name": f"v{k}", "draft": False, "prerelease": False, "published_at": iso(t + mins(300))})
            return r
        self.assertEqual(measured(repo())[0]["合併到上線中位數（小時）"], 2)
        self.assertEqual(measured(repo(), "--deploy", "releases")[0]["合併到上線中位數（小時）"], 4)  # 核對不了的，照時間推算
        self.assertIsNone(measured(repo(), "--deploy", "none")[0]["合併到上線中位數（小時）"])
        locked = repo()
        locked.deny = {"^/deployments": NO_ACCESS}
        m, text = measured(locked)
        self.assertEqual(m["合併到上線中位數（小時）"], 4)
        self.assertIn("部署紀錄", section(text, "沒有讀到的資料"))

    def test_checks_run_on_push(self):
        """檢查只設定成「推送就跑」，沒有設定 PR 觸發：推送後 10 分鐘才開 PR，一樣要對得到。"""
        r = FakeRepo("pushci")
        for k in range(30):
            t, n = day(1 + k * 2.8), k + 1
            r.pr(n, t, t + 2 * HOURS)
            r.run("push", f"f{n}", f"h{n}", t - mins(10), [("test", 0, 4)])
            r.run("push", "main", f"m{n}", t + 2 * HOURS, [("test", 0, 4, "failure" if k < 3 else "success")])
        m, _ = measured(r)
        self.assertEqual((m["等待時間中位數（秒）"], m["通過的檢查（次）"]), (240, 30))
        self.assertEqual((m["PR 檢查失敗（%）"], m["主線檢查失敗（%）"]), (0, 10))

    def test_same_check_runs_twice(self):
        """推送和 PR 都會觸發同一個工作流程：同一個版本跑兩次。"""
        r = FakeRepo("twice")
        for k in range(20):
            t, n = day(1 + k * 2.8), k + 1
            r.pr(n, t, t + 2 * HOURS)
            r.run("push", f"f{n}", f"h{n}", t, [("test", 0, 4)])
            r.run("pull_request", f"f{n}", f"h{n}", t + mins(.5), [("test", 0, 4)])
        m, text = measured(r)
        self.assertEqual((m["等待時間中位數（秒）"], m["通過的檢查（次）"]), (240, 20))
        self.assertIn("| 同一個版本，因為推送和 PR 各跑了一次 | 20 | 50% |", text)

    def test_gate_job(self):
        """必要檢查只有一個 3 秒的「總關卡」，它要等其他工作都過。真正花時間的是 12 分鐘的 build。"""
        r = FakeRepo("gate")
        r.rules = [required("all-green")]
        for k in range(30):
            t, n = day(1 + k * 2.8), k + 1
            r.pr(n, t, t + 2 * HOURS)
            r.run("pull_request", f"f{n}", f"h{n}", t, [("lint", 5, 1), ("build", 5, 12), ("all-green", 5 + 12 * 60 + 4, .05)])
        m, text = measured(r)
        self.assertEqual((m["等待時間中位數（秒）"], m["決定等待時間的工作"]), (5 + 720 + 4 + 3, "build"))
        self.assertNotIn("不必等這些檢查通過，也能合併：", text)

    def test_review_rounds(self):
        """2 小時後審查要求修改，5 小時後改好推送，8 小時核准，9 小時合併。"""
        r = FakeRepo("rounds")
        for k in range(30):
            t, n = day(1 + k * 2.8), k + 1
            r.pr(n, t, t + 9 * HOURS)
            r.event(n, "reviewed", t + mins(5), "coderabbitai[bot]", state="commented")
            r.event(n, "reviewed", t + 1 * HOURS, "alice", state="commented")  # 自己留的不算
            r.event(n, "reviewed", t + 2 * HOURS, "bob", state="changes_requested")
            r.event(n, "reviewed", t + 8 * HOURS, "bob", state="approved")
            r.run("pull_request", f"f{n}", "old", t, [("test", 0, 6)])
            r.run("pull_request", f"f{n}", f"h{n}", t + 5 * HOURS, [("test", 0, 6)])
        m, text = measured(r)
        self.assertEqual((m["等第一次審查中位數（分）"], m["審查後來回修改中位數（分）"], m["等合併中位數（分）"]), (120, 360, 60))
        self.assertIn("AI 審查", surveyed(r))

    def test_one_person_without_review(self):
        """一個人的專案，沒有審查紀錄：不能說等審查 0 分鐘，要說沒有紀錄。"""
        r = FakeRepo("solo", files=["CLAUDE.md", "Demo.sln", "src/App.csproj"])
        for k in range(30):
            t, n = day(1 + k * 2.8), k + 1
            r.pr(n, t, t + mins(60), body="Generated with [Claude Code](https://claude.com)" if k < 20 else "")
            r.run("pull_request", f"f{n}", "old", t, [("test", 0, 6)])
            r.run("pull_request", f"f{n}", f"h{n}", t + mins(30), [("test", 0, 6)])
        m, text = measured(r)
        self.assertIsNone(m["等第一次審查中位數（分）"])
        self.assertIn("沒有審查紀錄", text)
        self.assertIn(f"| {named('修改中')} | 50% | 30 分 0 秒 |", text)
        told = surveyed(r)
        for word in ("1 個人", ".NET", "CLAUDE.md", "20 個"):
            self.assertIn(word, told)

    def test_ai_agents_are_not_upgrade_bots(self):
        """AI 代理開的 PR 要算進一般 PR：它和人寫的一樣要審、要合併。"""
        r = FakeRepo("agent")
        for k in range(20):
            t, n = day(1 + k * 2.8), k + 1
            r.pr(n, t, t + 4 * HOURS, user="copilot-swe-agent[bot]")
            r.event(n, "reviewed", t + 3 * HOURS, "alice", state="approved")
        m, _ = measured(r)
        self.assertEqual((m["合併的一般 PR（個）"], m["機器人 PR（個）"], m["等第一次審查中位數（分）"]), (20, 0, 180))
        self.assertEqual(measured(r, "--bot", "copilot-swe-agent[bot]")[0]["機器人 PR（個）"], 20)

    def test_no_pull_requests(self):
        """不走 PR，直接推到主線：看推送的檢查，並且講清楚。"""
        r = FakeRepo("direct")
        for k in range(30):
            r.run("push", "main", f"c{k}", day(1 + k * 2.8), [("test", 0, 5)])
            r.push(f"c{k}", day(1 + k * 2.8), user="alice" if k % 2 else "bob", message="Co-Authored-By: Codex <a@b.test>" if k < 9 else "改")
        m, text = measured(r)
        self.assertEqual((m["等待時間中位數（秒）"], m["合併的一般 PR（個）"]), (300, 0))
        told = surveyed(r)
        for words in ("沒有合併任何 PR", "主線有 30 個 commit，由 2 個人直接推上去", "至少 9 個 commit 看得出用了 AI", "檢查在推上主線之後才跑"):
            self.assertIn(words, told)

    def test_no_ci(self):
        """沒有任何自動檢查：這件事本身就是發現，流程照樣量。"""
        r = FakeRepo("noci")
        for k in range(25):
            t, n = day(1 + k * 2.8), k + 1
            r.pr(n, t, t + 6 * HOURS)
            r.event(n, "commented", t + 4 * HOURS, "bob")
        m, text = measured(r)
        self.assertEqual((m["通過的檢查（次）"], m["等第一次審查中位數（分）"]), (0, 240))
        self.assertIn("合併的一般 PR 25 個（夠用）、通過的檢查 0 次（不夠）", text)  # PR 的數字照樣可以用
        self.assertIn("沒有自動檢查", surveyed(r))


class MissingData(unittest.TestCase):
    def test_no_permission_degrades(self):
        """權限不夠：能量的照樣量，不能量的列出缺什麼、有什麼影響、怎麼補。"""
        r = FakeRepo("locked", deny={"^/actions": NO_ACCESS, "/(check-runs|statuses)$": NO_ACCESS, "^/deployments": NO_ACCESS})
        for k in range(30):
            t, n = day(1 + k * 2.8), k + 1
            r.pr(n, t, t + 6 * HOURS)
            r.event(n, "reviewed", t + 4 * HOURS, "bob", state="approved")
        m, text = measured(r)
        self.assertEqual((m["等第一次審查中位數（分）"], m["等待時間中位數（秒）"]), (240, None))
        self.assertNotIn("沒有 PR 檢查", text)  # 是讀不到，不是沒有
        self.assertNotIn("沒有自動檢查", surveyed(r))
        gaps = section(text, "沒有讀到的資料")
        for word in ("GitHub Actions", "別家服務", "部署紀錄", "沒有權限"):
            self.assertIn(word, gaps)

    def test_free_plan_is_not_a_gap(self):
        """方案本來就沒有這個功能，不算缺資料。"""
        r = FakeRepo("free", deny={"^/rules": PLAN})
        r.pr(1, day(80), day(81))
        self.assertNotIn("合併規則", measured(r)[1].split("怎麼算的")[0])

    def test_wrong_or_forked_repo(self):
        """這個 repo 是分支出來的副本，PR 都在原本的專案：要講出來。"""
        r = FakeRepo("copy", fork=True, parent={"full_name": "upstream/app"})
        self.assertIn("upstream/app", surveyed(r))


if __name__ == "__main__":
    unittest.main()
