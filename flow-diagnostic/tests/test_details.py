"""真實專案裡常見的細節：同一個檢查跑好幾次、設定檔撞名、推送很久才開 PR……每一項都曾經讓數字算錯，或很容易算錯。"""
import contextlib
import io
import re
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path
from unittest import mock

from fake_github import FakeRepo, day, iso, mins, required
from helper import figures, gh_api, measure, measured, named, project, run, surveyed, all_real, gates
import collect
from test_measure import by_hand
from test_projects import NO_ACCESS, section

HOURS = timedelta(hours=1)


def each(repo, count=30, open_for=120, **more):
    """平均開 count 個 PR，每個開 open_for 分鐘。逐一給（編號, 開的時間）。"""
    for k in range(count):
        t, n = day(1 + k * 85 / count), k + 1
        repo.pr(n, t, t + mins(open_for), **more)
        yield n, t


class Checks(unittest.TestCase):
    def test_job_allowed_to_fail(self):
        """實驗用的工作每次都失敗，但設定成失敗也沒關係，整次執行算成功：不能因此變成「沒有一次通過」。"""
        r = FakeRepo("allowed")
        for n, t in each(r):
            r.run("pull_request", f"f{n}", f"h{n}", t, [("test", 0, 6), ("next", 0, 8, "failure")], conclusion="success")
        m, _ = measured(r)
        self.assertEqual((m["通過的檢查（次）"], m["等待時間中位數（秒）"], m["PR 檢查失敗（%）"]), (30, 480, 0))

    def test_check_that_always_fails(self):
        """別家服務有一個 20 分鐘的檢查永遠是紅的，大家照樣合併：它沒有擋住誰。"""
        r = FakeRepo("alwaysred")
        for n, t in each(r):
            r.run("pull_request", f"f{n}", f"h{n}", t, [("test", 0, 6)])
            r.check(f"h{n}", "experimental", t, t + mins(20), "failure")
        m, text = measured(r)
        self.assertEqual((m["通過的檢查（次）"], m["等待時間中位數（秒）"]), (30, 360))
        self.assertIn("不必等這些檢查通過，也能合併：experimental（20 分 0 秒）", text)

    def test_rerun_until_green(self):
        """10 個 PR 第一次失敗，沒改程式，20 分鐘後重跑就過，過了才合併：是偶發失敗，不是沒過就合併。"""
        r = FakeRepo("rerun")
        for n, t in each(r):
            if n <= 10:
                r.run("pull_request", f"f{n}", f"h{n}", t, [("test", 0, 5, "failure", 1), ("test", 20 * 60, 5, "success", 2)], attempt=2, conclusion="success")
            else:
                r.run("pull_request", f"f{n}", f"h{n}", t, [("test", 0, 5)])
        m, text = measured(r)
        self.assertEqual((m["疑似偶發失敗（次）"], m["通過的檢查（次）"], m["等待時間中位數（秒）"]), (10, 20, 300))
        self.assertNotIn("還沒跑完或沒有通過", text)

    def test_status_reported_again(self):
        """授權確認這種檢查，每次有人留言就會再回報一次：看第一次通過的時間，也不算重跑。"""
        r = FakeRepo("cla")
        for n, t in each(r):
            r.run("pull_request", f"f{n}", f"h{n}", t, [("test", 0, 6)])
            r.status(f"h{n}", "license/cla", ("success", t + mins(.2)), ("success", t + mins(60)))
        m, _ = measured(r)
        self.assertEqual((m["通過的檢查（次）"], m["等待時間中位數（秒）"], m["疑似偶發失敗（次）"]), (30, 360, 0))

    def test_steps_survive_other_services(self):
        """有別家服務回報時，GitHub Actions 的排隊和步驟照樣要看得到，不然找不到能改的地方。"""
        r = FakeRepo("mixed")
        for n, t in each(r):
            r.run("pull_request", f"f{n}", f"h{n}", t, [("test", 12, 6)])
            r.status(f"h{n}", "codecov/patch", ("pending", t + mins(1)), ("success", t + mins(7)))
        m, text = measured(r)
        self.assertEqual((m["等待時間中位數（秒）"], m["排隊中位數（秒）"], m["決定等待時間的工作"]), (420, 12, "codecov/patch"))
        self.assertIn("| test | 30 | 12 秒 | 6 分 0 秒 |", text)

    def test_pr_opened_long_after_push(self):
        """推送時別家服務就跑完了（18 分鐘），5 個 PR 兩天後才開：那兩天不是在等檢查。"""
        r = FakeRepo("latepr")
        for n, t in each(r):
            pushed = t - timedelta(days=2) if n % 6 == 0 else t
            r.check(f"h{n}", "buildkite/all", pushed, pushed + mins(18))
            r.run("pull_request", f"f{n}", f"h{n}", t, [("label", 0, 2)], wf="Labeler")
        m, _ = measured(r)
        self.assertEqual((m["等待時間中位數（秒）"], m["等待時間最慢 5%（秒）"]), (1080, 1080))

    def test_final_status_only(self):
        """有些服務只在結束時回報一次，看不到開始：用推送的時間當開始，不能說等 0 秒。"""
        r = FakeRepo("finalonly")
        for n, t in each(r):
            r.status(f"h{n}", "jenkins", ("success", t + mins(25)))
        self.assertEqual(measured(r)[0]["等待時間中位數（秒）"], 25 * 60)

    def test_gate_job_waits_for_a_runner(self):
        """總關卡在 build 結束後才排隊，等機器等了 5 分鐘：花最久的仍然是 build。"""
        r = FakeRepo("slowgate")
        r.rules = [required("all-green")]
        for n, t in each(r):
            i = r.run("pull_request", f"f{n}", f"h{n}", t, [("build", 5, 12), ("all-green", 5 + 720 + 300, .05)])
            r.jobs[i][1]["created_at"] = iso(t + mins(12) + timedelta(seconds=6))
        m, _ = measured(r)
        self.assertEqual((m["決定等待時間的工作"], m["等待時間中位數（秒）"]), ("build", 1028))

    def test_most_people_merge_before_checks_finish(self):
        """檢查 10 分鐘，大家 3 分鐘就合併：等待時間照樣要有，而且要講出這件事。"""
        r = FakeRepo("early")
        for n, t in each(r, open_for=3):
            r.run("pull_request", f"f{n}", f"h{n}", t, [("test", 0, 10)])
        m, text = measured(r)
        self.assertEqual((m["等待時間中位數（秒）"], m["等待時間看哪些檢查"]), (600, "全部的檢查"))
        self.assertIn("多半在檢查通過之前就合併", text)
        self.assertIn("還沒跑完或沒有通過：30 個 PR", text)

    def test_unfinished_checks_are_read_again(self):
        """還在跑的檢查不能存起來重用，不然下一次看到的還是舊的。"""
        from collect import read_checks
        r, t = FakeRepo("running"), day(80)
        r.check("h1", "build", t, None)
        with tempfile.TemporaryDirectory() as raw, mock.patch.object(gh_api, "fetch", r.fetch):
            self.assertEqual(read_checks(r.name, "h1", gh_api.Raw(Path(raw)), gh_api.Gaps()), [])
            r.checks["h1"][0].update(completed_at=iso(t + mins(9)))
            self.assertEqual([c["secs"] for c in read_checks(r.name, "h1", gh_api.Raw(Path(raw)), gh_api.Gaps())], [540])


