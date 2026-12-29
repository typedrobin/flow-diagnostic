"""返工：三種撤回的寫法、修正寫明是哪個 PR 造成的、確認過的才算數。預期值都是用紙筆算的。"""
import json
import unittest

from fake_github import FakeRepo, day, mins
from helper import collect, compared, figures, kept, measured, rework
from test_projects import section

TITLE, RATE, SURE = "審查負擔、返工與外部貢獻者", "返工的 PR（%）", "返工的候選"


def team(name, n=20, **more):
    """n 個 PR，每 3 天一個，各改各的檔案。#n 在第 3n 天 2 點合併，主線的 commit 是 m<編號>。"""
    r = FakeRepo(name, **more)
    for i in range(1, n + 1):
        r.pr(i, day(i * 3, 1), day(i * 3), changed=[f"src/{i}.py"])
    return r


class WhichOne(unittest.TestCase):
    """從標題看撤回的是哪個 PR。"""

    def test_titles(self):
        for title, own, wanted in (('Revert "加功能 (#12)"', None, 12), ('Revert "加功能 (#12)" (#34)', 34, 12), ('Revert "Fix #9: 當掉 (#12)" (#34)', 34, 12), ('Revert "Revert "加功能 (#12)" (#34)" (#56)', 56, 34),
                                   ("Revert #12", None, 12), ("Reverts PR #12 (#34)", 34, 12), ("Revert “加功能 (#12)”", None, 12), ("還原「加功能 (#12)」", None, 12), ("撤回 #12 的改動", None, 12),
                                   ('Revert "Merge pull request #12 from acme/f12"', None, 12), ('Revert "加功能" (#34)', 34, None), ('Revert "加功能"', None, None), ("revert: feat(api): 加功能 (#34)", 34, None)):
            self.assertEqual(collect.undone(title, own), wanted, title)

    def test_said_in_the_text(self):
        """說明裡的寫法。第三種是 flutter/flutter 的真實格式，連結的文字會折行；下一行才提到的 issue 不算。"""
        for said, wanted in (("Reverts acme/app#12", [12]), ("This reverts commit 1234567.\n\nReverted https://github.com/acme/app/pull/12 on behalf of someone", [12]),
                             ("Reverts: [[flutter_tools] Replace ResidentWebRunner with\nWebFlutterDevice](https://github.com/acme/app/pull/12)\n\nInitiated by: someone", [12]),
                             ("Reverts other/repo#12", []), ("This reverts commit 1234567.\nFixes #99", []), ("This reverts commit 1234567.\n\n[See #99](https://github.com/acme/app/issues/99)", [])):
            self.assertEqual(collect.mentioned(collect.UNDONE, said, "acme/app"), wanted, said)

    def test_not_a_revert(self):
        for title in ("加功能 (#12)", "fix: revert button (#12)", "Reverse the list #12", "Add a way to revert #12"):
            self.assertIsNone(collect.undone(title), title)

    def test_who_caused_it(self):
        """修正寫明是哪個 PR 造成的。這些說法都來自真實專案的提交紀錄；只是提到別的 PR 或 issue 的不算。"""
        for said, wanted in (("A regression caused by #68259", [68259]), ("This is a regression from #67453.", [67453]), ("Likely introduced with #180631", [180631]), ("has been silently disabled on every Windows build since #158210", [158210]),
                             ("The bug was introduced in https://github.com/acme/app/pull/12", [12]), ("Broken by acme/app#12", [12]), ("這個錯誤是 #12 造成的", [12]), ("#12 弄壞了登入", [12]), ("Few bugs from #14985:", [14985]),
                             ("Fixes #12", []), ("Closes #12", []), ("Part of #12", []), ("Related to #12", []), ("Same fix as #12", []), ("Caused by other/repo#12", []), ("Adds a regression test for #12", []), ("Follow-up to #12", [])):
            self.assertEqual(collect.blamed(said, "acme/app"), wanted, said)


