"""報告裡的每個數字都要查得到出處，而且講的是同一件事：從文字裡認出時間、百分比和次數，和資料對一遍。預期值是用紙筆算的。"""
import unittest

from helper import facts, figures

PLAN = {"目標": [{"指標": "等待時間中位數（秒）", "原本": 216, "預期": 132, "目標": "<= 145", "需要": 20}, {"指標": "疑似偶發失敗（%）", "原本": 1.2, "預期": 0, "目標": "<= 0", "需要": 250}],
        "自己量的": [{"指標": "本機跑完全部測試（秒）", "數值": 101, "看了幾筆": 5}], "失敗原因": [{"原因": "看不出來", "次數": 21}]}
METRICS = {"等待時間中位數（秒）": 216.0, "開出到合併中位數（分）": 64.6, "通過的檢查（次）": 107, "疑似偶發失敗（%）": 1.2, "每天合併的 PR": 3.2, "決定等待時間的工作": "build", "合併佇列中位數（分）": None,
           "起伏": {"等待時間中位數（秒）": [198.0, 231.0]}, "最近每天": {"合併的一般 PR（個）": 3.13}}
TEXTS = {"metrics.md": "中位數 **3 分 36 秒**，最慢的 5% **4 分 15 秒**。\n| test | 39% | 1,489 |\n", "附錄.md": "| 編號 | 結果 |\n| 47 | 測試占 18% |\n| 測試數 | 1775 |\n重複跑了 70 次。"}


class Read(unittest.TestCase):
    def values(self, text, kind):
        return [round(f["value"], 2) for f in facts.read(text) if f["kind"] == kind]

    def test_time(self):
        for text, seconds in {"3 分 36 秒": [216], "3分36秒": [216], "1 小時 20 分": [4800], "2 天 3 小時": [183600], "6m 21s": [381], "6m21s": [381], "1 hour 5 minutes": [3900], "2 個小時": [7200],
                              "3 分半": [210], "1.5 小時": [5400], "7–9 分鐘": [420, 540], "7-9 分鐘": [420, 540], "10 到 15 秒": [10, 15], "94.7、100.7、102.5 秒": [94.7, 100.7, 102.5],
                              "2 分 1 秒到 2 分 23 秒": [121, 143], "1,200 秒": [1200], "中位數**216 秒**，共16 天": [216, 1382400], "期間 2026-02-10 到 2026-03-31，49 天": [4233600]}.items():
            self.assertEqual(self.values(text, "時間"), seconds, text)

    def test_share_and_count(self):
        for text, expected in {"少 34–44%": [34, 44], "+12%，-5 個百分點": [12, 5], "20 percent": [20]}.items():
            self.assertEqual(self.values(text, "比例"), expected, text)
        self.assertEqual(self.values("164 次裡 2 次，1,775 個測試", "個數"), [164, 2, 1775])

    def test_not_a_measurement(self):
        """日期、編號、第幾個、設定值和網址都不是量到的數字。"""
        for text in ("第 30 天", "12 月 24 日", "#103、#104", "8 分支", "2 分之 1", "`timeout: 10 分鐘`", "[說明](https://x.test/40%25/30 次)", "<!-- 30 次 -->", "版本 3.0", "版本 8", "版本：8。", "bef2024", "每 3 個月", "v2 小時"):
            self.assertEqual(facts.read(text), [], text)


class Lost(unittest.TestCase):
    """數字有沒有出現過，先不管講的是什麼。"""

    def lost(self, text):
        return [said for _, said, _ in facts.lost(text, facts.known(TEXTS, METRICS, PLAN), topics=False)]

    def test_found(self):
        """照抄、換單位、四捨五入、約略的說法，都查得到。"""
        for text in ("3 分 36 秒", "216 秒", "3.6 分鐘", "4 分鐘", "約 4 分鐘", "超過 3 分鐘", "4 分 15 秒", "64 分 36 秒", "39%", "約 40%", "18%", "1,489 個", "1,775 個測試", "70 次", "107 次", "250 次檢查", "101 秒", "21 次",
                     "少 33%", "少 39%", "2 分 25 秒以內", "少 1.2 個百分點", "198 到 231 秒"):  # (216-145)/216 = 32.9%；(216-132)/216 = 38.9%
            self.assertEqual(self.lost(text), [], text)

    def test_not_found(self):
        for text, said in {"等待時間 5 分 36 秒。": ["5 分 36 秒"], "將近 6 分鐘": ["6 分鐘"], "占 45%": ["45%"], "1,776 個測試": ["1,776 個"], "116 秒，占 61%": ["116 秒", "61%"], "7–9 分鐘": ["7 分鐘", "9 分鐘"], "跑了 47 次": ["47 次"], "跑了 36 次": ["36 次"]}.items():  # 47 是檢查的編號，36 是 3 分 36 秒的一部分
            self.assertEqual(self.lost(text), said, text)

    def test_too_small_to_tell(self):
        """0%、100% 和不到 20 的次數到處都有，查了也沒有意義。"""
        self.assertEqual(self.lost("0% 到 100%，3 個問題、19 次"), [])

    def test_line_numbers(self):
        self.assertEqual(facts.lost("第一行\n\n等 5 分 36 秒", facts.known(TEXTS, METRICS, PLAN)), [(3, "5 分 36 秒", [])])

    def test_date_line_is_checked_elsewhere(self):
        """「建議下次診斷」那一行有自己的檢查。"""
        self.assertEqual(self.lost("**建議下次診斷：2 月 2 日以後**（20 件大約要 40 天）"), [])
        self.assertEqual(self.lost("<!-- 建議下次診斷 -->Next: about 40 days"), [])