class Workflows(unittest.TestCase):
    def test_same_name_and_changing_names(self):
        """兩個設定檔都叫 CI；部署每次的名稱都不同：用檔案分辨，不是用名稱。"""
        r = FakeRepo("names")
        for n, t in each(r):
            r.run("pull_request", f"f{n}", f"h{n}", t, [("a", 0, 3)], path=".github/workflows/ci-a.yml")
            r.run("pull_request", f"f{n}", f"h{n}", t, [("b", 0, 9)], path=".github/workflows/ci-b.yml")
            r.run("workflow_dispatch", "main", f"m{n}", t + 5 * HOURS, [("go", 0, 1)], wf=f"Deploy v{n}", path=".github/workflows/deploy.yml")
        m, _ = measured(r)
        self.assertEqual((m["通過的檢查（次）"], m["等待時間中位數（秒）"], m["合併到上線中位數（小時）"]), (30, 540, 3))
        self.assertIn("`workflow:deploy.yml`", surveyed(r))

    def test_runs_after_the_pr_is_closed(self):
        """PR 關閉時才觸發的清理工作常常失敗：沒有人在等，不能算進 PR 檢查的失敗率。"""
        r = FakeRepo("cleanup")
        for n, t in each(r):
            r.run("pull_request", f"f{n}", f"h{n}", t, [("test", 0, 6)])
            r.run("pull_request", f"f{n}", f"h{n}", t + 2 * HOURS + timedelta(seconds=5), [("cleanup", 0, 1, "failure")], wf="Cleanup")
        m, text = measured(r)
        self.assertEqual((m["PR 檢查失敗（%）"], m["通過的檢查（次）"]), (0, 30))
        self.assertNotIn("對不到 PR", text)

    def test_nightly_broken_and_nobody_noticed(self):
        """排程測試從第 60 天起每晚失敗，到現在都沒有好。"""
        r = FakeRepo("rotten")
        for k in range(90):
            r.run("schedule", "main", f"n{k}", day(k, 18), [("nightly", 5, 60, "failure" if k >= 60 else "success")], wf="Nightly")
        _, text = measured(r)
        self.assertIn("到現在還沒恢復：排程的 Nightly（03/01 開始，已經失敗 30 次）", text)
        self.assertIn("只有排程或手動執行的檢查", text)

    def test_develop_is_the_main_line(self):
        """預設分支是 main，但平常合併到 develop：主線要看 develop。"""
        r = FakeRepo("gitflow")
        for n, t in each(r, base="develop"):
            r.run("pull_request", f"f{n}", f"h{n}", t, [("test", 0, 6)])
            r.run("push", "develop", f"m{n}", t + 2 * HOURS, [("test", 0, 6, "failure" if n <= 3 else "success")])
        m, text = measured(r)
        self.assertEqual((m["主線檢查失敗（%）"], m["PR 檢查失敗（%）"]), (10, 0))
        self.assertIn("| PR 合併之後，在 develop 又跑一次內容相同的檢查 | 30 | 50% |", text)
        self.assertIn("develop", surveyed(r))

    def test_queue_result_is_reused_on_main(self):
        """合併佇列測過的版本就是進主線的版本，主線又跑一次就是重複。"""
        r = FakeRepo("queued")
        for n, t in each(r, open_for=20):
            r.run("pull_request", f"f{n}", f"h{n}", t, [("lint", 0, 1)], wf="Lint")
            r.run("merge_group", f"gh-readonly-queue/main/pr-{n}-abc", f"m{n}", t + mins(7), [("full", 5, 12)])
            r.run("push", "main", f"m{n}", t + mins(20), [("full", 5, 12)])
        self.assertIn("| PR 合併之後，在 main 又跑一次內容相同的檢查 | 30 | 33% |", measured(r)[1])


