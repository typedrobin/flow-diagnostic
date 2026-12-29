"""報告寫得白不白話：不用代名詞、專有名詞先解釋、不用箭頭代替文字、句子完整又不會太長、每個問題和建議該寫的都有寫。"""
import unittest

from helper import facts, plain

WORDS = """# x 診斷報告書

這段期間有 50 個 PR（一份等待檢查的改動）已經合併（把改動放進正式版本）。
"""
LIST = """
## 名詞表

- **PR**：一份等待檢查的改動。
- **合併**：把改動放進正式版本。
"""
PROBLEM = """
**問題 1：測試沒有同時執行**

- **發生了什麼事**：自動測試一個接一個執行。
- **有什麼影響**：作者每次都要多等兩分鐘。
- **為什麼會發生**：設定檔沒有打開同時執行的選項。
- **把握：高**。同樣的測試跑過兩次，結果都一樣。
"""
IDEA = """
**建議 1：把測試分成兩份**

- **誰要做什麼**：負責人在設定檔加上兩行。
- **做完會怎樣**：作者每次少等兩分鐘。
- **怎麼確認做好了**：負責人看最近 20 次檢查的時間。
- **怎麼復原**：負責人把兩行設定刪掉。
"""


class Pronouns(unittest.TestCase):
    def found(self, text):
        return [said for _, said in plain.pronouns(text)]

    def test_found(self):
        for text, said in {"檢查很慢，它會一直等。": "它", "他們還沒看。": "他們", "前者比較快。": "前者", "原因同上。": "同上", "上述問題要先改。": "上述", "此問題很嚴重。": "此", "該檔案太大。": "該", "設定及其原因。": "其",
                           "這會讓作者多等。": "這", "因為那是舊的設定。": "那", "測試失敗，那是舊的設定造成的。": "那", "這些都要改。": "這些", "這樣做比較快。": "這樣"}.items():
            self.assertEqual(self.found(text), [said], text)

    def test_not_pronouns(self):
        """有接著說清楚是什麼的，不是代名詞；別的詞裡剛好有這些字，也不是。"""
        self.assertEqual(self.found("因此、如此、此外、從此、彼此。應該檢查。只跑該跑的檢查。164 次執行裡，其中 2 次失敗。其他、其餘、其實、尤其、與其。這個專案、這份報告、這 8 個測試、這段期間、那時候、這一次。其他人。吉他。"), [])

    def test_code_is_not_text(self):
        self.assertEqual(self.found("設定值是 `it 它 this`，見 [說明](https://x.test/它)。<!-- 它 -->"), [])

    def test_line_numbers(self):
        self.assertEqual(plain.pronouns("第一行。\n\n它很慢。"), [(3, "它")])