class Reverts(unittest.TestCase):
    """三種撤回的寫法都要認得，直接推上主線的也算。"""

    def found(self, r):
        m, text = measured(r)
        return m, section(text, TITLE)

    def test_number_in_the_title(self):
        """標題寫原本的編號，說明只寫程式版本的代號（用指令撤回時就是這樣）。21 個裡 1 個，4.8%。"""
        r = team("title")
        r.pr(30, day(16, 1), day(16), changed=["src/other.py"], title='Revert "改 (#5)"', body="This reverts commit 1234567890abcdef.")
        m, said = self.found(r)
        self.assertEqual((m["合併滿 7 天的 PR（個）"], m[RATE]), (21, 4.8))
        self.assertIn("#5 → #30（隔 24.0 小時）", said)

    def test_only_the_version(self):
        """只寫程式版本的代號：從主線的 commit 找出是哪個 PR。代號可以只寫前幾碼。"""
        r = team("sha", 4)
        for i in range(5, 21):
            r.pr(i, day(i * 3, 1), day(i * 3), changed=[f"src/{i}.py"])
        r.prs[5]["merge_commit_sha"] = "abcdef1234567890abcdef1234567890abcdef12"
        r.pr(30, day(16, 1), day(16), changed=["src/other.py"], title='Revert "改"', body="This reverts commit abcdef1234.")
        m, said = self.found(r)
        self.assertEqual(m[RATE], 4.8)
        self.assertIn("#5 → #30（隔 24.0 小時）", said)

    def test_pushed_straight_to_main(self):
        """直接推上主線的撤回：沒有 PR，也要算。20 個 PR 裡 1 個，5%。"""
        r = team("push")
        r.push("fedcba9876543210", day(16), "alice", 'Revert "改 (#5)"\n\nThis reverts commit m5.', changed=["src/5.py"])
        m, said = self.found(r)
        self.assertEqual((m["合併滿 7 天的 PR（個）"], m[RATE]), (20, 5))
        self.assertIn("#5 → 直接推上主線的 fedcba9（隔 24.0 小時）", said)

    def test_opened_by_a_bot(self):
        """撤回的 PR 是機器人開的，也要算。"""
        r = team("bot")
        r.pr(30, day(16, 1), day(16), user="revert[bot]", changed=["src/5.py"], title='Reverts "改 (#5)"')
        m, said = self.found(r)
        self.assertEqual(m[RATE], 5)
        self.assertIn("#5 → #30", said)

    def test_back_again(self):
        """撤回之後改好再放回去：只算原本的 PR 一次，撤回的那個 PR 不算返工。22 個裡 1 個，4.5%。"""
        r = team("again")
        r.pr(30, day(16, 1), day(16), changed=["src/5.py"], title='Revert "改 (#5)"')
        r.pr(31, day(17, 1), day(17), changed=["src/5.py"], title='Revert "Revert "改 (#5)" (#30)"')
        m, said = self.found(r)
        self.assertEqual((m["合併滿 7 天的 PR（個）"], m[RATE]), (22, 4.5))
        self.assertNotIn("#30 →", said)

    def test_cannot_tell_which(self):
        """看不出撤回哪一個的，說有幾次，不能當作沒有。"""
        r = team("unknown")
        r.pr(30, day(16, 1), day(16), changed=["src/x.py"], title='Revert "改"')
        r.push("fedcba9876543210", day(40), "alice", 'Revert "很久以前的改動"\n\nThis reverts commit 9999999999.', changed=["src/y.py"])
        m, said = self.found(r)
        self.assertEqual(m[RATE], 0)
        self.assertIn("另有 2 次撤回，看不出撤回的是哪個 PR", said)

    def test_long_ago(self):
        """寫明編號、但撤回的是期間以前的 PR：不是這段期間的返工，也不是看不出來。"""
        r = team("older")
        r.pr(300, day(16, 1), day(16), changed=["src/x.py"], title='Revert "改 (#250)"')
        m, said = self.found(r)
        self.assertEqual(m[RATE], 0)
        self.assertNotIn("次撤回，看不出", said)


class Clues(unittest.TestCase):
    """候選照可能性排：不太可能的排後面並說明原因，不直接拿掉。"""
    ADDED, OTHER = "@@ -1,2 +1,3 @@\n 開頭的內容在這裡\n+total = price * count\n 結尾的內容在這裡", "@@ -90,2 +90,3 @@\n 很後面的另一段內容\n+something_else = True\n 很後面的下一段內容"

    def repo(self):
        r = team("clues")
        for n, by in ((3, 41), (5, 42), (7, 43), (9, 44)):
            r.pr(by, day(n * 3 + 1, 1), day(n * 3 + 1), changed=[f"src/{n}.py"], title="fix: 修正")
            r.patches[n, f"src/{n}.py"] = self.ADDED
            r.patches[by, f"src/{n}.py"] = self.OTHER if by == 41 else "@@ -1,3 +1,3 @@\n 開頭的內容在這裡\n-total = price * count\n+total = price * max(count, 0)\n 結尾的內容在這裡"
        r.prs[42]["body"], r.reported[900] = "Fixes #900", day(1)
        r.prs[43]["title"] = "fix: bump foo for RUSTSEC-2026-0001"
        return r

    def test_order_and_reasons(self):
        m, text = measured(self.repo())
        said = section(text, TITLE)
        self.assertEqual((m["返工的候選（個）"], len(m[SURE])), (4, 4))  # 一個都沒有拿掉
        self.assertIn("比較可能的 1 組：#9 → #44（隔 24.0 小時）：改到或緊鄰前一個 PR 寫的 1 行", said)
        less = said.split("不太可能的 3 組")[1]
        for reason in ("#3 → #41（隔 24.0 小時）：沒有改到前一個 PR 寫的內容", "#5 → #42（隔 24.0 小時）：#900 在前一個 PR 合併之前就有人回報", "#7 → #43（隔 24.0 小時）：在處理套件的安全通報"):
            self.assertIn(reason, less)

    def test_cannot_read(self):
        """讀不到改了哪幾行時，不能說不太可能。"""
        r = self.repo()
        r.patches.clear()
        r.prs[42]["body"] = ""
        said = section(measured(r)[1], TITLE)
        self.assertIn("看不出可能性的 3 組", said)

    def test_raw_has_no_code(self):
        """存下來的只有每一行的代號，沒有程式內容。"""
        raw = kept(self.repo())
        self.assertNotIn("price", str(raw))
        self.assertIn("比較可能的 1 組", measured(self.repo(), replay=raw)[1])