STEPS = """## 步驟

| 步驟 | 中位數 | 占等待時間 |
|---|---|---|
| 格式檢查 | 51 秒 | 24% |
| 建置 | 38 秒 | 18% |
| lint | 12 秒 | 6% |

| 週一 | 通過的檢查 | 等檢查的時間 |
|---|---|---|
| 2026-12-07 | 48 | 98 秒 |

後端排隊要 8 秒。
"""


class Topic(unittest.TestCase):
    """數字一樣還不夠，講的要是同一件事：共同的詞要夠多。"""

    def lost(self, text):
        return [(said, where) for _, said, where in facts.lost(text, facts.known({"metrics.md": STEPS}, {"疑似偶發失敗（%）": 1.2, "等待時間中位數（秒）": 216}, {}))]

    def test_same_thing(self):
        for text in ("格式檢查要 51 秒，占 24%", "- 建置：38 秒", "lint 12 秒", "疑似偶發失敗 1.2%", "等待時間中位數 3 分 36 秒", "後端只排隊 8 秒"):
            self.assertEqual(self.lost(text), [], text)

    def test_other_thing(self):
        """24% 是格式檢查的，寫成建置的就要擋下來，並說出資料裡是什麼。"""
        self.assertEqual(self.lost("建置占 24%"), [("24%", ["格式檢查"])])
        self.assertEqual(self.lost("| 前端排隊 | 98 秒 |"), [("98 秒", ["2026-12-07"])])
        self.assertEqual(self.lost("部署要 9 分鐘"), [("9 分鐘", [])])  # 資料裡根本沒有

    def test_short_name_with_a_note(self):
        """步驟叫「建置（警告視為錯誤）」，報告只寫「建置」也認得。"""
        source = facts.known({"metrics.md": "| 建置（警告視為錯誤） | 38 秒 |"}, {}, {})
        self.assertEqual(facts.lost("最花時間的是建置，38 秒", source), [])
        self.assertEqual(facts.lost("最花時間的是部署，38 秒", source), [(1, "38 秒", ["建置（警告視為錯誤）"])])

    def test_plain_words(self):
        """量測結果的名稱，換成白話也認得：偶發失敗是誤報，等待時間是等檢查。"""
        for text in ("疑似誤報 1.2%", "每次等檢查，中位數 216 秒"):
            self.assertEqual(self.lost(text), [], text)

    def test_common_words_prove_nothing(self):
        """「現在」「中位數」「這次」到處都有，不能證明是同一件事。"""
        self.assertEqual(self.lost("現在的中位數，這次大約 216 秒"), [("216 秒", ["作者推送改動之後，等自動檢查跑完的時間（中位數）"])])
        source = facts.known({"metrics.md": "| Run actions/checkout@v5 | 41 秒 |"}, {}, {})  # 步驟沒有取名字時，GitHub 都叫 Run
        self.assertEqual(facts.lost("Run npm ci 要 41 秒", source), [(1, "41 秒", ["Run actions/chec…"])])
        self.assertEqual(facts.lost("checkout 要 41 秒", source), [])

    def test_only_a_few_words_in_common(self):
        """白話的句子都會寫到「測試」。共同的詞比最像的那一行少很多，就只是剛好寫到，不是在講同一件事。"""
        source = facts.known({"附錄.md": "- 最慢的 48 個測試都在等時間過去，合計 116 秒。\n- 單獨執行 1,489 個測試，要 94.2 秒。"}, {}, {})
        found = lambda text: [(said, where) for _, said, where in facts.lost(text, source)]
        self.assertEqual(found("有 48 個測試都在等時間過去，合計 116 秒。"), [])
        self.assertEqual(found("有 1,489 個測試都在等時間過去，合計 116 秒。"), [("1,489 個", ["單獨執行 1,489 個測試，要…"])])

    def test_each_sentence_or_the_whole_line(self):
        """一行有好幾句話的時候，出處像其中一句就可以。那一句沒有再說一次在講什麼的話，看整行。"""
        source = facts.known({"附錄.md": "| 後端通過的測試 | 1,775 個 |\n| 故意放進 4 種時間錯誤，改之前和改之後由幾個測試抓到 | 25 個 |\n| 後端的測試要跑多久 | 98 秒 |\n| 第一週通過的檢查 | 48 次 |"}, {}, {})
        for text in ("通過的測試還是 1,775 個。故意放進 4 種時間錯誤，改之前和改之後都由同樣的 25 個測試抓到。", "**後端的測試變慢了。** 第一週的中位數是 98 秒。"):
            self.assertEqual(facts.lost(text, source), [], text)

    def test_full_names(self):
        """每個指標的完整名稱，配自己的數字要認得；配別的指標的數字，要擋下來。名稱裡到處都有的詞（自動檢查、時間、比例），不能證明是同一件事。"""
        keys = ["等待時間中位數（秒）", "排隊中位數（秒）", "開出到合併中位數（分）", "等第一次審查中位數（分）", "等核准跑檢查中位數（分）", "合併佇列中位數（分）", "合併到上線中位數（小時）", "返工隔多久中位數（小時）"]
        rates = ["PR 檢查失敗（%）", "疑似偶發失敗（%）", "沒有獨立驗證的 PR（%）", "返工的 PR（%）", "審查最多的人占（%）", "只改文件的 PR 占執行次數（%）", "外部 PR 超過 7 天沒人回應（%）"]
        for group, unit in ((keys, None), (rates, "%")):
            values = {key: 23 + 7 * i for i, key in enumerate(group)}
            source = facts.known({}, values, {})
            said = lambda key, value: f"{figures.label(key)}是 {figures.shown(key, value)}。"
            for key in group:
                self.assertEqual(facts.lost(said(key, values[key]), source), [], key)
                mixed = [other for other in group if other != key and not facts.lost(said(key, values[other]) if unit else f"{figures.label(key)}是 {figures.shown(other, values[other])}。", source)]
                self.assertEqual(mixed, [], key)

    def test_numbers_of_last_time(self):
        """上次的數字只能寫在改善分析，或寫明是上次的。照抄成這次的現況，要擋下來。"""
        source = facts.known({"compare.md": "| 指標 | 上次 | 這次 |\n|---|---|---|\n| PR 檢查失敗 | 3.6% | 3.3% |", "metrics.md": "| PR 檢查失敗 | 3.3% |"}, {}, {})
        found = lambda text, **more: [(said, where) for _, said, where in facts.lost(text, source, **more)]
        wrong = "## 改善分析\n\nPR 檢查失敗 3.6% → 3.3%\n\n## 現況基準\n\nPR 檢查失敗 3.6%"
        self.assertEqual(found(wrong), [("3.6%", ["和上次的比較：PR 檢查失敗"])])
        self.assertEqual(found("## 現況基準\n\nPR 檢查失敗 3.3%，上次的檢查失敗是 3.6%"), [])
        self.assertEqual(found(wrong, topics=False), [])  # 別的語言，看不出哪一段是改善分析

    def test_where(self):
        """提示要讓人看得懂：附錄的逐項檢查說第幾項，長的句子只留開頭，不帶標記。"""
        texts = {"附錄.md": "| 47 | 修測試 | 紀錄 | 占 18% | 採用 |", "metrics.md": "- **排隊時間**：每一次大約都要等候 41 秒左右才會開始執行。"}
        self.assertEqual([where for _, _, where in facts.lost("部署占 18%\n部署 41 秒", facts.known(texts, {}, {}))], [["附錄第 47 項"], ["排隊時間：每一次大約都要等候 4…"]])

    def test_rows_of_numbers_use_the_header(self):
        """整列都是數字的，看表頭：等待、檢查。"""
        self.assertEqual(self.lost("三週前等待時間是 98 秒"), [])
        self.assertEqual(self.lost("| 日期 | 等待時間 |\n|---|---|\n| 12/07 | 98 秒 |"), [])
        self.assertEqual(self.lost("失敗的檢查花了 98 秒"), [("98 秒", ["2026-12-07"])])  # 只有「檢查」一樣，不夠


