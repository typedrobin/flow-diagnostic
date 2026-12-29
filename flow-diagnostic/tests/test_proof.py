"""把握照證據決定：每個問題都要指出證據是哪一筆紀錄，寫得比紀錄撐得起的還高，就不能打包。"""
import copy
import json
import unittest

import test_pack
from helper import pack, previous, proof, trial
from test_pack import PLAN, REPORT, START, SURE, appendix, aims
from test_trial import AFTER, BEFORE, counted, timed

FAST = timed(BEFORE, AFTER, 名稱="跑完全部測試", 改了什麼={"檔案": 1, "加": 1, "刪": 0})
FIXED = counted(10, 0, 10, 名稱="通知測試")
WAITING = {"問題": 1, "重點": "等待時間", "把握": "高", "試跑": ["跑完全部測試"], "卡在哪": "測試在等假的時鐘走完一小時"}
SAID = f"**把握：高**。{trial.short(FAST).rstrip('。')}"
PATCH = "diff --git a/x b/x\n+改了\n"


def files(*trials, patch=PATCH):
    return {name: text for t in trials for name, text in ((f"試跑-{t['名稱']}.json", json.dumps(t, ensure_ascii=False)), (f"試跑-{t['名稱']}.patch", patch))}


def plan(*proof, **more):
    return {**PLAN, "證據": list(proof), **more}


def problem(said):
    return REPORT.replace(SURE, said)