class Causes(unittest.TestCase):
    def test_another_file(self):
        """修正改的是別的檔案，但是說明寫了是哪個 PR 造成的（nodejs.org 的 #9342 就是這樣）。21 個裡 1 個。"""
        r = team("cause")
        r.pr(30, day(17, 1), day(17), changed=["src/new.py"], title="fix: 選錯安裝方式", body="This bug was introduced in #5.")
        m, text = measured(r)
        self.assertEqual(m[RATE], 4.8)
        self.assertIn("#5 → #30（隔 2.0 天）", section(text, TITLE))

    def test_stated_beats_files(self):
        """寫明的那一個，比改到同樣檔案的那一個優先。"""
        r = team("stated")
        r.pr(30, day(17, 1), day(17), changed=["src/4.py"], title="fix: 算錯", body="Regression from #5")
        self.assertEqual(measured(r)[0][SURE], [[5, 30, 48]])


class Confirmed(unittest.TestCase):
    """程式找到的只是候選，打開看過、確認是返工的才算數。"""

    def repo(self):
        """20 個 PR，#2 和 #5 隔天各有一個修正，改到同一個檔案：22 個裡有 2 個候選，9.1%。只有 #5 是真的，就是 4.5%。"""
        r = team("sure")
        r.pr(30, day(7, 1), day(7), changed=["src/2.py"], title="fix: 別的錯")
        r.pr(31, day(16, 1), day(16), changed=["src/5.py"], title="fix: #5 少算一天")
        return r

    def test_candidates(self):
        m, text = measured(self.repo())
        self.assertEqual((m[RATE], m[SURE], m["返工的候選（個）"]), (9.1, [[2, 30, 24], [5, 31, 24]], 2))
        said = section(text, TITLE)
        self.assertIn("可能是返工的有 2 個", said)
        self.assertIn("逐一打開", said)

    def test_settled(self):
        """把確認的結果套進去：只算「是」的。同樣的結果套兩次，數字不變。"""
        m = measured(self.repo())[0]
        plan = {"返工確認": [{"原本": 2, "後來": 30, "是返工": "不是", "怎麼看出來的": "修的是更早的錯"}, {"原本": 5, "後來": 31, "是返工": "是", "怎麼看出來的": "說明寫了修 #5"}]}
        once = rework.settle(m, plan["返工確認"])
        self.assertEqual((once[RATE], [round(x, 1) for x in once["起伏"][RATE]]), (4.5, [round(x, 1) for x in figures.rate_spread(1, 22)]))
        self.assertEqual(rework.settle(once, plan["返工確認"]), once)
        self.assertEqual(m[RATE], 9.1)  # 原本的不能被改掉

    def test_not_yet(self):
        """還有沒確認的，就沒有可以用的數字。"""
        m = measured(self.repo())[0]
        self.assertIsNone(rework.settle(m, [{"原本": 5, "後來": 31, "是返工": "是"}])[RATE])
        self.assertEqual(rework.unsettled(m, [{"原本": 5, "後來": 31, "是返工": "是"}]), [[2, 30, 24]])

    def test_none_found(self):
        """沒有候選，就不必確認：0%。"""
        m = measured(team("clean"))[0]
        self.assertEqual((m[RATE], m[SURE], rework.settle(m, [])[RATE]), (0, [], 0))

    def test_too_many(self):
        """候選太多時平均抽 20 組來確認，再照比例算。40 個裡面抽到的 20 組有 5 組是真的，就是四分之一。"""
        r = FakeRepo("many")
        for i in range(1, 41):  # 每 12 小時一個 PR，兩小時後各有一個修正
            r.pr(i, day(1) + mins(720 * i), day(1) + mins(720 * i + 10), changed=[f"src/{i}.py"])
            r.pr(100 + i, day(1) + mins(720 * i + 100), day(1) + mins(720 * i + 120), changed=[f"src/{i}.py"], title="fix")
        m = measured(r)[0]
        self.assertEqual((m["返工的候選（個）"], len(m[SURE]), m["合併滿 7 天的 PR（個）"], m[RATE]), (40, 20, 80, 50))
        sure = [{"原本": a, "後來": b, "是返工": "是" if i % 4 == 0 else "不是"} for i, (a, b, _) in enumerate(m[SURE])]
        self.assertEqual(rework.settle(m, sure)[RATE], 12.5)  # 50% 的四分之一


