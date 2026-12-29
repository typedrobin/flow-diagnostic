"""說明文件和程式要對得上：文件裡寫的指標名稱、選項、章節、門檻、版本和格式，程式裡都要有。"""
import contextlib
import io
import json
import re
import unittest
from datetime import timedelta
from pathlib import Path

from fake_github import FakeRepo, day
from helper import compare, compared, facts, figures, flow, gates, measure, measured, pack, plain, project, proof, ready, rework, trial
from test_compare import GOAL, faster, last
from test_measure import by_hand
from test_signals import daily
from version import VERSION

SKILL = Path(__file__).resolve().parent.parent
read = lambda name: (SKILL / name).read_text(encoding="utf-8")
GUIDES = ["SKILL.md", "references/checklist.md", "references/goals.md", "references/report.md", "references/evidence.md"]
CHECKLIST, GOALS, REPORT, EVIDENCE = map(read, GUIDES[1:])


def options(program):
    said = io.StringIO()
    with contextlib.redirect_stdout(said), contextlib.suppress(SystemExit):
        program.main(["--help"])
    return set(re.findall(r"--[a-z-]+", said.getvalue()))


class Docs(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.numbers, monthly = measured(by_hand())  # 每週只有 3 次，所以看每月的變化
        r = FakeRepo("weekly")
        for k in range(24):
            r.pr(k + 1, day(60 + k), day(60 + k) + timedelta(hours=1))
            r.run("pull_request", f"b{k + 1}", f"h{k + 1}", day(60 + k), [("test", 0, 5)])
        hand = {"指標": "規則做到的比例（%）", "數值": 70, "看了幾筆": 30, "怎麼量": "自己數"}
        cls.compared = compared(faster(), last(GOAL, hand=[hand]), "1=#900")[0]
        changed = daily("changed", lambda n: [("test", 0, 5)], changed={40: [".github/workflows/ci.yml"]})
        cls.text = monthly + measured(r)[1] + measured(changed)[1] + cls.compared

    def test_metric_names(self):
        named = set(re.findall(r"`([^`\s]*[^`]*（[^`）]+）)`", GOALS))
        self.assertGreater(len(named), 12)
        self.assertEqual(named - set(self.numbers), set())

    def test_every_number_has_a_plain_name(self):
        """會拿來比較、會寫進報告的指標，每一個都要有一般人看得懂的名稱。流程的每一段也是。"""
        shown = {k for k in self.numbers if k.endswith(compare.UNITS) or k in compare.MORE_IS_BETTER | compare.NO_SIDE}
        self.assertGreater(len(shown), 20)
        self.assertEqual((shown | set(flow.STAGES)) - set(figures.PLAIN), set())

    def test_plan_example(self):
        """goals.md 的範例，照著寫就能通過交件前的檢查。"""
        plan = json.loads(re.search(r"```json\n(.*?)```", GOALS, re.S)[1])
        measured_now = {g["指標"]: g["原本"] for g in plan["目標"] if g["指標"] in self.numbers}
        failed = sum(x["次數"] for x in plan["失敗原因"])
        measured_now[gates.GATES] = {**self.numbers[gates.GATES], "檢查": {"test": {"設定檔": [".github/workflows/ci.yml"], "步驟": ["Checkout", "Run tests"]}}}  # 範例寫的步驟，假的專案沒有
        self.assertEqual(pack.check_plan(plan, {**self.numbers, **measured_now, "通過的檢查（次）": 50, "主線檢查（次）": 50, "要看原因的失敗（次）": failed}), [])
        for word in ("`\"每天幾筆\": 0.4`", "寫「全部」"):  # 程式會看的另外兩種寫法
            self.assertIn(word, GOALS)

    def test_options(self):
        known = {name: options(program) for name, program in {"measure": measure, "project": project, "ready": ready, "pack": pack, "trial": trial}.items()}
        self.assertEqual({o for name in GUIDES for o in re.findall(r"(?<![\w-])(--[a-z][a-z-]+)", read(name))} - set().union(*known.values()) - {"--no-script", "--repo", "--log-failed", "--attempt", "--no-build", "--disable-build-servers", "--project", "--no-daemon", "--filter-method"}, set())  # 最後幾個是 bun、gh、dotnet 和 gradle 的
        for command in re.findall(r"scripts/(\w+)\.py ([^`\n]*)", read("SKILL.md")):
            self.assertLessEqual(set(re.findall(r"--[a-z-]+", command[1])), known.get(command[0], set()), command[0])

    def test_sections(self):
        titles = "\n".join(line for line in self.text.split("\n") if line.startswith("#"))
        named = {name for guide in (CHECKLIST, GOALS, read("SKILL.md")) for name in re.findall(r"(?:量測結果|`metrics\.md` 的|照)「([^」]+)」(?!做)", guide)}
        self.assertGreater(len(named), 8)
        for name in named | {"怎麼算的"}:
            self.assertIn(name, titles)

    def test_every_item(self):
        """75 項檢查：合作方式 16 項、自動檢查 59 項，一項都不少，順序和打包時檢查的一樣。每一項都有層和怎麼查，沒有「同上」。"""
        rows = [[c.strip() for c in line.strip("|").split("|")] for line in CHECKLIST.split("## 合作方式", 1)[1].split("\n") if re.match(r"\| (\d+|[A-Z]) \|", line)]
        self.assertEqual([r[0] for r in rows], pack.ITEMS)
        self.assertEqual((len(rows), sum(r[0].isdigit() for r in rows)), (75, 59))
        for r in rows:
            self.assertEqual(len(r), 4 if r[0].isdigit() else 3, r[0])
            self.assertTrue(all(r) and "同上" not in r[-1], r[0])
            if r[0].isdigit():
                self.assertRegex(r[2], "^(通用|技術：.+|症狀：.+)$")

    def test_what_others_do(self):
        """20 個公開專案常見的 6 個做法，和「檢查顯示通過，其實沒有檢查」這類容易漏看的地方，都寫進原本的項目，不另外加編號。"""
        rows = {m[1]: m[0] for m in re.finditer(r"(?m)^\| (\d+|[A-Z]) \|.*$", CHECKLIST.split("## 合作方式", 1)[1])}
        for item, words in {"B": ("48 小時", "AI 可以自己決定"), "F": ("親自看過",), "G": ("核准之後", "再看一次"), "J": ("固定的人負責", "先撤回", "隔離", "一個故障"), "M": ("if: always()", "continue-on-error", "核准之後"),
                            "5": ("接下來",), "46": ("重複跑",), "47": ("隔離", "過期"), "50": ("草稿", "標題或標籤")}.items():
            for word in words:
                self.assertIn(word, rows[item], item)

    def test_report_layout(self):
        """報告的段落和註解，文件和打包的程式寫的一樣。"""
        order = ["改善分析", "摘要", "現況基準", "建議", "下次的目標"]
        for name in order:
            self.assertRegex(REPORT, rf"\n\| {name} \|")
        marks = {*order, "第一份基準", "人名", "版本不同", "建議下次診斷", "版本", "檢查結果", "問題", "把握", "量不到的時間", "獨立驗證", "開工文字", "挑錯"}
        self.assertEqual(set(re.findall(r"<!-- (\S+) -->", REPORT)), marks)
        for name in marks:
            self.assertIn(f'"{name}"', read("scripts/pack.py"))
        for name in (pack.REPORT, pack.NOTES, "plan.json"):
            self.assertIn(f"<資料夾>/{name}", read("SKILL.md"))

    def test_text_to_start_with(self):
        """report.md 的「開工用的文字」範例，照著寫就能通過打包的檢查。"""
        example = re.search(r"````markdown\n(.*?)````", REPORT, re.S)[1]
        idea = {"編號": "1", "看哪裡": [".github/workflows/ci.yml"]}
        self.assertEqual(pack.check_starts(f"## 開工用的文字\n\n{example}", [idea], "owner/name"), [])
        for word in pack.START:
            self.assertIn(word, REPORT.split("### 開工用的文字")[1].split("````")[0])

    def test_facts_to_say(self):
        """打包時會檢查現況基準有沒有說的事，report.md 都要先教；例子也要照做。"""
        numbers = {"打開的一般 PR（個）": 52, "還沒合併的 PR（個）": 8, "關掉、沒有合併的 PR（個）": 4, "看到第一個失敗中位數（秒）": 360, "沒有通過時全部跑完中位數（秒）": 720, "有人核准過的 PR（個）": 24, "核准後又改的 PR（%）": 5,
                   "檢查的設定改過": {"改過設定的 PR": [[5, "2026-03-01"]], "中途才有的檢查": {}, "後來沒有的檢查": {}}}
        told = REPORT.split("## 現況基準一定要寫的三件事")[1].split("\n### ")[0]
        shown = re.sub(r"(?m)^> ?", "", REPORT.split("\n現況基準裡")[1].split("\n建議的總表")[0])
        self.assertEqual(len(pack.must_say(numbers)), 5)
        for key, words, said in pack.must_say(numbers):
            self.assertRegex(told, words)
            self.assertTrue(any(re.search(words, line) and (not key or facts.holds(line, key, numbers[key])) for line in shown.split("\n")), said)

    def test_rework(self):
        """返工確認只能寫哪幾種回答，goals.md 和程式一樣；範例裡兩種都有。"""
        sure = json.loads(re.search(r"```json\n(.*?)```", GOALS, re.S)[1])["返工確認"]
        self.assertLessEqual({x["是返工"] for x in sure}, set(rework.ANSWERS))
        self.assertTrue(all(x["怎麼看出來的"] for x in sure) and len(sure) == 2)
        for word in rework.ANSWERS:
            self.assertIn(f"「{word}」", GOALS)

    def test_gates(self):
        """把關的檢查分四種，SKILL.md、goals.md 和程式一樣；範例照著寫就算確認過。"""
        table = read("SKILL.md").split("| 是什麼 | 怎麼分 |", 1)[1].split("\n\n", 1)[0]
        self.assertEqual([line.split("|")[1].strip() for line in table.split("\n")[2:]], list(gates.KINDS))
        told = GOALS.split("- **把關確認**", 1)[1].split("\n- **", 1)[0]
        for kind in gates.KINDS:
            self.assertIn(f"「{kind}」", told)
        for x in json.loads(re.search(r"```json\n(.*?)```", GOALS, re.S)[1])["把關確認"]:
            self.assertEqual((gates.lacking(x["檢查"], x, {"檢查": {}, "只靠檢查": []}), bool(x["怎麼看出來的"])), ("", True))

    def test_shown_name(self):
        """工具會把名稱美化成「Flow diagnostic」。能指定顯示名稱的，要和技能的名稱一樣。"""
        name = re.search(r"^name: (.*)$", read("SKILL.md"), re.M)[1]
        self.assertEqual(name, "flow-diagnostic")
        self.assertIn(f'\ninterface:\n  display_name: "{name}"\n', read("agents/openai.yaml"))

    def test_when_to_use(self):
        """有人問分工做得好不好時會用到；要畫圖、做設計的不用。說明不能超過工具能讀的 1,024 個字。"""
        about = re.search(r"^description: (.*)$", read("SKILL.md"), re.M)[1]
        self.assertLessEqual(len(about), 1024)
        use, _, avoid = about.partition("時使用。")
        self.assertIn("graph engineering", use)
        self.assertRegex(avoid, "畫分工圖[^。]*知識圖譜[^。]*也不用")
        self.assertIn("### 和 graph engineering 的對照", GOALS)

    def test_conclusions(self):
        """SKILL.md 列的每一種結論，都是程式會印出來的話。"""
        table = read("SKILL.md").split("| 結論 | 做法 |", 1)[1].split("\n\n", 1)[0]
        said = [line.split("|")[1].strip() for line in table.split("\n")[2:]]
        self.assertEqual(len(said), 5)
        for line in said:
            self.assertIn(line, read("scripts/ready.py"))

    def test_trial_examples(self):
        """evidence.md 的兩個範例照著寫，除了資料夾和核心數，不必再改就能跑；表格說明了每一個欄位。"""
        examples = [json.loads(x.replace("<暫存>/", "/不存在/")) for x in re.findall(r"```json\n(\{.*?)```", EVIDENCE, re.S)]
        self.assertEqual([x["比什麼"] for x in examples], ["時間", "失敗"])
        for x in examples:
            self.assertEqual([p for p in trial.problems({k: v for k, v in x.items() if k != "核心"}) if "找不到" not in p], [])
        for word in (*trial.NEEDED, *trial.ONLY["時間"], *trial.ONLY["失敗"], *trial.MORE_WORDS, trial.MISSED):
            self.assertIn(word, EVIDENCE)
        for word in (trial.FASTER, trial.SLOWER, trial.SAME, trial.CANNOT):
            self.assertIn(word, EVIDENCE.split("| 結論 | 意思 |")[1].split("\n\n")[0])

    def test_trial_numbers(self):
        """重複幾次、差多少才算，文件和程式一樣。"""
        rows = re.findall(r"(?m)^\| (每次都會|兩次裡有一次|十次裡有一次|二十次裡有一次|一百次裡有一次).*? \| (\d+)", EVIDENCE)
        self.assertEqual([int(n) for _, n in rows], [trial.rounds_for(rate) for rate in (1, .5, .1, .05, .01)])
        self.assertEqual(round(100 * trial.at_most(0, 70)), 4)
        self.assertIn(f"差 {100 * trial.LEAST:.0f}% 以上，而且剛好碰上的可能性不到 {100 * trial.CHANCE}%", EVIDENCE)
        for n in (trial.FULL, trial.SHORT):
            self.assertIn(f"{n} ", EVIDENCE)

    def test_proof_example(self):
        """「寫進計畫」的範例：重點和把握只用程式認得的，合作方式那一筆真的可以寫高。"""
        rows = json.loads("{" + re.search(r"```json\n(\"證據\".*?)```", EVIDENCE, re.S)[1] + "}")["證據"]
        for x in rows:
            self.assertTrue(x["重點"] in proof.KINDS and x["把握"] in proof.LEVELS and (x.get("試跑") or x.get("根據") or x.get("逐筆看過")), x)
        self.assertEqual(proof.ceiling(rows[3], {}), ("高", []))

    def test_limits(self):
        """幾筆才算夠、占幾 % 才值得改，文件和程式寫的一樣。"""
        self.assertIn(f"都有 {measure.ENOUGH} 筆以上", read("SKILL.md"))
        for guide in ("SKILL.md", "references/goals.md"):
            self.assertIn(f"{measure.FEW} 到 {measure.ENOUGH - 1} 筆", read(guide))
        self.assertIn(f"不到 {measure.SMALL}% 的寫「占比太小，先不改」", CHECKLIST)

    def test_version(self):
        self.assertIn(f'\n  version: "{VERSION}"\n', read("SKILL.md"))
        self.assertIn(f"\n# 開發流程診斷（版本 {VERSION}）\n", read("SKILL.md"))  # 打開檔案第一眼就看得到

    def test_no_big_or_small_version(self):
        for name in GUIDES:
            self.assertNotRegex(read(name), "大版|小版|X\\.Y", name)

    def test_old_words(self):
        """改掉的說法不能留在別處：報告改叫診斷報告書、不再固定三個月、合作方式是 16 項、兩組合起來說成 75 項檢查。"""
        for name in GUIDES:
            self.assertNotRegex(read(name), "建議書|三個月|11 項|59 項和 16 項|59 項 CI/CD|16 項合作方式|逐項結果|檢查表」", name)
        for name in ("SKILL.md", "references/checklist.md", "references/report.md"):
            self.assertIn("75 項檢查", read(name))

    def test_failure_reasons(self):
        """失敗的六種原因，SKILL.md 寫的名稱、意思和程式一樣。"""
        table = read("SKILL.md").split("| 原因 | 怎麼分 |", 1)[1].split("\n\n", 1)[0]
        rows = [[c.strip() for c in line.strip("|").split("|")] for line in table.split("\n")[2:]]
        self.assertEqual(dict(rows), flow.REASONS)
        for reason in {x["原因"] for x in json.loads(re.search(r"```json\n(.*?)```", GOALS, re.S)[1])["失敗原因"]}:
            self.assertIn(reason, flow.REASONS)

    def test_confidence(self):
        """把握分三級，怎麼分寫在一張表裡；例子也要照做。"""
        table = REPORT.split("| 把握 | ", 1)[1].split("\n\n", 1)[0]
        self.assertEqual([line.split("|")[1].strip() for line in table.split("\n")[2:]], ["高", "中", "低"])
        for problem in re.findall(r"> \*\*問題 \d.*?(?=\n\n)", REPORT, re.S):
            self.assertRegex(problem, r"把握：(高|中|低)")

    def test_examples_are_plain(self):
        """report.md 的例子和 checklist.md 的範例，自己也要通過白話的檢查。寫報告的人會照著例子寫。"""
        blocks = [re.sub(r"(?m)^> ?", "", x) for x in re.findall(r"(?:^>.*\n)+", REPORT.split("\n## 例子\n", 1)[1], re.M)]
        self.assertGreater(len(blocks), 6)
        text = "\n\n".join(blocks)
        self.assertEqual((plain.pronouns(text), plain.arrows(text), plain.unfinished(text), plain.long_ones(text)), ([], [], [], []))
        for kind, wanted in (("問題", plain.PROBLEM), ("建議", plain.IDEA)):
            told, lost = plain.fields(text, kind, wanted)
            self.assertEqual((told >= 1, lost), (True, []), kind)
        rows = [plain.cells(line) for line in CHECKLIST.split("## 合作方式", 1)[0].split("\n") if re.match(r"\| \d+ \|", line)]
        self.assertGreater(len(rows), 2)
        for row in rows:
            self.assertEqual((plain.cell(row[3]), plain.cell(row[4])), ([], []), row[0])

    def test_plain_rules(self):
        """打包時會檢查的寫法，report.md 都要先說，寫的人才不會寫完才被擋。"""
        for word in (*plain.PROBLEM, *plain.IDEA, "## 名詞表", "**最有感的發現**", "三到五個", "代名詞", "箭頭", f"{plain.LONG} 個字", "這次沒有需要你決定的事"):
            self.assertIn(word, REPORT)

    def test_files_exist(self):
        for name in re.findall(r"(?:references|scripts)/[\w.]+\.(?:md|py)", read("SKILL.md")):
            self.assertTrue((SKILL / name).exists(), name)
        for name in GUIDES:  # 目錄連得到標題
            titles = {re.sub(r"[^\w\u4e00-\u9fff -]", "", t).strip().lower().replace(" ", "-") for t in re.findall(r"^#+ (.+)$", read(name), re.M)}
            self.assertEqual(set(re.findall(r"\]\(#([^)]+)\)", read(name))) - titles, set(), name)


if __name__ == "__main__":
    unittest.main()