class People(unittest.TestCase):
    def test_bots_that_look_like_people(self):
        """有些機器人用一般帳號：它們先留言，不能算「第一次有人審查」。"""
        r = FakeRepo("robots")
        for n, t in each(r, open_for=30 * 60):
            r.event(n, "commented", t + mins(1), "k8s-ci-robot")
            r.event(n, "commented", t + mins(7), "codecov-commenter")
            r.event(n, "reviewed", t + 20 * HOURS, "bob", state="approved")
        self.assertEqual(measured(r)[0]["等第一次審查中位數（分）"], 1200)
        self.assertIn("bob", surveyed(r))

    def test_ai_review_is_mentioned(self):
        """只有 AI 審查：不能算有人審，但也不能說完全沒有審。"""
        r = FakeRepo("aireview")
        for n, t in each(r):
            r.event(n, "reviewed", t + mins(4), "coderabbitai[bot]", state="commented")
        m, text = measured(r)
        self.assertIsNone(m["等第一次審查中位數（分）"])
        self.assertIn("30 個有 AI 審查", text)

    def test_members_who_use_forks(self):
        """自己人習慣從自己的副本開 PR：不是外部貢獻者。"""
        r = FakeRepo("forks")
        for n, t in each(r, owner="alice", role="MEMBER"):
            r.run("pull_request", f"f{n}", f"h{n}", t, [("test", 900, 6)], owner="alice")
        m, _ = measured(r)
        self.assertEqual((m["等核准跑檢查中位數（分）"], m["排隊中位數（秒）"]), (None, 900))
        self.assertNotIn("外部", surveyed(r))


class Period(unittest.TestCase):
    def test_pr_opened_before_the_period(self):
        """PR 在期間開始之前就開了：它的檢查不在執行清單裡，仍然要看得到通過了沒有。它開了多久，不算進這段期間的時間。"""
        r = FakeRepo("edge")
        for k in range(20):
            n, t = k + 1, day(50 + k * .4)
            r.pr(n, t, day(61 + k))
            r.run("pull_request", f"f{n}", f"h{n}", t, [("test", 0, 6)])
        m, text = measured(r, days="30")
        m = gates.settle(m, all_real(m))
        self.assertEqual((m["沒有獨立驗證的 PR（%）"], m["開出到合併中位數（分）"]), (0, None))
        self.assertIn("更早就打開的 PR，有 20 個在這段期間合併，時間都沒有算進來", text)

    def test_months_when_weeks_are_too_thin(self):
        """一週只有兩三次檢查的專案，每週一列全是空的：改成每月。"""
        r = FakeRepo("thin")
        for n, t in each(r):
            r.run("pull_request", f"f{n}", f"h{n}", t, [("test", 0, 6)])
        self.assertIn("| 2026-02 | ", measured(r)[1])

    def test_two_prs_share_a_version(self):
        """同一個版本開到兩個分支：讀同一份檢查，不能互相干擾。"""
        r = FakeRepo("shared")
        for n, t in each(r):
            r.pr(n + 100, t, t + mins(120), base="release", branch=f"f{n}", head=f"h{n}")
            r.run("pull_request", f"f{n}", f"h{n}", t, [("test", 0, 6)])
        self.assertEqual(measured(r)[0]["等待時間中位數（秒）"], 360)