class TimeProof(test_pack.Packing):
    def test_backed_by_a_trial(self):
        """真的試跑過：把握可以寫高。完整的記錄自動放進附錄，紀錄和試過的改動放進壓縮檔。"""
        made, said = self.packed(problem(SAID), plan=plan(WAITING), files=files(FAST))
        self.assertIsNotNone(made, said)
        self.assertIn("## 試跑的記錄", made["附錄.md"])
        self.assertIn("### 試跑：跑完全部測試", made["附錄.md"])
        self.assertEqual(made["原始資料/試跑-跑完全部測試.patch"], PATCH)
        self.assertEqual(json.loads(made["原始資料/試跑-跑完全部測試.json"])["每一次"], FAST["每一次"])
        self.assertIn("| 試跑-跑完全部測試.patch |", made["附錄.md"])
        self.assertEqual([t["名稱"] for t in previous.read(str(self.made))["試跑"]], ["跑完全部測試"])

    def test_broken_in_six_ways(self):
        """把證據改壞，每一種都要擋下來。"""
        change = lambda **more: {**copy.deepcopy(FAST), **more}
        once, failed, fewer = change(每一次=FAST["每一次"][:2]), change(), change()
        for r in [r for r in failed["每一次"] if r["哪一邊"] == "改後"][:2]:
            r.update(成功=False, 結束碼=1)
        for r in fewer["每一次"]:
            r["做了幾個"] = 1775 if r["哪一邊"] == "改前" else 1475
        for expected, broken in {"最高只能寫「低」": files(once), "2 次沒有成功": files(failed), "只做了 1,475 個": files(fewer), "找不到試跑「跑完全部測試」": {},
                                 "兩邊的時間有重疊": files(timed([16, 17, 18, 19, 20], [15, 14, 19.5, 17.5, 13], 名稱="跑完全部測試"))}.items():
            self.refused(expected, report=problem(SAID), plan=plan(WAITING), files=broken)
        self.refused("最高只能寫「中」", report=problem("**把握：高**。看紀錄換算的"), plan=plan({**PLAN["證據"][0], "把握": "高"}))

    def test_one_round_each_by_editing_the_number(self):
        """把輪數也改成 1，一樣擋得下來。"""
        t = timed(BEFORE[:1], AFTER[:1], 名稱="跑完全部測試")
        self.refused("只跑 1 次", report=problem(SAID), plan=plan(WAITING), files=files(t))

    def test_three_rounds(self):
        t = timed(BEFORE[:3], AFTER[:3], 名稱="跑完全部測試")
        said = trial.short(t).rstrip("。")
        self.refused("最高只能寫「中」", report=problem(f"**把握：高**。{said}"), plan=plan(WAITING), files=files(t))
        self.assertIsNotNone(self.packed(problem(f"**把握：中**。{said}"), plan=plan({**WAITING, "把握": "中"}), files=files(t))[0])

    def test_say_what_it_waits_for(self):
        """說不出卡在哪，把握最高寫中。程式量不到核心的時候，要另外寫怎麼看出來的。"""
        self.refused("卡在哪", report=problem(SAID), plan=plan({**WAITING, "卡在哪": ""}), files=files(FAST))
        blind = copy.deepcopy(FAST)
        for r in blind["每一次"]:
            r["運算秒"] = r["整台電腦的運算秒"] = None
        report = problem(f"**把握：高**。{trial.short(blind).rstrip('。')}")
        self.refused("怎麼看出來的", report=report, plan=plan(WAITING), files=files(blind))
        self.assertIsNotNone(self.packed(report, plan=plan({**WAITING, "怎麼看出來的": "拿掉那段等待，時間就少了那麼多"}), files=files(blind))[0])

    def test_report_and_plan_agree(self):
        self.refused("報告寫「中」", plan=plan(WAITING), files=files(FAST))
        self.refused("沒有寫到試跑「跑完全部測試」的數字", report=problem("**把握：高**。真的試改過"), plan=plan(WAITING), files=files(FAST))
        self.refused("問題 1 沒有證據", plan=plan())
        self.refused("報告沒有問題 2", plan=plan(*PLAN["證據"], {**PLAN["證據"][0], "問題": 2}))
        self.refused("「重點」", plan=plan({**PLAN["證據"][0], "重點": "速度"}))
        self.refused("要寫「根據」", plan=plan({**PLAN["證據"][0], "根據": ""}))
        self.refused("可靠度要用比失敗的試跑", report=problem(SAID), plan=plan({**WAITING, "重點": "可靠度"}), files=files(FAST))

    def test_useless_ones_are_kept(self):
        """試過沒有用的，也放進附錄和壓縮檔；不能拿來當建議的根據。"""
        same = timed([2.01, 2.16, 1.94, 2.06, 2.03], [1.99, 1.81, 1.94, 1.93, 1.93], 名稱="換工具")
        made, said = self.packed(files=files(same))
        self.assertIsNotNone(made, said)
        self.assertIn("### 試跑：換工具", made["附錄.md"])
        self.refused("不能當建議的根據", plan={**PLAN, "建議": [{**PLAN["建議"][0], "試跑": ["換工具"]}]}, files=files(same))

    def test_private_things_in_trials(self):
        """資料夾的位置拿掉；改動裡的電子郵件和像密鑰的內容換掉，並且說出來。"""
        t = copy.deepcopy(FAST)
        t.update(改前="/home/someone/before", 改後="/home/someone/after", 指令="cd /home/someone/before && dotnet test")
        t["條件"]["怎麼跑"].update(改前=t["改前"], 改後=t["改後"], 指令=t["指令"])
        made, said = self.packed(problem(SAID), plan=plan(WAITING), files=files(t, patch=PATCH + "+a@corp.example.com\n+ghp_" + "a1B2" * 9 + "\n"))
        self.assertIsNotNone(made, said)
        self.assertNotIn("someone", made["附錄.md"] + made["原始資料/試跑-跑完全部測試.json"])
        self.assertNotRegex(made["原始資料/試跑-跑完全部測試.patch"], "corp.example|ghp_")
        self.assertIn("直接套用會失敗", said)

    def test_other_encodings(self):
        """試改的檔案不是 UTF-8，放進壓縮檔之後一個位元組都不能變。"""
        body = PATCH.encode() + "+註解\n".encode("big5")
        self.assertEqual(pack.safe_patch(body), (body, False))
        cleaned, changed = pack.safe_patch(body + b"+a@corp.example.com\n")
        self.assertTrue(changed and cleaned.startswith(body) and b"corp" not in cleaned)

    def test_settings_are_hidden(self):
        """環境變數可能有密碼：壓縮檔只留名稱，不留內容。前幾次的紀錄也一樣。"""
        t = copy.deepcopy(FAST)
        t["環境變數"] = t["條件"]["怎麼跑"]["環境變數"] = {"DB_PASSWORD": "hunter2"}
        t["之前的"] = [{"結論": "看不出差別", "理由": [], "條件": copy.deepcopy(t["條件"]), "每一次": []}]
        made, said = self.packed(problem(SAID), plan=plan(WAITING), files=files(t))
        self.assertIsNotNone(made, said)
        self.assertNotIn("hunter2", "".join(made.values()))
        self.assertIn("DB_PASSWORD", made["原始資料/試跑-跑完全部測試.json"])

    def test_verdict_is_worked_out_again(self):
        """紀錄裡留著舊的結論：交付的檔案要用現在的紀錄重新算，下次比較才不會讀到舊的。"""
        half = {**copy.deepcopy(FAST), "結論": trial.judge(FAST)}
        half["每一次"] = half["每一次"][:4]
        made, said = self.packed(files=files(half))
        self.assertIsNotNone(made, said)
        self.assertEqual(json.loads(made["原始資料/試跑-跑完全部測試.json"])["結論"]["結論"], "不能下結論")

    def test_tell_who_starts(self):
        """建議試過的話，開工用的文字要說改動放在哪裡。"""
        tried = plan(WAITING, 建議=[{**PLAN["建議"][0], "試跑": ["跑完全部測試"]}])
        self.refused("沒有寫到：試跑-跑完全部測試.patch", report=problem(SAID), plan=tried, files=files(FAST))
        told = START.replace("還沒有試過。", "看壓縮檔的 原始資料/試跑-跑完全部測試.patch。試驗用的，要照專案的規則重寫。")
        self.assertIsNotNone(self.packed(problem(SAID), notes=appendix(start=told), plan=tried, files=files(FAST))[0])