class Terms(unittest.TestCase):
    def test_explained_first(self):
        self.assertEqual(plain.unexplained(WORDS + "\n## 摘要\n\n這個專案有 50 個 PR 已經合併。\n"), [])
        self.assertEqual(plain.unexplained("## 摘要\n\n作者打開 PR（一份等待檢查的改動），然後 PR 通過檢查。\n"), [])

    def test_never_explained(self):
        self.assertEqual(plain.unexplained(WORDS + "\n## 摘要\n\n主線的檢查失敗，CI 沒有通知作者。\n"), ["主線", "CI"])

    def test_explained_too_late(self):
        """第一次出現的時候就要解釋，只寫在最後的名詞表來不及。"""
        self.assertEqual(plain.unexplained("## 摘要\n\n主線壞了。主線（大家共用的正式版本）要先修。\n"), ["主線"])
        said = "\n".join(plain.check("# 報告\n\n這段期間有 50 個 PR。\n\n## 名詞表\n\n- **PR**：一份等大家確認的改動。\n", 0))
        self.assertIn("第 3 行「PR」：PR（一份等大家確認的改動）", said)

    def test_inside_brackets(self):
        """詞本來就在括號裡：解釋接在冒號後面，不必再放一層括號。"""
        self.assertEqual(plain.unexplained("## 摘要\n\n作者要等 2 天（中位數：從小排到大，正中間的數字）。\n"), [])
        said = "\n".join(plain.check("## 摘要\n\n作者要等 2 天（中位數）。\n", 0))
        self.assertIn("第 3 行「中位數」：中位數：把所有數字從小排到大，正中間的那一個", said)

    def test_brackets_in_brackets(self):
        self.assertEqual(plain.nested("第一行（正常）。\n要等 2.3 天（中位數（從小排到大，正中間的數字））。\n名稱是（test (3.12)），設定是 `（（`，見[說明（一）](x（y（z））.md)。"), [2])
        self.assertIn("括號裡面又有括號", "\n".join(plain.check("## 摘要\n\n要等 2 天（中位數（從小排到大，正中間的數字））。\n", 0)))

    def test_explained_twice(self):
        """同一個詞只解釋一次。括號裡是別的說明，不算再解釋一次。"""
        text = "作者推送（把程式傳到 GitHub）改動。\n\n作者推送（把改好的程式傳上去）之後要等。\n\n推送（這段期間共有五百多次）很多。\n\n- **推送**：作者把改好的程式傳到 GitHub。\n"
        self.assertEqual(plain.repeated(text), [(3, "推送")])
        self.assertIn("第 3 行「推送」", "\n".join(plain.check(text, 0)))

    def test_list_comes_last(self):
        """名詞表放在最後，不能擋在結論前面。用到的詞都要在裡面，跳著讀的人才查得到。"""
        good = WORDS + "\n## 摘要\n\n等 PR 合併最花時間。這次沒有需要你決定的事。\n"
        self.assertEqual(plain.check(good + LIST, 0), [])
        self.assertIn("「名詞表」少了用到的詞", "\n".join(plain.check(good, 0)))
        self.assertIn("- **合併**：", "\n".join(plain.check(good + LIST.replace("- **合併**：把改動放進正式版本。\n", ""), 0)))
        self.assertIn("移到報告的最後", "\n".join(plain.check(good + LIST + "\n## 風險\n\n沒有。\n", 0)))
        self.assertIn("移到報告的最後", "\n".join(plain.check(good.replace("\n## 摘要", "\n- **PR**：一份等大家確認的改動。\n\n## 摘要") + LIST, 0)))

    def test_short_start(self):
        """第一段之前只留幾句，讀的人很快就看到結論。"""
        text = WORDS + "整理的人只讀了資料，沒有改動任何檔案。" * 12 + "\n\n## 摘要\n\n等待太久。這次沒有需要你決定的事。\n" + LIST
        self.assertIn("第一段之前太長", "\n".join(plain.check(text, 0)))

    def test_part_of_another_word(self):
        self.assertEqual(plain.unexplained("專案用合併佇列（排隊等著放進正式版本的地方）。\n"), [])
        self.assertEqual(plain.unexplained(WORDS + "\n## 摘要\n\nPRINT 和 CIRCLE 不是縮寫。\n"), [])

    def test_suggestions_pass_the_number_check(self):
        """建議貼上的解釋裡不能有數字，不然貼上去之後，會被當成查不到出處的數字。"""
        self.assertEqual({word: said for word, said in plain.TERMS.items() if facts.read(said) or facts.counts(said)}, {})

    def test_suggestions_pass(self):
        """建議的寫法照抄，就要通過。"""
        for word, told in plain.TERMS.items():
            said = "\n".join(plain.check(f"這段文字用到{word}。\n", 0))
            self.assertEqual(plain.unexplained(said.split(f"「{word}」：", 1)[1].split("\n")[0]).count(word), 0, word)

    def test_suggestions_have_no_other_terms(self):
        """括號裡的解釋不能再用到別的專有名詞，不然括號裡還要有括號。"""
        for word, told in plain.TERMS.items():
            self.assertEqual([x for x in plain.TERMS if x != word and plain.named(x).search(told.split("。")[0])], [], word)

    def test_what_to_write(self):
        """被擋下來時，直接給一句可以貼上的解釋。"""
        said = "\n".join(plain.check(WORDS + "\n## 摘要\n\n主線的檢查失敗了。這次沒有需要你決定的事。\n", 0))
        self.assertIn("主線（大家共用的正式版本）", said)


class Sentences(unittest.TestCase):
    def test_arrows(self):
        """用文字說從多少變成多少。表格裡的數字可以用箭頭。"""
        self.assertEqual(plain.arrows("時間 101 → 31 秒。\n| 時間 | 101 秒 → 31 秒 |\n`a -> b`\n從 101 秒縮短到 31 秒。\n"), [1])

    def test_unfinished(self):
        """每一行都要是說完整的句子。標題、表格和程式不算。"""
        text = "## 摘要\n\n- 退回：還原那個 PR\n- 負責人把設定改回原本的內容。\n| 表格 | 不算 |\n**問題 1：測試很慢**\n\n**最有感的發現**\n\n原因有兩個：\n\n```\n程式不算\n```\n"
        self.assertEqual(plain.unfinished(text), [(3, "退回：還原那個 PR")])

    def test_too_long(self):
        long = "負責人" + "先確認設定，" * 12 + "再合併。"
        self.assertEqual([line for line, _ in plain.long_ones(f"短的句子。\n{long}\n")], [2])
        self.assertEqual(plain.long_ones("負責人先確認設定。" * 14), [])


