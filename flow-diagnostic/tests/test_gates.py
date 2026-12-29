"""獨立驗證不能只看「檢查有通過」：AI 審自己、AI 那一步根本沒有執行、只檢查標題，都不算有確認過。靠哪些檢查把關，要打開設定檔確認才算數。"""
import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from fake_github import FakeRepo, day, iso, mins
from helper import compared, gates, kept, measured, named
from test_projects import section

RATE, SURE, ASK = "沒有獨立驗證的 PR（%）", "合併前有沒有獨立驗證", "還要確認"
STEP = "Run review"
REAL = {"檢查": "test", "是什麼": "真的檢查", "怎麼看出來的": "執行 make test"}
TITLE = {"檢查": "semantic-pull-request", "是什麼": "只看格式", "怎麼看出來的": "只看標題的寫法"}
CLAUDE = {"檢查": "claude-review", "是什麼": "AI 審查", "哪一家": "Claude", "哪一步": STEP, "怎麼看出來的": "設定檔呼叫 AI 審查"}


WHO = {"claude": "Claude <noreply@anthropic.com>", "codex": "Codex <noreply@openai.com>"}


def repo(*checks, by="claude", days=30, review=None, name="gate", event="pull_request"):
    """每 2.5 天一個 PR，檢查都通過。checks 的每一項是名稱，或（名稱, 每一步的結果）。by 是哪一家的 AI 寫的，None 是人寫的；review 是誰審的。"""
    r = FakeRepo(name)
    for n in range(1, days + 1):
        t = day(n * 2.5)
        r.pr(n, t, t + mins(60), changed=[f"src/{n}.py"])
        if by:
            r.commit(n, t, f"改\n\nCo-Authored-By: {WHO[by]}")
        if review:
            r.event(n, "reviewed", t + mins(20), review, state="commented")
        for check in checks:
            title, steps = check if isinstance(check, tuple) else (check, None)
            branch = f"f{n}" if event == "pull_request" else f"gh-readonly-queue/main/pr-{n}-abc"
            i = r.run(event, branch, f"h{n}" if event == "pull_request" else f"q{n}", t, [(title, 0, 3)], wf=title)
            if steps:
                r.jobs[i][0]["steps"] = [{**r.jobs[i][0]["steps"][0], "name": step, "conclusion": steps(n) if callable(steps) else steps} for step, steps in steps.items()]
    return r


ran, skipped = {"Checkout": "success", STEP: "success"}, {"Checkout": "success", STEP: "skipped"}


class Holes(unittest.TestCase):
    """檢查都是綠燈，其實沒有獨立驗證。"""

    def rate(self, r, *sure):
        """還沒確認之前沒有數字；確認之後是多少。"""
        m, text = measured(r)
        self.assertIsNone(m[RATE])
        self.assertNotIn(RATE, m["起伏"])
        self.assertIn(ASK, section(text, SURE))
        self.assertNotIn("%", section(text, SURE))
        self.assertEqual(gates.unsettled(gates.settle(m, sure), sure), [])
        return gates.settle(m, sure)[RATE]

    def test_same_ai_as_a_check(self):
        """Claude 寫、Claude 審，只是把審查做成檢查：30 個全部沒有獨立驗證。"""
        self.assertEqual(self.rate(repo(("claude-review", ran)), CLAUDE), 100)

    def test_step_was_skipped(self):
        """人寫的 PR，AI 審查那一步有 20 個被略過，檢查照樣是綠燈：30 個裡 20 個，66.7%。"""
        r = repo(("claude-review", {"Checkout": "success", STEP: lambda n: "skipped" if n <= 20 else "success"}), by=None)
        self.assertEqual(self.rate(r, CLAUDE), 66.7)
        self.assertIn(f"{STEP}（20 個 PR）", section(measured(r)[1], SURE))

    def test_tests_were_skipped(self):
        """真的測試也一樣：執行測試那一步沒有執行，就沒有確認過。"""
        self.assertEqual(self.rate(repo(("test", skipped)), {**REAL, "哪一步": STEP}), 100)

    def test_only_the_title(self):
        self.assertEqual(self.rate(repo("semantic-pull-request"), TITLE), 100)

    def test_merge_queue(self):
        """合併佇列裡只檢查標題，也不算。"""
        self.assertEqual(self.rate(repo("semantic-pull-request", event="merge_group"), TITLE), 100)

    def test_other_service_did_not_run(self):
        """別家服務回報「略過」，GitHub 照樣當成通過。"""
        r = repo()
        for n in range(1, 31):
            r.check(f"h{n}", "outer review", day(n * 2.5), day(n * 2.5) + mins(3), "skipped")
        self.assertEqual(measured(r)[0][RATE], 100)