class OtherProof(test_pack.Packing):
    def test_failures(self):
        said = trial.short(FIXED).rstrip("。")
        proof = {"問題": 1, "重點": "可靠度", "把握": "高", "試跑": ["通知測試"]}
        self.assertIsNotNone(self.packed(problem(f"**把握：高**。{said}"), plan=plan(proof), files=files(FIXED))[0])
        rare = counted(2, 0, 70, 名稱="通知測試")
        said = trial.short(rare).rstrip("。")
        self.refused("最高只能寫「中」", report=problem(f"**把握：高**。{said}"), plan=plan(proof), files=files(rare))
        self.assertIsNotNone(self.packed(problem(f"**把握：中**。{said}"), plan=plan({**proof, "把握": "中"}), files=files(rare))[0])

    def test_working_together(self):
        """合作方式：20 筆以上或全部逐筆看過、重看的判斷一樣、找得到造成問題的例子，才能寫高。"""
        seen = {f"#{i}": "有" if i % 3 else "沒有" for i in range(1, 21)}
        again = {k: seen[k] for k in list(seen)[:10]}
        full = {"問題": 1, "重點": "合作方式", "把握": "高", "逐筆看過": seen, "重看": again, "造成問題的例子": "#3 沒有寫清楚，重做了兩個檔案"}
        report = problem("**把握：高**。每一筆都看過")
        made, said = self.packed(report, plan=plan(full))
        self.assertIsNotNone(made, said)
        few = {"#1": "有", "#2": "沒有"}
        self.assertIsNotNone(self.packed(report, plan=plan({**full, "逐筆看過": few, "重看": few, "全部": "這段期間只有 2 份"}))[0])
        for expected, worse in {"只看了 2 筆": {"逐筆看過": few, "重看": few}, "只重看 3 筆": {"重看": dict(list(again.items())[:3])}, "#1 重看的判斷不一樣": {"重看": {**again, "#1": "沒有"}},
                                "造成問題的例子": {"造成問題的例子": ""}}.items():
            self.refused(expected, report=report, plan=plan({**full, **worse}))
        self.refused("最高只能寫「低」", report=report, plan=plan({**full, "逐筆看過": {}}))


    def test_not_proven_yet(self):
        """改後失敗比較少，但可能只是剛好：可以證明問題真的發生過，不能證明修法有效。"""
        ideas = {**PLAN, "建議": [{**PLAN["建議"][0], "試跑": ["通知測試"]}]}
        self.refused("看不出差別，不能當建議的根據", plan=ideas, files=files(counted(2, 0, 70, 名稱="通知測試")))
        self.assertEqual(proof.check_ideas(ideas["建議"], {"通知測試": FIXED}), [])