class Wording(unittest.TestCase):
    def test_every_stage_is_explained(self):
        """表格裡出現的每一段，「怎麼算的」都要有說明。"""
        how = "".join(text for _, text in measure.DEFINITIONS)
        for stage in measure.STAGES:
            self.assertIn(f"「{figures.label(stage)}」（", how)

    def test_one_name_one_meaning(self):
        """「開出到合併」只算這段期間打開的 PR。每週的變化和分期比較看的是那時合併的 PR，算法不同，不能用同一個名稱，也要說明差在哪裡。"""
        r = FakeRepo("names")
        self.assertEqual(len(list(each(r, 40, 2))), 40)
        text = measured(r, "--split", "2026-02-15T00:00=後半")[1]
        for title in ("分期比較", "的變化"):
            part = text.split(title + "\n", 1)[1].split("\n## ", 1)[0]
            self.assertIn("合併的 PR 開了多久", part)
            self.assertNotIn("PR 從打開到合併的時間", part)
        self.assertIn("- **合併的 PR 開了多久**：", text)

    def test_only_what_is_needed_is_explained(self):
        """沒有 PR 是另外推上主線的，就不必解釋那是什麼。"""
        r = FakeRepo("plain")
        self.assertEqual(len(list(each(r, 30, 2))), 30)
        self.assertNotIn("**另外推上主線的 PR**", measured(r)[1])
        for n, p in r.prs.items():
            p["merged_at"] = p["merge_commit_sha"] = None
            r.push(f"c{n}", day(80), message=f"改 (#{n})")
        self.assertIn("- **另外推上主線的 PR**：", measured(r)[1])

    def test_manual_runs_are_not_called_checks(self):
        r = FakeRepo("manual")
        for k in range(6):
            r.run("workflow_dispatch", "main", f"d{k}", day(5 + k * 10), [("ship", 0, 5)], wf="Ship")
        text = measured(r)[1]
        self.assertIn("| 其他執行（手動、部署等） | 6 |", text)
        self.assertNotIn("其他檢查", text)

    def test_time_zones(self):
        """Windows 的 Python 可能沒有時區資料，要說得出該怎麼改。"""
        self.assertEqual(str(measure.zone("+08:00")), "UTC+08:00")
        with self.assertRaises(SystemExit) as stop:
            measure.zone("Asia/Nowhere")
        self.assertIn("改寫成 +08:00 這種格式", str(stop.exception))


class Survey(unittest.TestCase):
    def test_empty_repo(self):
        """剛建立、還沒有任何內容：GitHub 回 409，要說得出原因，不能當掉。"""
        empty = "gh: Git Repository is empty. (HTTP 409)"
        r = FakeRepo("empty", deny={"^/git/trees": empty, "^/commits": empty})
        told = surveyed(r)
        self.assertIn("**先確認**：這個 repo 還是空的，沒有東西可以診斷", told)
        self.assertNotIn("讀取權限", told)  # 不是權限的問題
        self.assertEqual(measured(r)[0]["資料等級"], "只看設定")

    def test_quiet_project(self):
        """這段時間沒有任何改動：不能推論成「不走 PR」。"""
        told = surveyed(FakeRepo("quiet"))
        self.assertIn("最近 90 天沒有合併任何 PR，主線也沒有 commit", told)
        self.assertIn("這段時間沒有改動，看不出來", told)
        self.assertNotIn("不走 PR", told)

    def test_many_workflows_per_push(self):
        """一次推送跑 6 個設定檔，算一次檢查。預估的等級要和真的量出來的一樣。"""
        r = FakeRepo("fan")
        for k in range(4):
            t, n = day(50 + k * 8), k + 1
            r.pr(n, t, t + timedelta(hours=2))
            for w in range(6):
                r.run("pull_request", f"b{n}", f"h{n}", t, [(f"job{w}", 0, 5)], wf=f"W{w}")
        self.assertIn("一般 PR 4 個、檢查約 4 次", surveyed(r))
        self.assertIn("**只看設定**", surveyed(r))
        self.assertEqual(measured(r)[0]["資料等級"], "只看設定")


