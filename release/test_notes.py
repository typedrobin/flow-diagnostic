"""發行說明的檢查：寫齊的要過，缺漏和行話要擋下來。"""
import json
import unittest

import notes

GOOD = """這個工具會看你的專案，告訴你改動從寫好到上線，時間花在哪裡、哪裡容易出錯。這一版主要讓它更可靠，也更容易看懂。

### 這一版有什麼不同

**1. 會看通過是不是真的有檢查**

以前只要顯示通過，就當作有人看過。現在會打開每項檢查的設定，看它到底做了什麼，再告訴你有多少改動其實沒有人看過。

### 我需要做什麼？

- **第一次用**：下載檔案後安裝。
- **已經在用舊版**：換掉原本的資料夾。
- **以前診斷過**：把上次的壓縮檔一起附上。"""
TITLE = "檢查亮綠燈，不代表有人檢查過"
TEXT = f"# 紀錄\n\n## 7.0：{TITLE}（2026-12-26）\n\n{GOOD}\n\n## 5.0\n\n- 第一版。\n"


class Check(unittest.TestCase):
    def test_good(self):
        self.assertEqual(notes.check(TEXT, "7.0"), [])

    def test_the_real_one(self):
        """現在的 CHANGELOG.md 要合格。"""
        text = (notes.ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
        self.assertEqual(notes.check(text, notes.split(text)[0][0]), [])

    def test_like_before(self):
        """以前那種只列幾點的寫法，要被擋下來。"""
        self.assertTrue(notes.lacking(None, "- 多量「互撞的 PR」。\n\n**和 6.1 的診斷比較**：可以。"))

    def test_version_without_notes(self):
        self.assertIn("最上面要是 7.1", notes.check(TEXT, "7.1")[0])

    def test_whole_numbers(self):
        """8 以後是整數，還要寫診斷的數字會不會變；以前的版本照舊。"""
        def text(said):
            return TEXT.replace("## 7.0：", "## 8：").replace("### 我需要", f"{said}\n\n### 我需要")
        self.assertIn("診斷的數字會不會變", notes.check(text(""), "8")[0])
        self.assertIn("診斷的數字會不會變", notes.check(text("**診斷的數字會不會變**："), "8")[0])
        for said in ("不會。", "會。等待時間可能變長，因為以前算得太短。"):
            self.assertEqual(notes.check(text(f"**診斷的數字會不會變**：{said}"), "8"), [])

    def test_numbers_match_the_code(self):
        """公告說數字會變，version.py 的這一版就要有紀錄；說不會變，就不能有。標錯版本也要擋下。"""
        def text(said):
            return TEXT.replace("## 7.0：", "## 9：").replace("### 我需要", f"**診斷的數字會不會變**：{said}\n\n### 我需要")
        moves, stays = text("會。等待時間可能變長，因為以前算得太短。"), text("不會。")
        some = {"等待時間": "算法改了"}
        for said, changed, good in ((moves, {9: some}, True), (moves, {"9": some}, True), (moves, {}, False), (moves, {8: some}, False), (moves, {9: {}}, False),
                                    (stays, {}, True), (stays, {8: some}, True), (stays, {9: {}}, True), (stays, {9: some}, False)):
            self.assertEqual(not notes.unmatched(said, changed), good, (said == moves, changed))
        self.assertEqual(notes.unmatched(TEXT, {7: some}), [])  # 有小數點的舊版不檢查

    def test_the_real_numbers_match(self):
        self.assertEqual(notes.unmatched((notes.ROOT / "CHANGELOG.md").read_text(encoding="utf-8"), notes.moved()), [])

    def test_each_problem(self):
        for old, new, said in ((GOOD.split("\n")[0], "改了一些東西。", "開頭"), ("**1. 會看通過是不是真的有檢查**", "會看", "小標題"), ("### 我需要做什麼？", "### 其他", "依序"),
                               ("- **以前診斷過**：把上次的壓縮檔一起附上。", "", "以前診斷過"), (GOOD.split("\n")[6], "更準了。", "太短")):
            self.assertIn(old, GOOD)
            self.assertIn(said, "".join(notes.lacking(TITLE, GOOD.replace(old, new))), said)

    def test_jargon(self):
        for word in notes.JARGON:
            self.assertEqual(notes.lacking(TITLE, GOOD + f"\n\n這次改了 {word} 的部分。"), [f"「{word}」是行話，要換成白話"])
        self.assertEqual(notes.lacking(TITLE, GOOD + "\n\n[網址](https://example.com/CI) SCIENCE"), [])

    def test_pr_needs_a_word(self):
        self.assertIn("解釋「PR」", notes.lacking(TITLE, GOOD + "\n\n每週幾個 PR。")[0])
        self.assertEqual(notes.lacking(TITLE, GOOD + "\n\n每週幾個 PR。「PR」是請大家確認改動的申請。"), [])


NEWS = "以前只要顯示通過，就當作有人看過。現在會打開每項檢查的設定，再告訴你有多少改動其實沒有人看過。"
TECH = "改了什麼：讀檢查的設定檔再判斷。驗證：新增會失敗的測試，全部測試通過。限制：只認得常見的設定檔寫法。"
ENTRY = f"## 公告\n\n{NEWS}\n\n## 會變的數字\n\n沒有\n\n## 技術紀錄\n\n{TECH}\n"


class Entry(unittest.TestCase):
    """changes/ 裡還沒發布的說明。"""
    def test_good(self):
        self.assertEqual(notes.lacking_entry(ENTRY), [])
        self.assertEqual(notes.lacking_entry(ENTRY.replace(NEWS, "不放公告")), [])
        self.assertEqual(notes.lacking_entry(ENTRY.replace("沒有\n\n## 技術", "- 返工的 PR（%）：打開看過才算\n- 每天合併的 PR：機器人分開算\n\n## 技術")), [])

    def test_each_problem(self):
        for old, new, said in (("## 公告", "", "依序"), ("## 會變的數字", "", "依序"), ("## 技術紀錄", "", "依序"), (NEWS, "修好了", "以前怎樣"), ("以前", "", "以前怎樣"), ("現在", "", "以前怎樣"),
                               (TECH, "改好了", "技術紀錄太短"), ("沒有\n\n## 技術", "\n## 技術", "會變的數字"), ("沒有\n\n## 技術", "- 返工的 PR\n\n## 技術", "會變的數字"), ("就當作", "就把占比當作", "行話")):
            self.assertIn(old, ENTRY)
            self.assertIn(said, "".join(notes.lacking_entry(ENTRY.replace(old, new, 1))), said)

    def test_jargon_only_matters_in_the_news(self):
        self.assertEqual(notes.lacking_entry(ENTRY + "\n重算、指標、CI\n"), [])

    def test_the_real_ones(self):
        """現在 changes/ 裡的都要合格；寫法說明不算。"""
        self.assertNotIn("README.md", notes.pending())
        self.assertEqual([p for text in notes.pending().values() for p in notes.lacking_entry(text)], [])


class PullRequest(unittest.TestCase):
    def test_normal(self):
        """改了技能就要附說明；只改維護用的檔案不用。"""
        def go(*files):
            return notes.check_pr(files, "7.3", "7.3", ["a.md"])
        self.assertTrue(go("flow-diagnostic/SKILL.md"))
        self.assertTrue(go("flow-diagnostic/SKILL.md", "changes/README.md"))
        self.assertEqual(go("flow-diagnostic/SKILL.md", "changes/檢查.md"), [])
        self.assertEqual(go("AGENTS.md"), [])

    def test_release(self):
        """發布時，小檔案要整理進公告並刪掉。"""
        self.assertIn("a.md", notes.check_pr(["flow-diagnostic/SKILL.md"], "7.3", "8", ["a.md"])[0])
        self.assertEqual(notes.check_pr(["flow-diagnostic/SKILL.md", "changes/a.md"], "7.3", "8", []), [])

    def test_next_number(self):
        """每次發布加 1，沒有小數點。"""
        for before, now, good in (("7.3", "8", True), ("8", "9", True), ("9", "10", True), ("7.3", "7.4", False), ("8", "8.1", False), ("8", "10", False), ("8", "7", False)):
            self.assertEqual(not notes.check_pr([], before, now, []), good, (before, now))


class License(unittest.TestCase):
    def test_same(self):
        """授權條款有兩份，安裝包裡的和最外層的要一樣。"""
        self.assertEqual((notes.ROOT / "LICENSE").read_bytes(), (notes.ROOT / "flow-diagnostic/LICENSE").read_bytes())


class Page(unittest.TestCase):
    def test_details_at_the_end(self):
        said = notes.page(GOOD, "demo/app", "7.0", "6.1", ["乙 (#8)", "沒有 PR 的", "甲 (#7)"])
        self.assertTrue(said.startswith("這個工具"))
        self.assertIn("- 甲（[#7](https://github.com/demo/app/pull/7)）\n- 乙（[#8](https://github.com/demo/app/pull/8)）\n", said)
        self.assertIn("https://github.com/demo/app/compare/v6.1...v7.0", said)
        self.assertNotIn("沒有 PR 的", said)
        self.assertNotIn("compare", notes.page(GOOD, "demo/app", "7.0", None, []))


class Publish(unittest.TestCase):
    def setUp(self):
        self.real, notes.pages = notes.pages, lambda text, repo: {"7.0": ("7.0：新", "新的\n"), "6.0": ("6.0：舊", "舊的\n"), "5.0": ("5.0", "x\n")}

    def tearDown(self):
        notes.pages = self.real

    def calls(self, there):
        made = []
        def gh(*command):
            made.append(command[1:4])
            return json.dumps(there)
        notes.publish("", "7.0", "demo/app", "a.skill", gh)
        return made[1:]

    def test_new_version(self):
        """新版就發布。沒有發布過的舊版不補發，5.0 不動。"""
        self.assertEqual(self.calls([]), [("release", "create", "v7.0")])

    def test_only_what_changed(self):
        """內容一樣就不動；CHANGELOG 改過的才更新發布頁。"""
        same = {"tag_name": "v7.0", "name": "7.0：新", "body": "新的\r\n"}
        self.assertEqual(self.calls([same, {"tag_name": "v6.0", "name": "6.0", "body": None}]), [("release", "edit", "v6.0")])
        self.assertEqual(self.calls([same]), [])


if __name__ == "__main__":
    unittest.main()
