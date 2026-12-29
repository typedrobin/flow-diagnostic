"""PR 怎麼進主線。有些專案不按合併按鈕，由機器人或人把改動推上主線，GitHub 只會顯示「關閉」。這些要算成合併，真的放棄的不能算。預期值是用紙筆算的。"""
import json
import unittest
from datetime import timedelta
from unittest import mock

from fake_github import FakeRepo, day, iso, mins
from helper import asked, compared, kept, measure, measured, surveyed, gates
from test_compare import row
from test_details import each
from test_ready import GOAL, last, verdict

URL = "https://github.com/acme/{name}/pull/{n}"
MARKS = {  # {在哪裡看到的: 推上主線的 commit 怎麼寫}
    "Node.js": "改\n\nPR-URL: " + URL + "\nReviewed-By: Rita <r@x.test>", "PyTorch": "改\n\nPull Request resolved: " + URL + "\nApproved by: https://github.com/rita", "Angular": "改\n\nPR Close #{n}",
    "Go": "改\n\nGitHub-Last-Rev: abc\nGitHub-Pull-Request: acme/{name}#{n}", "Copybara": "改\n\nCOPYBARA_INTEGRATE_REVIEW=" + URL + " from fan:x abc\nPiperOrigin-RevId: 1", "標題": "改 (#{n})", "Spark": "改\n\nCloses #{n} from fan/x.",
}


def landed(name, marks, count=40, bot="land-bot", **more):
    """每兩天開一個 PR：2 小時後審查，10 小時後由機器人推上主線，GitHub 只顯示關閉。marks 輪流使用。"""
    r = FakeRepo(name)
    for n in range(1, count + 1):
        t = day(n * 2)
        r.pr(n, t, closed=t + mins(600) + mins(1), changed=[f"src/{n}.py"], **more)
        r.run("pull_request", f"f{n}", f"h{n}", t, [("test", 0, 20)])
        r.event(n, "reviewed", t + mins(120), "rita", state="approved")
        r.event(n, "closed", t + mins(601), bot)
        r.push(f"c{n}", t + mins(600), message=marks[n % len(marks)].format(name=name, n=n))
    return r