class Goals(test_pack.Packing):
    NAME = "跑完全部測試比改善前少（%）"

    def goal(self, name=NAME, first=0, wanted=">= 50", hope=87, **sample):
        aimed = {"指標": name, "原本": first, "預期": hope, "目標": wanted, "靠哪幾項": ["1"], "需要": 5, "不能變差": ["等待時間中位數（秒）"]}
        return {**PLAN, "目標": [*PLAN["目標"], aimed], "自己量的": [{"指標": name, "數值": first, "看了幾筆": 5, "怎麼量": "改善前是 abc1234，輪流各跑 5 次", "哪天量的": "2026-03-31", **sample}]}

    def test_seconds_depend_on_the_computer(self):
        """自己量的秒數，換一台電腦就不能比，要改用比例當目標。從紀錄數出來的、沿用上次的不算。"""
        seconds = self.goal("跑完全部測試（秒）", 90, "<= 40", 30)
        report = aims(REPORT, "| 後端測試 | 90 秒 | 40 秒以下 |")
        self.refused("比改善前少（%）", report=report, plan=seconds)
        self.assertNotIn("換一台電腦", self.packed(report, plan=self.goal("跑完全部測試（秒）", 90, "<= 40", 30, 每天幾筆=2))[1])
        made, said = self.packed(aims(REPORT, "| 跑完全部測試比改善前少 | 0% | 50% 以上 |"), plan=self.goal())
        self.assertIsNotNone(made, said)

    def test_number_comes_from_the_trial(self):
        """寫了少幾 %，就要和試跑的一樣：87.4%。"""
        for expected, sample in {"要寫「試跑」": {}, "量到的是 87.4": {"試跑": "跑完全部測試", "數值": 60}}.items():
            self.refused(expected, plan=self.goal(**{"數值": 60, **sample}), files=files(FAST))
        self.assertNotIn("量到的是", self.packed(plan=self.goal(數值=87.4, 試跑="跑完全部測試"), files=files(FAST))[1])

    def test_carried_over(self):
        """上次做完的建議和上次量的數字，沿用到這次：試跑的檔案在上次的壓縮檔裡，不必再有一份。"""
        old = {"指標": self.NAME, "數值": 60, "試跑": "跑完全部測試", "哪天量的": "2026-01-31"}
        this = {"建議": [], "目標": [], "自己量的": [old]}
        self.assertEqual(proof.check_hand(this, {}, set(), [dict(old)]), [])
        for changed in ({"數值": 70}, {"哪天量的": "2026-03-31"}):
            self.assertTrue(proof.check_hand({**this, "自己量的": [{**old, **changed}]}, {}, set(), [old]), changed)
        ideas = {"建議": [{"編號": "1", "做完": "2026-02-01T00:00+00:00", "試跑": ["跑完全部測試"]}, {"編號": "2", "試跑": ["沒有這個"]}]}
        said = proof.check_ideas(pack.fresh(ideas, last={"plan": {}}), {})
        self.assertEqual([x[:4] for x in said], ["建議 2"])


if __name__ == "__main__":
    unittest.main()