class Confirmed(unittest.TestCase):
    """真的有確認過的，照樣要算有。"""

    def rate(self, r, *sure):
        m = measured(r)[0]
        self.assertEqual(gates.unsettled(m, sure), [])
        return gates.settle(m, sure)[RATE]

    def test_real_test_next_to_it(self):
        """有真的測試通過，同時有 AI 審自己、只看標題的檢查：照樣有。確認測試是真的就夠了，其他的不必再打開。"""
        self.assertEqual(self.rate(repo("test", ("claude-review", skipped), "semantic-pull-request"), REAL), 0)

    def test_name_sounds_like_ai(self):
        """名稱裡有 AI 的一般測試，看設定檔確認，不看名稱。"""
        self.assertEqual(self.rate(repo("test-openai-provider"), {**REAL, "檢查": "test-openai-provider"}), 0)

    def test_another_ai(self):
        """別家的 AI 真的審過：做成檢查，或直接在 PR 上審查，都算有。人寫的 PR，哪一家審都算。"""
        self.assertEqual(self.rate(repo(("claude-review", ran), by="codex"), CLAUDE), 0)
        self.assertEqual(self.rate(repo(("claude-review", ran), by=None), CLAUDE), 0)
        self.assertEqual(measured(repo(("claude-review", ran), review="coderabbitai[bot]"))[0][RATE], 0)

    def test_people_looked(self):
        """有人審過的 PR，不必再確認檢查是什麼。"""
        m, text = measured(repo("semantic-pull-request", review="rita"))
        self.assertEqual((m[RATE], gates.unsettled(m, [])), (0, []))
        self.assertNotIn(ASK, section(text, SURE))

    def test_two_ways_to_run(self):
        """同一項檢查有兩個 AI 步驟，每次只執行其中一個：有一個執行就算。"""
        one_of = {"有工具": lambda n: "success" if n % 2 else "skipped", "沒工具": lambda n: "skipped" if n % 2 else "success"}
        self.assertEqual(self.rate(repo(("claude-review", one_of), by=None), {**CLAUDE, "哪一步": ["有工具", "沒工具"]}), 0)


class Answers(unittest.TestCase):
    def left(self, r, sure):
        return [name for name, *_ in gates.unsettled(measured(r)[0], [sure])]

    def test_not_an_answer(self):
        """看不懂的回答、沒寫是哪一家的 AI、有步驟被略過卻沒寫看哪一步、步驟的名稱寫錯，都還要再確認。"""
        for changed in ({"是什麼": "應該是測試"}, {"哪一家": ""}, {"哪一步": ""}, {"哪一步": "Run reviews"}):
            self.assertEqual(self.left(repo(("claude-review", skipped)), {**CLAUDE, **changed}), ["claude-review"], changed)
        self.assertEqual(self.left(repo(("claude-review", ran)), {**CLAUDE, "哪一步": ""}), [])  # 每一步都有執行，不必寫

    def test_cannot_tell(self):
        """看不出來的不算有，也不算沒有。剩下不到 20 個可以看，就沒有比例。"""
        sure = [{**REAL, "是什麼": "看不出來"}]
        m = gates.settle(measured(repo("test"))[0], sure)
        self.assertIsNone(m[RATE])
        self.assertIn("30 個看不出來", gates.said(m, sure))

    def test_who_wrote_it_is_unknown(self):
        """只知道是 AI 寫的，不知道哪一家，審的是 Claude：看不出是不是審自己，不能說有。"""
        r = repo(("claude-review", ran), by=None)
        for n in r.prs:
            r.prs[n]["body"] = "Written with the help of AI"
        self.assertIsNone(self.settled(r, CLAUDE)[RATE])
        self.assertIsNone(self.settled(repo(("claude-review", ran)), {**CLAUDE, "哪一家": "看不出來"})[RATE])

    def settled(self, r, *sure):
        return gates.settle(measured(r)[0], sure)

    def test_ask_only_what_matters(self):
        """列出每一項檢查、幾個 PR 靠它、設定檔在哪裡。"""
        m, text = measured(repo("test", "semantic-pull-request"))
        self.assertEqual([(name, n) for name, n, _ in gates.unsettled(m, [])], [("semantic-pull-request", 30), ("test", 30)])
        self.assertRegex(section(text, SURE), r"\| test \| 30 個 \| \S+\.yml \|")

    def test_too_few(self):
        """不到 5 個 PR：說明不下結論，不列表，也不要求確認。想看的人執行 gates.py 還是看得到。"""
        m, text = measured(repo("test", days=3))
        self.assertEqual(gates.unsettled(m, []), [])
        self.assertNotIn("| test |", section(text, SURE))
        self.assertIn("| test | 3 個 |", "\n".join(gates.to_open(m)))
        self.assertIn("不到 5 個", section(text, SURE))

    def test_command(self):
        """確認完之後，印出可以寫進報告的數字。"""
        with tempfile.TemporaryDirectory() as out:
            for name, x in (("metrics.json", measured(repo("semantic-pull-request"))[0]), ("plan.json", {"把關確認": [TITLE]})):
                Path(out, name).write_text(json.dumps(x, ensure_ascii=False), encoding="utf-8")
            printed = io.StringIO()
            with contextlib.redirect_stdout(printed):
                gates.main([out])
        self.assertIn("有改程式的 PR 有 30 個，其中 30 個（100%）合併之前沒有別人", printed.getvalue())