class Landed(unittest.TestCase):
    def test_everything_is_pushed_by_a_bot(self):
        """40 個 PR 都是推上主線的，寫法有七種。開出到合併 10 小時：等第一次審查 2 小時，剩下 8 小時等合併。"""
        r = landed("landed", list(MARKS.values()))
        m, text = measured(r)
        self.assertEqual((m["資料等級"], m["合併的一般 PR（個）"], m["開出到合併中位數（分）"], m["等第一次審查中位數（分）"], m["等合併中位數（分）"]), ("完整診斷", 40, 600, 120, 480))
        self.assertEqual(m["不是按合併按鈕的 PR（個）"], 40)
        self.assertIn("40 個 PR 在 GitHub 上顯示「關閉」，其實改動已經推上主線，所以算成合併", text)
        said = surveyed(r)
        self.assertIn("合併 40 個 PR", said)
        self.assertIn("40 個在 GitHub 上顯示「關閉」，其實改動已經推上主線", said)
        self.assertNotIn("沒有合併任何 PR", said)

    def test_every_way_of_writing(self):
        for where, mark in MARKS.items():
            self.assertEqual(measured(landed("landed", [mark], count=6))[0]["合併的一般 PR（個）"], 6, where)

    def test_time_is_when_it_reached_main(self):
        """先推上主線、過三天才想到要關 PR：合併的時間看推上去的那一刻，不是關閉的時間。"""
        r = landed("late", [MARKS["Node.js"]])
        for n, p in r.prs.items():
            p["closed_at"] = p["updated_at"] = iso(day(n * 2) + timedelta(days=3))
        self.assertEqual(measured(r)[0]["開出到合併中位數（分）"], 600)

    def test_landed_twice(self):
        """推上去、被撤回、改好再推一次：算最後那一次。撤回的那個 commit 標題裡也有編號，但它不是這個 PR。"""
        r = FakeRepo("again")
        for n in range(1, 11):
            t = day(n * 5)
            r.pr(n, t, closed=t + mins(3000))
            r.push(f"a{n}", t + mins(600), message=f"改 (#{n})")
            r.push(f"b{n}", t + mins(900), message=f'Revert "改 (#{n})"\n\nThis reverts commit a{n}.')
            r.push(f"c{n}", t + mins(3000), message=f"改 (#{n})")
        m, _ = measured(r)
        self.assertEqual((m["合併的一般 PR（個）"], m["開出到合併中位數（分）"]), (10, 3000))

    def test_stacked_pull_requests(self):
        """一個疊一個的 PR，目標不是主線，而是工具自己開的分支。推上主線一樣算合併。"""
        r = landed("stacked", [MARKS["PyTorch"]], base="gh/alice/1/base")
        m, _ = measured(r)
        self.assertEqual(m["合併的一般 PR（個）"], 40)

    def test_given_up(self):
        """真的放棄的不能算成合併：沒有人提到它；是別的 PR 取代它；commit 說的是別的 repo；commit 比 PR 還早；或是還開著。"""
        r = FakeRepo("given-up")
        for n in range(1, 21):
            r.pr(n, day(n * 3), day(n * 3, 8))
        r.pr(101, day(10), closed=day(12))
        r.pr(102, day(10), closed=day(12))
        r.pr(103, day(10), closed=day(12))
        r.pr(104, day(10), closed=day(12))
        r.pr(105, day(10))
        r.pr(106, day(10), closed=day(40))
        r.push("m4", day(12, 8), message="重寫一次 (#4)\n\nCloses #102")  # #4 是按按鈕合併的，它取代了 #102
        r.push("x1", day(12), message="改\n\nPR-URL: https://github.com/other/thing/pull/103")
        r.push("x2", day(9), message="改 (#104)")
        r.push("x3", day(12), message="改 (#105)")
        r.push("x4", day(20), message="改\n\nCloses #106")  # 提到之後 20 天才關，不是這個 commit 關的
        r.push("x5", day(21), message="改\n\nFixes #7777")
        m, text = measured(r)
        self.assertEqual((m["合併的一般 PR（個）"], m["不是按合併按鈕的 PR（個）"]), (20, 0))
        self.assertNotIn("其實改動已經推上主線", text)

    def test_cannot_tell(self):
        """很多 PR 只顯示關閉，主線上又有很多看不出是哪個 PR 的 commit：可能有漏掉的，要請使用者確認，不能當成都放棄了。"""
        r = FakeRepo("unclear")
        for n in range(1, 41):
            t = day(n * 2)
            r.pr(n, t, t + mins(300) if n <= 10 else None, closed=None if n <= 10 else t + mins(300))
            if n > 10:
                r.push(f"c{n}", t + mins(299), message="Fixed #35001 -- 改")  # 編號是別套系統的票
        expected = "30 個 PR 在 GitHub 上顯示「關閉、沒有合併」，同一段時間主線又有 30 個 commit 看不出是哪個 PR 的"
        self.assertIn(expected, measured(r)[1])
        self.assertIn(expected, surveyed(r))
        r.commits = []  # 主線上沒有別的 commit，就是真的放棄了
        self.assertNotIn("看不出是哪個 PR 的", measured(r)[1] + surveyed(r))

    def test_only_the_newest_part_is_read(self):
        """主線的 commit 太多，只讀得到最近 20 個（第 42 到 80 天）：更早關閉的不知道有沒有進主線，不能當成放棄，所以期間從讀得到的地方算起。"""
        r = landed("huge", [MARKS["Node.js"]])
        with mock.patch.object(measure, "MOST_COMMITS", 20):
            m, text = measured(r)
        self.assertEqual((m["合併的一般 PR（個）"], m["from"][:10]), (20, iso(day(42))[:10]))
        self.assertIn("只看最近 48 天", text)

    def test_cannot_read_commits(self):
        r = landed("hidden", [MARKS["Node.js"]])
        r.deny = {"/commits$": "gh: Resource not accessible by integration (HTTP 403)"}
        m, text = measured(r)
        self.assertEqual((m["合併的一般 PR（個）"], m["不是按合併按鈕的 PR（個）"]), (0, None))
        self.assertIn("| 主線的 commit | 沒有權限 |", text)

    def test_what_is_kept(self):
        """原始資料只留編號、時間、帳號和幾個記號，不留 commit 的內文和信箱。沒有網路也能重算出一樣的數字。"""
        r = landed("kept", [MARKS["Node.js"].replace("改\n", "客戶的機密\n")])
        saved = kept(r)
        text = json.dumps(saved, ensure_ascii=False)
        self.assertNotIn("機密", text)
        self.assertNotIn("@", text)
        self.assertEqual(measured(r, replay=saved, fetch=lambda path: self.fail("不應該連網路"))[0], measured(r)[0])