class NextTime(unittest.TestCase):
    """下次比較時，兩次都用確認過的數字。"""

    def repo(self, name="next"):
        """上次（第 1 到 45 天）：每天一個 PR，4 組候選、只有 1 組是真的。這次（46 天以後）：2 組候選，都是真的。"""
        r = FakeRepo(name)
        for i in range(1, 81):
            r.pr(i, day(i, 1), day(i), changed=[f"src/{i}.py"])
        for i, first in enumerate((5, 10, 15, 20, 50, 60)):
            r.pr(200 + i, day(first + 1, 3), day(first + 1, 4), changed=[f"src/{first}.py"], title="fix: 算錯")
        r.pr(300, day(45, 5), day(45, 6), changed=["ci.yml"], title="改善")
        return r

    def last(self, r, **more):
        m, _ = measured(r, "--until", "2026-02-14T00:00:00Z", days="45")
        plan = {"kind": "計畫", "建議": [{"編號": "1", "做什麼": "加測試", "看哪裡": ["ci.yml"], "預計做完": "2026-02-14"}], "目標": [], "自己量的": [], **more}
        return {"metrics.json": m, "plan.json": plan}

    SEEN = [{"原本": a, "後來": b, "是返工": "是" if a == 5 else "不是", "怎麼看出來的": "看過"} for a, b in ((5, 200), (10, 201), (15, 202), (20, 203))]
    NOW = [{"原本": a, "後來": b, "是返工": "是", "怎麼看出來的": "看過"} for a, b in ((50, 204), (60, 205))]

    def row(self, text):
        return next(line for line in text.split("\n") if line.startswith("| " + figures.label(RATE)))

    def test_both_confirmed(self):
        """上次：第 1 到 37 天的 37 個 PR 加上 4 個修正，41 個裡 1 個是真的，2.4%。這次：第 46 到 80 天的 35 個加上 2 個修正，37 個裡 2 個，5.4%。"""
        r = self.repo()
        text = compared(r, self.last(r, 返工確認=self.SEEN), "1=#300", plan={"返工確認": self.NOW})[0]
        self.assertIn("| 2.4% | 5.4% |", self.row(text))
        self.assertNotIn("還要確認的返工", text)

    def test_older_version(self):
        """4.0 的返工沒有人打開確認過。沒有上次的原始資料可以重算時，不能直接比，也要說明原因。"""
        last = self.last(self.repo())
        last["metrics.json"] = {k: v for k, v in last["metrics.json"].items() if not k.startswith("返工的候選")} | {"版本": "4.0"}
        text = compared(self.repo(), last, "1=#300", plan={"返工確認": self.NOW})[0]
        self.assertIn("算法不同，不能比", self.row(text))
        self.assertIn(figures.label(RATE), text.partition("不能直接比：")[2].partition("\n")[0])

    def test_ask_first(self):
        """上次或這次有還沒確認的，先列出來請人打開看，不能拿候選來比。"""
        text = compared(self.repo(), self.last(self.repo()), "1=#300", plan={"返工確認": self.NOW[:1]})[0]
        self.assertIn("還沒確認", self.row(text))
        listed = text.partition("## 還要確認的返工")[2].partition("\n## ")[0]
        for pair in ("#5 → #200", "#20 → #203", "#60 → #205"):
            self.assertIn(pair, listed)
        self.assertNotIn("#50 → #204", listed)


class Kept(unittest.TestCase):
    def test_no_text_is_stored(self):
        """內文只留下看得出來的編號和代號，不存文字。"""
        r = team("quiet")
        r.pr(30, day(16, 1), day(16), changed=["src/5.py"], title='Revert "改 (#5)"', body="This reverts commit abcdef1234.\n秘密計畫 introduced in #7")
        saved = json.dumps(kept(r), ensure_ascii=False)
        self.assertIn("abcdef1234", saved)
        self.assertNotIn("秘密計畫", saved)


if __name__ == "__main__":
    unittest.main()