class ComparedWithLast(unittest.TestCase):
    def repo(self):
        """每天一個 PR，只有標題檢查。改善是 #900，第 60 天合併。"""
        r = FakeRepo("then")
        for d in range(5, 90):
            r.pr(d, day(d, 6), day(d, 7), changed=[f"src/{d}.py"])
            r.run("pull_request", f"f{d}", f"h{d}", day(d, 6), [("semantic-pull-request", 0, 3)] + ([("test", 0, 5)] if d >= 60 else []))
        r.pr(900, day(60, 1), day(60, 5), changed=["ci.yml"], title="加上測試")
        return r

    def last(self, r, sure=(), old=False, raw=False):
        m = measured(r, "--until", iso(day(60)), days="60")[0]
        if old:  # 以前的算法：綠燈就算有
            m = {**{k: v for k, v in m.items() if k != gates.GATES}, RATE: 0}
        plan = {"kind": "計畫", "建議": [{"編號": "1", "做什麼": "加測試", "看哪裡": ["ci.yml"], "預計做完": "2026-03-01"}], "自己量的": [], "把關確認": list(sure),
                "目標": [{"指標": RATE, "原本": m[RATE], "預期": 0, "目標": "<= 5", "靠哪幾項": ["1"], "需要": 20, "不能變差": ["開出到合併中位數（分）"]}]}
        return {"metrics.json": m, "plan.json": plan, **({"github.json": kept(r, "--until", iso(day(60)), "--days", "60")} if raw else {})}

    def row(self, text):
        return next([c.strip() for c in line.strip("|").split("|")] for line in text.split("\n") if line.startswith(f"| {named('沒有獨立驗證的 PR')} |"))

    def test_both_confirmed(self):
        r = self.repo()
        old = self.last(r, [TITLE])
        old["plan.json"]["目標"][0]["原本"] = 100
        text = compared(r, old, "1=#900", plan={"把關確認": [REAL]})[0]
        self.assertEqual((self.row(text)[1:3], self.row(text)[6]), (["100%", "0%"], "達到"))
        self.assertNotIn("還要確認的檢查", text)

    def test_ask_first(self):
        r = self.repo()
        text = compared(r, self.last(r), "1=#900", plan={"把關確認": []})[0]
        self.assertIn("要先確認把關的檢查", self.row(text)[6])
        listed = text.partition("## 還要確認的檢查")[2].partition("\n## ")[0]
        self.assertIn("test", listed)
        self.assertIn("semantic-pull-request", listed)

    def test_redo_from_the_old_records(self):
        """以前的診斷說 0%，因為標題檢查是綠燈。有原始資料：重算之後是 100%。"""
        r = self.repo()
        text = compared(r, self.last(r, old=True, raw=True), "1=#900", plan={"把關確認": [REAL, TITLE]})[0]
        self.assertEqual((self.row(text)[1:3], self.row(text)[6]), (["100%", "0%"], "達到"))

    def test_not_enough_to_redo(self):
        """沒有原始資料，不能重算，就寫不能比。"""
        r = self.repo()
        text = compared(r, self.last(r, old=True), "1=#900", plan={"把關確認": [REAL]})[0]
        self.assertIn("不能比", self.row(text)[6])

    def test_guard(self):
        """別的目標達到了，但「不能變差」的獨立驗證還沒確認，或兩次不能比，都要說出來。"""
        r = self.repo()
        for old, sure, expected in ((False, [], "要先確認把關的檢查"), (True, [REAL], "看不出有沒有變差")):
            last = self.last(r, [TITLE], old=old)
            last["plan.json"]["目標"] = [{"指標": "開出到合併中位數（分）", "原本": 60, "預期": 60, "目標": "<= 60", "靠哪幾項": ["1"], "需要": 20, "不能變差": [RATE]}]
            text = compared(r, last, "1=#900", plan={"把關確認": sure})[0]
            self.assertIn(expected, text)


if __name__ == "__main__":
    unittest.main()