class FromRealProjects(unittest.TestCase):
    """拿 8 個公開專案的檔案清單和 commit 訊息核對時，發現判斷錯的地方。"""

    def test_main_language(self):
        """主要用 Go 的專案，某個小資料夾有一個 package.json，不能看起來像 JavaScript 專案。沒有套件設定檔的語言也要看得出來。"""
        go, c = FakeRepo("go", files=("evals/package.json", "go.mod", "main.go")), FakeRepo("c", files=("Makefile", "a.c"))
        go.languages, c.languages = {"TypeScript": 20, "Go": 980}, {"Perl": 100, "C": 890, "Shell": 10}
        self.assertIn("**技術**：主要是 Go（98%）；另外看到 JavaScript／TypeScript\n", surveyed(go))
        self.assertIn("**技術**：主要是 C（89%）、Perl（10%）\n", surveyed(c))
        net = [f"src/{n}/{n}.csproj" for n in "ABC"] + ["src/A/Dockerfile", "src/B/Dockerfile", "src/A/package.json"]
        self.assertIn("**技術**：.NET、Docker、JavaScript／TypeScript\n", surveyed(FakeRepo("net", files=net)))  # 沒有語言比例時，多的排前面

    def test_visual_studio_solution_can_be_cpp(self):
        said = surveyed(FakeRepo("cpp", files=("PCbuild/pcbuild.sln", "PCbuild/ssl.vcxproj")))
        self.assertIn("**技術**：C／C++\n", said)

    def test_azure_settings_in_a_folder(self):
        for file in (".azure-pipelines/ci.yml", ".azure/pipelines/ci.yml", "azure-pipelines.yml"):
            self.assertIn("有 Azure Pipelines 的設定檔", surveyed(FakeRepo("azure", files=(file,))), file)

    def test_several_pr_templates(self):
        self.assertIn(".github/PULL_REQUEST_TEMPLATE/bug.md", surveyed(FakeRepo("forms", files=(".github/PULL_REQUEST_TEMPLATE/bug.md",))))

    def test_ways_to_say_ai_helped(self):
        for line in ("Co-Authored-By: Claude Opus 4 (1M context) <noreply@anthropic.com>", "Co-authored-by: Claude <noreply@anthropic.com>", "Co-authored-by: claude[bot] <1+claude[bot]@users.noreply.github.com>",
                     "Co-authored-by: Anthropic Claude <claude@anthropic.com>", "Co-authored-by: Copilot App <1+Copilot@users.noreply.github.com>", "Co-authored-by: copilot-swe-agent[bot] <1+x@users.noreply.github.com>",
                     "Co-authored-by: Cursor Agent <1+cursoragent@users.noreply.github.com>", "Co-authored-by: Devin AI <1+devin-ai-integration[bot]@users.noreply.github.com>", "Co-authored-by: google-labs-jules[bot] <1+x@users.noreply.github.com>",
                     "Assisted-by: Claude Code (Claude Opus 4)", "Assisted-by: OpenAI Codex", "Assisted-by: ChatGPT", "Assisted-by: Antigravity (Gemini)", "Assisted-by: LLM", "Assisted-by: OpenCode (GLM 4.6)", "Assisted-by: a closed-source coding agent", "Co-authored-by: Grok Build <noreply@x.ai>", "Co-authored-by: Claude <1+claude@users.noreply.github.com>", "Generated-by: ChatGPT 5", "Co-authored-by: devin-ai-integration[bot] <1+x@users.noreply.github.com>",
                     "The tests were written with the help of AI, and I reviewed them.", "Built by me with the assistance of Claude Code.", "Developed with AI assistance and reviewed by me.", "Generated with [Claude Code](https://claude.com/claude-code)",
                     "Claude-Session: https://claude.ai/code/session_x"):
            self.assertTrue(collect.AI_TEXT.search("改\n\n" + line + "\nSigned-off-by: a <a@b.test>"), line)

    def test_people_are_not_ai(self):
        """Claude、Jules、Devin、Ai 也是人名；在 AI 公司上班的也是人。"""
        for line in ("Co-authored-by: Claude Martin <claude.martin@b.test>", "Co-authored-by: Jules Petit <jules@b.test>", "Co-authored-by: Devin Smith <devin@b.test>", "Co-authored-by: Ai Nakamura <ai@b.test>",
                     "Co-authored-by: Jane Doe <jane@openai.com>", "Co-authored-by: John Roe <john@anthropic.com>", "Co-authored-by: Ann Lee <ann@startup.ai>", "Assisted-by: Jane Doe <jane@corp.test>", "Assisted-by:", "Reviewed-by: Copilot fans", "fix(copilot): replace windows with win32",
                     "Written without the help of AI.", "Adds AI assistance to the editor.", "Fixed with the help of Claude Martin.", "Reads rows with the help of a cursor."):
            self.assertIsNone(collect.AI_TEXT.search("改\n\n" + line), line)

    def test_branches_opened_by_ai(self):
        """AI 開的分支都用斜線。減號的多半是在做那個功能，例如 cursor-pagination；Devin 自己的分支也可能叫 devin/xxx。"""
        for branch, login, ai in (("codex/fix-login", "alice", True), ("claude/fix-login", "alice", True), ("cursor-pagination", "alice", False),
                                  ("copilot-setup", "alice", False), ("devin/login-page", "devin-smith", False), ("jules/x", "Jules99", False)):
            self.assertEqual(bool(collect.ai_branch(branch, login)), ai, branch)

    def test_which_ai(self):
        """同一家的產品算同一個 AI；看不出是哪一家的就叫「AI」。"""
        for line, names in (("Co-Authored-By: Claude Opus <noreply@anthropic.com>", ["claude"]), ("Assisted-by: Codex (GPT-5)", ["openai"]), ("Co-authored-by: google-labs-jules[bot] <1+x@users.noreply.github.com>", ["google"]),
                            ("Assisted-by: Claude Code\nCo-authored-by: Copilot <1+x@users.noreply.github.com>", ["claude", "copilot"]), ("Assisted-by: a closed-source coding agent", ["AI"]), ("改", [])):
            self.assertEqual(collect.signed_by_ai("改\n\n" + line), names, line)

    def test_automatic_accounts(self):
        """帳號型別是一般使用者、名稱看得出是自動程式的，算機器人。只是名字剛好有 bot 的人不能算。"""
        for login, kind in (("engine-flutter-autoroll", "機器人"), ("skia-autoroller", "機器人"), ("flutteractionsbot", "機器人"), ("BrewTestBot", "機器人"), ("pytorchupdatebot", "機器人"), ("k8s-ci-robot", "機器人"),
                            ("botantony", "人"), ("zaniebot", "人"), ("bot-digital-customer-success", "人"), ("abbot", "人"), ("carol", "人")):
            self.assertEqual(collect.who({"login": login, "type": "User"}), kind, login)

    def test_files_in_other_places(self):
        """給 AI 的說明、審查負責人和檢查的設定，不一定放在最常見的位置。"""
        files = (".github/agents/triage.md", ".github/instructions/a.instructions.md", ".github/instructions/b.instructions.md", ".agent/rules/x.md", ".gemini/config.yaml", "skills/dev/SKILL.md", "skills/ops/SKILL.md")
        for file, shown in zip(files, (".github/agents/", ".github/instructions/", ".github/instructions/", ".agent/", ".gemini/", "skills/", "skills/")):
            self.assertRegex(surveyed(FakeRepo("ai-files", files=(file, "a.py"))), rf"\*\*AI\*\*：有 {re.escape(shown)}(；|\n)", file)
        self.assertIn("沒有看到給 AI 的說明檔", surveyed(FakeRepo("product", files=("src/skills/list.py", "agents/run.py"))))
        self.assertIn("**協作規則**：OWNERS（3 個資料夾各有自己的審查負責人）", surveyed(FakeRepo("owners", files=("OWNERS", "pkg/a/OWNERS", "pkg/b/OWNERS"))))
        self.assertIn("沒有 CONTRIBUTING", surveyed(FakeRepo("vendored", files=("deps/v8/OWNERS",))))  # 別人的程式碼帶進來的
        for file, tool in ((".ci.yaml", "LUCI"), ("build/azure-pipelines/product-build.yml", "Azure Pipelines"), ("eng/pipelines/ci.yml", "Azure Pipelines")):
            self.assertIn(f"有 {tool} 的設定檔", surveyed(FakeRepo("ci", files=(file,))), file)

    def test_copied_from_somewhere_else(self):
        """主線的 commit 大多有匯出的記號：寫程式和審查可能在別的地方，這裡的時間不代表真正的開發時間。只有幾個的不算。"""
        for mark in ("GitOrigin-RevId: abc", "PiperOrigin-RevId: 123", "fbshipit-source-id: abc"):
            for marked, warned in ((20, True), (10, False)):
                r = FakeRepo("copied")
                for n, t in each(r, 30, 3):
                    if n <= marked:
                        r.push(f"m{n}", t + mins(3), message=f"改 (#{n})\n\n{mark}")
                for text in (surveyed(r), measured(r)[1]):
                    self.assertEqual("從別的地方（例如公司內部的程式庫）匯出來的" in text, warned, (mark, marked))

    def test_hints_in_pr_template_are_not_ai(self):
        """範本裡的提示（看不見的註解、沒有勾的選項）會出現在每一個 PR，不能因此算成用了 AI。"""
        for body, ai in (("改\n<!-- 用了 AI 請寫\nCo-authored-by: Claude Code -->", False), ("改\r\n- [ ] Written with the help of AI\r\n- [x] 測過", False), ("改\n- [x] Written with the help of AI", True)):
            r = FakeRepo("hint")
            for n, _ in each(r, 6, body=body):
                pass
            self.assertIn("至少 6 個看得出用了 AI" if ai else "看不出有沒有用 AI", surveyed(r), body)

    def test_preparing_a_release_is_not_a_release(self):
        for name, live in (("Prepare Release", False), ("prepare release pr", False), ("Release Drafter", False), ("Deploy docs", False), ("Post-release version bump", False), ("Prerelease", False), ("Publish Package", True), ("Deployment", True), ("deploy", True)):
            r = FakeRepo("ship")
            r.run("push", "main", "s1", day(50), [("go", 5, 1)], wf=name)
            self.assertEqual(f"看起來是 `workflow:{name}`" in surveyed(r), live, name)

    def test_what_counts_as_documents(self):
        for path, doc in (("README.md", True), ("docs/conf.py", True), ("Doc/conf.py", True), ("doc/src/sgml/ref.sgml", True), ("packages/a/docs/flow.png", True), ("changelog/1.bugfix.rst", True), (".github/CODEOWNERS", True), ("LICENSE.txt", True),
                          ("internal/docs/man.go", False), ("src/app/docs/page.tsx", False), ("src/plugins/license.ts", False), ("testing/requirements.txt", False), (".github/workflows/ci.yml", False)):
            self.assertEqual(bool(re.search(measure.DOCS, path)), doc, path)

    def written_in_documents(self, share, count=30):
        """每個 PR 有一次檢查。前面 share 個只改文件，後面的改程式。"""
        r = FakeRepo("handbook")
        for n, t in each(r, count):
            r.prs[n]["title"], r.changed[n] = "改", [f"content/{n}.md" if n <= share else f"src/{n}.py"]
            r.run("pull_request", f"f{n}", f"h{n}", t, [("build", 0, 9)])
        return r

    def test_documents_are_the_product(self):
        """30 個 PR 裡 16 個只改文件：這個專案的內容就是文件，它們的檢查不是可以省的，合併前也一樣要看有沒有人確認過。"""
        m, text = measured(self.written_in_documents(16))
        self.assertIsNone(m["只改文件的 PR 占執行次數（%）"])
        self.assertNotIn("| 只改文件的 PR |", text)
        self.assertIn("有改程式或文件的 PR 有 30 個", text)
        self.assertIn("30 個 PR 裡有 16 個只改文件，所以把文件當成主要內容", text)

    def test_documents_are_not_the_product(self):
        """剛好一半、PR 太少、或使用者自己說哪些是文件，都照平常的算。"""
        for repo, options in ((self.written_in_documents(15), ()), (self.written_in_documents(18, count=19), ()), (self.written_in_documents(16), ("--docs", r"\.md$"))):
            m, text = measured(repo, *options)
            self.assertNotIn("把文件當成主要內容", text)
            self.assertIn("| 只改文件的 PR |", text)

    def test_labeler_does_not_need_approval(self):
        """外部貢獻者的 PR：貼標籤的流程馬上就跑，真正的檢查等 100 分鐘才核准。不能因此看不出在等核准。"""
        r = FakeRepo("label")
        for n, t in each(r, open_for=300, user="guest", owner="guest"):
            r.run("pull_request_target", f"f{n}", f"h{n}", t, [("label", 5, .1)], wf="Labeler", owner="guest")
            r.run("pull_request", f"f{n}", f"h{n}", t, [("test", 6000, 8)], owner="guest")
        m, _ = measured(r)
        self.assertEqual((m["等核准跑檢查中位數（分）"], m["等待時間中位數（秒）"]), (100, 480))

    def test_history_in_one_day(self):
        """整批匯入的紀錄，時間不代表平常的步調，要先問。"""
        r = FakeRepo("import")
        for n in range(1, 13):
            r.pr(n, day(40, n / 4), day(40, n / 4 + .1))
        self.assertIn("12 個 PR 裡有 12 個在 2026-02-09 同一天合併", surveyed(r))
        usual = FakeRepo("usual")
        for n, _ in each(usual, 12):
            pass
        self.assertNotIn("同一天合併", surveyed(usual))

    def test_names_that_look_like_bots(self):
        """zaniebot 這種一般帳號看不出是不是機器人（它其實是人），列出來讓使用者說。"""
        r = FakeRepo("bots")
        for n, _ in each(r, 6, user="zaniebot"):
            pass
        self.assertIn("zaniebot（6 個）看起來像機器人，先算成一般 PR", surveyed(r))
        self.assertNotIn("看起來像機器人", surveyed(r, "--bot", "zaniebot"))