class Fields(unittest.TestCase):
    def check(self, problems, ideas, count=1):
        return "\n".join(plain.check(f"{WORDS}\n## 摘要\n\n測試太慢，建議把測試分成兩份。這次沒有需要你決定的事。\n\n## 問題與原因\n{problems}\n## 建議\n{ideas}{LIST}", count))

    def test_complete(self):
        self.assertEqual(self.check(PROBLEM, IDEA), "")

    def test_problem(self):
        self.assertIn("問題 1 少了：有什麼影響", self.check(PROBLEM.replace("**有什麼影響**：作者每次都要多等兩分鐘。", "時間很長。"), IDEA))
        self.assertIn("問題 2 少了：發生了什麼事、有什麼影響、為什麼會發生", self.check(PROBLEM + "\n**問題 2：沒有人看**\n\n- 把握：中。只看了 10 個 PR。\n", IDEA))

    def test_idea(self):
        self.assertIn("建議 1 少了：怎麼復原", self.check(PROBLEM, IDEA.replace("- **怎麼復原**：負責人把兩行設定刪掉。\n", "")))
        self.assertIn("plan.json 有 2 項建議，報告只說明了 1 項", self.check(PROBLEM, IDEA, count=2))

    def test_empty_answer(self):
        """寫了欄位，後面沒有說完整，也不算。"""
        self.assertIn("建議 1 少了：誰要做什麼", self.check(PROBLEM, IDEA.replace("負責人在設定檔加上兩行。", "待定")))


class Summary(unittest.TestCase):
    def check(self, summary, full=False):
        return "\n".join(plain.check(f"{WORDS}\n## 摘要\n\n{summary}\n\n## 現況基準\n\n沒有。\n{LIST}", 0, full))

    def test_findings(self):
        """資料夠的時候，摘要要有三到五個發現，每個都有數字。資料不夠時可以不寫，不要硬湊。"""
        text = lambda *found: "等人審查最花時間。\n\n**最有感的發現**\n\n" + "\n".join(f"{i}. {x}" for i, x in enumerate(found, 1)) + "\n\n這次沒有需要你決定的事。"
        good = "**人比較慢。** 作者要等 21 小時。"
        self.assertIn("三到五個", self.check("等人審查最花時間。這次沒有需要你決定的事。", True))
        self.assertEqual(self.check("等人審查最花時間。這次沒有需要你決定的事。"), "")
        self.assertIn("三到五個", self.check(text(good, good), True))
        self.assertEqual(self.check(text(good, good)), "")
        self.assertEqual(self.check(text(good, good, good), True), "")
        self.assertIn("最多五個", self.check(text(*[good] * 6)))
        self.assertEqual(self.check(text(good, good, good) + "\n\n- 負責人先做第一件事。\n- 負責人再做第二件事。\n- 負責人最後檢查。", True), "")  # 後面接著的清單不是發現
        self.assertIn("第 2 個發現沒有數字", self.check(text(good, "審查的人很忙。", good), True))
        self.assertIn("放在表格前面", self.check("等人審查最花時間。\n\n| 重點 | 現在 |\n|---|---|\n| 等 | 久 |\n\n" + text(good, good, good).partition("\n\n")[2], True))

    def test_starts_with_the_answer(self):
        self.assertIn("摘要的第一句", self.check("| 重點 | 現在 |\n|---|---|\n| 等檢查 | 6 分 |\n\n這次沒有需要你決定的事。"))
        self.assertEqual(self.check("這個專案最需要縮短等檢查的時間。這次沒有需要你決定的事。"), "")

    def test_says_what_to_decide(self):
        self.assertIn("需要使用者決定", self.check("這個專案最需要縮短等檢查的時間。"))
        self.assertEqual(self.check("這個專案最需要縮短等檢查的時間。需要你決定的事有兩件，寫在「要決定的事」。"), "")


if __name__ == "__main__":
    unittest.main()