class Holds(unittest.TestCase):
    def test_same(self):
        """「改善分析」的一列有沒有照抄：單位可以換，數字不能變。"""
        for text, line in (("3 分 36 秒", "| 等待 | 216 秒 → 2 分 10 秒 |"), ("3.2", "| 每天合併 | 3.2 → 4 |"), ("—", "| 隨便 |"), ("-40%", "少 40%"), ("1.2%", "1.2% → 0%")):
            self.assertTrue(facts.same(text, line), text)
        for text, line in (("3 分 36 秒", "| 等待 | 3 分 46 秒 |"), ("3.2", "| 每天合併 | 3.3 |"), ("1.2%", "2.1%")):
            self.assertFalse(facts.same(text, line), text)

    def test_row(self):
        row = "| 每次等檢查 | 216 秒 | 121–143 秒（少 34–44%） | 2 分 25 秒以內 | 3.2 | 20 個 PR |"
        for metric, value in (("等待時間中位數（秒）", 216), ("等待時間中位數（秒）", 145), ("隨便（分）", 3.6), ("每天合併的 PR", 3.2), ("返工的 PR（%）", 34)):
            self.assertTrue(facts.holds(row, metric, value), (metric, value))
        for metric, value in (("等待時間中位數（秒）", 230), ("返工的 PR（%）", 20), ("每天合併的 PR", 4)):
            self.assertFalse(facts.holds(row, metric, value), (metric, value))
        self.assertFalse(facts.holds("約 4 分鐘", "等待時間中位數（秒）", 300))  # 約略的說法，不能當成目標的數字


if __name__ == "__main__":
    unittest.main()