class BigProjects(unittest.TestCase):
    """90 天合併 600 個 PR，每個推送 3 次，每次跑 4 個設定檔，共 7,200 次執行。GitHub 一小時最多給 5,000 次查詢，不能全部用掉。"""

    def project(self, slow_after=90, held=0, again=0, outside=False):
        """每個設定檔跑 6 分鐘，第 slow_after 天之後變成 10 分鐘。每 again 個 PR 有一個，最後一次推送要重跑才通過。"""
        r = FakeRepo("big")
        for n in range(1, 601):
            d = 1 + n * 88 / 600
            t, owner = day(d), f"u{n}" if outside else "acme"
            r.pr(n, t, t + mins(900), user=f"u{n}", owner=owner)
            for k in range(3):
                for wf in ("ci", "lint", "docs", "e2e"):
                    length, twice = 10 if d > slow_after else 6, again and n % again == 0 and k == 2 and wf == "e2e"
                    jobs = [(wf, held * 60, length, "failure", 1), (wf, held * 60 + 1200, length, "success", 2)] if twice else [(wf, held * 60, length)]
                    r.run("pull_request", f"f{n}", f"h{n}" if k == 2 else f"h{n}v{k}", t + mins(200 * k), jobs, wf=wf, owner=owner, conclusion="success", attempt=2 if twice else 1)
        return r

    def test_leaves_quota_for_others(self):
        r = self.project()
        m, _ = measured(r)
        self.assertLess(len(r.asked), 2600)
        self.assertEqual((m["資料等級"], m["等待時間中位數（秒）"]), ("完整診斷", 360))

    def test_now_means_the_latest(self):
        """最後 6 天檢查變慢了，「現在的等待時間」要看得出來。"""
        m, text = measured(self.project(slow_after=84))
        self.assertEqual(m["等待時間中位數（秒）"], 600)
        self.assertIn("| 6 分 0 秒 |", text)  # 之前的週或月，還是 6 分鐘

    def test_flaky_is_estimated_from_what_was_read(self):
        """300 次重跑只讀一部分，次數要推算回來；也不能因為特別去讀重跑的，讓工作的失敗率看起來更高。"""
        m, text = measured(self.project(again=2))
        self.assertAlmostEqual(m["疑似偶發失敗（次）"], 300, delta=15)
        row = next(line for line in section(text, "失敗與偶發失敗").split("\n") if line.startswith("| e2e |"))
        rate = int(row.split("|")[4].strip().rstrip("%"))  # 每個 PR 三次推送、每兩個 PR 重跑一次：每 7 次執行失敗 1 次
        self.assertAlmostEqual(rate, 14, delta=5)

    def test_waiting_for_approval(self):
        """外部貢獻者的 PR 等 100 分鐘才核准。沒有讀到執行細節的，也要量得到。"""
        _, text = measured(self.project(held=100, outside=True))
        row = next(line for line in section(text, "一個 PR 的時間花在哪裡").split("\n") if line.startswith(f"| {named('等核准跑檢查')} |"))
        self.assertEqual([x.strip() for x in row.split("|")][3:6], ["1.7 小時", "1.7 小時", "200"])