class OtherQueues(unittest.TestCase):
    """別家工具的合併佇列：核准之後，程式把 PR 和主線併在一起，推到自己的分支測過，才放上主線。這段時間在等機器，不是在等人。"""

    def repo(self, name, enter, count=30, sha=lambda n: f"q{n}", approved=120, merged=320):
        """每個 PR 2 小時後核准，320 分鐘後進主線。enter(repo, 編號, 開 PR 的時間) 造出佇列裡的檢查。"""
        r = FakeRepo(name)
        for n in range(1, count + 1):
            t = day(n * 2)
            r.pr(n, t, t + mins(merged), changed=[f"src/{n}.py"])
            r.prs[n]["merge_commit_sha"] = sha(n)
            r.run("pull_request", f"f{n}", f"h{n}", t, [("test", 0, 20)])
            r.event(n, "reviewed", t + mins(approved), "rita", state="approved")
            enter(r, n, t)
        return r

    def waits(self, r, *expected):
        m, text = measured(r)
        self.assertEqual((m["等合併中位數（分）"], m["合併佇列中位數（分）"]), expected)
        return m, text

    def test_tested_version_becomes_main(self):
        """像 Rust：測過的那個版本直接變成主線，分支名稱看不出是哪個 PR。核准後 6 分鐘開始測，等合併 6 分鐘，佇列 194 分鐘。
        同一個分支上失敗的那次也是佇列的檢查；人自己試跑的分支（try）沒有進主線，不是。"""
        def enter(r, n, t):
            r.run("push", "automation/bors/auto", f"q{n}", t + mins(126), [("full", 0, 190)])
            r.run("push", "automation/bors/try", f"t{n}", t + mins(30), [("full", 0, 30)])
        r = self.repo("bors", enter)
        r.run("push", "automation/bors/auto", "bad", day(3, 9), [("full", 0, 30, "failure")])
        _, text = self.waits(r, 6, 194)
        self.assertIn("| 合併佇列檢查 | 31 | 1 |", text)
        self.assertIn("| 其他執行（手動、部署等） | 30 | 0 |", text)
        self.assertIn("用合併佇列（分支 `automation/bors/auto`）", surveyed(r))

    def test_several_at_once(self):
        """三個 PR 一起測、一起進主線：只有最後一個的版本對得上，另外兩個同時合併，也算在佇列裡等。"""
        def enter(r, n, t):
            first = day((n - 1) // 3 * 6 + 6)
            r.prs[n].update({"merged_at": iso(first + mins(320)), "closed_at": iso(first + mins(320)), "updated_at": iso(first + mins(320)), "created_at": iso(first)})
            r.runs[-1]["created_at"] = iso(first)
            r.events[n][-1]["submitted_at"] = iso(first + mins(120))
            if n % 3 == 0:
                r.run("push", "staging", f"q{n}", first + mins(126), [("full", 0, 190)])
        self.waits(self.repo("rollup", enter), 6, 194)

    def test_number_in_the_branch(self):
        """像 Trunk：分支名稱裡有 PR 的編號，測的版本不會直接變成主線。"""
        enter = lambda r, n, t: r.run("push", f"trunk-merge/pr-{n}/0a1b2c3d", f"z{n}", t + mins(150), [("full", 0, 160)])
        self.waits(self.repo("trunk", enter, sha=lambda n: f"m{n}"), 30, 170)

    def test_draft_opened_by_the_queue(self):
        """像 Mergify：佇列自己開一個草稿 PR 來測，標題寫著在測哪幾個。那個草稿不是真的 PR，檢查也不能算成 PR 的檢查。"""
        def enter(r, n, t):
            if n % 2 == 0:
                begun = t + mins(140)
                r.prs[n - 1].update({k: iso(t + mins(320)) for k in ("merged_at", "closed_at", "updated_at")})
                r.pr(500 + n, begun, closed=t + mins(320), user="mergify[bot]", branch=f"mergify/merge-queue/{n}", title=f"merge queue: checking main (abc123) and [#{n - 1} + #{n}] together")
                r.run("pull_request", f"mergify/merge-queue/{n}", f"h{500 + n}", begun, [("test", 0, 170)])
        r = self.repo("mergify", enter, sha=lambda n: f"m{n}")
        m, _ = measured(r)
        self.assertEqual((m["合併佇列中位數（分）"], m["PR 檢查（次）"], m["等待時間中位數（秒）"]), (180, 30, 1200))

    def test_people_are_not_machines(self):
        """像 PyTorch：貼標籤就會先跑一次完整的檢查，這時候還沒有人核准。等核准的時間是在等人，不能算成在等機器。"""
        early = lambda r, n, t: r.run("push", f"ciflow/trunk/{n}", f"h{n}", t + mins(5), [("full", 0, 60)])
        self.waits(self.repo("early", early, sha=lambda n: f"m{n}"), 200, None)
        late = lambda r, n, t: (early(r, n, t), r.run("push", f"ciflow/trunk/{n}", f"h{n}", t + mins(130), [("full", 0, 180)]))
        self.waits(self.repo("late", late, sha=lambda n: f"m{n}"), 10, 190)

    def test_not_a_queue(self):
        """合併之後才從主線切出去的發布分支，版本和主線一樣，但不是佇列。人開的 PR，分支叫 merge-queue 也不是。"""
        def enter(r, n, t):
            r.run("push", f"release/{n}", f"q{n}", t + mins(330), [("package", 0, 10)])
            r.prs[n]["head"]["ref"] = f"merge-queue/pr-{n}"
            r.runs[-2]["head_branch"] = f"merge-queue/pr-{n}"
        m, text = self.waits(self.repo("release", enter), 200, None)
        self.assertEqual(m["PR 檢查（次）"], 30)
        self.assertNotIn("合併佇列檢查", text)

    def test_queue_we_cannot_see(self):
        """都是程式按下合併的，但看不到佇列的檢查（可能在別家服務跑）：要說「等合併」裡可能有等機器的時間。"""
        r = self.repo("hidden-queue", lambda r, n, t: r.event(n, "closed", t + mins(320), "merge-bot"), sha=lambda n: f"m{n}")
        hint = "30 個 PR 是由程式合併的，但看不到程式排隊和測試的紀錄，所以「PR 通過自動檢查，等人合併」的時間裡，可能有一部分是在等電腦跑完"
        self.assertIn(hint, measured(r)[1])
        for n in range(1, 31):
            r.events[n][-1]["actor"] = {"login": "alice", "type": "User"}
        self.assertNotIn("由程式合併的", measured(r)[1])


class WithLastTime(unittest.TestCase):
    """有上一次的診斷時：推上主線的 PR 也要算進累積的資料，建議由這種 PR 做完的，也要認得出來。"""

    def repo(self):
        r = FakeRepo("x")
        for i, d in enumerate(range(40, 90), 1):
            r.pr(i, day(d, 1), closed=day(d, 2.1))
            r.push(f"c{i}", day(d), message=f"改\n\nPR-URL: https://github.com/acme/x/pull/{i}")
            r.run("pull_request", f"f{i}", f"h{i}", day(d, 1.5), [("test", 0, 5)])
        r.pr(900, day(69, 1), closed=day(69, 5.1), title="把測試分成兩份")
        r.push("c900", day(69, 5), message="把測試分成兩份\n\nPR-URL: https://github.com/acme/x/pull/900", changed=[".github/workflows/ci.yml"])
        return r

    def test_enough(self):
        """第 69 天 5 點推上去，之後第 70 到 89 天有 20 個，夠了。"""
        text, facts = asked(self.repo(), last(), "--live", "1=#900")
        self.assertEqual(verdict(text), "夠了，可以開始診斷")
        self.assertEqual(facts["做完"][0]["時間"], "2026-03-10T05:00:00+00:00")
        self.assertIn("| #900 | 把測試分成兩份 |", asked(self.repo(), last())[0])

    def test_compare(self):
        said, _, numbers = compared(self.repo(), last(GOAL), "1=#900")
        self.assertEqual(numbers["合併的一般 PR（個）"], 20)
        self.assertIn("| 達到 | 2026-03-10 起 20 個 PR |", said)

    def test_last_time_did_not_count_them(self):
        """上次沒有把推上主線的 PR 算進去（舊版的紀錄），這次算了：兩次看的 PR 不同，和 PR 有關的都不能比。等待時間看的是檢查，照樣能比。"""
        both = [{**GOAL, "指標": "開出到合併中位數（分）", "原本": 300, "預期": 60, "目標": "<= 90"}, GOAL]
        old = last(*both, **{"開出到合併中位數（分）": 300, "沒有獨立驗證的 PR（%）": 5, "不是按合併按鈕的 PR（個）": None})
        said = compared(self.repo(), old, "1=#900")[0]
        self.assertEqual((row(said, "開出到合併中位數")[3], row(said, "開出到合併中位數")[6]), ("上次少算了另外推上主線的 PR，不能比", "不能比"))
        self.assertEqual(row(said, "沒有獨立驗證的 PR")[3], "上次少算了另外推上主線的 PR，不能比")
        self.assertIn("| 達到 | 2026-03-10 起 20 個 PR |", said)
        old["metrics.json"]["不是按合併按鈕的 PR（個）"] = 48
        old["metrics.json"][gates.GATES] = {"看了": 20, "哪些 PR": "有改程式的 PR", "沒有": [1], "檢查": {}, "只靠檢查": []}  # 上次也記下了靠哪些檢查把關
        old["metrics.json"].update({"一次就過的 PR（%）": None, "互撞的 PR（%）": None})  # 也量過這兩個
        self.assertNotIn("不能比", compared(self.repo(), old, "1=#900")[0])

    def test_really_given_up(self):
        r = self.repo()
        r.pr(901, day(70), closed=day(71))
        with self.assertRaises(SystemExit) as stop:
            asked(r, last(), "--live", "1=#901")
        self.assertIn("#901 還沒合併", str(stop.exception))


class Ordinary(unittest.TestCase):
    def test_nothing_changes(self):
        """按按鈕合併的專案，數字不受影響，也不多說。"""
        r = FakeRepo("plain")
        self.assertEqual(len(list(each(r, 30, 10))), 30)
        m, text = measured(r)
        self.assertEqual((m["合併的一般 PR（個）"], m["不是按合併按鈕的 PR（個）"]), (30, 0))
        self.assertNotIn("推上主線", text)


if __name__ == "__main__":
    unittest.main()