class Choices(unittest.TestCase):
    def test_unknown_deploy_source(self):
        """使用者打錯來源的名稱：直接講看得到哪些，不能當成沒有上線。"""
        r = FakeRepo("typo")
        for n, t in each(r):
            r.run("push", "main", f"m{n}", t + 3 * HOURS, [("go", 0, 1)], wf="Deploy")
        with self.assertRaises(SystemExit) as stop, contextlib.redirect_stderr(io.StringIO()):
            measured(r, "--deploy", "workflow:Ship")
        self.assertIn("workflow:Deploy", str(stop.exception))

    def test_no_access_to_pull_requests(self):
        """讀不到 PR 清單：檢查的時間照樣量，不能說沒有 PR。"""
        r = FakeRepo("nopulls", deny={"^/pulls": NO_ACCESS})
        for n, t in each(r):
            r.run("pull_request", f"f{n}", f"h{n}", t, [("test", 0, 6)])
        m, text = measured(r)
        self.assertEqual(m["等待時間中位數（秒）"], 360)
        self.assertIn("PR 清單", section(text, "沒有讀到的資料"))
        self.assertNotIn("沒有合併任何 PR", surveyed(r))


class OneFolderPerProject(unittest.TestCase):
    def test_other_project_in_the_same_folder(self):
        """同一個資料夾先後看兩個專案，會混到別人的資料，所以不給用。同一個專案可以接著用。"""
        with tempfile.TemporaryDirectory() as out:
            for program in (project, measure, project):
                run(program, by_hand(), "--out", out)
            for program in (project, measure):
                with self.assertRaises(SystemExit) as stop:
                    run(program, FakeRepo("other"), "--out", out)
                self.assertIn("acme/multi 的資料", str(stop.exception))


if __name__ == "__main__":
    unittest.main()
